"""列迁移（R9 自 db.py 逐字迁出）：全部幂等 ALTER——旧库升级路径。

init_db() 在 SCHEMA 之后按序调用；二次执行无副作用（test_ddl_contract 幂等用例）。"""
from __future__ import annotations

import sqlite3
from contextvars import ContextVar

from ..textutil import cjk_bigram
from .schema import SCHEMA


def _migrate_qa_doc_mode(conn: sqlite3.Connection) -> None:
    """Round6-P1：qa_logs 加 doc_mode——每模式 SLO（专业/普通文档问答延迟分列）
    的数据源。历史行 doc_mode=''（未知口径，趋势展示时如实标注）。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(qa_logs)")]
    if cols and "doc_mode" not in cols:
        conn.execute("ALTER TABLE qa_logs ADD COLUMN doc_mode TEXT DEFAULT ''")


# 请求作用域 doc_mode（chat 端点 set，log_qa 读）——LLM 调用栈深处无需逐层透传
qa_doc_mode: ContextVar[str] = ContextVar("qa_doc_mode", default="")


def _migrate_chunks_context(conn: sqlite3.Connection) -> None:
    """深挖工程 2.1：chunks 加索引/展示分离列（text_index/section_hier/pages_json/
    vec_ctx）+ 影子全文表 chunks_fts_ctx + 2.3 的 chunk_contexts 缓存表。
    回填口径：text_index 初始回填为 text（none 档语义），vec_ctx 初始为空。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(chunks)")]
    for name, decl in (("text_index", "TEXT DEFAULT ''"),
                       ("section_hier", "TEXT DEFAULT ''"),
                       ("pages_json", "TEXT DEFAULT '[]'"),
                       ("vec_ctx", "BLOB"),
                       ("text_index_llm", "TEXT DEFAULT ''"),
                       ("vec_ctx_llm", "BLOB"),
                       ("figure_id", "TEXT DEFAULT ''"),
                       ("has_formula", "INTEGER DEFAULT 0")):
        if cols and name not in cols:
            conn.execute(f"ALTER TABLE chunks ADD COLUMN {name} {decl}")
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts_ctx USING fts5("
                 "chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61')")
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts_ctx_llm USING fts5("
                 "chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61')")


def _migrate_qa_run_tag(conn: sqlite3.Connection) -> None:
    """深挖工程 0.1：qa_logs 加 run_tag——评测按题归集 LLM 调用次数与 token。
    并发题（compare 并行）各自 set 自己的 contextvar，线程隔离后仍可精确归属。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(qa_logs)")]
    if cols and "run_tag" not in cols:
        conn.execute("ALTER TABLE qa_logs ADD COLUMN run_tag TEXT DEFAULT ''")


# 调用归属标记（评测 set，log_qa 读）：同一题的全部 LLM 调用共享 run_tag
qa_run_tag: ContextVar[str] = ContextVar("qa_run_tag", default="")


def _migrate_tracked_items_meta(conn: sqlite3.Connection) -> None:
    """Round4：tracked_items 加 abstract/citation_count/venue——推荐五分量中
    citation/keyword 此前对追踪候选恒为中性 0.5/标题词（评审指「假分」）；
    abstract 随抓取带入（OAI dc:description / Atom summary），引用数/venue 由
    推荐 S2 批量懒补回填。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(tracked_items)")]
    if not cols:
        return
    for name, decl in {"abstract": "TEXT DEFAULT ''",
                       "citation_count": "INTEGER",
                       "venue": "TEXT DEFAULT ''"}.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE tracked_items ADD COLUMN {name} {decl}")


def _migrate_references_rich(conn: sqlite3.Connection) -> None:
    """Phase 0：references 加结构化列——authors/year/venue/title_norm。
    解析层本就产出 year（旧版落库丢弃）；authors/venue/title_norm 为新增抽取。
    供模块五图谱 title_norm 匹配与模块六写作 References 白名单去重使用。"""
    cols = [r[1] for r in conn.execute('PRAGMA table_info("references")')]
    if not cols:
        return
    add = {
        "authors":    "TEXT DEFAULT ''",   # 作者跨度（title 前段，>180 字符截断 et al.）
        "year":       "INTEGER DEFAULT 0",
        "venue":      "TEXT DEFAULT ''",   # 期刊/会议线索（尾段清洗）
        "title_norm": "TEXT DEFAULT ''",   # 归一标题：白名单/图谱匹配键
    }
    for name, decl in add.items():
        if name not in cols:
            conn.execute(f'ALTER TABLE "references" ADD COLUMN {name} {decl}')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_refs_title_norm ON "references"(title_norm)')


