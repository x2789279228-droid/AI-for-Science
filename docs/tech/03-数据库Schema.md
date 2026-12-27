# 03 · 数据库 Schema

> **用途**：Meridian — 科研助手 Agent 持久层的完整 Schema 参考：表清单与分域、逐表列 / 索引 / 关联、FTS5 虚表与影子表机制、迁移与加固（F1–F5）、备份恢复入口。
> **读者**：参赛者、评委、后续维护与二次开发人员。
> **更新日期**：2026-12-27。
> **对应代码版本**：`main @ d8495bdc`（2026-12-27；代码与 CI 的最后一次提交，其后仅文档提交；结构以 `api/app/db/schema.py`、`api/app/db/migrations.py`、`api/app/db/__init__.py` 与 `fresh-db-inventory.json` 为准）。

---

## 1. 概览

### 1.1 存储形态

| 项 | 事实 | 出处 |
|---|---|---|
| 引擎 | SQLite（单文件库），Python 标准库 `sqlite3` | `api/app/db/_runtime.py` |
| 主库路径 | `data/scholar.db`（`DB_PATH = DATA_DIR / "scholar.db"`；`DATA_DIR` 可用 `SCHOLAR_DATA_DIR` 覆盖） | `api/app/config.py` |
| 断点库 | `data/checkpoints.db`（LangGraph `SqliteSaver`，与主库分离，不在本文表清单内） | `api/app/config.py` `CHECKPOINT_DB_PATH`、`api/app/agents/checkpointer.py` |
| 日志模式 | `PRAGMA journal_mode=WAL`（每个连接建立时执行）；`busy_timeout=30000`、`foreign_keys=ON`、`temp_store=MEMORY` | `_runtime.py::connect()` |
| 写事务 | 进程内全局 `_write_lock` + `tx()` 上下文：成功 `commit`，任何 `BaseException` 退出都回滚；同线程嵌套 `tx()` 显式抛 `RuntimeError`（防死锁） | `_runtime.py` |
| 并发口径 | 单进程内写串行化（单写者）；无 Redis / Postgres / 独立向量库 | `_runtime.py`、`docs/落地架构说明.md` |
| 外键 | Schema **未声明任何 SQL `FOREIGN KEY`**（`fresh-db-inventory.json` 全部表 `foreign_keys: []`）；`PRAGMA foreign_keys=ON` 已开启但不约束；级联删除 / 派生行改挂由应用层（`api/app/library/cleanup.py`、`api/app/db/migrations.py`、`api/app/library/dedup.py` 等）实现 | 见各表「外键与关联」 |
| 视图 / 触发器 | 0 个视图、0 个触发器（`fresh-db-inventory.json` `views: []`、`triggers: []`） | 同上 |

### 1.2 结构计数（2026-12-27 10:53，`fresh-db-inventory.json`）

| 对象类 | 数量 | 说明 |
|---|---|---|
| 常规表 | **45** | `api/app/db/schema.py` 的 `SCHEMA` 建表（`CREATE TABLE IF NOT EXISTS`，幂等） |
| FTS5 虚表 | **3** | `chunks_fts`、`chunks_fts_ctx`、`chunks_fts_ctx_llm`（各带 5 张影子表） |
| FTS5 影子表 | **15** | 每张虚表的 `_data / _idx / _content / _docsize / _config`（FTS5 内部存储） |
| 内部表 | **1** | `sqlite_sequence`（`AUTOINCREMENT` 序列） |
| 合计（`sqlite_master` 中的表对象） | **64** | `45 + 3 + 15 + 1` |
| 索引对象 | **78** | 含 32 个显式命名索引（`SCHEMA` 23 条 `CREATE INDEX` + 迁移追加 9 条）+ 46 个 `UNIQUE` / 主键自动索引（`sqlite_autoindex_*`） |
| 校验 | `PRAGMA integrity_check = ok` | 在全新临时库上跑 `init_db()` 导出 |

> **另有 4 张运行时建表**（不在 `init_db()` 的 45 张之内，随首次使用在 `lifespan` / 首次调用时建）：`chat_threads`、`chat_conversations`（`api/app/threads_store.py::init()`）与 `trace_events`、`trace_event_rows`（`api/app/trace_store.py::init()`）。它们同样落在 `data/scholar.db`，列在下文 §4.3，复跑 `db_inventory.py` 只覆盖 `init_db()` 的 45 张。

### 1.3 按域分组的表清单（45 张常规表）

| 域 | 表（数量） | 说明 |
|---|---|---|
| 文献与解析 | `papers`、`references`、`jobs`、`dedup_alerts`、`version_diffs`、`citation_intents`、`annotations`（7） | 文献主表、参考文献条目、后台任务、去重预警、DiffLens 差异缓存、引用意图、读书台划线 |
| 检索索引 | `chunks`、`chunk_contexts`、`figure_descs`、`formula_reads`、`embed_ledger`、`media_vecs`（6） + 3 张 FTS5 虚表 | 检索块（三套索引文本 + 向量）、LLM 上下文句缓存、图描述缓存、公式读法缓存、向量引擎账本、视觉向量；FTS5 三虚表见 §5 |
| 问答与审计 | `qa_logs`、`answer_cache`、`artifacts`、`health_snapshots`、`meta`（5） + 运行时 `chat_threads`、`chat_conversations`、`trace_events`、`trace_event_rows` | 调用审计、答案级缓存、V1 校验清单、健康评分快照、持久化键值；运行时为线程账本与回放账本 |
| 翻译 | `translations`、`terminology`、`translation_exports`（3） | 块级译文缓存、全局术语表、导出审计 |
| 图谱与论断 | `graph_adj`、`claims`、`claim_evidence`、`claim_edges`、`claim_aliases`、`claim_vectors`、`kg_entities`、`kg_mentions`、`kg_edges`、`kg_papers`、`kg_communities`、`survey_reports`、`future_checks`（13） | 文献邻接、V2 论断图谱 6 表、GraphRAG 实体图 5 表、领域综述缓存、外部进展核查 |
| 记忆 | `memory_events`、`entities`、`memory_edges`（3） | 模块七时间线事件、记忆层实体消解、记忆因果 / 时序边 |
| 推荐与追踪 | `tracking_subscriptions`、`tracked_items`、`user_profiles`、`recommendations`、`recommend_feedback`（5） | arXiv 订阅与条目、匿名多用户画像、推荐流水、赞踩反馈 |
| 产物与系统 | `writing_drafts`、`csv_datasets`、`viz_artifacts`（3） | 写作草稿（框架 / 可验证写作）、CSV 数据集、图表与图注产物 |

### 1.4 命名与存储约定

- **主键**：业务主表用 `TEXT PRIMARY KEY`（无 `AUTOINCREMENT`）；`db.new_id(prefix)` 生成 `prefix + uuid4().hex[:12]`（如 `p_`、`job_`、`da_`、`vd_`、`an_`、`art_`、`kge_`、`fc_`、`sr_`、`va_`、`wd_`、`ts_`、`ti_`、`r_` 等）。日志 / 明细类表用 `INTEGER PRIMARY KEY AUTOINCREMENT`（如 `qa_logs`、`translations`、`claim_edges`、`claim_evidence`、`recommend_feedback`）；`memory_events` 为 TEXT 主键。
- **JSON 列**：命名 `*_json` 或语义名（如 `scores`、`data`、`steps`），以 TEXT 存 JSON；读取处在 `api/app/**` 解析，解析失败按空值降级。
- **向量列**：`BLOB`（float32 小端，`vec / vec_ctx / vec_ctx_llm / paper_vec / media_vecs.vec / claim_vectors.vec`）。
- **时间列**：`REAL`（UTC epoch 秒，`db.now()` / `time.time()`）；`memory_events.ts` 等对外输出 ISO 8601（+08:00）。
- **页码**：DB / DocIR 内部 0 基；`annotations.page`、`kg_mentions.page` 存 DocIR 页（0 基），`/api/kg/entity` 出参 +1 为 1 基；SSE 对外统一 1 基。
- **软归档**：`papers.status`（`active` / `archived`）替代物理删除；硬删除走 `library/cleanup.py::delete_paper` 级联清理。

---

## 2. 分域 ER 图（逻辑关联，非 SQL 外键）

> 说明：数据库未声明 SQL 外键；下图为**逻辑关联**（按列名 / 业务语义），用于阅读与排障。

### 2.1 文献与解析 / 检索索引

```mermaid
erDiagram
    papers ||--o{ chunks : "paper_id"
    papers ||--o{ references_list : "references.paper_id"
    papers ||--o{ jobs : "paper_id"
    papers ||--o{ annotations : "paper_id"
    papers ||--o{ dedup_alerts : "new/existing_paper_id"
    papers ||--o{ version_diffs : "base/target_id"
    papers ||--o{ figure_descs : "paper_id"
    papers ||--o{ formula_reads : "paper_id"
    papers ||--o{ chunk_contexts : "paper_id"
    papers ||--o{ embed_ledger : "paper_id"
    papers ||--o{ media_vecs : "paper_id"
    papers ||--o{ citation_intents : "paper_id+idx"
    chunks ||--o| chunks_fts : "chunk_id"
    chunks ||--o| chunks_fts_ctx : "chunk_id"
    chunks ||--o| chunks_fts_ctx_llm : "chunk_id"
    papers {
        TEXT id PK
        TEXT title
        TEXT doc_type
        TEXT status
        TEXT family_id
        TEXT file_hash
    }
    chunks {
        TEXT id PK
        TEXT paper_id
        INTEGER seq
        TEXT text
        TEXT text_cjk
    }
    jobs {
        TEXT id PK
        TEXT paper_id
        TEXT kind
        TEXT status
    }
    dedup_alerts {
        TEXT id PK
        TEXT new_paper_id
        TEXT existing_paper_id
        TEXT status
    }
    version_diffs {
        TEXT id PK
        TEXT base_id
        TEXT target_id
    }
    annotations {
        TEXT id PK
        TEXT user_id
        TEXT paper_id
        TEXT block_id
    }
    references_list {
        TEXT id PK
        TEXT paper_id
        INTEGER idx
        TEXT title_norm
    }
```

### 2.2 问答与审计（含运行时 4 表）

```mermaid
erDiagram
    chat_conversations ||--o{ chat_threads : "conversation_id"
    chat_threads ||--o| trace_events : "thread_id"
    trace_events ||--o{ trace_event_rows : "thread_id"
    chat_threads ||--o{ artifacts : "thread_id"
    chat_threads ||--o{ answer_cache : "key(由请求派生)"
    papers ||--o{ chat_threads : "paper_ids_json(逻辑)"
    qa_logs {
        INTEGER id PK
        REAL ts
        TEXT module
        TEXT prompt_version
        TEXT run_tag
        TEXT doc_mode
    }
    chat_threads {
        TEXT thread_id PK
        TEXT conversation_id
        INTEGER turn
        TEXT status
    }
    chat_conversations {
        TEXT conversation_id PK
        TEXT title
    }
    trace_events {
        TEXT thread_id PK
        TEXT conversation_id
        INTEGER turn
        TEXT events_json
    }
    trace_event_rows {
        INTEGER rowid PK
        TEXT thread_id
        TEXT kind
    }
    answer_cache {
        TEXT key PK
        TEXT question
        TEXT answer
        INTEGER hits
    }
    artifacts {
        TEXT id PK
        TEXT type
        TEXT thread_id
        TEXT manifest_sha256
    }
    health_snapshots {
        TEXT date PK
        REAL total
        TEXT git_head
    }
    meta {
        TEXT key PK
        TEXT value
    }
```

