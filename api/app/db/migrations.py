"""列迁移（R9 自 db.py 逐字迁出）：全部幂等 ALTER——旧库升级路径。

init_db() 在 SCHEMA 之后按序调用；二次执行无副作用（test_ddl_contract 幂等用例）。"""
from __future__ import annotations

import base64
import json
import sqlite3
import time
from contextvars import ContextVar

from ..log import logger
from ..textutil import cjk_bigram

# F2：FTS 与 chunks 内容一次性重新同步的 marker（存 PRAGMA user_version，不动表/DDL）。
_FTS_SYNC_VERSION = 1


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



# ---------- F3/F4 去重归档公共件（只读内容表；FTS 虚表/影子表绝不直接改） ----------

_PAPER_DERIVED_TABLES = ("chunks", "references", "translations", "jobs",
                         "figure_descs", "formula_reads")
_FTS_SHADOW_SUFFIXES = ("_data", "_idx", "_content", "_docsize", "_config")


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def _virtual_tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND lower(sql) LIKE 'create virtual table%'")}


def _fts_chunk_tables(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND lower(sql) LIKE 'create virtual table%' "
        "AND name LIKE 'chunks_fts%' ORDER BY name")]


def _fetch_dicts(conn: sqlite3.Connection, sql: str,
                 params: tuple = ()) -> list[dict]:
    """与 row_factory 无关的查询：返回 [{列名: 值}]（Row / tuple 连接都兼容）。"""
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description or []]
    return [dict(zip(cols, tuple(r))) for r in cur.fetchall()]


def _row_identifier(row: dict):
    """归档键标识：优先 id 列，否则 rowid 别名。"""
    return row["id"] if row.get("id") is not None else row["__rowid__"]


def _json_safe_row(row: dict) -> dict:
    out: dict = {}
    for key, val in row.items():
        if isinstance(val, (bytes, bytearray, memoryview)):
            out[key] = {"__bytes_b64__": base64.b64encode(bytes(val)).decode("ascii")}
        else:
            out[key] = val
    return out


def _archive_row(conn: sqlite3.Connection, table: str, row: dict,
                 key_id: object, reason: str) -> str:
    """把将被删除的行整行 JSON 归档到既有 meta 表；返回 meta key（恢复可按 key 取回）。"""
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL, "
                 "ts REAL NOT NULL DEFAULT 0)")
    key = f"dup_archive:{table}:{key_id}"
    payload = _json_safe_row(row)
    payload["_archived_at"] = time.time()
    payload["_archive_reason"] = reason
    payload["_original_table"] = table
    conn.execute("INSERT OR REPLACE INTO meta(key,value,ts) VALUES(?,?,?)",
                 (key, json.dumps(payload, ensure_ascii=False), time.time()))
    return key


def _paper_derived_score(conn: sqlite3.Connection, paper_id: str,
                         tables: set[str]) -> int:
    score = 0
    for t in _PAPER_DERIVED_TABLES:
        if t in tables:
            score += conn.execute(f'SELECT COUNT(*) FROM "{t}" WHERE paper_id=?',
                                  (paper_id,)).fetchone()[0]
    if "dedup_alerts" in tables:
        score += conn.execute(
            "SELECT COUNT(*) FROM dedup_alerts WHERE new_paper_id=? OR existing_paper_id=?",
            (paper_id, paper_id)).fetchone()[0]
    if "version_diffs" in tables:
        score += conn.execute(
            "SELECT COUNT(*) FROM version_diffs WHERE base_id=? OR target_id=?",
            (paper_id, paper_id)).fetchone()[0]
    return score


def _repoint_chunks_and_fts(conn: sqlite3.Connection, loser: str, winner: str,
                            stats: dict) -> None:
    """F3 chunks 改挂：只 UPDATE 内容表 chunks；FTS 虚表不直接 UPDATE，按行删除重建。"""
    if "chunks" not in _table_names(conn):
        return
    affected = [r[0] for r in conn.execute("SELECT id FROM chunks WHERE paper_id=?",
                                           (loser,))]
    if not affected:
        return
    affected_set = set(affected)
    conn.execute("UPDATE chunks SET paper_id=? WHERE paper_id=?", (winner, loser))
    stats["repointed"] += len(affected)
    stats["chunks"] += len(affected)
    for t in _fts_chunk_tables(conn):
        cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')}
        if not {"chunk_id", "paper_id", "text_cjk"} <= cols:
            continue
        old_rows = conn.execute(
            f'SELECT chunk_id, text_cjk FROM "{t}" WHERE paper_id=?', (loser,)).fetchall()
        conn.execute(f'DELETE FROM "{t}" WHERE paper_id=?', (loser,))
        if t == "chunks_fts":
            # 与 F2 同一口径：主 FTS 文本按 chunks 的有效 text_cjk（回退 text）重建
            for cid in affected:
                row = conn.execute(
                    "SELECT COALESCE(NULLIF(text_cjk, ''), text) FROM chunks WHERE id=?",
                    (cid,)).fetchone()
                if row:
                    conn.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) "
                                 "VALUES(?,?,?)", (cid, winner, row[0]))
                    stats["fts_rows"] += 1
        else:
            # ctx/llm 影子 FTS 保留其文本，仅换挂 winner（受影响 chunk 的旧行重建）
            for cid, txt in old_rows:
                if cid in affected_set:
                    conn.execute(f'INSERT INTO "{t}"(chunk_id,paper_id,text_cjk) '
                                 "VALUES(?,?,?)", (cid, winner, txt))
                    stats["fts_rows"] += 1


