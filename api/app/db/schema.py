"""SQLite SCHEMA（R9 自 db.py 逐字迁出）：papers/chunks(FTS5)/jobs/qa_logs/references 等全量 DDL。

历史 DDL 逐字节不变（data-real 快照与用户现有库零迁移可开）；审查批的唯一新增是
annotations 表（自 annotation_routes 的请求时 ad-hoc DDL 迁入，列定义与其逐字一致——
存量库已建该表时 CREATE TABLE IF NOT EXISTS 为 no-op）。配套索引走 migrations._migrate_indexes。
（tests/contract/test_ddl_contract.py 钉住最终形态，有意变更须再生金样。）"""
from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
  id          TEXT PRIMARY KEY,
  title       TEXT NOT NULL DEFAULT '',
  arxiv_id    TEXT DEFAULT '',
  file_path   TEXT NOT NULL,
  file_hash   TEXT NOT NULL,
  page_count  INTEGER DEFAULT 0,
  docir_path  TEXT DEFAULT '',
  version     TEXT DEFAULT '',
  supersedes  TEXT DEFAULT '',
  created_at  REAL NOT NULL,
  meta_json   TEXT DEFAULT '{}',
  doc_type    TEXT DEFAULT 'paper'     -- paper（学术文献）| general（普通文档）
);

CREATE TABLE IF NOT EXISTS chunks (
  id           TEXT PRIMARY KEY,
  paper_id     TEXT NOT NULL,
  seq          INTEGER NOT NULL,
  text         TEXT NOT NULL,
  text_cjk     TEXT DEFAULT '',         -- CJK bigram 预切（FTS 中文命中，见 rag/cjk.py）
  page         INTEGER,
  bbox_json    TEXT DEFAULT '[]',
  section_path TEXT DEFAULT '',
  block_ids    TEXT DEFAULT '[]',
  kind         TEXT DEFAULT 'detail',   -- detail | summary | table
  vec          BLOB,                    -- 索引时计算的 dense 向量（float32 LE）
  -- 深挖工程 2.1：索引/展示文本分离（text 只管展示与引文核对；text_index 管检索）
  text_index   TEXT DEFAULT '',
  section_hier TEXT DEFAULT '',         -- 层级章节路径（2.2，" › " 连接）
  pages_json   TEXT DEFAULT '[]',
  vec_ctx      BLOB,                    -- title_section 档索引文本的向量
  text_index_llm TEXT DEFAULT '',       -- llm 档（title 前缀 + LLM 上下文句）
  vec_ctx_llm  BLOB,                    -- llm 档索引文本的向量
  figure_id    TEXT DEFAULT '',         -- 深挖工程 3.1：图块的 DocIR figure id（f*）
  has_formula  INTEGER DEFAULT 0        -- 3.4：含公式块（检索加成触发）
);
CREATE INDEX IF NOT EXISTS idx_chunks_paper ON chunks(paper_id, seq);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61'
);

-- 深挖工程 2.1：影子全文索引（title_section 档读这里；none 档读 chunks_fts）
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts_ctx USING fts5(
  chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61'
);

-- 深挖工程 2.1：llm 档影子全文索引（2.4 三变体 A/B「切配置不重建」的保守扩展：
-- 计划单影子表无法同时支撑 ctx_title 与 ctx_llm 两个变体的即时切换）
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts_ctx_llm USING fts5(
  chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61'
);

-- 深挖工程 2.3：LLM 上下文句缓存（block_key 命中即跳过 LLM，可中断续跑）
CREATE TABLE IF NOT EXISTS chunk_contexts (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id      TEXT NOT NULL,
  block_key     TEXT NOT NULL,
  prompt_version TEXT NOT NULL DEFAULT '',
  model         TEXT DEFAULT '',
  context       TEXT DEFAULT '',
  guard_dropped INTEGER DEFAULT 0,
  created_at    REAL NOT NULL,
  UNIQUE(paper_id, block_key)
);

-- 深挖工程 3.2：图描述缓存（figure_key=sha1(paper_id,figure_id,图片字节哈希)；
-- 图片变了就重算。has_readout=描述含模型读数（诚实风险标记，3.1）
CREATE TABLE IF NOT EXISTS figure_descs (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  figure_key    TEXT NOT NULL,
  paper_id      TEXT NOT NULL,
  figure_id     TEXT NOT NULL,
  model         TEXT DEFAULT '',
  prompt_version TEXT NOT NULL DEFAULT '',
  descr         TEXT DEFAULT '',
  has_readout   INTEGER DEFAULT 0,
  created_at    REAL NOT NULL,
  UNIQUE(paper_id, figure_id)
);