### 2.3 翻译 / 图谱与论断

```mermaid
erDiagram
    papers ||--o{ translations : "paper_id"
    papers ||--o{ translation_exports : "paper_id"
    terms_terminology ||--o{ translations : "术语优先(逻辑)"
    claims ||--o{ claim_evidence : "claim_id"
    claims ||--o{ claim_edges : "src/dst_claim_id"
    claims ||--o{ claim_vectors : "claim_id"
    claim_aliases }o--|| claims : "claim_id"
    kg_entities ||--o{ kg_mentions : "entity_id"
    chunks ||--o{ kg_mentions : "chunk_id"
    kg_entities ||--o{ kg_edges : "src/dst"
    kg_communities ||--o{ kg_entities : "community(逻辑)"
    kg_papers ||--o{ kg_entities : "LLM 抽取账本(逻辑)"
    papers ||--o{ graph_adj : "src/dst"
    claims {
        TEXT id PK
        TEXT text_norm
        TEXT text_hash
        TEXT paper_id
        REAL last_seen
    }
    claim_evidence {
        INTEGER id PK
        TEXT claim_id
        TEXT chunk_id
        TEXT status
    }
    claim_edges {
        INTEGER id PK
        TEXT src_claim_id
        TEXT dst_claim_id
        TEXT relation
    }
    claim_vectors {
        TEXT claim_id PK
        TEXT model PK
        BLOB vec
    }
    claim_aliases {
        TEXT alias_hash PK
        TEXT claim_id
        TEXT method
    }
    kg_entities {
        TEXT id PK
        TEXT name
        TEXT type
        REAL degree
        INTEGER community
    }
    kg_mentions {
        TEXT entity_id PK
        TEXT chunk_id PK
        INTEGER page
    }
    kg_edges {
        TEXT src PK
        TEXT dst PK
        TEXT relation PK
    }
    kg_papers {
        TEXT paper_id PK
        TEXT llm_status
    }
    kg_communities {
        TEXT sig PK
        INTEGER community_id PK
        TEXT summary_status
    }
    graph_adj {
        TEXT src PK
        TEXT dst PK
        TEXT kind PK
    }
    translations {
        INTEGER id PK
        TEXT paper_id
        TEXT block_id
        TEXT lang
        TEXT src_hash
    }
    terms_terminology {
        TEXT term
        TEXT translation
    }
    translation_exports {
        TEXT id PK
        TEXT paper_id
        TEXT fmt
    }
```

### 2.4 记忆 / 推荐与追踪 / 产物与系统

```mermaid
erDiagram
    memory_events ||--o{ memory_edges : "src/dst"
    memory_events ||--o{ entities : "entities_json(逻辑)"
    tracking_subscriptions ||--o{ tracked_items : "sub_id"
    recommendations ||--o{ recommend_feedback : "rec_id"
    csv_datasets ||--o{ viz_artifacts : "dataset_id"
    papers ||--o{ recommend_feedback : "title 关键词(逻辑)"
    memory_events {
        TEXT id PK
        TEXT user_id
        TEXT kind
        TEXT status
        TEXT source
        REAL ts
    }
    entities {
        TEXT id PK
        TEXT user_id
        TEXT canonical_name
    }
    memory_edges {
        TEXT id PK
        TEXT src
        TEXT dst
        TEXT relation
        TEXT status
    }
    tracking_subscriptions {
        TEXT id PK
        TEXT query_type
        TEXT value
        REAL last_run
    }
    tracked_items {
        TEXT id PK
        TEXT sub_id
        TEXT arxiv_id
        TEXT status
    }
    user_profiles {
        TEXT user_id PK
        TEXT keywords
    }
    recommendations {
        TEXT id PK
        TEXT user_id
        TEXT title
        TEXT scores
    }
    recommend_feedback {
        INTEGER id PK
        TEXT rec_id
        INTEGER vote
    }
    writing_drafts {
        TEXT id PK
        TEXT status
        TEXT steps
    }
    csv_datasets {
        TEXT id PK
        TEXT name
        INTEGER row_count
    }
    viz_artifacts {
        TEXT id PK
        TEXT dataset_id
        TEXT spec
    }
```

---

## 3. 逐表说明（每张表一节）

> 格式：**用途** → **列**（名 / 类型 / 约束 / 含义）→ **索引**（名称 / 列 / 是否唯一）→ **外键与关联**。约束列中 `PK`=主键、`NOT NULL`=非空、`DEFAULT x`=默认值；表级 `UNIQUE(...)` 的自动索引在各表索引行注明。含义核实自 `schema.py` 注释、`migrations.py` 迁移注释与 `api/app/**` 读写代码；未能进一步核实的列标注「用途见 `<文件>`」。

### 3.1 文献与解析

#### 1. `papers` — 文献主表

**用途**：学术文献（`doc_type=paper`）与普通文档（`doc_type=general`）主记录；软归档 / 版本族 / 元数据 / 向量指纹均挂在此表。`api/app/db/schema.py`、`api/app/library/upload.py`、`api/app/services/library.py`。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 论文 id（`p_` + 12 hex） |
| `title` | TEXT | NOT NULL, DEFAULT `''` | 标题（上传时由文件名生成，解析 / 改名回填） |
| `arxiv_id` | TEXT | DEFAULT `''` | arXiv 编号（可带版本号） |
| `file_path` | TEXT | NOT NULL | 上传 PDF 的存放路径（宿主绝对路径；出参不暴露） |
| `file_hash` | TEXT | NOT NULL | PDF 内容 SHA-256（精确去重键，与 `doc_type` 联合唯一） |
| `page_count` | INTEGER | DEFAULT 0 | 页数 |
| `docir_path` | TEXT | DEFAULT `''` | DocIR JSON 落盘路径（空 = 未解析） |
| `version` | TEXT | DEFAULT `''` | 版本号（族视图排序键 `_ver_int`） |
| `supersedes` | TEXT | DEFAULT `''` | 本版取代的旧版 `paper_id` |
| `created_at` | REAL | NOT NULL | 入库时间 epoch |
| `meta_json` | TEXT | DEFAULT `'{}'` | 解析元数据 JSON（含 `orig_filename` 等；出参详情剥离） |
| `doc_type` | TEXT | DEFAULT `'paper'` | 文档类型：`paper`（学术文献）\| `general`（普通文档）；迁移 `_migrate_papers_doc_type` |
| `family_id` | TEXT | DEFAULT `''` | 同族键（arXiv 基 id 优先，否则标题归一） |
| `status` | TEXT | DEFAULT `'active'` | `active` \| `archived`（软归档） |
| `superseded_by` | TEXT | DEFAULT `''` | 被谁取代（archived 时指向 canonical / 新版） |
| `abstract` | TEXT | DEFAULT `''` | 摘要 |
| `authors_json` | TEXT | DEFAULT `'[]'` | 作者列表 JSON |
| `content_sig` | BLOB | — | 正文 MinHash 指纹（128×f4） |
| `paper_vec` | BLOB | — | title+abstract 论文级向量（float32 LE） |
| `meta_source` | TEXT | DEFAULT `''` | 元数据来源（`arxiv_api` \| `llm` \| `heuristic`，可追加 `crossref` 等） |
| `doi` | TEXT | DEFAULT `''` | DOI（标识符精确层） |
| `pub_year` | INTEGER | DEFAULT 0 | 发表年份 |
| `venue` | TEXT | DEFAULT `''` | 期刊 / 会议线索 |

**索引**：`idx_papers_file_type_hash`（`file_hash, doc_type`，**唯一**；由迁移 `_migrate_papers_doc_type` 创建）；主键自动索引 `sqlite_autoindex_papers_1`（`id`，TEXT 主键非 rowid 别名）。**外键与关联**：无 SQL 外键；被 `chunks / references / jobs / translations / annotations / dedup_alerts / version_diffs / figures…` 等以 `paper_id` 逻辑引用；`family_id` 关联同族成员。

#### 2. `references` — 参考文献条目

**用途**：解析产出的参考文献列表（单篇内按 `idx` 排序），供引用含金量、图谱、星野、写作白名单使用。表名是 SQL 关键字，SQL 中需引号 `"references"`。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 条目 id（`db.new_id` 生成） |
| `paper_id` | TEXT | NOT NULL | 所属论文 id |
| `idx` | INTEGER | — | 条目在参考文献列表中的序号 |
| `raw` | TEXT | — | 原始条目文本 |
| `title` | TEXT | DEFAULT `''` | 解析出的标题 |
| `arxiv_id` | TEXT | DEFAULT `''` | 解析出的 arXiv 编号 |
| `doi` | TEXT | DEFAULT `''` | 解析出的 DOI |
| `year_source` | TEXT | DEFAULT `''` | 年份来源：`''` 未标 \| `parse` 解析定年 \| `external` 外部回填 |
| `ext_source` | TEXT | DEFAULT `''` | 外部元数据源（1a.4 回填） |
| `ext_id` | TEXT | DEFAULT `''` | 外部元数据 id |
| `ext_title` | TEXT | DEFAULT `''` | 外部元数据标题 |
| `citation_count` | INTEGER | DEFAULT 0 | 外部引用数 |
| `resolved_at` | REAL | DEFAULT 0 | 外部解析时间（断点续跑锚点） |
| `authors` | TEXT | DEFAULT `''` | 作者跨度文本（title 前段，>180 字符截断 et al.） |
| `year` | INTEGER | DEFAULT 0 | 年份 |
| `venue` | TEXT | DEFAULT `''` | 期刊 / 会议线索（尾段清洗） |
| `title_norm` | TEXT | DEFAULT `''` | 归一标题（白名单 / 图谱 / 星野匹配键） |

**索引**：`idx_refs_paper`（`paper_id, idx`，非唯一）；`idx_refs_title_norm`（`title_norm`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `papers.id`；`citation_intents` 按 `(paper_id, idx)` 关联。

#### 3. `jobs` — 后台任务