def _repoint_loser_references(conn: sqlite3.Connection, loser: str, winner: str) -> dict:
    """把 loser 的派生行改挂 winner；联合唯一键冲突残留归档后删（返回统计）。"""
    stats = {"repointed": 0, "conflicts": [], "fts_rows": 0, "chunks": 0}
    tables = _table_names(conn)
    virtual = _virtual_tables(conn)
    shadow = {f"{v}{sfx}" for v in virtual for sfx in _FTS_SHADOW_SUFFIXES}
    _repoint_chunks_and_fts(conn, loser, winner, stats)
    for t in sorted(tables):
        if t == "chunks" or t in virtual or t in shadow:
            continue
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
        if "paper_id" not in cols:
            continue
        cur = conn.execute(f'UPDATE OR IGNORE "{t}" SET paper_id=? WHERE paper_id=?',
                           (winner, loser))
        if cur.rowcount and cur.rowcount > 0:
            stats["repointed"] += cur.rowcount
        leftovers = _fetch_dicts(
            conn, f'SELECT rowid AS __rowid__, * FROM "{t}" WHERE paper_id=?',
            (loser,))
        for r in leftovers:
            rid = _row_identifier(r)
            stats["conflicts"].append(_archive_row(
                conn, t, r, f"{rid}", f"paper_dup_conflict:{loser}->{winner}"))
            conn.execute(f'DELETE FROM "{t}" WHERE rowid=?', (r["__rowid__"],))
    for table, ca, cb in (("dedup_alerts", "new_paper_id", "existing_paper_id"),
                          ("version_diffs", "base_id", "target_id"),
                          ("graph_adj", "src", "dst")):
        if table not in tables:
            continue
        for col in (ca, cb):
            cur = conn.execute(f'UPDATE OR IGNORE "{table}" SET "{col}"=? WHERE "{col}"=?',
                               (winner, loser))
            if cur.rowcount and cur.rowcount > 0:
                stats["repointed"] += cur.rowcount
        leftover = _fetch_dicts(
            conn, f'SELECT rowid AS __rowid__, * FROM "{table}" '
            f'WHERE "{ca}"=? OR "{cb}"=? OR ("{ca}"=? AND "{cb}"=?)',
            (loser, loser, winner, winner))
        for r in leftover:
            rid = _row_identifier(r)
            stats["conflicts"].append(_archive_row(
                conn, table, r, f"{rid}", f"paper_dup_conflict:{loser}->{winner}"))
            conn.execute(f'DELETE FROM "{table}" WHERE rowid=?', (r["__rowid__"],))
    return stats