def _migrate_reference_meta(conn: sqlite3.Connection) -> None:
    """深挖工程 1a.4：references 加外部元数据列——year_source（年份来源）、
    ext_source/ext_id/ext_title（外部解析）、citation_count、resolved_at（断点续跑）。
    year_source 语义：''=未标 / 'parse'=解析定年 / 'external'=外部回填——
    backfill_ref_years 只重算 '' 或 'parse' 的行，不冲掉外部年份。"""
    cols = [r[1] for r in conn.execute('PRAGMA table_info("references")')]
    if not cols:
        return
    add = {
        "year_source":     "TEXT DEFAULT ''",
        "ext_source":      "TEXT DEFAULT ''",
        "ext_id":          "TEXT DEFAULT ''",
        "ext_title":       "TEXT DEFAULT ''",
        "citation_count":  "INTEGER DEFAULT 0",
        "resolved_at":     "REAL DEFAULT 0",
    }
    for name, decl in add.items():
        if name not in cols:
            conn.execute(f'ALTER TABLE "references" ADD COLUMN {name} {decl}')


def _migrate_papers_module1(conn: sqlite3.Connection) -> None:
    """旧库升级：papers 加模块一 P0 列（软归档/语义去重/结构化元数据）。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(papers)")]
    if not cols:
        return
    add = {
        "family_id":    "TEXT DEFAULT ''",     # 同族键：arxiv 基 id 优先，否则标题归一
        "status":       "TEXT DEFAULT 'active'",   # active | archived（软归档）
        "superseded_by": "TEXT DEFAULT ''",    # 被谁取代（archived 时指向 canonical）
        "abstract":     "TEXT DEFAULT ''",
        "authors_json": "TEXT DEFAULT '[]'",
        "content_sig":  "BLOB",                # 正文 MinHash 指纹（128×f4）
        "paper_vec":    "BLOB",                # title+abstract 论文级向量（float32 LE）
        "meta_source":  "TEXT DEFAULT ''",     # arxiv_api | llm | heuristic（诚实标注）
    }
    for name, decl in add.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE papers ADD COLUMN {name} {decl}")
    # file_hash 精确去重唯一性（TOCTOU 最后一道防线）→ 已由 _migrate_papers_doc_type
    # 的复合唯一索引 (file_hash, doc_type) 接管：双模式下同一文件允许两种类型各存一份，
    # 单列唯一索引会与「同文件双类型」行冲突（建索引即因重复失败），故此处不再创建。


def _migrate_papers_dedup2(conn: sqlite3.Connection) -> None:
    """旧库升级（9 层方案 L2）：papers 加标识符/元数据列——DOI/年份/ venue。
    metadata.py 三层抽取本就产出这三个字段，落列后进入标识符精确层与 year 特征。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(papers)")]
    if not cols:
        return
    add = {
        "doi":      "TEXT DEFAULT ''",   # 标识符精确层（_norm_doi 归一后比对）
        "pub_year": "INTEGER DEFAULT 0", # year 特征 exp(-|Δ|/3) + LLM 判重提示
        "venue":    "TEXT DEFAULT ''",   # LLM 判重提示（期刊/会议线索）
    }
    for name, decl in add.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE papers ADD COLUMN {name} {decl}")


def _migrate_papers_doc_type(conn: sqlite3.Connection) -> None:
    """双模式：papers 加 doc_type 列——paper（学术文献，默认）| general（普通文档）。
    存量库不加数据迁移：DEFAULT 'paper' 天然把全部既有文档归入专业模式。
    file_hash 唯一索引升级为 (file_hash, doc_type) 复合唯一：同一文件允许
    以两种类型各存一份，同类型内并发去重防线不变。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(papers)")]
    if not cols:
        return
    if "doc_type" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN doc_type TEXT DEFAULT 'paper'")
    idx = {r[1] for r in conn.execute("PRAGMA index_list(papers)")}
    if "idx_papers_file_hash" in idx:
        conn.execute("DROP INDEX idx_papers_file_hash")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_papers_file_type_hash "
                 "ON papers(file_hash, doc_type)")


def _migrate_qa_prompt_version(conn: sqlite3.Connection) -> None:
    """旧库升级：qa_logs 加 prompt_version 列（Prompt 审计，4.5）。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(qa_logs)")]
    if cols and "prompt_version" not in cols:
        conn.execute("ALTER TABLE qa_logs ADD COLUMN prompt_version TEXT DEFAULT ''")