**用途**：解析 / 版本差异 / 图描述 / 续建索引等后台作业的状态账本（`jobs.start()` worker 消费）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 任务 id（`job_` + 12 hex） |
| `paper_id` | TEXT | DEFAULT `''` | 相关论文 id |
| `kind` | TEXT | NOT NULL | 任务类型（`parse` \| `version_diff` \| `figure_desc` \| `index_tail` 等，见 `api/app/jobs.py`） |
| `status` | TEXT | NOT NULL, DEFAULT `'queued'` | `queued` \| `running` \| `cancel_requested` \| `done` \| `error` \| `cancelled` |
| `progress` | REAL | DEFAULT 0 | 进度 0..1 |
| `message` | TEXT | DEFAULT `''` | 状态消息（落库前脱敏路径，`records.update_job`） |
| `payload` | TEXT | DEFAULT `'{}'` | 任务载荷 JSON |
| `created_at` | REAL | NOT NULL | 创建时间 |
| `updated_at` | REAL | NOT NULL | 更新时间 |

**索引**：`idx_jobs_kind_paper`（`kind, paper_id, created_at`，非唯一）；`idx_jobs_created`（`created_at`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `papers.id`。

#### 4. `dedup_alerts` — 内容级去重预警

**用途**：语义去重命中后的双向 pending 预警与三态决策终态（`covered` / `kept` / `coexisted`）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 预警 id（`da_` + 12 hex） |
| `new_paper_id` | TEXT | NOT NULL | 新上传侧论文 id |
| `existing_paper_id` | TEXT | NOT NULL | 既有侧论文 id |
| `score` | REAL | DEFAULT 0 | 加权精判总分 |
| `breakdown_json` | TEXT | DEFAULT `'{}'` | 特征分量 JSON（`{title, vector, author, minhash, containment, ngram, rerank, llm, year}` + 旗标） |
| `reason` | TEXT | DEFAULT `''` | 触发理由 / 摘要 |
| `status` | TEXT | NOT NULL, DEFAULT `'pending'` | `pending` \| `covered` \| `kept` \| `coexisted`（LLM 判异族否决 → pending 直接删除） |
| `created_at` | REAL | NOT NULL | 创建时间 |
| `decided_at` | REAL | — | 决策时间（终态写入） |

**索引**：`idx_dedup_new`（`new_paper_id, status`，非唯一）；`idx_dedup_existing`（`existing_paper_id, status`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `papers.id`（双侧）。

#### 5. `version_diffs` — DiffLens 版本差异缓存

**用途**：任意两版本（`base_id` → `target_id`）差异结果的落库缓存（paired with `jobs.kind='version_diff'`）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 差异记录 id（`vd_` + 12 hex） |
| `base_id` | TEXT | NOT NULL | 旧版本 paper_id |
| `target_id` | TEXT | NOT NULL | 新版本 paper_id |
| `stats_json` | TEXT | DEFAULT `'{}'` | 摘要统计（`sections_changed / paras_changed / numbers_changed` 等） |
| `payload_json` | TEXT | DEFAULT `'{}'` | 完整对齐 diff 载荷（前端 DiffLens 渲染） |
| `created_at` | REAL | NOT NULL | 创建 / 更新时间 |

**索引**：UNIQUE `(base_id, target_id)` 自动索引（`sqlite_autoindex_version_diffs_1/2`）；主键自动索引；无显式命名索引。**外键与关联**：逻辑关联 `papers.id`。

#### 6. `citation_intents` — 出向引用意图

**用途**：引用意图五档落库（按 `(paper_id, idx, prompt_version)` 幂等；同版本重复打开零 LLM 调用）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `idx` | INTEGER | NOT NULL | 参考文献条目序号 |
| `prompt_version` | TEXT | NOT NULL, DEFAULT `''` | 意图判定 Prompt 版本 |
| `intent` | TEXT | NOT NULL, DEFAULT `'perfunctory'` | `background` \| `uses` \| `compares` \| `critiques` \| `perfunctory` |
| `created_at` | REAL | NOT NULL | 写入时间 |

**索引**：UNIQUE `(paper_id, idx, prompt_version)` 自动索引；主键自动索引。**外键与关联**：逻辑关联 `papers.id` 与 `references(paper_id, idx)`。

#### 7. `annotations` — 读书台划线 / 批注

**用途**：DocIR 块级锚点（`block_id` + `bbox`）的划线 / 批注持久化；按 `X-User-Id` 分桶。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 批注 id（`an_` + 12 hex） |
| `user_id` | TEXT | NOT NULL, DEFAULT `''` | 匿名用户桶（`X-User-Id` 或 `local`） |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `block_id` | TEXT | DEFAULT `''` | DocIR 块 id（缺省时仅按 page 记录） |
| `page` | INTEGER | DEFAULT 1 | 1 基人读页码 |
| `quote` | TEXT | DEFAULT `''` | 划线原文（服务端截 400 字符） |
| `note` | TEXT | DEFAULT `''` | 批注（截 400 字符） |
| `bbox_json` | TEXT | DEFAULT `'[]'` | 块级归一化 bbox `[x0,y0,x1,y1]`（≤4 个有限浮点） |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：`idx_annotations_user_paper`（`user_id, paper_id`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `papers.id` 与 `chunks.block_ids`。

### 3.2 检索索引

#### 8. `chunks` — 检索块

**用途**：解析后的最小检索单元（文本 + 三套索引文本 + 对应向量），FTS / dense / 混合检索的数据源。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 块 id（稳定 `chunk_id`） |
| `paper_id` | TEXT | NOT NULL | 所属论文 id |
| `seq` | INTEGER | NOT NULL | 块在篇内序号 |
| `text` | TEXT | NOT NULL | 展示文本 |
| `text_cjk` | TEXT | DEFAULT `''` | CJK bigram 预切文本（FTS 中文命中） |
| `page` | INTEGER | — | 0 基页码 |
| `bbox_json` | TEXT | DEFAULT `'[]'` | 归一化 bbox 列表 JSON |
| `section_path` | TEXT | DEFAULT `''` | 章节路径 |
| `block_ids` | TEXT | DEFAULT `'[]'` | 关联 DocIR 块 id 列表 JSON |
| `kind` | TEXT | DEFAULT `'detail'` | `detail` \| `summary` \| `table` |
| `vec` | BLOB | — | dense 向量（float32 LE） |
| `text_index` | TEXT | DEFAULT `''` | 索引文本（`none` 档；展示 / 检索分离） |
| `section_hier` | TEXT | DEFAULT `''` | 层级章节路径（`" › "` 连接） |
| `pages_json` | TEXT | DEFAULT `'[]'` | 块跨越的页列表 JSON |
| `vec_ctx` | BLOB | — | `title_section` 档索引文本向量 |
| `text_index_llm` | TEXT | DEFAULT `''` | `llm` 档索引文本（title 前缀 + LLM 上下文句） |
| `vec_ctx_llm` | BLOB | — | `llm` 档索引文本向量 |
| `figure_id` | TEXT | DEFAULT `''` | 图块的 DocIR figure id（`f*`） |
| `has_formula` | INTEGER | DEFAULT 0 | 含公式块标记（检索加成触发） |

**索引**：`idx_chunks_paper`（`paper_id, seq`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `papers.id`；三张 FTS 虚表按 `chunk_id` 对应；`kg_mentions.chunk_id`、`claim_evidence.chunk_id`、`media_vecs.chunk_id` 逻辑引用。

#### 9. `chunk_contexts` — LLM 上下文句缓存

**用途**：`CHUNK_CONTEXT_MODE=llm` 档的 LLM 上下文句缓存（`block_key` 命中即跳过 LLM，可中断续跑）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `block_key` | TEXT | NOT NULL | 块键 |
| `prompt_version` | TEXT | NOT NULL, DEFAULT `''` | 上下文生成 Prompt 版本 |
| `model` | TEXT | DEFAULT `''` | 产出模型 |
| `context` | TEXT | DEFAULT `''` | 上下文句 |
| `guard_dropped` | INTEGER | DEFAULT 0 | 护栏丢弃标记（1 = 已丢弃） |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：UNIQUE `(paper_id, block_key)` 自动索引；主键自动索引。**外键与关联**：逻辑关联 `papers.id`。

#### 10. `figure_descs` — 图描述缓存

**用途**：深挖工程 3.2 的图描述缓存（`figure_key = sha1(paper_id, figure_id, 图片字节哈希)`，图片变了重算）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `figure_key` | TEXT | NOT NULL | 图内容签名键 |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `figure_id` | TEXT | NOT NULL | DocIR 图 id |
| `model` | TEXT | DEFAULT `''` | 产出模型 |
| `prompt_version` | TEXT | NOT NULL, DEFAULT `''` | Prompt 版本 |
| `descr` | TEXT | DEFAULT `''` | 图描述 |
| `has_readout` | INTEGER | DEFAULT 0 | 描述含模型读数（诚实风险标记） |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：UNIQUE `(paper_id, figure_id)` 自动索引；主键自动索引。**外键与关联**：逻辑关联 `papers.id`、DocIR `figures[].id`。

#### 11. `formula_reads` — 公式读法缓存

**用途**：公式读法缓存（`block_key = sha1(latex 与 prompt_version)`）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `block_key` | TEXT | NOT NULL | latex + Prompt 版本签名键 |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `block_id` | TEXT | NOT NULL | DocIR 块 id |
| `model` | TEXT | DEFAULT `''` | 产出模型 |
| `prompt_version` | TEXT | NOT NULL, DEFAULT `''` | Prompt 版本 |
| `reading` | TEXT | DEFAULT `''` | 公式读法文本 |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：UNIQUE `(paper_id, block_id)` 自动索引；主键自动索引。**外键与关联**：逻辑关联 `papers.id`、`chunks.block_ids`。

#### 12. `embed_ledger` — 向量引擎账本

**用途**：每篇每列的向量由哪个嵌入模型产出（换文本引擎时按篇判定是否需重嵌）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `paper_id` | TEXT | PK（复合） | 论文 id |
| `col` | TEXT | PK（复合） | `vec` \| `vec_ctx` \| `vec_ctx_llm` \| `paper_vec` |
| `model` | TEXT | NOT NULL | 产出该列向量的嵌入模型名 |
| `dim` | INTEGER | DEFAULT 0 | 向量维度（字节数 / 4） |
| `n` | INTEGER | DEFAULT 0 | 该列非空向量数 |
| `built_at` | REAL | NOT NULL | 写入 / 构建时间 |

**索引**：复合主键自动索引；无显式命名索引。**外键与关联**：逻辑关联 `papers.id` 与 `chunks`。

#### 13. `media_vecs` — 视觉向量

**用途**：四通道检索的视觉通道——图 / 表 / 公式块的图像向量（由视觉引擎多模态端点产出，与文本向量空间独立）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `chunk_id` | TEXT | PK | 块 id（每块一行） |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `modality` | TEXT | NOT NULL | `figure` \| `table` \| `formula` |
| `model` | TEXT | NOT NULL | 视觉引擎型号（换引擎后旧行不参与检索） |
| `vec` | BLOB | — | 图像向量（float32 LE） |
| `img_sig` | TEXT | DEFAULT `''` | 裁图内容签名（sha1 前 16 位；未变不重算） |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：`idx_media_vecs_paper`（`paper_id, model`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `chunks.id`、`papers.id`。