def _migrate_papers_doc_type(conn: sqlite3.Connection) -> None:
    """双模式：papers 加 doc_type 列——paper（学术文献，默认）| general（普通文档）。
    存量库不加数据迁移：DEFAULT 'paper' 天然把全部既有文档归入专业模式。
    file_hash 唯一索引升级为 (file_hash, doc_type) 复合唯一：同一文件允许
    以两种类型各存一份，同类型内并发去重防线不变。

    F3：唯一索引已存在 → O(1) 跳过；缺失且确有重复组时先修复再建索引：
    winner = created_at 最新 → 派生数据量最多 → id 字典序；loser 整行归档进
    meta(dup_archive:papers:<id>)，派生行改挂 winner（FTS 虚表/影子表不直接改，
    由 chunks 内容表重建受影响行），联合唯一键冲突残留归档后删，再删 loser。
    已知限制：文件路径仅在归档中保留、磁盘文件不删除（日志注明「文件未删除」）；
    只存在于 JSON 载荷里的 paper_id（如记忆事件 content）不自动改挂，审计请按归档
    loser id 检索。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(papers)")]
    if not cols:
        return
    if "doc_type" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN doc_type TEXT DEFAULT 'paper'")
    idx = {r[1] for r in conn.execute("PRAGMA index_list(papers)")}
    if "idx_papers_file_hash" in idx:
        conn.execute("DROP INDEX idx_papers_file_hash")
    if "idx_papers_file_type_hash" in idx:
        return   # 已建唯一索引：正常启动不再扫描重复/删除
    dup_groups = conn.execute(
        "SELECT file_hash, doc_type FROM papers GROUP BY file_hash, doc_type "
        "HAVING COUNT(*) > 1").fetchall()
    if dup_groups:
        tables = _table_names(conn)
        for grp in dup_groups:
            fh, dt = grp[0], grp[1]
            rows = _fetch_dicts(
                conn, "SELECT rowid AS __rowid__, * FROM papers "
                "WHERE file_hash IS ? AND doc_type IS ?", (fh, dt))
            if len(rows) < 2:
                continue

            def _rank(r: dict) -> tuple:
                try:
                    created = float(r["created_at"] or 0)
                except (TypeError, ValueError):
                    created = 0.0
                return (-created, -_paper_derived_score(conn, r["id"], tables), str(r["id"]))

            ordered = sorted(rows, key=_rank)
            winner = ordered[0]
            for loser in ordered[1:]:
                arch_key = _archive_row(conn, "papers", loser, loser["id"],
                                        f"papers_duplicate:{fh}:{dt}")
                stats = _repoint_loser_references(conn, loser["id"], winner["id"])
                conn.execute("DELETE FROM papers WHERE id=?", (loser["id"],))
                logger.warning(
                    f"papers 重复键 (file_hash={fh!r}, doc_type={dt!r})：保留 {winner['id']}，"
                    f"归档并删除 {loser['id']}（归档 {arch_key}；改挂 {stats['repointed']} 行"
                    f"（含 chunks {stats['chunks']} / FTS 重建 {stats['fts_rows']}）；"
                    f"唯一键冲突归档删除 {len(stats['conflicts'])} 行；"
                    f"文件未删除；JSON 载荷内 paper_id 引用未自动改挂，"
                    f"审计请按归档 loser id 检索）", module="db")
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
        # F1：手工重建 chunks_fts，不再 executescript(SCHEMA)——后者会隐式 COMMIT
        # 挂起事务，使外层迁移事务无法回滚（失败留下「部分提交 + FTS 缺失」）。
        conn.execute("DROP TABLE chunks_fts")
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5("
            "chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61')")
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
    # F2：已有 FTS 行不按 chunks.text_cjk 重新同步（半迁移/旧库脏文本会永久残留）。
    # 低成本一次性修复：只在该库未做过内容同步（marker 未置位）时比较一次；
    # 有漂移才整表重建 FTS（O(n) 一次），无漂移只花了比较成本后置 marker；
    # 此后每次启动只读 PRAGMA user_version（O(1)）跳过本段，不重扫/不重建。
    if conn.execute("PRAGMA user_version").fetchone()[0] < _FTS_SYNC_VERSION:
        stale = conn.execute(
            "SELECT 1 FROM chunks c JOIN chunks_fts f ON f.chunk_id = c.id "
            "WHERE f.text_cjk != COALESCE(NULLIF(c.text_cjk, ''), c.text) LIMIT 1"
        ).fetchone()
        if stale:
            conn.execute("DELETE FROM chunks_fts")
            conn.execute(
                "INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) "
                "SELECT id, paper_id, COALESCE(NULLIF(text_cjk,''), text) FROM chunks "
                "ORDER BY paper_id, seq")
        conn.execute(f"PRAGMA user_version = {_FTS_SYNC_VERSION}")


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
    # F4：future_checks 按 idea_sig 去重（幂等；索引已存在 → O(1) 完全跳过）。
    # 仅索引缺失时探测重复组：保留 checked_at 最新（NULL 视为最旧，平局取大 rowid）；
    # loser 整行归档 meta(dup_archive:future_checks:<id>) 后删除，再建唯一索引。
    fc_idx = {r[1] for r in conn.execute("PRAGMA index_list(future_checks)")}
    if "idx_future_checks_sig" not in fc_idx:
        groups = conn.execute(
            "SELECT idea_sig FROM future_checks GROUP BY idea_sig HAVING COUNT(*) > 1"
        ).fetchall()
        for grp in groups:
            sig = grp[0]
            rows = _fetch_dicts(
                conn, "SELECT rowid AS __rowid__, * FROM future_checks WHERE idea_sig IS ? "
                "ORDER BY (checked_at IS NULL) ASC, COALESCE(checked_at, -9e18) DESC, "
                "rowid DESC", (sig,))
            if len(rows) < 2:
                continue
            keep = rows[0]
            deleted: list[str] = []
            for r in rows[1:]:
                rid = _row_identifier(r)
                _archive_row(conn, "future_checks", r, str(rid),
                             f"future_checks_duplicate:{sig}")
                conn.execute("DELETE FROM future_checks WHERE rowid=?", (r["__rowid__"],))
                deleted.append(str(rid))
            logger.warning(
                f"future_checks 重复 idea_sig={sig!r}：保留 {keep['id']}，"
                f"归档并删除 {deleted}（NULL checked_at 视为最旧；"
                f"归档 meta=dup_archive:future_checks:<id>；"
                f"JSON 载荷内引用不自动改挂，请按归档 id 审计）", module="db")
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