def _migrate_cjk_index(conn: sqlite3.Connection) -> None:
    """旧库升级：chunks 加 text_cjk 列并回填，FTS 重建到 text_cjk（无需重解析 PDF）。

    回填幂等且无条件（审查批 #5）：只补 text_cjk 为 NULL/'' 的行——此前 gated on
    「列刚加上」的标记，进程若死在 ALTER 提交后、回填完成前，回填会被永久跳过。
    已迁移库上这是一次空集 SELECT，启动开销可忽略。
    FTS 回填（审查批 #4）：行数落后时只补缺失的 chunk_id（此前全量重插会让
    已入索引的 chunk 重复出现，同 chunk 被召回多次、BM25 失真）；并在确有重复时
    先按 chunk_id 去重（保留最小 rowid）。两条语句均幂等，3.8k 行量级毫秒级。"""

    chunk_cols = [r[1] for r in conn.execute("PRAGMA table_info(chunks)")]
    if chunk_cols and "text_cjk" not in chunk_cols:
        conn.execute("ALTER TABLE chunks ADD COLUMN text_cjk TEXT DEFAULT ''")
    fts_cols = [r[1] for r in conn.execute("PRAGMA table_info(chunks_fts)")]
    if fts_cols and "text" in fts_cols and "text_cjk" not in fts_cols:
        conn.execute("DROP TABLE chunks_fts")     # 旧列名 text → 重建为新 schema
        conn.executescript(SCHEMA)
    # text_cjk 回填：无条件、幂等（只动空行；同一行并发下也只写相同值）
    empty = conn.execute(
        "SELECT id, text FROM chunks WHERE text_cjk IS NULL OR text_cjk=''").fetchall()
    for r in empty:
        conn.execute(
            "UPDATE chunks SET text_cjk=? WHERE id=? AND (text_cjk IS NULL OR text_cjk='')",
            (cjk_bigram(r["text"]), r["id"]))
    # FTS 重复行治理：同 chunk_id 只保留最小 rowid（仅确有重复时执行，幂等）。
    # 两段式（先物化保留集入 TEMP 表再删）——SQLite 对「DELETE 的子查询读同一张
    # 被删表」明确不保证行为，不能直接写 NOT IN (SELECT ... FROM chunks_fts)。
    dups = conn.execute("SELECT COUNT(*) FROM (SELECT chunk_id FROM chunks_fts "
                        "GROUP BY chunk_id HAVING COUNT(*) > 1)").fetchone()[0]
    if dups:
        # IF NOT EXISTS + 先清空：上一轮若在 CREATE 与 DROP 之间中断，同名临时表会残留
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS _fts_keep (rid INTEGER)")
        conn.execute("DELETE FROM _fts_keep")
        conn.execute("INSERT INTO _fts_keep(rid) SELECT MIN(rowid) FROM chunks_fts GROUP BY chunk_id")
        conn.execute("DELETE FROM chunks_fts WHERE rowid NOT IN (SELECT rid FROM _fts_keep)")
        conn.execute("DROP TABLE _fts_keep")
    # FTS 孤儿行（chunk 已删、索引行还在）：既让已删除的块仍可被检索到，也会让下面的
    # 缺失探测失真。子查询读的是 chunks（另一张表），可直接 NOT IN。
    conn.execute("DELETE FROM chunks_fts WHERE chunk_id NOT IN (SELECT id FROM chunks)")
    # FTS 缺行 → 只回填缺失的 chunk_id（一条 INSERT ... SELECT，不再全量重插）。
    # 触发条件按「是否存在缺失的 id」判断，而不是比较两张表的总行数——总数比较在 FTS
    # 存在孤儿行时会误判为「已齐」，真正缺失的行永远补不上。
    missing = conn.execute(
        "SELECT 1 FROM chunks WHERE id NOT IN (SELECT chunk_id FROM chunks_fts) LIMIT 1"
    ).fetchone()
    if missing:
        conn.execute(
            "INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) "
            "SELECT id, paper_id, COALESCE(NULLIF(text_cjk,''), text) FROM chunks "
            "WHERE id NOT IN (SELECT chunk_id FROM chunks_fts) ORDER BY paper_id, seq")