### 3.3 问答与审计

#### 14. `qa_logs` — 调用审计日志

**用途**：LLM / 问答调用审计（模块、token、耗时、guardrail、prompt 版本、评测归属、文档模式）；`/api/audit/prompts`、`/api/metrics`、健康报告的聚合源。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `ts` | REAL | NOT NULL | 调用时间 epoch |
| `module` | TEXT | NOT NULL | 调用模块（qa / translate / memory / discover 等） |
| `model` | TEXT | DEFAULT `''` | 模型名 |
| `question` | TEXT | DEFAULT `''` | 问题（截 2000 字符，`records.log_qa`） |
| `prompt` | TEXT | DEFAULT `''` | 提示词摘要（截 4000 字符） |
| `answer` | TEXT | DEFAULT `''` | 回答（截 8000 字符） |
| `prompt_tokens` | INTEGER | DEFAULT 0 | 输入 token |
| `completion_tokens` | INTEGER | DEFAULT 0 | 输出 token |
| `latency_ms` | INTEGER | DEFAULT 0 | 延迟毫秒 |
| `guardrail` | TEXT | DEFAULT `''` | guardrail 字符串（如 `graph:…;…`） |
| `prompt_version` | TEXT | DEFAULT `''` | 本次调用 Prompt 版本（`doc_mode` / `run_tag` 经迁移补列） |
| `run_tag` | TEXT | DEFAULT `''` | 调用归属标记（评测按会话归集；生产为 conversation_id；迁移 `_migrate_qa_run_tag`） |
| `doc_mode` | TEXT | DEFAULT `''` | 文档模式（`paper` \| `general` \| `''` 未知；迁移 `_migrate_qa_doc_mode`） |

**索引**：`idx_qa_logs_ts`（`ts`，非唯一）；主键自动索引。**外键与关联**：无（审计独立表）；`run_tag` 与 `chat_threads.conversation_id` 逻辑对应。

#### 15. `answer_cache` — 答案级缓存

**用途**：P6 答案级缓存（命中断路：0 次 LLM；键含问题、选文、模式、思考档、模型、Prompt 版本、`data_revision`、`memory_revision`）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `key` | TEXT | PK | 缓存键（sha256） |
| `question` | TEXT | NOT NULL | 归一化后的问题文本（展示 / 调试用） |
| `paper_ids_json` | TEXT | NOT NULL | 排序后的选文 id 列表 JSON |
| `doc_mode` | TEXT | NOT NULL | 文档模式 |
| `thinking_effort` | TEXT | NOT NULL | 思考档位（auto / off / low / deep） |
| `model` | TEXT | NOT NULL | 模型名 |
| `prompt_version` | TEXT | NOT NULL | Prompt 版本 |
| `data_revision` | INTEGER | NOT NULL | 数据修订号（写路径 bump） |
| `memory_revision` | INTEGER | NOT NULL | 记忆修订号 |
| `answer` | TEXT | NOT NULL | 缓存答案 |
| `claims_json` | TEXT | DEFAULT `'[]'` | claims JSON |
| `guardrails_json` | TEXT | DEFAULT `'[]'` | guardrails JSON |
| `mode` | TEXT | DEFAULT `''` | `generative` \| `extractive` \| `refusal` |
| `anchors_json` | TEXT | DEFAULT `'{}'` | `E#` → 溯源锚点 JSON |
| `trace_json` | TEXT | DEFAULT `'[]'` | 收尾 trace 卡片（可空） |
| `created_at` | REAL | NOT NULL | 写入时间 |
| `hits` | INTEGER | DEFAULT 0 | 命中计数 |

**索引**：`idx_answer_cache_created`（`created_at`，非唯一）；主键自动索引。**外键与关联**：无（键由请求派生）。

#### 16. `artifacts` — V1 产物证据清单

**用途**：V1 校验总线每次产物级校验写一行（`answer/survey/writing_section/translation/memory_brief/community_summary/future_check`）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 产物 id（`art_` + 12 hex） |
| `type` | TEXT | NOT NULL | 产物类型（见上） |
| `thread_id` | TEXT | DEFAULT `''` | 所属线程 / 会话句柄 |
| `text_hash` | TEXT | NOT NULL | 产物文本归一化 SHA-256（= manifest.text_sha256） |
| `claims_json` | TEXT | DEFAULT `'[]'` | verify.py 产物 claims 全量 |
| `guardrails_json` | TEXT | DEFAULT `'[]'` | guardrails 列表 |
| `manifest_json` | TEXT | NOT NULL | 确定性证据清单 JSON（键排序 / 无时间戳） |
| `manifest_sha256` | TEXT | NOT NULL | 清单自身指纹（防篡改校验） |
| `model` | TEXT | DEFAULT `''` | 模型 |
| `prompt_version` | TEXT | DEFAULT `''` | Prompt 版本 |
| `paper_ids_json` | TEXT | DEFAULT `'[]'` | 关联论文 id 列表 |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：`idx_artifacts_thread`（`thread_id, created_at`，非唯一）；`idx_artifacts_type`（`type, created_at`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `chat_threads.thread_id`、`claims.artifact_id`。

#### 17. `health_snapshots` — 健康评分卡日快照

**用途**：`/api/health-report` 按日 upsert 的快照（`date` 主键，把「此刻健康分」变成时间序列；样本不足 / 置灰的日子也记）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `date` | TEXT | PK | 日期 `YYYY-MM-DD`（本地时区） |
| `ts` | REAL | NOT NULL | 最近一次写入时刻 |
| `total` | REAL | — | 当日总分（样本不足 / 置灰为 NULL） |
| `runtime_total` | REAL | — | 运行时可观测口径的分项总分（用途见 `api/app/services/health.py`） |
| `coverage` | REAL | — | 观测到的权重占比 |
| `scores_json` | TEXT | DEFAULT `'{}'` | 各维度分数 `{维度: {value, n, state}}` |
| `alerts_json` | TEXT | DEFAULT `'[]'` | 警报列表 JSON |
| `insufficient` | INTEGER | DEFAULT 0 | 样本不足标记 |
| `greyed` | INTEGER | DEFAULT 0 | 置灰标记 |
| `git_head` | TEXT | DEFAULT `''` | 写入时 git HEAD（分数波动的归因线索） |

**索引**：主键自动索引；无显式命名索引。**外键与关联**：无。

#### 18. `meta` — 持久化键值元信息

**用途**：跨进程真相源：`data_revision` / `memory_revision`；迁移去重归档（`dup_archive:<table>:<id>`）；`_archive_row` 写入（`migrations.py`）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `key` | TEXT | PK | 键（如 `data_revision`、`memory_revision`、`dup_archive:papers:<id>`） |
| `value` | TEXT | NOT NULL | 值（JSON 或标量文本） |
| `ts` | REAL | NOT NULL, DEFAULT 0 | 写入时间 |

**索引**：主键自动索引；无显式命名索引。**外键与关联**：无。

#### 19–22. 运行时建表（不在 `init_db()` 的 45 张之内）

> 由 `api/app/threads_store.py::init()`（`lifespan` 内调用）与 `api/app/trace_store.py::init()`（首次使用 / `get_trace`）幂等建表；同库 `data/scholar.db`。`db_inventory.py` 只跑 `init_db()`，故它们不计入 45 张，但线上库一定存在。

##### 19. `chat_threads` — 会话线程账本
**用途**：断点续跑的状态账本（`thread_id = <conversation_id>:<turn>`）；图状态本体在 `checkpoints.db`。来源 `api/app/threads_store.py`。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `thread_id` | TEXT | PK | 线程 id（`conversation_id:turn`） |
| `conversation_id` | TEXT | NOT NULL | 会话 id |
| `turn` | INTEGER | NOT NULL | 轮次（从 1 递增） |
| `question` | TEXT | NOT NULL | 问题全文 |
| `paper_ids_json` | TEXT | NOT NULL, DEFAULT `'[]'` | 选文 id 列表 JSON |
| `status` | TEXT | NOT NULL, DEFAULT `'running'` | `running` \| `done` \| `failed` |
| `error` | TEXT | DEFAULT `''` | 失败原因（截 500 字符） |
| `answer` | TEXT | DEFAULT `''` | 答案（截 8000 字符） |
| `doc_mode` | TEXT | NOT NULL, DEFAULT `''` | `paper` \| `general` \| `''`（legacy，两模式均可见） |
| `resume_attempts` | INTEGER | NOT NULL, DEFAULT 0 | 已恢复次数（上限 3，`MAX_RESUME_ATTEMPTS`） |
| `created_at` | REAL | NOT NULL | 创建时间 |
| `updated_at` | REAL | NOT NULL | 更新时间 |

**索引**：`idx_threads_conv`（`conversation_id, turn`，非唯一）；`idx_threads_status`（`status`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `trace_events.thread_id`、`artifacts.thread_id`。

##### 20. `chat_conversations` — 会话标题覆盖
**用途**：ChatGLM 式会话侧栏的重命名标题（核心账本 `chat_threads` 不动）。来源 `threads_store.py`。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `conversation_id` | TEXT | PK | 会话 id |
| `title` | TEXT | NOT NULL, DEFAULT `''` | 自定义标题（≤80 字符） |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：主键自动索引。**外键与关联**：逻辑关联 `chat_threads.conversation_id`。

##### 21. `trace_events` — 回放账本基座
**用途**：问答事件流回放（`/api/qa/{trace_id}`）的 base 快照；`events_json` 为压缩后的整段 JSON（P10 追加式改造）。来源 `api/app/trace_store.py`。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `thread_id` | TEXT | PK | 线程 id（= trace_id） |
| `conversation_id` | TEXT | NOT NULL, DEFAULT `''` | 会话 id |
| `turn` | INTEGER | NOT NULL, DEFAULT 0 | 轮次 |
| `question` | TEXT | NOT NULL, DEFAULT `''` | 问题 |
| `status` | TEXT | NOT NULL, DEFAULT `'running'` | `running` \| `done` \| `failed` |
| `events_json` | TEXT | NOT NULL, DEFAULT `'[]'` | 事件 JSON 数组（base；旧库整段历史天然兼容） |
| `n_events` | INTEGER | NOT NULL, DEFAULT 0 | 事件总量计数（追加式账本；迁移补列） |
| `updated_at` | REAL | NOT NULL | 更新时间 |

**索引**：`idx_trace_conv`（`conversation_id, updated_at`，非唯一）；`idx_trace_updated`（`updated_at`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `chat_threads.thread_id`；追加行在 `trace_event_rows`。

##### 22. `trace_event_rows` — 追加式回放行
**用途**：未合并的事件追加行（只追加，单行 JSON；超过 256 行摊还压缩回 `trace_events.events_json`）。来源 `trace_store.py`。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `rowid` | INTEGER | PK AUTOINCREMENT | 追加序号 |
| `thread_id` | TEXT | NOT NULL | 线程 id |
| `kind` | TEXT | NOT NULL | 事件名（`final` / `trail` 等） |
| `data_json` | TEXT | NOT NULL | 事件载荷 JSON |
| `ts` | REAL | NOT NULL | 追加时间戳 |