-- 深挖工程 3.4：公式读法缓存（block_key=sha1(latex 与 prompt_version)）
CREATE TABLE IF NOT EXISTS formula_reads (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  block_key     TEXT NOT NULL,
  paper_id      TEXT NOT NULL,
  block_id      TEXT NOT NULL,
  model         TEXT DEFAULT '',
  prompt_version TEXT NOT NULL DEFAULT '',
  reading       TEXT DEFAULT '',
  created_at    REAL NOT NULL,
  UNIQUE(paper_id, block_id)
);

CREATE TABLE IF NOT EXISTS "references" (
  id        TEXT PRIMARY KEY,
  paper_id  TEXT NOT NULL,
  idx       INTEGER,
  raw       TEXT,
  title     TEXT DEFAULT '',
  arxiv_id  TEXT DEFAULT '',
  doi       TEXT DEFAULT '',
  year_source    TEXT DEFAULT '',   -- ''=未标 | parse=解析定年 | external=外部回填（1a.4）
  ext_source     TEXT DEFAULT '',
  ext_id         TEXT DEFAULT '',
  ext_title      TEXT DEFAULT '',
  citation_count INTEGER DEFAULT 0,
  resolved_at    REAL DEFAULT 0
);

-- 4.7 翻译：全局术语表（同一术语全文译法一致）
CREATE TABLE IF NOT EXISTS terminology (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  term        TEXT NOT NULL,
  translation TEXT NOT NULL,
  source      TEXT DEFAULT 'manual',   -- manual | selection
  created_at  REAL NOT NULL,
  UNIQUE(term)
);

-- 4.7 翻译：block 级译文缓存（src_hash 命中即跳过 LLM → 可中断续译）
CREATE TABLE IF NOT EXISTS translations (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id   TEXT NOT NULL,
  block_id   TEXT NOT NULL,
  lang       TEXT NOT NULL DEFAULT 'zh',
  text       TEXT NOT NULL,
  src_hash   TEXT NOT NULL,
  format_ok  INTEGER NOT NULL DEFAULT 1,   -- 占位符校验通过=1；被翻译/丢失=0（前端灰提示）
  created_at REAL NOT NULL,
  UNIQUE(paper_id, block_id, lang)
);