def _migrate_indexes(conn: sqlite3.Connection) -> None:
    """审查批（#9/#16）：高频聚合/过滤列补索引 + future_checks 去重键。

    全部 CREATE INDEX IF NOT EXISTS（幂等，二次执行零副作用）；在 init_db 末尾调用，
    此时 qa_logs/jobs/recommendations/annotations（表 DDL 已随 SCHEMA 建立）均存在。
    future_checks 先按 idea_sig 去重（每组保留 checked_at 最新、平局取更大 rowid——
    同一请求批量落库共享同一时间戳），再加唯一索引：此后 graph_routes 的
    INSERT OR REPLACE 才是真正的按去重键 upsert。"""
    conn.execute("CREATE INDEX IF NOT EXISTS idx_qa_logs_ts ON qa_logs(ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_recommendations_user ON recommendations(user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_annotations_user_paper "
                 "ON annotations(user_id, paper_id)")
    # references 按论文取（详情页 / 图谱批量连边）：此前没有 paper_id 索引，EXPLAIN 为全表 SCAN
    conn.execute('CREATE INDEX IF NOT EXISTS idx_refs_paper ON "references"(paper_id, idx)')
    # 记忆事件流按用户 + 时间倒序取（/api/memory 时间线、漂移检测与巩固 worker 每轮都调）
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_ev_user_ts ON memory_events(user_id, ts)")
    # future_checks 按 idea_sig 去重（幂等：仅确有重复时执行）。
    # 同样两段式：保留集（每组 checked_at 最新，平局取更大 rowid——同一请求批量
    # 落库共享同一时间戳）先物化进 TEMP 表，再按 rowid NOT IN 删除——
    # DELETE 子查询不得读被删表本身（SQLite 不保证该行为，实测会多删）。
    dups = conn.execute(
        "SELECT COUNT(*) - COUNT(DISTINCT idea_sig) FROM future_checks").fetchone()[0]
    if dups:
        # IF NOT EXISTS + 先清空：上一轮若在 CREATE 与 DROP 之间中断，同名临时表会残留
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS _fc_keep (rid INTEGER)")
        conn.execute("DELETE FROM _fc_keep")
        conn.execute(
            "INSERT INTO _fc_keep(rid) "
            "SELECT f1.rowid FROM future_checks f1 WHERE NOT EXISTS ("
            " SELECT 1 FROM future_checks f2 WHERE f2.idea_sig = f1.idea_sig"
            " AND (f2.checked_at > f1.checked_at"
            "      OR (f2.checked_at = f1.checked_at AND f2.rowid > f1.rowid)))")
        conn.execute("DELETE FROM future_checks WHERE rowid NOT IN (SELECT rid FROM _fc_keep)")
        conn.execute("DROP TABLE _fc_keep")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_future_checks_sig "
                 "ON future_checks(idea_sig)")


def _migrate_writing_drafts_v6(conn: sqlite3.Connection) -> None:
    """V6（纵向拓展方针）：writing_drafts 加可验证写作列——status/steps 支撑
    提纲确认→分节起草→断点续跑；claims_json/coverage_json 存每节校验产物；
    topic/prompt_version/model 归因。旧行（一次性框架）status 缺省 'done'，
    迁移幂等，旧行为零变化。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(writing_drafts)")]
    for name, decl in (("status", "TEXT DEFAULT 'done'"),
                       ("steps", "TEXT DEFAULT '[]'"),
                       ("topic", "TEXT DEFAULT ''"),
                       ("claims_json", "TEXT DEFAULT '{}'"),
                       ("coverage_json", "TEXT DEFAULT '{}'"),
                       ("prompt_version", "TEXT DEFAULT ''"),
                       ("model", "TEXT DEFAULT ''"),
                       ("updated_at", "REAL")):
        if cols and name not in cols:
            conn.execute(f"ALTER TABLE writing_drafts ADD COLUMN {name} {decl}")


def _migrate_translations_v9(conn: sqlite3.Connection) -> None:
    """V9（纵向拓展方针）：translations 加保真列——fidelity_json（警告清单）、
    fidelity_ok（无 high 级警告；与 format_ok 正交，占位符口径不动）、
    alignment_json（句级对齐）。幂等 ALTER，旧行 NULL=未测（如实口径）。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(translations)")]
    for name, decl in (("fidelity_json", "TEXT"),
                       ("fidelity_ok", "INTEGER"),
                       ("alignment_json", "TEXT")):
        if cols and name not in cols:
            conn.execute(f"ALTER TABLE translations ADD COLUMN {name} {decl}")