**索引**：`idx_trace_rows_thread`（`thread_id, rowid`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `trace_events.thread_id`（删除 / 剪枝连带清行）。

### 3.4 翻译

#### 23. `translations` — 块级译文缓存

**用途**：块级译文缓存（`src_hash` 命中即跳过 LLM → 可中断续译）；V9 追加保真 / 对齐列。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `block_id` | TEXT | NOT NULL | 块 id |
| `lang` | TEXT | NOT NULL, DEFAULT `'zh'` | 语言键：`zh` \| `en` \| 复合键 `zh|academic` 等（`cache_key(lang, mode)`；`zh|academic` 兼容 legacy `zh`） |
| `text` | TEXT | NOT NULL | 译文文本 |
| `src_hash` | TEXT | NOT NULL | 源块文本哈希（新鲜度：只下发与当前 DocIR 一致的译文） |
| `format_ok` | INTEGER | NOT NULL, DEFAULT 1 | 占位符校验通过 = 1；不通过 = 0 |
| `created_at` | REAL | NOT NULL | 创建时间 |
| `fidelity_json` | TEXT | — | 保真警告 JSON（V9 迁移补列；旧行 NULL = 未测） |
| `fidelity_ok` | INTEGER | — | 无 high 级警告 = 1 / 有 = 0（旧行 NULL） |
| `alignment_json` | TEXT | — | 句级对齐 JSON（V9 迁移补列；旧行 NULL） |

**索引**：UNIQUE `(paper_id, block_id, lang)` 自动索引；主键自动索引。**外键与关联**：逻辑关联 `papers.id`、`chunks.id`（`block_id`）。

#### 24. `terminology` — 全局术语表

**用途**：术语全文译法一致（同一 `term` 全局唯一；手动 CRUD / 划词自动 / 导入）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `term` | TEXT | NOT NULL | 术语（唯一） |
| `translation` | TEXT | NOT NULL | 标准译法 |
| `source` | TEXT | DEFAULT `'manual'` | `manual` \| `selection` \| `import` |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：UNIQUE `(term)` 自动索引；主键自动索引。**外键与关联**：无。

#### 25. `translation_exports` — 导出审计

**用途**：译文导出（PDF / MD / HTML）的审计记录。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 导出记录 id |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `fmt` | TEXT | NOT NULL | `pdf` \| `md` \| `html` |
| `target_lang` | TEXT | NOT NULL, DEFAULT `'zh'` | `zh` \| `en` |
| `mode` | TEXT | NOT NULL, DEFAULT `'academic'` | `academic` \| `literal` |
| `layout` | TEXT | NOT NULL, DEFAULT `'overlay'` | `overlay` \| `bilingual` \| `mono` |
| `path` | TEXT | NOT NULL | 导出文件路径 |
| `pages` | INTEGER | DEFAULT 0 | 导出页数（PDF） |
| `replaced` | INTEGER | DEFAULT 0 | 原位替换块数 |
| `overflow_count` | INTEGER | DEFAULT 0 | 溢出块数 |
| `created_at` | REAL | NOT NULL | 导出时间 |

**索引**：主键自动索引；无显式命名索引。**外键与关联**：逻辑关联 `papers.id`。

### 3.5 图谱与论断

#### 26. `graph_adj` — 文献关系邻接

**用途**：文献关系邻接索引（图通道篇级扩展：`cites` / `cocites` / `shares_entities` / `same_community` 等）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `src` | TEXT | PK（复合） | 论文 id（源） |
| `dst` | TEXT | PK（复合） | 论文 id（目标） |
| `kind` | TEXT | PK（复合） | 关系类型（`cites` / `cocites` / `shares_entities` / `same_community` 等） |
| `weight` | REAL | DEFAULT 1 | 边权 |
| `evidence_json` | TEXT | DEFAULT `'{}'` | 证据 JSON |

**索引**：`idx_graph_adj_src`（`src, kind`，非唯一）；复合主键自动索引。**外键与关联**：逻辑关联 `papers.id`（源 / 目标）。

#### 27. `claims` — V2 论断节点

**用途**：论断级证据图谱节点（只做展示 / 审计 / 冲突分析，**不进检索通道**）；确定性 id = `clm_<sha1(text_norm+scope)[:12]>`。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 论断 id（`clm_` + 12 hex） |
| `text_norm` | TEXT | NOT NULL | 归一化原文（空白 / 全角归一） |
| `text_hash` | TEXT | NOT NULL | 归一化文本哈希（近似合并键） |
| `scope` | TEXT | DEFAULT `''` | `paper` / `experiment` / `dataset`（抽取期缺省空） |
| `polarity` | TEXT | DEFAULT `'positive'` | `positive` / `negative` / `qualified` |
| `paper_id` | TEXT | DEFAULT `''` | 首证据归属论文 id |
| `first_seen` | REAL | NOT NULL | 首次出现时间 |
| `last_seen` | REAL | NOT NULL | 最近出现时间 |
| `support_count` | INTEGER | DEFAULT 0 | 支持计数 |
| `conflict_count` | INTEGER | DEFAULT 0 | 冲突计数 |
| `artifact_id` | TEXT | DEFAULT `''` | 来源产物 id |
| `thread_id` | TEXT | DEFAULT `''` | 来源线程 id |

**索引**：`idx_claims_paper`（`paper_id, last_seen`，非唯一）；`idx_claims_hash`（`text_hash`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `claims`→`claim_evidence` / `claim_edges` / `claim_vectors` / `claim_aliases`；`papers.id`。

#### 28. `claim_evidence` — 论断证据链

**用途**：论断的证据块引用（稳定 `chunk_id`；`E#` 是会话内编号不落库）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `claim_id` | TEXT | NOT NULL | 论断 id |
| `chunk_id` | TEXT | NOT NULL | 稳定块引用 |
| `paper_id` | TEXT | DEFAULT `''` | 论文 id |
| `page` | INTEGER | — | 页码（0 基） |
| `quote` | TEXT | DEFAULT `''` | 引文原文 |
| `quote_sha256` | TEXT | DEFAULT `''` | 引文哈希 |
| `status` | TEXT | DEFAULT `''` | `supported` / `needs_check` / `unsupported` / `absent` |
| `artifact_id` | TEXT | DEFAULT `''` | 来源产物 id |
| `seen_at` | REAL | NOT NULL | 记录时间 |

**索引**：`idx_claim_evidence_claim`（`claim_id`，非唯一）；`idx_claim_evidence_chunk`（`chunk_id`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `claims.id`、`chunks.id`。

#### 29. `claim_edges` — 论断关系边

**用途**：论断间关系（`supports` / `contradicts` / `extends` / `replicates`）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `src_claim_id` | TEXT | NOT NULL | 源论断 id |
| `dst_claim_id` | TEXT | NOT NULL | 目标论断 id |
| `relation` | TEXT | NOT NULL | `supports` \| `contradicts` \| `extends` \| `replicates` |
| `confidence` | REAL | DEFAULT 0 | 置信度 |
| `relation_source` | TEXT | DEFAULT `'rule'` | `rule` \| `llm`（如实标） |
| `evidence_json` | TEXT | DEFAULT `'{}'` | 证据 JSON |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：UNIQUE `(src_claim_id, dst_claim_id, relation)` 自动索引；`idx_claim_edges_src`（`src_claim_id`，非唯一）；`idx_claim_edges_dst`（`dst_claim_id`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `claims.id`（双侧）。

#### 30. `claim_aliases` — 近似合并账本

**用途**：改述 → 同一论断节点的可追溯记录。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `alias_hash` | TEXT | PK | 被合并变体的 `sha256(text_norm+scope)` |
| `claim_id` | TEXT | NOT NULL | 合并到的论断 id |
| `method` | TEXT | DEFAULT `'exact'` | `exact` \| `near0.90` |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：主键自动索引。**外键与关联**：逻辑关联 `claims.id`。

#### 31. `claim_vectors` — 论断向量

**用途**：论断 embedding（近似去重时同论断只算一次；`model` 隔离向量空间）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `claim_id` | TEXT | PK（复合） | 论断 id（= `claims.id`） |
| `model` | TEXT | PK（复合） | 产出向量引擎型号 |
| `vec` | BLOB | NOT NULL | float32 小端向量 |

**索引**：复合主键自动索引。**外键与关联**：逻辑关联 `claims.id`。

#### 32. `kg_entities` — 实体图节点（GraphRAG 层 2）

**用途**：文献层实体（方法 / 模型 / 数据集 / 任务 / 指标 / 其他）；与记忆层 `entities` 无关。每轮 build 整表重写。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | `kge_` + 归一键 sha1 前 16 位（稳定、重建幂等） |
| `name` | TEXT | NOT NULL | 实体名 |
| `type` | TEXT | NOT NULL | `method` \| `dataset` \| `task` \| `metric` \| `model` \| `other` |
| `aliases_json` | TEXT | DEFAULT `'[]'` | 别名 JSON 列表 |
| `description` | TEXT | DEFAULT `''` | LLM 一句话描述（空 = 未生成） |
| `source` | TEXT | NOT NULL, DEFAULT `'seed'` | `seed` \| `rule` \| `llm` |
| `paper_count` | INTEGER | DEFAULT 0 | 提及论文数（df） |
| `mention_count` | INTEGER | DEFAULT 0 | 提及总次数 |
| `degree` | REAL | DEFAULT 0 | 加权度（关联边权之和；节点大小） |
| `community` | INTEGER | DEFAULT -1 | 实体社区 id；-1 = 未划分 |

**索引**：`idx_kg_entities_type`（`type`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `kg_mentions.entity_id`、`kg_edges.src/dst`、`kg_communities`（`community` 编号）。

#### 33. `kg_mentions` — 实体 → 块提及

**用途**：实体落到 chunk 的接地（每条图命中都是真实块）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `entity_id` | TEXT | PK（复合） | 实体 id |
| `chunk_id` | TEXT | PK（复合） | 块 id |
| `paper_id` | TEXT | NOT NULL | 论文 id |
| `page` | INTEGER | — | 0 基页码（出参 +1） |
| `n` | INTEGER | DEFAULT 1 | 该块内出现次数 |

**索引**：`idx_kg_mentions_chunk`（`chunk_id`，非唯一）；`idx_kg_mentions_paper`（`entity_id, paper_id`，非唯一）；复合主键自动索引。**外键与关联**：逻辑关联 `kg_entities.id`、`chunks.id`、`papers.id`。

#### 34. `kg_edges` — 实体关系边