CREATE TABLE IF NOT EXISTS jobs (
  id         TEXT PRIMARY KEY,
  paper_id   TEXT DEFAULT '',
  kind       TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'queued',  -- queued|running|error
  progress   REAL DEFAULT 0,
  message    TEXT DEFAULT '',
  payload    TEXT DEFAULT '{}',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_kind_paper ON jobs(kind, paper_id, created_at);

CREATE TABLE IF NOT EXISTS translation_exports (   -- 模块三 P0-2：导出审计
  id             TEXT PRIMARY KEY,
  paper_id       TEXT NOT NULL,
  fmt            TEXT NOT NULL,             -- pdf | md | html
  target_lang    TEXT NOT NULL DEFAULT 'zh',
  mode           TEXT NOT NULL DEFAULT 'academic',
  layout         TEXT NOT NULL DEFAULT 'overlay',  -- overlay | bilingual | mono
  path           TEXT NOT NULL,
  pages          INTEGER DEFAULT 0,
  replaced       INTEGER DEFAULT 0,
  overflow_count INTEGER DEFAULT 0,
  created_at     REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tracking_subscriptions (  -- 模块四 P0-3：arXiv 订阅
  id         TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  query_type TEXT NOT NULL,             -- keyword | author | category
  value      TEXT NOT NULL,
  enabled    INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL,
  last_run   REAL NOT NULL DEFAULT 0    -- 水位线：重启续跑/断网补拉的 from 锚点
);

CREATE TABLE IF NOT EXISTS tracked_items (           -- 模块四 P0-3：追踪条目（去重入库）
  id        TEXT PRIMARY KEY,
  sub_id    TEXT NOT NULL,
  arxiv_id  TEXT NOT NULL,
  title     TEXT DEFAULT '',
  published TEXT DEFAULT '',
  authors   TEXT DEFAULT '[]',
  status    TEXT DEFAULT 'new',         -- new | known(库内已有) | dismissed
  added_at  REAL NOT NULL,
  UNIQUE(sub_id, arxiv_id)
);

CREATE TABLE IF NOT EXISTS user_profiles (           -- 模块四 P0-4：多用户画像（冷启动内容推荐）
  user_id   TEXT PRIMARY KEY,
  keywords  TEXT DEFAULT '{}',         -- 关键词 → 计数（反馈 ±加权）
  updated_at REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS recommendations (         -- 模块四 P0-4：推荐流水（含理由与分量）
  id         TEXT PRIMARY KEY,
  user_id    TEXT NOT NULL,
  title      TEXT NOT NULL,
  arxiv_id   TEXT DEFAULT '',
  pdf_url    TEXT DEFAULT '',
  scores     TEXT NOT NULL,            -- JSON：各分量分值（可解释）
  reason     TEXT NOT NULL,
  created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS recommend_feedback (      -- 模块四 P0-4：赞/踩（重加权依据）
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  rec_id     TEXT NOT NULL,
  user_id    TEXT NOT NULL,
  vote       INTEGER NOT NULL,         -- 1 赞 | -1 踩
  created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS survey_reports (           -- 模块五 P0-2：整批综述缓存
  id           TEXT PRIMARY KEY,
  paper_ids_sig TEXT NOT NULL,         -- 排序后 paper_ids 拼接（缓存键）
  stats        TEXT DEFAULT '{}',      -- 图谱统计（节点/边/社区/年份跨度）
  content_md   TEXT DEFAULT '',
  sections     TEXT DEFAULT '[]',      -- [{title, content, claims, anchors}]
  created_at   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS future_checks (           -- 模块五 P0-3：外部进展核查证据
  id             TEXT PRIMARY KEY,
  idea_sig       TEXT NOT NULL,        -- idea 归一签名（去重键）
  idea_text      TEXT NOT NULL,
  source_paper   TEXT DEFAULT '',
  verdict        TEXT NOT NULL,        -- solved | partial | open | open_unverified
  confidence     REAL DEFAULT 0.0,
  evidence       TEXT DEFAULT '[]',    -- [{title, year, citation_count, quote}]
  external_count INTEGER DEFAULT 0,
  checked_at     REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS writing_drafts (           -- 模块六 P0-2：论文框架草稿
  id              TEXT PRIMARY KEY,
  idea            TEXT NOT NULL,
  paper_ids       TEXT DEFAULT '[]',
  outline         TEXT DEFAULT '[]',
  sections        TEXT DEFAULT '[]',
  references_json TEXT DEFAULT '[]',    -- references 为 SQL 关键字，故用 _json 后缀
  guardrails      TEXT DEFAULT '[]',
  created_at      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS csv_datasets (             -- 模块六 P0-3：CSV 数据集
  id          TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  columns     TEXT NOT NULL,          -- JSON [{name, dtype}]
  row_count   INTEGER NOT NULL,
  data        TEXT NOT NULL,          -- JSON rows（≤5MB 上限由路由守卫）
  sha256      TEXT DEFAULT '',
  created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS viz_artifacts (            -- 模块六 P0-3：图表与图注产物
  id          TEXT PRIMARY KEY,
  dataset_id  TEXT NOT NULL,
  spec        TEXT NOT NULL,          -- ECharts 兼容 spec（table/line/bar/radar）
  caption     TEXT DEFAULT '',
  created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_logs (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          REAL NOT NULL,
  module      TEXT NOT NULL,
  model       TEXT DEFAULT '',
  question    TEXT DEFAULT '',
  prompt      TEXT DEFAULT '',
  answer      TEXT DEFAULT '',
  prompt_tokens INTEGER DEFAULT 0,
  completion_tokens INTEGER DEFAULT 0,
  latency_ms  INTEGER DEFAULT 0,
  guardrail   TEXT DEFAULT '',               -- 记录 guardrail 事件
  prompt_version TEXT DEFAULT '',            -- 本次调用所用 prompt 版本（审计）
  run_tag     TEXT DEFAULT ''                -- 调用归属标记（评测按题归集 LLM 用量；生产默认空）
);

-- 深挖工程 1b.1：出向引用意图落库（按 (paper_id, idx, prompt_version) upsert；
-- 取代 600s 进程内缓存的过期重算，同版本重复打开图谱零 LLM 调用）
CREATE TABLE IF NOT EXISTS citation_intents (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id       TEXT NOT NULL,
  idx            INTEGER NOT NULL,
  prompt_version TEXT NOT NULL DEFAULT '',
  intent         TEXT NOT NULL DEFAULT 'perfunctory',
  created_at     REAL NOT NULL,
  UNIQUE(paper_id, idx, prompt_version)
);

-- 模块一 P0：内容级去重预警（独立于 jobs 表，三态决策落库）
CREATE TABLE IF NOT EXISTS dedup_alerts (
  id               TEXT PRIMARY KEY,
  new_paper_id     TEXT NOT NULL,
  existing_paper_id TEXT NOT NULL,
  score            REAL DEFAULT 0,
  breakdown_json   TEXT DEFAULT '{}',   -- 特征分量 {title,vector,author,minhash,containment,ngram,rerank,llm,year} + 旗标
  reason           TEXT DEFAULT '',
  status           TEXT NOT NULL DEFAULT 'pending',  -- pending|covered|kept|coexisted（LLM 判异族否决 → pending 直接删除，决策审计走 qa_logs）
  created_at       REAL NOT NULL,
  decided_at       REAL
);
CREATE INDEX IF NOT EXISTS idx_dedup_new ON dedup_alerts(new_paper_id, status);
CREATE INDEX IF NOT EXISTS idx_dedup_existing ON dedup_alerts(existing_paper_id, status);

-- 模块一 P0：DiffLens 版本差异结果缓存
CREATE TABLE IF NOT EXISTS version_diffs (
  id           TEXT PRIMARY KEY,
  base_id      TEXT NOT NULL,             -- 旧版本 paper_id
  target_id    TEXT NOT NULL,             -- 新版本 paper_id
  stats_json   TEXT DEFAULT '{}',         -- {sections_changed, paras_changed, numbers_changed}
  payload_json TEXT DEFAULT '{}',         -- 完整对齐 diff 载荷（前端 DiffLens 渲染）
  created_at   REAL NOT NULL,
  UNIQUE(base_id, target_id)
);

-- 模块七 R1：时间感知记忆——事件流（append-only 只增不删，(event, time) 二元组）
CREATE TABLE IF NOT EXISTS memory_events (
  id             TEXT PRIMARY KEY,
  user_id        TEXT DEFAULT 'local',
  conversation_id TEXT DEFAULT '',
  turn           INTEGER DEFAULT 0,
  thread_id      TEXT DEFAULT '',
  ts             REAL NOT NULL,           -- 事件发生时间（UTC epoch；API 层输出 ISO 8601）
  kind           TEXT NOT NULL,           -- hypothesis | experiment_result | finding | decision | preference | topic
  content        TEXT NOT NULL,
  subject        TEXT DEFAULT '',
  entities_json  TEXT DEFAULT '[]',
  t_valid_from   REAL,                    -- 事实有效窗（NULL=开区间）
  t_valid_to     REAL,
  status         TEXT NOT NULL DEFAULT 'active',  -- hypothesis 走 FSM（store.HYPOTHESIS_TRANSITIONS）；其余 active|superseded
  confidence     REAL DEFAULT 0.0,
  verdict_source TEXT DEFAULT '',         -- judge | evidence | manual | ''（未判定）
  importance     INTEGER DEFAULT 5,       -- LLM 1-10 分
  access_count   INTEGER DEFAULT 0,
  last_access    REAL DEFAULT 0,
  strength       REAL DEFAULT 0.5,        -- FadeMem v(t)，初值=importance/10（清单 §2.3）
  layer          TEXT DEFAULT 'LML',      -- LML（β=0.8 慢衰减）| SML（β=1.2 快衰减），P1 worker 迁移
  vec            BLOB,                    -- float32 LE（复用 indexing 管线，R3 起写入）
  source         TEXT NOT NULL DEFAULT 'rule',  -- llm | rule | manual | agent
  meta_json      TEXT DEFAULT '{}'        -- FSM 转移历史 transitions[] / E# 映射 / corrected_from
);
CREATE INDEX IF NOT EXISTS idx_mem_ev_conv ON memory_events(conversation_id, turn);
CREATE INDEX IF NOT EXISTS idx_mem_ev_kind ON memory_events(kind, status, ts);

-- 模块七 R1：实体消解（规则归一；P1 升级 LLM 别名判定）
CREATE TABLE IF NOT EXISTS entities (
  id             TEXT PRIMARY KEY,
  user_id        TEXT DEFAULT 'local',
  canonical_name TEXT NOT NULL,
  aliases_json   TEXT DEFAULT '[]',       -- 小写别名集（含 canonical 的小写形式）
  type           TEXT DEFAULT '',
  created_at     REAL NOT NULL,
  UNIQUE(user_id, canonical_name)
);

-- 模块七 R1：因果/时序边（UNIQUE 三元组 + UPSERT 确认计数，清单 §2.5；关系翻转标 superseded 保留演化史）
CREATE TABLE IF NOT EXISTS memory_edges (
  id             TEXT PRIMARY KEY,
  src            TEXT NOT NULL,           -- memory_events.id
  dst            TEXT NOT NULL,
  relation       TEXT NOT NULL,           -- refutes | supersedes | supports | elaborates | same_topic | cause
  kind           TEXT DEFAULT 'rule',     -- rule（P0）| llm（P1 升级）
  confirm_count  INTEGER DEFAULT 1,       -- 同三元组再次确认次数（证据强度信号）
  evidence_json  TEXT DEFAULT '{}',       -- {evidence: [...], superseded_by_relation: ...}
  verdict_source TEXT DEFAULT '',
  ts             REAL NOT NULL,
  t_valid_from   REAL,
  t_valid_to     REAL,
  status         TEXT DEFAULT 'active',   -- active | superseded
  UNIQUE(src, dst, relation)
);
CREATE INDEX IF NOT EXISTS idx_mem_edges_dst ON memory_edges(dst, status);

-- 读书台注释层（子午星图 P5）：划线/批注持久化（审查批 #12：自 annotation_routes
-- 的请求时 ad-hoc DDL 迁入 SCHEMA——不再每请求抢写锁建表，且纳入 DDL 契约）
CREATE TABLE IF NOT EXISTS annotations (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL DEFAULT '',
  paper_id TEXT NOT NULL,
  block_id TEXT DEFAULT '',
  page INTEGER DEFAULT 1,
  quote TEXT DEFAULT '',
  note TEXT DEFAULT '',
  bbox_json TEXT DEFAULT '[]',
  created_at REAL NOT NULL
);

-- 健康中心日快照（2026-12-22）：/api/health-report 生成报告时按日 upsert（date 主键），
-- 把「此刻健康分」变成时间序列；git_head 把分数变化归因到 commit。样本不足 / 置灰的
-- 日子也记（total 为空），趋势图画空心点。
CREATE TABLE IF NOT EXISTS health_snapshots (
  date TEXT PRIMARY KEY,                    -- YYYY-MM-DD（本地时区）
  ts REAL NOT NULL,                         -- 最近一次写入时刻
  total REAL,                               -- 当日总分（样本不足 / 置灰为 NULL）
  runtime_total REAL,
  coverage REAL,                            -- 观测到的权重占比
  scores_json TEXT DEFAULT '{}',            -- {维度: {value, n, state}}
  alerts_json TEXT DEFAULT '[]',            -- [{key, level, detail}]
  insufficient INTEGER DEFAULT 0,
  greyed INTEGER DEFAULT 0,
  git_head TEXT DEFAULT ''
);

-- 四通道检索（2026-12-22）：向量引擎账本——每篇每列的向量由哪个嵌入模型产出。换文本引擎
-- （如切到 BGE）时按篇判定是否需要重嵌：dense 的维度检查挡不住「同维不同模型」。
-- 由 indexing.record_ledger 在索引落库 / 回填时 upsert；无账本行的旧论文按维度兼容。
CREATE TABLE IF NOT EXISTS embed_ledger (
  paper_id  TEXT NOT NULL,
  col       TEXT NOT NULL,            -- vec | vec_ctx | vec_ctx_llm | paper_vec
  model     TEXT NOT NULL,            -- 产出该列向量的嵌入模型名
  dim       INTEGER DEFAULT 0,        -- 向量维度（float32 LE，字节数/4）
  n         INTEGER DEFAULT 0,        -- 该列非空向量数
  built_at  REAL NOT NULL,
  PRIMARY KEY(paper_id, col)
);

-- GraphRAG 层 2（2026-12-22）：文献实体图。与记忆层 entities（模块七，user_id 作用域）无关——
-- 这里是文献层：节点 = 方法 / 数据集 / 任务 / 指标 / 模型；kg_mentions 把实体落到 chunk（图检索
-- 通道的接地：每条图命中都是真实块）；kg_edges 是实体间共现与类型化关系。全是词表 + 块文本的
-- 派生数据，每次 build 整表重写（当前规模秒级）。
CREATE TABLE IF NOT EXISTS kg_entities (
  id            TEXT PRIMARY KEY,            -- kge_ + 归一键 sha1 前 16 位（稳定、重建幂等）
  name          TEXT NOT NULL,
  type          TEXT NOT NULL,               -- method | dataset | task | metric | model | other
  aliases_json  TEXT DEFAULT '[]',
  description   TEXT DEFAULT '',             -- LLM 一句话描述；空 = 未生成
  source        TEXT NOT NULL DEFAULT 'seed',  -- seed | rule | llm
  paper_count   INTEGER DEFAULT 0,           -- 提及论文数（df）
  mention_count INTEGER DEFAULT 0,
  degree        REAL DEFAULT 0,              -- 加权度（关联边权之和；可视化节点大小）
  community     INTEGER DEFAULT -1           -- 实体社区 id；-1 = 未划分
);
CREATE INDEX IF NOT EXISTS idx_kg_entities_type ON kg_entities(type);

CREATE TABLE IF NOT EXISTS kg_mentions (
  entity_id  TEXT NOT NULL,
  chunk_id   TEXT NOT NULL,
  paper_id   TEXT NOT NULL,
  page       INTEGER,
  n          INTEGER DEFAULT 1,              -- 该块内出现次数
  PRIMARY KEY(entity_id, chunk_id)
);
CREATE INDEX IF NOT EXISTS idx_kg_mentions_chunk ON kg_mentions(chunk_id);
CREATE INDEX IF NOT EXISTS idx_kg_mentions_paper ON kg_mentions(entity_id, paper_id);

CREATE TABLE IF NOT EXISTS kg_edges (
  src           TEXT NOT NULL,               -- 共现边 src < dst；类型化关系 src → dst
  dst           TEXT NOT NULL,
  relation      TEXT NOT NULL DEFAULT 'cooccur',  -- cooccur | uses | evaluated_on | compares | proposes | improves | instance_of
  weight        REAL DEFAULT 1,              -- 共现块数 / 关系强度
  evidence_json TEXT DEFAULT '[]',           -- 最多 3 条 {chunk_id, paper_id, page}
  source        TEXT NOT NULL DEFAULT 'rule',
  PRIMARY KEY(src, dst, relation)
);
CREATE INDEX IF NOT EXISTS idx_kg_edges_src ON kg_edges(src);
CREATE INDEX IF NOT EXISTS idx_kg_edges_dst ON kg_edges(dst);

-- 逐论文构建账本：卡片签名（变才重调 LLM）+ 二档结果缓存（同签名零 LLM 调用）
CREATE TABLE IF NOT EXISTS kg_papers (
  paper_id       TEXT PRIMARY KEY,
  card_sig       TEXT DEFAULT '',
  n_entities     INTEGER DEFAULT 0,
  n_mentions     INTEGER DEFAULT 0,
  llm_status     TEXT NOT NULL DEFAULT 'off',  -- off | done | unavailable | error
  llm_json       TEXT DEFAULT '',            -- 校验后的二档输出（entities + relations）
  model          TEXT DEFAULT '',
  prompt_version TEXT DEFAULT '',
  built_at       REAL NOT NULL
);

-- 层 3：实体社区 + 摘要（sig = 成员集合签名，成员变了才重算；旧行随重建删除）
CREATE TABLE IF NOT EXISTS kg_communities (
  sig             TEXT NOT NULL,
  community_id    INTEGER NOT NULL,
  member_json     TEXT DEFAULT '[]',         -- 实体 id 列表
  label           TEXT DEFAULT '',           -- top 实体名（规则，立即可用）
  member_count    INTEGER DEFAULT 0,
  paper_ids_json  TEXT DEFAULT '[]',
  year_span_json  TEXT DEFAULT '[]',
  summary         TEXT DEFAULT '',           -- LLM 综述（[E#] 强制引用）
  claims_json     TEXT DEFAULT '[]',         -- ClaimTrace
  anchors_json    TEXT DEFAULT '{}',
  guardrails_json TEXT DEFAULT '[]',
  summary_status  TEXT NOT NULL DEFAULT 'pending',  -- pending | done | unavailable | failed
  model           TEXT DEFAULT '',
  prompt_version  TEXT DEFAULT '',
  updated_at      REAL NOT NULL,
  PRIMARY KEY(sig, community_id)
);

-- 文献关系邻接索引（图通道篇级扩展用）：cites / cocites / shares_entities / same_community
CREATE TABLE IF NOT EXISTS graph_adj (
  src           TEXT NOT NULL,               -- 论文 id
  dst           TEXT NOT NULL,
  kind          TEXT NOT NULL,
  weight        REAL DEFAULT 1,
  evidence_json TEXT DEFAULT '{}',
  PRIMARY KEY(src, dst, kind)
);
CREATE INDEX IF NOT EXISTS idx_graph_adj_src ON graph_adj(src, kind);

-- 四通道检索 · 通道 4（2026-12-22）：视觉向量——图 / 表 / 公式块的图像向量，由**视觉引擎**的多模态端点
-- 产出，与 chunks.vec（文本引擎）是两个向量空间，故独立成表。model 列记产出引擎：换视觉引擎后
-- 旧行不参与检索（查询向量只与同模型的行比）。按块 upsert，img_sig（裁图内容签名）没变不重算。
CREATE TABLE IF NOT EXISTS media_vecs (
  chunk_id   TEXT PRIMARY KEY,
  paper_id   TEXT NOT NULL,
  modality   TEXT NOT NULL,            -- figure | table | formula
  model      TEXT NOT NULL,            -- 视觉引擎型号
  vec        BLOB,                     -- float32 LE
  img_sig    TEXT DEFAULT '',          -- 图像内容签名（sha1 前 16 位）
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_vecs_paper ON media_vecs(paper_id, model);

-- P6（性能优化方针 12-23）· 答案级缓存：key = sha256(归一化问题 + sorted(paper_ids) +
-- doc_mode + thinking_effort + model + prompt_version + data_revision + memory_revision)。
-- data_revision 取持久化 meta 行（进程内 cache._revision 重启归零，不能直接当持久键）。
-- 命中在 prepare_chat 短路（0 次 LLM），写发生在 runner 拿到 final 之后；TTL 与行数上限
-- 由 ANSWER_CACHE_TTL_S / ANSWER_CACHE_MAX_ROWS 控制，prune 在写入时顺带做。
CREATE TABLE IF NOT EXISTS answer_cache (
  key             TEXT PRIMARY KEY,
  question        TEXT NOT NULL,              -- 归一化后的问题（展示/调试用，非键本体）
  paper_ids_json  TEXT NOT NULL,              -- sorted list
  doc_mode        TEXT NOT NULL,
  thinking_effort TEXT NOT NULL,
  model           TEXT NOT NULL,
  prompt_version  TEXT NOT NULL,
  data_revision   INTEGER NOT NULL,
  memory_revision INTEGER NOT NULL,
  answer          TEXT NOT NULL,
  claims_json     TEXT DEFAULT '[]',
  guardrails_json TEXT DEFAULT '[]',
  mode            TEXT DEFAULT '',            -- generative | extractive | refusal
  anchors_json    TEXT DEFAULT '{}',          -- E# → 溯源锚点（缓存回放用）
  trace_json      TEXT DEFAULT '[]',          -- 收尾 trace 卡片（可空）
  created_at      REAL NOT NULL,
  hits            INTEGER DEFAULT 0           -- 命中计数（演示可观测）
);
CREATE INDEX IF NOT EXISTS idx_answer_cache_created ON answer_cache(created_at);

-- 持久化键值元信息（P6：data_revision / memory_revision 的跨进程真相源。
-- 进程内 cache._revision 重启归零；不持久化则重启后新答案会命中旧进程写下的缓存行，
-- 或反过来旧 revision 的行被当成新数据答案——两者都是脏读）
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  ts    REAL NOT NULL DEFAULT 0
);

-- V1（纵向拓展方针）· 校验总线产物表：每次产物级校验写一行。
-- manifest_json 是确定性证据清单（键排序/空白归一/无时间戳，verification/manifest.py）；
-- manifest_sha256 是清单自身指纹（manifest_fingerprint），导出方据此校验未被篡改。
-- claims/guardrails 冗余成列是为审计直查（manifest 里只有 hash 与状态视图）。
CREATE TABLE IF NOT EXISTS artifacts (
  id               TEXT PRIMARY KEY,          -- art_<12hex>
  type             TEXT NOT NULL,             -- answer/survey/writing_section/translation/memory_brief/community_summary/future_check
  thread_id        TEXT DEFAULT '',
  text_hash        TEXT NOT NULL,             -- 产物文本归一化 SHA256（= manifest.text_sha256）
  claims_json      TEXT DEFAULT '[]',         -- verify.py 产物 claims 全量
  guardrails_json  TEXT DEFAULT '[]',
  manifest_json    TEXT NOT NULL,
  manifest_sha256  TEXT NOT NULL,             -- manifest 指纹（防篡改校验）
  model            TEXT DEFAULT '',
  prompt_version   TEXT DEFAULT '',
  paper_ids_json   TEXT DEFAULT '[]',
  created_at       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_thread ON artifacts(thread_id, created_at);
CREATE INDEX IF NOT EXISTS idx_artifacts_type ON artifacts(type, created_at);
-- V2（纵向拓展方针）· 论断级证据图谱：每次回答的 claims 沉淀成可查询图。
-- 只做展示/审计/冲突分析，**不进检索通道**（实体图通道四次 A/B 不过线的教训）。
-- 稳定 ID：id = clm_<sha1(text_norm+scope)[:12]>；近似合并（改述）走 claim_aliases 可追溯。
-- 旧版本结论不自动覆盖新版本：无 valid_to 物理删除，冲突由 claim_edges 显式表达。
CREATE TABLE IF NOT EXISTS claims (
  id             TEXT PRIMARY KEY,         -- clm_<12hex>（确定性：text_norm+scope 哈希）
  text_norm      TEXT NOT NULL,            -- 归一化原文（空白/全角归一）
  text_hash      TEXT NOT NULL,
  scope          TEXT DEFAULT '',          -- paper/experiment/dataset（抽取期缺省空）
  polarity       TEXT DEFAULT 'positive',  -- positive/negative/qualified（否定句绝不并入正句）
  paper_id       TEXT DEFAULT '',          -- 首证据归属
  first_seen     REAL NOT NULL,
  last_seen      REAL NOT NULL,
  support_count  INTEGER DEFAULT 0,
  conflict_count INTEGER DEFAULT 0,
  artifact_id    TEXT DEFAULT '',
  thread_id      TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_claims_paper ON claims(paper_id, last_seen);
CREATE INDEX IF NOT EXISTS idx_claims_hash ON claims(text_hash);

CREATE TABLE IF NOT EXISTS claim_evidence (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id     TEXT NOT NULL,
  chunk_id     TEXT NOT NULL,             -- 稳定块引用（E# 是会话内编号，不落库）
  paper_id     TEXT DEFAULT '',
  page         INTEGER,
  quote        TEXT DEFAULT '',
  quote_sha256 TEXT DEFAULT '',
  status       TEXT DEFAULT '',           -- supported/needs_check/unsupported/absent
  artifact_id  TEXT DEFAULT '',
  seen_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_claim_evidence_claim ON claim_evidence(claim_id);
CREATE INDEX IF NOT EXISTS idx_claim_evidence_chunk ON claim_evidence(chunk_id);

CREATE TABLE IF NOT EXISTS claim_edges (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  src_claim_id   TEXT NOT NULL,
  dst_claim_id   TEXT NOT NULL,
  relation       TEXT NOT NULL,           -- supports/contradicts/extends/replicates
  confidence     REAL DEFAULT 0,
  relation_source TEXT DEFAULT 'rule',    -- rule/llm（LLM 失败走规则，如实标）
  evidence_json  TEXT DEFAULT '{}',
  created_at     REAL NOT NULL,
  UNIQUE(src_claim_id, dst_claim_id, relation)
);
CREATE INDEX IF NOT EXISTS idx_claim_edges_src ON claim_edges(src_claim_id);
CREATE INDEX IF NOT EXISTS idx_claim_edges_dst ON claim_edges(dst_claim_id);

-- 近似合并账本（改述→同节点的可追溯记录；去重精度金标校准后才启用 embedding 口径）
CREATE TABLE IF NOT EXISTS claim_aliases (
  alias_hash TEXT PRIMARY KEY,            -- 被合并变体的 sha256(text_norm+scope)
  claim_id   TEXT NOT NULL,
  method     TEXT DEFAULT 'exact',        -- exact/near0.90
  created_at REAL NOT NULL
);

-- 论断向量（性能收口 2026-12-24）：近似去重的 embedding 每条论断只算一次。
-- 此前每条新 claim 都把同论文池（≤400 条）整池重嵌——回答关键路径上的嵌入量
-- K×(池子+2)/回答、随池子线性增长（phase-d 全量轮实测：14 个回答池子到 66、单回答
-- 重嵌 72 个批次并打爆嵌入配额）。model 列按引擎型号隔离（同 embed_ledger 口径）：
-- 换模型不混用不同向量空间。存量无向量行首次触达时补嵌一次。
CREATE TABLE IF NOT EXISTS claim_vectors (
  claim_id  TEXT NOT NULL,                -- = claims.id
  model     TEXT NOT NULL,                -- 产出该向量的引擎型号
  vec       BLOB NOT NULL,                -- float32 小端（同 chunks.vec 打包口径）
  PRIMARY KEY (claim_id, model)
);
"""