**用途**：实体间共现与类型化关系。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `src` | TEXT | PK（复合） | 源实体 id（共现边 `src < dst`） |
| `dst` | TEXT | PK（复合） | 目标实体 id |
| `relation` | TEXT | PK（复合）, DEFAULT `'cooccur'` | `cooccur` \| `uses` \| `evaluated_on` \| `compares` \| `proposes` \| `improves` \| `instance_of` |
| `weight` | REAL | DEFAULT 1 | 共现块数 / 关系强度 |
| `evidence_json` | TEXT | DEFAULT `'[]'` | 最多 3 条证据 `{chunk_id, paper_id, page}` |
| `source` | TEXT | NOT NULL, DEFAULT `'rule'` | 规则 / LLM 来源 |

**索引**：`idx_kg_edges_src`（`src`，非唯一）；`idx_kg_edges_dst`（`dst`，非唯一）；复合主键自动索引。**外键与关联**：逻辑关联 `kg_entities.id`。

#### 35. `kg_papers` — 逐论文构建账本

**用途**：实体图构建的逐论文签名与二档 LLM 结果缓存（签名没变零 LLM 调用）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `paper_id` | TEXT | PK | 论文 id |
| `card_sig` | TEXT | DEFAULT `''` | 卡片签名 |
| `n_entities` | INTEGER | DEFAULT 0 | 该篇抽出的实体数 |
| `n_mentions` | INTEGER | DEFAULT 0 | 该篇提及数 |
| `llm_status` | TEXT | NOT NULL, DEFAULT `'off'` | `off` \| `done` \| `unavailable` \| `error` |
| `llm_json` | TEXT | DEFAULT `''` | 校验后的二档输出（entities + relations） |
| `model` | TEXT | DEFAULT `''` | 模型名 |
| `prompt_version` | TEXT | DEFAULT `''` | Prompt 版本 |
| `built_at` | REAL | NOT NULL | 构建时间 |

**索引**：主键自动索引。**外键与关联**：逻辑关联 `papers.id`。

#### 36. `kg_communities` — 实体社区与摘要（层 3）

**用途**：实体社区（Louvain）+ 社区摘要 / 论断（`[E#]` 强制引用）；成员集合签名变更才重算。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `sig` | TEXT | PK（复合） | 成员集合签名 |
| `community_id` | INTEGER | PK（复合） | 社区编号 |
| `member_json` | TEXT | DEFAULT `'[]'` | 成员实体 id 列表 JSON |
| `label` | TEXT | DEFAULT `''` | 社区标签（top 实体名，规则） |
| `member_count` | INTEGER | DEFAULT 0 | 成员数 |
| `paper_ids_json` | TEXT | DEFAULT `'[]'` | 涉及论文 id 列表 |
| `year_span_json` | TEXT | DEFAULT `'[]'` | 年份跨度 JSON |
| `summary` | TEXT | DEFAULT `''` | LLM 综述正文 |
| `claims_json` | TEXT | DEFAULT `'[]'` | ClaimTrace JSON |
| `anchors_json` | TEXT | DEFAULT `'{}'` | `E#` → 锚点 JSON |
| `guardrails_json` | TEXT | DEFAULT `'[]'` | guardrails JSON |
| `summary_status` | TEXT | NOT NULL, DEFAULT `'pending'` | `pending` \| `done` \| `unavailable` \| `failed` |
| `model` | TEXT | DEFAULT `''` | 摘要模型 |
| `prompt_version` | TEXT | DEFAULT `''` | Prompt 版本 |
| `updated_at` | REAL | NOT NULL | 更新时间 |

**索引**：复合主键自动索引。**外键与关联**：逻辑关联 `kg_entities.community`；`kg_entities.id` 在 `member_json` 中。

#### 37. `survey_reports` — 整批领域综述缓存

**用途**：`POST /api/graph/survey` 的缓存（`paper_ids_sig` = 排序后 paper_ids 拼接）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 综述 id（`sr_` + 12 hex） |
| `paper_ids_sig` | TEXT | NOT NULL | 排序后 paper_ids 拼接（缓存键） |
| `stats` | TEXT | DEFAULT `'{}'` | 图谱统计 JSON |
| `content_md` | TEXT | DEFAULT `''` | 综述全文 Markdown |
| `sections` | TEXT | DEFAULT `'[]'` | `[{title, content, claims, anchors}]` JSON |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：主键自动索引。**外键与关联**：逻辑关联 `papers.id`（`paper_ids_sig` 内）。

#### 38. `future_checks` — 外部最新进展核查

**用途**：`POST /api/future-checks` 的外部证据判定结果（`idea_sig` 去重键唯一）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 记录 id（`fc_` + 12 hex） |
| `idea_sig` | TEXT | NOT NULL | idea 归一签名（去重键） |
| `idea_text` | TEXT | NOT NULL | idea 文本（截 400 字符） |
| `source_paper` | TEXT | DEFAULT `''` | 来源论文 id |
| `verdict` | TEXT | NOT NULL | `solved` \| `partial` \| `open` \| `open_unverified` |
| `confidence` | REAL | DEFAULT 0.0 | 置信度 |
| `evidence` | TEXT | DEFAULT `'[]'` | 外部证据 JSON `[{title, year, citation_count, quote}]` |
| `external_count` | INTEGER | DEFAULT 0 | 外部证据条数 |
| `checked_at` | REAL | NOT NULL | 核查时间 |

**索引**：`idx_future_checks_sig`（`idea_sig`，**唯一**；迁移 `_migrate_indexes` 建，建前按 `idea_sig` 去重归档）；主键自动索引。**外键与关联**：逻辑关联 `papers.id`（`source_paper`）。

### 3.6 记忆

#### 39. `memory_events` — 时间感知记忆事件流

**用途**：模块七 append-only 事件流（假设 / 实验结果 / 发现 / 决定 / 偏好 / 主题）；时间有效窗、FSM 状态、衰减强度（FadeMem v(t)）均在内。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 事件 id |
| `user_id` | TEXT | DEFAULT `'local'` | 用户桶（默认 `local`） |
| `conversation_id` | TEXT | DEFAULT `''` | 会话 id |
| `turn` | INTEGER | DEFAULT 0 | 轮次 |
| `thread_id` | TEXT | DEFAULT `''` | 线程 id |
| `ts` | REAL | NOT NULL | 事件发生时间（UTC epoch；API 输出 ISO 8601） |
| `kind` | TEXT | NOT NULL | `hypothesis` \| `experiment_result` \| `finding` \| `decision` \| `preference` \| `topic` |
| `content` | TEXT | NOT NULL | 事件内容 |
| `subject` | TEXT | DEFAULT `''` | 主体 |
| `entities_json` | TEXT | DEFAULT `'[]'` | 实体列表 JSON |
| `t_valid_from` | REAL | — | 事实有效窗起（NULL = 开区间） |
| `t_valid_to` | REAL | — | 事实有效窗止（NULL = 开区间） |
| `status` | TEXT | NOT NULL, DEFAULT `'active'` | hypothesis 走 FSM（`store.HYPOTHESIS_TRANSITIONS`）；其余 `active` \| `superseded` 等 |
| `confidence` | REAL | DEFAULT 0.0 | 置信度 |
| `verdict_source` | TEXT | DEFAULT `''` | `judge` \| `evidence` \| `manual` \| `''`（未判定） |
| `importance` | INTEGER | DEFAULT 5 | LLM 1–10 重要度 |
| `access_count` | INTEGER | DEFAULT 0 | 访问计数 |
| `last_access` | REAL | DEFAULT 0 | 最近访问时间 |
| `strength` | REAL | DEFAULT 0.5 | 衰减强度（初值 = importance/10） |
| `layer` | TEXT | DEFAULT `'LML'` | `LML`（β=0.8 慢衰减）\| `SML`（β=1.2 快衰减） |
| `vec` | BLOB | — | 事件向量（float32 LE） |
| `source` | TEXT | NOT NULL, DEFAULT `'rule'` | `llm` \| `rule` \| `manual` \| `agent` |
| `meta_json` | TEXT | DEFAULT `'{}'` | FSM 转移历史 `transitions[]` / `E#` 映射 / `corrected_from` 等 |

**索引**：`idx_mem_ev_conv`（`conversation_id, turn`，非唯一）；`idx_mem_ev_kind`（`kind, status, ts`，非唯一）；`idx_mem_ev_user_ts`（`user_id, ts`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `memory_edges.src/dst`、`entities`（经 `entities_json`）。

#### 40. `entities` — 记忆层实体消解

**用途**：模块七实体归一（规则归一；P1 升级 LLM 别名判定）；**与 `kg_entities`（文献 GraphRAG 实体图）无关**。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 实体 id |
| `user_id` | TEXT | DEFAULT `'local'` | 用户桶 |
| `canonical_name` | TEXT | NOT NULL | 规范名 |
| `aliases_json` | TEXT | DEFAULT `'[]'` | 小写别名集 JSON（含 canonical 小写） |
| `type` | TEXT | DEFAULT `''` | 实体类型 |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：UNIQUE `(user_id, canonical_name)` 自动索引；主键自动索引。**外键与关联**：逻辑关联 `memory_events.entities_json`。

#### 41. `memory_edges` — 记忆因果 / 时序边

**用途**：记忆事件间关系（`refutes` / `supersedes` / `supports` / `elaborates` / `same_topic` / `cause`）；同三元组 UPSERT 确认计数，关系翻转标 `superseded` 保留演化史。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 边 id |
| `src` | TEXT | NOT NULL | 源事件 id |
| `dst` | TEXT | NOT NULL | 目标事件 id |
| `relation` | TEXT | NOT NULL | `refutes` \| `supersedes` \| `supports` \| `elaborates` \| `same_topic` \| `cause` |
| `kind` | TEXT | DEFAULT `'rule'` | `rule` \| `llm` |
| `confirm_count` | INTEGER | DEFAULT 1 | 同三元组再次确认次数 |
| `evidence_json` | TEXT | DEFAULT `'{}'` | 证据 JSON（`evidence` / `superseded_by_relation` 等） |
| `verdict_source` | TEXT | DEFAULT `''` | 判定来源 |
| `ts` | REAL | NOT NULL | 边时间 |
| `t_valid_from` | REAL | — | 有效窗起 |
| `t_valid_to` | REAL | — | 有效窗止 |
| `status` | TEXT | DEFAULT `'active'` | `active` \| `superseded` |

**索引**：UNIQUE `(src, dst, relation)` 自动索引；`idx_mem_edges_dst`（`dst, status`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `memory_events.id`（`src` / `dst`）。

### 3.7 推荐与追踪

#### 42. `tracking_subscriptions` — arXiv 订阅

**用途**：模块四 arXiv 追踪订阅（keyword / author / category）；`last_run` 为水位线。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 订阅 id（`ts_` + 12 hex） |
| `name` | TEXT | NOT NULL | 订阅名（≤80 字符） |
| `query_type` | TEXT | NOT NULL | `keyword` \| `author` \| `category` |
| `value` | TEXT | NOT NULL | 订阅值（≤200 字符） |
| `enabled` | INTEGER | NOT NULL, DEFAULT 1 | 启用标记 |
| `created_at` | REAL | NOT NULL | 创建时间 |
| `last_run` | REAL | NOT NULL, DEFAULT 0 | 上次刷新时间（水位线） |

**索引**：主键自动索引；无显式命名索引。**外键与关联**：逻辑关联 `tracked_items.sub_id`。

#### 43. `tracked_items` — 追踪条目

**用途**：订阅抓取到的 arXiv 条目（按 `(sub_id, arxiv_id)` 去重入库）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 条目 id（`ti_` + 12 hex） |
| `sub_id` | TEXT | NOT NULL | 所属订阅 id |
| `arxiv_id` | TEXT | NOT NULL | arXiv 编号 |
| `title` | TEXT | DEFAULT `''` | 标题（截 300 字符） |
| `published` | TEXT | DEFAULT `''` | 发布日期 |
| `authors` | TEXT | DEFAULT `'[]'` | 作者 JSON 数组 |
| `status` | TEXT | DEFAULT `'new'` | `new` \| `known`（库内已有）\| `dismissed` |
| `added_at` | REAL | NOT NULL | 入库时间 |
| `abstract` | TEXT | DEFAULT `''` | 摘要（截 800 字符；迁移补列） |
| `citation_count` | INTEGER | — | 引用数（推荐 S2 批量懒补回填；迁移补列） |
| `venue` | TEXT | DEFAULT `''` | 期刊 / 会议（迁移补列） |

**索引**：UNIQUE `(sub_id, arxiv_id)` 自动索引；主键自动索引。**外键与关联**：逻辑关联 `tracking_subscriptions.id`。

#### 44. `user_profiles` — 推荐多用户画像

**用途**：匿名多用户画像（冷启动内容推荐；关键词 → 计数，赞踩增量改写）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `user_id` | TEXT | PK | 匿名用户 id（规整后的 `X-User-Id`，缺省 `anonymous`） |
| `keywords` | TEXT | DEFAULT `'{}'` | 关键词 → 计数增量 JSON |
| `updated_at` | REAL | NOT NULL, DEFAULT 0 | 更新时间 |

**索引**：主键自动索引。**外键与关联**：无。

#### 45. `recommendations` — 推荐流水

**用途**：推荐结果（含可解释的分量与理由）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 推荐 id（`r_` + 12 hex） |
| `user_id` | TEXT | NOT NULL | 匿名用户 id |
| `title` | TEXT | NOT NULL | 标题（截 300 字符） |
| `arxiv_id` | TEXT | DEFAULT `''` | arXiv 编号 |
| `pdf_url` | TEXT | DEFAULT `''` | PDF 链接 |
| `scores` | TEXT | NOT NULL | 各分量分值 JSON（可解释） |
| `reason` | TEXT | NOT NULL | 推荐理由 |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：`idx_recommendations_user`（`user_id`，非唯一）；主键自动索引。**外键与关联**：逻辑关联 `recommend_feedback.rec_id`。

#### 46. `recommend_feedback` — 赞 / 踩反馈

**用途**：推荐赞踩（重加权画像依据）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | INTEGER | PK | 自增主键 |
| `rec_id` | TEXT | NOT NULL | 推荐 id |
| `user_id` | TEXT | NOT NULL | 匿名用户 id |
| `vote` | INTEGER | NOT NULL | `1` 赞 \| `-1` 踩 |
| `created_at` | REAL | NOT NULL | 反馈时间 |

**索引**：主键自动索引；无显式命名索引。**外键与关联**：逻辑关联 `recommendations.id`（孤儿行由 `records.prune_orphan_feedback` 清理）。

### 3.8 产物与系统

#### 47. `writing_drafts` — 写作草稿

**用途**：论文框架草稿（旧一次性路径）与 V6 可验证写作计划 / 分节草稿（`status / steps / claims_json / coverage_json` 等列由迁移 `_migrate_writing_drafts_v6` 追加）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 草稿 id（`wd_` + 12 hex） |
| `idea` | TEXT | NOT NULL | 写作主题 / 想法（截 300 字符） |
| `paper_ids` | TEXT | DEFAULT `'[]'` | 选文 id 列表 JSON |
| `outline` | TEXT | DEFAULT `'[]'` | 提纲 JSON（V6 含 `idea/sections/perspectives/target_words`） |
| `sections` | TEXT | DEFAULT `'[]'` | 成稿分节 JSON（含 `pending_review[]` 等） |
| `references_json` | TEXT | DEFAULT `'[]'` | 参考文献白名单 JSON（列名避 SQL 关键字） |
| `guardrails` | TEXT | DEFAULT `'[]'` | guardrails JSON |
| `created_at` | REAL | NOT NULL | 创建时间 |
| `status` | TEXT | DEFAULT `'done'` | `planned` \| `drafting` \| `partial` \| `done`（旧行缺省 `done`） |
| `steps` | TEXT | DEFAULT `'[]'` | 计划步骤 JSON（含未完成节，支撑 resume） |
| `topic` | TEXT | DEFAULT `''` | 主题摘要（idea 前 120 字） |
| `claims_json` | TEXT | DEFAULT `'{}'` | 每节 claims 校验产物 JSON |
| `coverage_json` | TEXT | DEFAULT `'{}'` | 每节 coverage JSON |
| `prompt_version` | TEXT | DEFAULT `''` | Prompt 版本 |
| `model` | TEXT | DEFAULT `''` | 模型名 |
| `updated_at` | REAL | — | 更新时间（起草租约判据，15 分钟） |

**索引**：主键自动索引；无显式命名索引。**外键与关联**：逻辑关联 `papers.id`（`paper_ids`）。

#### 48. `csv_datasets` — CSV 数据集

**用途**：模块六 Copilot 的 CSV 上传数据集（≤5MB / ≤10 万行，护栏见 `copilot_routes.py`）。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 数据集 id |
| `name` | TEXT | NOT NULL | 文件名 |
| `columns` | TEXT | NOT NULL | 列定义 JSON `[{name, dtype}]` |
| `row_count` | INTEGER | NOT NULL | 行数 |
| `data` | TEXT | NOT NULL | 数据行 JSON（读取时截前 50 行预览） |
| `sha256` | TEXT | DEFAULT `''` | 内容 SHA-256 |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：主键自动索引。**外键与关联**：逻辑关联 `viz_artifacts.dataset_id`。

#### 49. `viz_artifacts` — 图表与图注产物

**用途**：`POST /api/copilot/chart` 生成的 ECharts spec 与图注。

| 列 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `id` | TEXT | PK | 产物 id（`va_` + 12 hex） |
| `dataset_id` | TEXT | NOT NULL | 数据集 id |
| `spec` | TEXT | NOT NULL | ECharts 兼容 spec JSON（table/line/bar/radar/radar3d/scatter3d） |
| `caption` | TEXT | DEFAULT `''` | 学术图注 |
| `created_at` | REAL | NOT NULL | 创建时间 |

**索引**：主键自动索引。**外键与关联**：逻辑关联 `csv_datasets.id`。

---

## 4. FTS5 虚表与影子表

### 4.1 三张 FTS5 虚表的用途差异

三张虚表结构完全一致：`chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61'`（`api/app/db/schema.py`），按检索配置 `CHUNK_CONTEXT_MODE` 选择对应索引文本：

| 虚表 | 档位 | 索引文本来源 | 说明 |
|---|---|---|---|
| `chunks_fts` | `none`（主 FTS） | `chunks.text_cjk`（为空回退 `chunks.text`） | BM25 主通道；`CITATION` 等默认配置下与 `chunks` 同源重建 |
| `chunks_fts_ctx` | `title_section` | `chunks.text_index`（title 前缀 + 章节上下文） | 影子全文索引（深挖工程 2.1）；各篇 / 各块按索引文本写入 |
| `chunks_fts_ctx_llm` | `llm` | `chunks.text_index_llm`（title 前缀 + LLM 上下文句） | LLM 档影子全文索引（2.4 三变体 A/B 的保守扩展，切配置不重建） |

- 三张表都按 `chunk_id` 对应 `chunks.id`；`paper_id` 冗余用于按篇过滤 / 删除。
- 写入 / 删除：标准虚表 SQL（`INSERT INTO chunks_fts(...) VALUES(...)` / `DELETE FROM chunks_fts WHERE ...`）；**影子表 `chunks_fts_data / _idx / _content / _docsize / _config` 是 FTS5 内部存储，禁止直接 UPDATE / INSERT / DELETE**（会破坏 FTS 索引一致性；F3 修复明确「FTS 虚表 / 影子表不直接 UPDATE」）。

### 4.2 影子表

- 每张虚表 5 张影子表：`<v>_data`、`<v>_idx`、`<v>_content`、`<v>_docsize`、`<v>_config`；3 张虚表共 **15 张**（`fresh-db-inventory.json` 中 `kind: "fts5_shadow"`）。
- 影子表由 SQLite FTS5 自动维护，不计入 45 张常规表；`db_inventory.py` 输出中一并列出以便完整盘点。

### 4.3 一次性重同步机制（F2）

`api/app/db/migrations.py::_migrate_cjk_index` 在每次 `init_db()` 的无条件幂等步骤：

1. **补列**：`chunks` 无 `text_cjk` → `ALTER TABLE chunks ADD COLUMN text_cjk TEXT DEFAULT ''`；`chunks_fts` 若仍是旧结构（含 `text` 无 `text_cjk`）→ `DROP TABLE chunks_fts` 后 `CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61')`（F1：不再 `executescript(SCHEMA)`，避免隐式提交）。
2. **回填**：`text_cjk` 为空的行按 `cjk_bigram(text)` 回填（无条件、幂等）。
3. **去重**：`chunks_fts` 中同 `chunk_id` 多行时只保留最小 `rowid`（两段式：`TEMP TABLE _fts_keep` 物化保留集再删）。
4. **清孤儿**：`DELETE FROM chunks_fts WHERE chunk_id NOT IN (SELECT id FROM chunks)`（已删块残留的 FTS 行）。
5. **补缺失**：仅当存在 `chunks` 中未入 FTS 的 `id` 时，`INSERT ... SELECT ... WHERE id NOT IN (SELECT chunk_id FROM chunks_fts)`（一条语句，不再全量重插）。
6. **一次性内容同步（F2）**：读取 `PRAGMA user_version`；`< _FTS_SYNC_VERSION`（= 1）时检测 `chunks_fts.text_cjk` 与 `chunks` 有效文本（`COALESCE(NULLIF(text_cjk,''), text)`）是否存在漂移（`LIMIT 1` 探测）；有漂移则 `DELETE FROM chunks_fts` + 从 `chunks` 全量回灌；随后 `PRAGMA user_version = 1`。此后每次启动只读 `PRAGMA user_version`（O(1)）直接跳过，不重扫 / 不重建。

> 设计要点：`PRAGMA user_version` 是标记而不是表 / DDL 变更；FTS 虚表重同步只读写 `chunks` 内容表与 FTS 虚表本身，绝不直接改影子表。

---

## 5. 迁移机制

### 5.1 `init_db()` 执行序（`api/app/db/__init__.py`）

```
with _write_lock:
    conn = connect()                         # WAL / busy_timeout=30000 / foreign_keys=ON / temp_store=MEMORY
    _rollback_quietly(conn)                  # 收掉本线程连接上可能遗留的未结事务
    conn.executescript(SCHEMA)               # 45 张常规表 + 3 张 FTS5 虚表（全部 IF NOT EXISTS，幂等）
    conn.execute("BEGIN IMMEDIATE")          # F1：全部迁移放进同一显式写事务
    _migrate_cjk_index(conn)                 # chunks.text_cjk / chunks_fts 重建 / 回填 / 去重 / F2 同步
    _migrate_qa_prompt_version(conn)         # qa_logs.prompt_version
    _migrate_papers_module1(conn)            # papers 模块一列（family/status/supersedes/abstract/…）
    _migrate_papers_dedup2(conn)             # papers.doi/pub_year/venue
    _migrate_papers_doc_type(conn)           # papers.doc_type + (file_hash, doc_type) 唯一索引（F3）
    _migrate_references_rich(conn)           # references.authors/year/venue/title_norm + 索引
    _migrate_reference_meta(conn)            # references.year_source/ext_*/citation_count/resolved_at
    _migrate_tracked_items_meta(conn)        # tracked_items.abstract/citation_count/venue
    _migrate_qa_doc_mode(conn)               # qa_logs.doc_mode
    _migrate_qa_run_tag(conn)                # qa_logs.run_tag
    _migrate_writing_drafts_v6(conn)         # writing_drafts V6 列
    _migrate_translations_v9(conn)           # translations V9 列
    _migrate_chunks_context(conn)            # chunks 上下文列 + 影子 FTS 虚表
    _migrate_indexes(conn)                   # 高频过滤列索引 + future_checks 唯一索引（F4）
    conn.commit()
except BaseException as exc:
    _rollback_quietly(conn, original=exc)    # F5：整批回滚并重抛原异常
    raise
finally:
    _local.tx_depth = 0                      # 无论成败复位重入标记
```

- 每条迁移先 `PRAGMA table_info(...)` 检查列是否存在再 `ALTER TABLE ... ADD COLUMN`（幂等）；索引 / 虚表一律 `IF NOT EXISTS`。
- `SCHEMA` 中 23 条 `CREATE INDEX` 与迁移中的 9 条命名索引合计 32 个显式索引（见 §1.2）。
- 迁移失败时：`_rollback_quietly` 回滚整批并记录 rollback 自身失败（logger.error），不掩盖原异常；下次启动从干净状态重做（全部幂等）。
- 事务语义：`executescript` 会先 COMMIT 挂起事务，故 `begin` 后的显式迁移事务只包住全部 `_migrate_*`；`executescript(SCHEMA)` 之前先 `_rollback_quietly` 清掉历史残留。

### 5.2 2026-12-27 迁移加固（F1–F5）

出处：`api/app/db/migrations.py`、`api/app/db/__init__.py`、`api/app/db/_runtime.py`、`docs/testing/03-缺陷与登记事项.md` F 表。

| 编号 | 原风险 | 现行处置（代码位置） |
|---|---|---|
| **F1** | `DROP TABLE chunks_fts` 后 `conn.executescript(SCHEMA)` 隐式提交挂起事务，外层无法回滚，中途失败留「部分已提交 + FTS 缺失」中间态 | `init_db()`：`executescript(SCHEMA)` 后 `BEGIN IMMEDIATE` 包住**全部**迁移，任一失败整批回滚并重抛原异常；`_migrate_cjk_index` 移除 `executescript`，改为单条 `CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts ...`（`api/app/db/__init__.py`、`migrations.py`） |
| **F2** | FTS 已有行不按 `chunks.text_cjk` 重新同步，半迁移 / 旧库脏文本永久保留 | `PRAGMA user_version` 标记 `_FTS_SYNC_VERSION = 1`：`< 1` 时一次性 O(n) 检测漂移，有漂移才 `DELETE` + 从 `chunks` 全量回灌并置 marker；此后每次启动 O(1) 跳过（`migrations.py::_migrate_cjk_index`） |
| **F3** | 遗留库若同 `(file_hash, doc_type)` 有重复行，`CREATE UNIQUE INDEX` 抛 `IntegrityError`，`init_db()` 失败、服务起不来 | `_migrate_papers_doc_type`：按 `(file_hash, doc_type)` 分组，保留 winner（`created_at DESC` → 派生量 DESC → `id ASC`）；loser 整行归档 `meta(dup_archive:papers:<id>)`；派生行改挂 winner（`chunks.paper_id` UPDATE；其余表 `UPDATE OR IGNORE`，冲突残留归档后删）；`chunks_fts` 按 `chunks` 有效 `text_cjk` 删除 + 重插受影响行；FTS 虚表 / 影子表不直接 UPDATE；磁盘文件不删（归档留路径、日志注明「文件未删除」）；JSON 载荷内 paper id 不自动改挂（已知限制）；最后 `CREATE UNIQUE INDEX IF NOT EXISTS idx_papers_file_type_hash` |
| **F4** | `future_checks` 按 `idea_sig` 去重删行；`checked_at` 为 NULL 时重复行全部保留，建唯一索引阻断启动 | `_migrate_indexes`：索引已存在完全跳过；缺失时按 `idea_sig` 分组，保留 `checked_at IS NULL ASC` → `COALESCE(checked_at,-9e18) DESC` → `rowid DESC` 的一行，其余整行归档 `meta(dup_archive:future_checks:<id>)` 后删除，再建 `UNIQUE INDEX idx_future_checks_sig`；warning 记录保留 / 删除 id 并注明 JSON 引用不改挂 |
| **F5** | `_rollback_quietly` 吞掉 rollback 失败，叠加 F1 隐式提交可能掩盖「事务已部分提交」 | `_rollback_quietly(conn, original=None) -> bool`：失败时 `logger.error(..., module="db")` 同时包含 rollback 异常与原始异常，给原异常 `add_note(...)`，不重抛 rollback 异常、原异常照常传播；`tx()` 与 `init_db()` 都传 `original=exc`（`_runtime.py`） |

- **F6（只登记、未改）**：`api/app/agents/nodes/responder.py`、`api/app/agents/insights/citations.py` 的不可达死代码分支；不影响行为，待清理（见 `docs/testing/03-缺陷与登记事项.md` F6）。
- **回归测试**：`api/tests/test_db_migration_risks.py`、`api/tests/test_db_migrations_paths.py` 覆盖 F1–F5（详见 `docs/testing/03-缺陷与登记事项.md`，2026-12-27）；DDL 契约测试 `api/tests/contract/test_ddl_contract.py`、`api/tests/test_migration_schema_parity.py` 钉住最终 Schema 形态（本日未改 `schema.py`）。
- **迁移脚本**：无独立版本目录 / Alembic；全部迁移内嵌在 `api/app/db/migrations.py`，启动即自动执行；幂等保证可重复启动、可回滚后重做。

### 5.3 运行时建表的幂等

- `threads_store.init()`：`chat_threads` + `chat_conversations`（`executescript`，`IF NOT EXISTS`），并在旧库缺 `doc_mode` 列时补列；进程内 `_inited` 一次。
- `trace_store.init()`：`trace_events` + `trace_event_rows`（`IF NOT EXISTS`）；旧库补 `n_events` 列（`ALTER TABLE` 尝试，已存在则忽略）；首次 `append_trace` / `get_trace` 时触发。
- `annotation_routes._ensure_table()`：与 `db/schema.py` 的 `annotations` DDL 逐字一致的进程内一次性兜底（正常路径 `init_db()` 已建表）。

---

## 6. 备份与恢复要点

- **备份入口**：`scripts/backup.ps1`——对 `scholar.db` 与 `checkpoints.db` 用 SQLite `VACUUM INTO` 取一致快照（WAL 模式下不直接拷 `.db`，避免漏 `-wal` / 半 checkpoint 坏库），连同 `docir/`、`uploads/` 复制到 `backup-<时间戳>/`，默认保留 7 份（`-Keep` 可调），`-Snapshot` 可连带 `data-real/` 演示快照；备份目录内自动生成 `RESTORE.txt`；失败会清理半份备份并非零码退出。
- **恢复演练**：`scripts/restore_drill.py`——把最近一份备份恢复到临时目录并逐表核对行数（不碰在用目录，用完即删；对照源缺省 `data-real/scholar.db`，可 `--source` 指定）。WAL 恢复关键点：停 API → 拷回 `scholar.db / checkpoints.db / docir/ / uploads/` → 删除数据目录残留的 `*.db-wal` 与 `*.db-shm` → 重启 API。
- **迁移与恢复的关系**：升级启动时自动跑迁移；迁移失败整批回滚（F1–F5 后不再有部分提交残留），因此「恢复备份 → 重启」即可回到旧库一致态；被迁移归档的行保留在 `meta` 的 `dup_archive:<table>:<id>` 键中，可按 key 取回原文 JSON。
- **完整步骤、保留策略与升级 / 回滚流程**：见 `docs/ops/05-升级与回滚方案.md`（D6 编写）。

---

## 7. 生成方式与核对

- 本文 §1.2、§3 的列 / 类型 / 约束 / 索引 / 外键清单来自事实包中的结构快照：由 `facts/db_inventory.py`（位于 `_night_tests_20261226/facts/db_inventory.py`，仓库外事实包）在**全新临时目录**上用 `SCHOLAR_DATA_DIR` 覆盖后执行一次 `db.init_db()` 导出 `facts/fresh-db-inventory.json`（2026-12-27 10:53:14，`integrity_check: ok`，`total_objects_named_table: 64`，`counts: {table: 45, fts5_virtual: 3, fts5_shadow: 15, internal: 1}`，`explicit_indexes: 78`）。**不触碰 `data/` 开发库**。
- 复跑方式：用仓库后端 venv 的 Python 运行 `facts/db_inventory.py [输出路径]`，对比输出中的 `counts`、`schema_statements`、表名与列清单是否与本文一致。运行时 4 表（`chat_threads`、`chat_conversations`、`trace_events`、`trace_event_rows`）不在 `init_db()` 快照内，需在真实服务启动后查 `sqlite_master` 核对（本文按 `threads_store.py` / `trace_store.py` 的 DDL 逐列录入）。
- 迁移与加固的代码出处：`api/app/db/schema.py`、`api/app/db/migrations.py`、`api/app/db/__init__.py`、`api/app/db/_runtime.py`、`api/app/db/records.py`、`api/app/threads_store.py`、`api/app/trace_store.py`；风险登记见 `docs/testing/03-缺陷与登记事项.md`（F1–F6）。
