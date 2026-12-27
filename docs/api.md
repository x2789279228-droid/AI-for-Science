# Meridian API 参考

> **用途**：科研助手 Agent（Meridian）后端 HTTP / SSE API 全集参考：域分组、认证口径、通用约定、SSE 事件协议、错误码、速率限制、CORS 与逐端点请求 / 响应字段。
> **读者**：参赛者、评委、二次开发与联调人员。
> **更新日期**：2026-12-27。
> **对应代码版本**：`main @ d8495bdc`（2026-12-27；代码与 CI 的最后一次提交，其后仅文档提交）；端点全集以 2026-12-27 10:45 自本机服务导出的 OpenAPI 快照（77 路径 / 87 操作，OpenAPI 3.1.0，标题「科研助手 Agent API」v0.1.0）为准，字段以 `api/app/api_routes/*` 与 Pydantic 模型为准。

---

## 1. 概览

- **Base URL**：`http://localhost:8100`（`API_PORT` 可改；容器内端口 8100）。
- **协议**：HTTP/1.1 + JSON（UTF-8）；流式端点为 SSE（`text/event-stream`）。
- **端点全集**：**77 个路径 / 87 个操作**（`GET` 44、`POST` 35、`PATCH` 3、`DELETE` 5；以 OpenAPI 快照为准）。无 GraphQL、无 WebSocket。
- **健康检查**：`GET /api/health`（容器 healthcheck 同此路径）。

### 1.1 域分组表

| 域 | 路径前缀 | 用途 | 路径数 / 操作数 |
|---|---|---|---|
| 文献库与解析 | `/api/papers`、`/api/families`、`/api/jobs`、`/api/annotations` | 上传（单篇 / 批量）、列表、详情、改名、删除、归档恢复、重解析、去重三态决策、DiffLens 版本差异、DocIR、全文检索、PDF / 裁图取件、引用含金量、解析任务查询 / 取消、读书台划线批注 | 17 / 22 |
| 问答与会话 | `/api/chat`、`/api/threads`、`/api/conversations`、`/api/qa` | SSE 溯源问答、断点续跑、停止生成、线程 / 会话查询与管理、问答回放、最近问答 | 10 / 11 |
| 翻译与导出 | `/api/papers/{paper_id}/translate`、`/translation`、`/export`、`/api/translate/selection`、`/api/terminology` | 块级翻译 SSE、译文缓存读取、划词翻译、译文导出（PDF / MD / HTML）、术语表 CRUD 与导入导出 | 8 / 9 |
| 发现、追踪与推荐 | `/api/discover`、`/api/sandbox`、`/api/tracking`、`/api/recommendations` | 方向发现闭环、多源检索、下载入库、GitHub 复现风险分、沙箱产物图、arXiv 订阅 / 刷新 / 条目、推荐流与赞踩 | 12 / 13 |
| 图谱、综述与实体图 | `/api/graph`、`/api/kg`、`/api/ideas`、`/api/future-checks` | 引用图谱（含星野 / 动态化）、GraphRAG 实体图与实体卡、社区综述、整批领域综述、Future Work、外部最新进展核查 | 8 / 8 |
| Copilot | `/api/copilot` | 论文框架写作、可验证写作（计划 → 起草 → 续跑）、CSV 数据集、图表 spec 与图注、拓扑图脚本、中→英学术翻译 | 10 / 11 |
| 记忆 | `/api/memory` | 记忆时间线、假设 FSM 状态板、研究简报、记忆事件详情 / 人工修正 | 4 / 5 |
| 论断图谱 | `/api/claims` | 论断清单、节点详情、冲突面（只读；不进检索通道） | 3 / 3 |
| 证据清单 | `/api/artifacts` | 产物证据清单（manifest）只读导出 | 1 / 1 |
| 透明度、健康与指标 | `/api/audit`、`/api/health`、`/api/health-report`、`/api/metrics` | Prompt / 调用审计、健康检查、结果健康评分卡、运行指标 | 4 / 4 |
| **合计** | | | **77 / 87** |

> 归类口径：路径按主资源归属；例如 `/api/papers/{paper_id}/translate`、`/translation`、`/export` 归「翻译与导出」，`/api/papers/{paper_id}/ref-quality` 归「文献库与解析」。路径/操作计数可与 `docs/acceptance/` 中的 OpenAPI 快照复对。

---

## 2. 认证与用户

- **无登录鉴权**：后端没有账号、会话令牌或角色系统；任何能访问 API 的客户端都可读写（比赛演示档口径）。
- **匿名多用户画像**：部分端点按请求头 `X-User-Id` 分桶，用于匿名用户隔离与个性化，**不是多租户鉴权**（不校验身份、不隔离数据权限）：
  - 推荐与反馈（`/api/recommendations*`）：`X-User-Id` 缺省 `anonymous`，值须 ≤64 字符且只含字母数字、`-`、`_`（否则回退 `anonymous`）；推荐流水、画像与赞踩按此 id 隔离。
  - 读书台注释（`/api/annotations*`）：`X-User-Id` 缺省 `local`；列表 / 删除按此 id 过滤（前端按浏览器本地 uuid 传值）。
  - 限流分桶（见 §4）：`X-User-Id` 合规（≤64 且字母数字、`-`、`_`）时按它分桶，否则按对端地址。
- 其余端点不消费 `X-User-Id`。
- 评测请求标记：`POST /api/chat` 的 `eval_run`（默认 `false`）；`true` 时 artifacts 照写、claims 不入 V2 论断图谱（见 §9.1）。

---

## 3. 通用约定

| 项 | 约定 |
|---|---|
| 端口 | 默认 `8100`（`API_PORT` / compose `API_HOST_PORT`）；Web 开发端口 `3005`、compose `3000`，不属本 API |
| 内容类型 | 普通请求 / 响应 `application/json; charset=utf-8`；上传 `multipart/form-data`；CSV 导入为 JSON `{"csv": "..."}`；导出返回文件流（`application/pdf`、`text/markdown`、`text/html`、`text/csv; charset=utf-8`） |
| JSON 编码 | `ensure_ascii=False`，UTF-8 |
| 请求编号 | 所有响应回写 `X-Request-Id`：透传请求头值，或自动生成 12 位 hex；与 loguru 日志绑定。异常 JSON 体也带 `request_id` |
| ETag / 304 | 热点 GET 统一走 `etag_json`（`api/app/http.py`）：`ETag = "md5(json)"`（排除 `cached` / `cache_age` 易变键），响应头 `Cache-Control: no-cache`、`X-Data-Revision`；请求头 `If-None-Match` 命中（包含匹配）→ `304 Not Modified`（空体，头保留）。适用端点：`GET /api/families`、`GET /api/papers`、`GET /api/papers/{id}`、`GET /api/papers/{id}/docir`、`GET /api/papers/{id}/translation`、`GET /api/graph`、`GET /api/graph/sky`、`GET /api/kg`、`GET /api/kg/entity/{entity_id}` |
| 读缓存 | 上述端点响应带 `cached`（是否命中进程内缓存）与 `cache_age`（秒，保留 2 位）；缓存键含全局 `data_revision`（上传 / 删除 / 改名 / 解析完成等写路径 bump，立即失效）；TTL：families 15s、papers 5s、paper 详情 10s、graph / sky / kg 300s |
| 分页与列表 | 无游标 / 偏移分页；列表端点用 `limit`（多数有上下限钳制，见各端点）与过滤参数（`paper_id`、`status`、`doc_type`、`q` 等）；列表默认按时间倒序（少数例外在端点内注明） |
| 页码口径 | SSE 对外与阅读器统一 **1 基**人读页码；DocIR 内部 `page` 与 `GET /api/papers/{id}/docir?page=` / 翻译 `page` 为 **0 基**（`GET /api/papers/{id}/search` 返回的 `page` 为 0 基 DocIR 页；`/api/kg/entity` 的 `chunks[].page` 与 `page` 为 1 基） |
| 时间戳 | 数据库内 epoch 秒（REAL，UTC）；`/api/memory/*` 输出额外给 ISO 8601（+08:00）字段；`/api/qa/recent` 的 `ts` 为 `updated_at` epoch 秒 |
| 布尔 query 参数 | FastAPI 语法：`1/true/yes/on` 与 `0/false/no/off`；路径 / body 内布尔为 JSON `true/false` |
| 路径参数 | `{paper_id}`（如 `p_<12hex>`）、`{job_id}`（`job_<12hex>`）、`{thread_id}`（`<conversation_id>:<turn>`）、`{conversation_id}`、`{artifact_id}`、`{claim_id}`、`{draft_id}`、`{ds_id}`、`{rec_id}`、`{sub_id}`、`{item_id}`、`{entity_id}`、`{event_id}`、`{figure_id}`、`{aid}`、`{term}`、`{name}`、`{trace_id}` |
| 校验错误 | Pydantic / FastAPI 参数校验失败回 `422`（FastAPI 默认 `{"detail":[...]}` 结构）；业务校验回 `400`（`{"detail":"中文/英文文案"}`） |

---

## 4. 速率限制与并发闸

### 4.1 令牌桶限流（重端点 POST）

- **开关与默认**：`RATE_LIMIT_PER_MIN`（默认 **30** 次/分/用户；`0`=关闭）。单机单进程内存令牌桶（`api/app/ratelimit.py`），容量=rate、按 `rate/60` 每秒回填；首桶即满（允许瞬时 burst ≤ rate）；最多 4096 个桶（FIFO 淘汰最旧键）。
- **作用范围**：仅 `POST` 且路径等于或位于下列前缀之下（`api/app/main.py` `_HEAVY_POST_PREFIXES`）：
  `/api/chat`、`/api/papers`、`/api/translate`、`/api/copilot`、`/api/discover`、`/api/graph`、`/api/ideas`、`/api/future-checks`、`/api/recommendations`、`/api/subscriptions`、`/api/threads`、`/api/memory`、`/api/tracking`、`/api/terminology`。
  只读 GET 不在限流范围；`/api/annotations`、`/api/claims`、`/api/artifacts` 等不在上面清单里的 POST 不触发该限流。
- **分桶键**：合规 `X-User-Id`（≤64 且仅字母数字、`-`、`_`）优先，否则对端地址（`_peer_ip`）；`TRUST_PROXY=1` 且直连对端是环回地址时认 `X-Real-IP` 或首个 `X-Forwarded-For`（仅环回对端采信，直连伪造无效）。
- **超限响应**：`429`，头 `Retry-After: <≥1 秒>`、`X-RateLimit-Limit`、`X-RateLimit-Remaining: 0`、`X-Request-Id`；体 `{"detail":"rate_limited"}`。
- **进程内验收豁免**：无 `X-User-Id` 且对端为 `testclient` 的进程内测试请求不受限（e2e 走真端口照常受限）。

### 4.2 问答并发闸（chat worker gate）

- `POST /api/chat` 与 `POST /api/chat/{thread_id}/resume` 的 worker 受有界并发闸约束（`CHAT_WORKER_LIMIT`，`CHAT_QUEUE_WAIT_S` 排队等待；`limit<=0` 关闭）。
- 满闸且排队超时（SSE 尚未开始）→ `429`，头 `Retry-After`，体 `{"detail":"问答并发已满，请稍后重试","kind":"chat_saturated","retry_after_s": <N>}`。`resume` 满闸时会把线程状态回滚为 `failed`、撤销停止注册，可稍后重试。
- 观测：`GET /api/health` 的 `chat_gate`（`limit/inflight/queued_wait_s/rejected`）。

> 诚实口径：限流与并发闸都是**单机单进程**内存实现，不是分布式限流，也不是多租户鉴权。

---

## 5. CORS

- 默认（未设 `CORS_ALLOW_ANY=1`）：`_SameSiteCORSMiddleware`（`api/app/main.py`）——允许来源 =
  - `CORS_ORIGINS`（逗号分隔的额外白名单）；
  - `localhost` 与 `*.localhost`（任意端口）；
  - 环回 IP 与私网 IP 来源；
  - 与本 API 同 IP（同 Host）的公网 IP 来源。
  - **域名来源只认 `CORS_ORIGINS`**（否则可被 DNS rebinding 冒充）；`allow_methods=["*"]`、`allow_headers=["*"]`。
- `CORS_ALLOW_ANY=1`：恢复旧的 `allow_origins=["*"]` 任意来源口径（仅演示 / 临时排查用）。

---

## 6. 错误码参考表

所有业务异常的体为 `{"detail": "<文案>"}`（FastAPI 默认）；全局未处理异常与 SQLite 繁忙 / 写满由 `api/app/main.py` 兜底。

| 状态码 | 触发场景（代码出处） | 响应体 | 备注 |
|---|---|---|---|
| `400` | 参数 / 业务校验失败：空问题、`doc_mode` / `agent` 非法、混选两类文档、`paper_ids > 64`、`paper_ids` 为空 / 文献库为空（`services/chat.py`）；`doc_type` 非法、非 `.pdf`、魔数不是 `%PDF-`、标题空或 >300 字（`papers_routes.py` / `library/upload.py`）；去重决策非法 / 同篇 / 非同一族（`library/dedup.py`）；普通文档调用学术专属能力（`services/library.py` `require_paper_doc`）；`fmt/layout/target_lang/mode` 非法、无译文可导出（`export_routes.py`）；术语为空、CSV 为空；`bbox` >4 值或非有限浮点；记忆事件无 `content/status`、非 hypothesis 改状态、非法 FSM 转移、非法 ISO 时间 / 时间表达式；`vote` 非 ±1；`paper_ids` 为空、综述 <2 或 >50 篇；`description` / `idea` / `text` 为空、中→英检测非中文；`arxiv_id` 非法、`pdf_url` 不可用；`name` 为空等（逐端点为准） | `{"detail":"…"}` | 多数中文文案，部分英文（如 `not found`、`bad_doc_type:…`） |
| `404` | 资源不存在：论文 / 任务 / 线程 / trace / artifact / claim / 实体 / 数据集 / 草稿 / 订阅 / 条目 / 记忆事件 / 划线 / 裁图 / 图 / 无缓存差异 / 无译文 | `{"detail":"…"}` | 路径参数资源统一 404 |
| `409` | 并发 / 状态冲突：`reparse` 已有进行中任务；`resume` 线程已完成 / 仍在执行 / 超出恢复预算（3 次）/ 已在恢复中；写作草稿状态不可起草或起草租约未过期（`copilot_routes.py`） | `{"detail":"…"}` | |
| `413` | 体积 / 数量超限：上传 >200MB、批量 >20 文件（`BATCH_UPLOAD_MAX`）；CSV 数据集 >5MB；划词 `text/context` >8000 字符；`references_text` >256K 字符；术语导入 CSV >256K 字符或 >5000 条；中→英 `text` >20000 字符；订阅总数 ≥50；记忆时间线 `limit` 越界由 FastAPI 回 422（非 413） | `{"detail":"…"}` | |
| `415` | **本服务未显式返回**（无代码路径）；如遇由上游代理 / 客户端自行决定 | — | 保留说明 |
| `422` | FastAPI / Pydantic 请求校验失败：缺必填字段、类型不符、`limit` / `target_words` 等范围约束（`Query(ge=…, le=…)`、`Field(ge=…, le=…)`、`max_length`）、`body` 不是合法 JSON | `{"detail":[{…}]}` | FastAPI 默认结构 |
| `429` | ① 令牌桶限流（§4.1）`{"detail":"rate_limited"}`；② chat / resume 并发闸满（§4.2）`{"detail":"问答并发已满，请稍后重试","kind":"chat_saturated","retry_after_s":N}`；③ 上游 LLM 返回 429 通常被客户端重试 / 降级吸收，不直接透传 | 见左 | 带 `Retry-After` |
| `500` | 未处理异常：`{"detail":"服务器内部错误，请稍后重试","request_id":"<rid>"}`（日志打完整堆栈） | JSON | `X-Request-Id` 回写 |
| `502` | 上游失败：`discover/download` 下载失败、`tracking/refresh` 刷新失败、`copilot/diagram` 未知异常（脱敏路径） | `{"detail":"…"}` | |
| `503` | ① SQLite `locked` / `busy` → `{"detail":"数据库忙，请稍后重试"}` + `Retry-After: 2`；② `copilot/diagram` 的 `RuntimeError`（LLM 不可用且规则回退也失败时） | JSON | |
| `507` | SQLite 存储已满（`full`）→ `{"detail":"存储空间不足，请联系管理员清理磁盘"}` | JSON | |

> 说明：`400` 的具体分支极多，上表列的是类型与代表来源；逐端点的错误情形见 §8 各端点条目。`415` 仅在任务书清单中出现，代码里无对应 `raise`。

---

## 7. SSE 事件协议

### 7.1 传输与生命周期

- **响应头**：`Content-Type: text/event-stream`、`Cache-Control: no-cache`、`X-Accel-Buffering: no`；反代（Nginx）必须 `proxy_buffering off`。
- **帧格式**：`event: <kind>\ndata: <json>\n\n`（`ensure_ascii=False`）。
- **心跳**：链路连续 15 s 没有任何事件时发一行注释 `: keep-alive\n\n`（`api/app/sse.py` `HEARTBEAT_S=15.0`），所有解析器忽略注释行。
- **空闲超时**（按端点，`timeout_s`）：chat / resume 300 s、discover 600 s、discover/search 180 s、translate 1800 s、graph/summary 300 s、graph/survey 900 s、future-checks 900 s、ideas 600 s、copilot/writing 与 writing draft/resume 900 s。
  - chat / resume 超时兜底：`final`（`{"answer":"[执行超时]","claims":[],"mode":"none","guardrails":["timeout"],"trace":[]}`）+ `done`；
  - 其余端点超时兜底：`error`（`{"message":"<端点文案> timeout"}`）后结束（**不发 `done`**）；
  - `translate` 超时前置位 `stop`，已完成块已落缓存，重试即续译。
- **客户端断开**：生成器 `finally` 置位 `stop`（translate）并关闭事件队列（`EventQueue.closed`），后续事件丢弃；worker 本体继续跑完并落库（chat 断点续跑语义要求如此）。
- **事件序**：正常路径 `event: <kind>` 逐条转发，`done` 到达即结束；chat / resume 的 `done` 载荷为 `{"temperature": <float>}`，其余端点多为 `{}`。
- **协议版本**：v1.1 起 `trace` 为节点卡时间线；`plan/tool_call/tool_result/evidence/verifier` 为 Trace 增量；V3–V9 与 `time_window/time_check` 为 `final` 超集字段（不出现 = 本次没有）。

### 7.2 事件总表

方向均为服务端 → 客户端（SSE）。

| 事件名 | 出现端点 | 载荷（JSON） | 何时发 / 何时不发 |
|---|---|---|---|
| `meta` | `POST /api/chat`（含答案缓存命中） | `{"thread_id", "conversation_id"}` | 守卫事件之后、`memory_brief` / runner 之前；`/api/chat/{thread_id}/resume` **不发** |
| `cache_hit` | `POST /api/chat` | `{"age_s", "data_revision"}` | 答案级缓存（P6）命中时；随后直接 `final`（`cached:true`）→ `done`，0 次 LLM；未命中不发 |
| `memory_brief` | `POST /api/chat` | 研究简报 dict（`generated_at / engine / items / past_hypotheses / drift_hint / meta`；空简报 `{"empty":true}`；§9.1 封存开启时非空简报带 `artifact_id`） | `use_memory=true`（默认）才发；`use_memory=false` 整条链不发 |
| `guardrail` | `POST /api/chat` | `{"message", "kind"}`；`kind` ∈ `paper_cap`（选文 >8 截断）/ `doc_scope_pruned`（隐式全库自动收窄） | 仅这两个入口守卫发独立事件（在 `meta` 之前）；其余 guardrail 字符串只在 `final.guardrails` 里（不单独成事件） |
| `trace` | chat / resume | 节点卡 `{"node", "title", "summary", "payload"}`（`state.trace_card`） | 各图节点执行时；`final.trace` 亦收全量 |
| `plan` | chat / resume | `{"round", "mode", "steps":[…], "time_window"?, "source"?, "thought"?, "tool_calls"?}` | Planner 规划轮 / ReAct 轮 / recover 重规划时 |
| `tool_call` | chat / resume | `{"step_id", "tool", "agent", "args", …}`（`decision` / `call_id` 可选） | 工具调用开始（含被拒绝的模型调用） |
| `tool_result` | chat / resume | `{"step_id", "tool", "agent", "ok", "summary", "refs", "elapsed_ms", "error"?, "degraded"?, "payload"?}` | 工具返回（成功或失败） |
| `retrieval` | chat / resume | `{"channels":[…], "bm25_count", "dense_count", "hits":[…]}` | 收尾阶段（`_push_success`）在 `final` 之前发一次 |
| `evidence` | chat / resume | `{"channels", "bm25_count", "dense_count", "hits"}` | 证据融合（fuse）完成后；Evidence Pack `[E#]` 编号下发 |
| `verifier` | chat / resume | `{"verdict": "pass"\|"partial"\|"insufficient", "missing":[…], "evidence_count", "action": "respond"\|"recover"}` | 证据校验节点每次判定时 |
| `reasoning_delta` | chat / resume | `{"text"}` | 深度思考档且上游返回推理流时（`thinking` / `thinking_effort`）；非思考档不发 |
| `delta` | chat / resume；graph/summary；graph/survey | chat：“{"text":"增量 token"}”；综述：`{"section","text"}` | 生成式模式流式正文；`mode=extractive` / 拒答摘要式不发增量（整段在 `final.answer`） |
| `retrieval`/`artifact` | chat / resume | `artifact`：`{"kind": "compare_table", "table"}` / `{"kind": "chart_spec", "spec", …}` / `{"kind": "citation_graph", …}` / `{"kind": "outline", "outline"}` | Agent 专属产物：compare / viz / graph / writer 分支；其他 Agent 不发 |
| `failure` | chat / resume | `{"kind", "detail"?, …extra}`；`kind` ∈ `retrieval_miss` / `tool_error` / `verification_fail` / `format_invalid` / `budget_exceeded` / `abstain` 等（`agents/events.py` `emit_failure`） | V4 轨迹评测：失败产生点即发；正常成功路径不发 |
| `recover` | chat / resume | `{"count", "kind", "strategy", "route"}` | V4：失败分类 → 恢复策略映射实测记录（`recover` 节点） |
| `final` | 所有 SSE 端点 | 见 §7.3 / 各端点 | 终态结果（唯一必达的业务结果事件；超时兜底也为 `final` 或 `error`） |
| `error` | 除 chat / resume 外的 SSE 端点 | `{"message":"…"}` | 处理失败 / 超时（chat / resume 不用 `error`，失败也走 `final` + `guardrails`） |
| `done` | 所有 SSE 端点 | `{}`（chat / resume 为 `{"temperature":…}`） | 正常收尾；超时兜底（非 chat）直接 return 不发 `done` |
| `t_delta` | `POST /api/papers/{id}/translate` | `{"block_id", "text", "format_ok", "done", "total", "fidelity_ok"?, "fidelity_warnings"?, "alignment"?}` | 每译完一个块发一次（缓存命中同走）；`fidelity_*` / `alignment` 仅在开启且已计算时出现 |
| `status` | discover 系 / graph summary & survey / future-checks / ideas / copilot writing（含 draft / resume） | `{"stage", "note", …}`（具体键随端点） | 阶段进度；`graph/survey` 命中缓存也发 `{"stage":"cache","note":"命中缓存"}` |
| `discover_results` | `POST /api/discover`、`POST /api/discover/search` | `{"query", "entries":[…], "source"}` | 检索 / 精确解析 / 参考文献补全返回候选后 |

### 7.3 chat / resume 的 `final` 字段

**基础字段（恒在）**：`answer`、`claims[{text, status, support[], anchors[]}]`（ClaimTrace 四态：`supported` / `needs_check` / `unsupported` / `absent`）、`mode`（`generative` | `extractive` | `refusal` | `none`）、`guardrails[]`、`trace[]`、`anchors`（`E#` → `{page(1 基), bbox, block_ids, …}`，恒在，可为空）、`thread_id`、`conversation_id`。成功路径另带 `elapsed`（秒，1 位小数）、`agent`、`handoffs[]`。

**`resumable` 口径**：成功 `final` **不带** `resumable`；失败 `final` 带 `resumable: true|false`——`true` 仅表示真实可恢复中断（图级异常且 checkpoint 已落盘），可用 `POST /api/chat/{thread_id}/resume` 续跑；准备段失败 / 记账失败为 `false`。健康报告把 `resumable` 中断单列，不计可靠性失败。

**超集字段（不出现即本次没有）**：
- `artifact_id`（V1 证据清单 id，`VERIFICATION_MANIFEST=0` 时不发）
- `partial_missing`（部分回答缺失面）、`compare_table`、`graph_data`、`outline`、`chart_spec`（对应 Agent 产物）
- `memory_anchors`（`M#` → 会话回放）
- `time_window`、`time_check`（§9.7 时序生态）
- `conflicts`、`sufficiency`（V3，开关 `ANSWER_CONFLICT_DETECT`）
- `memory_conflicts`（V8，`MEMORY_CONFLICT_DETECT` 默认开）
- 缓存命中轮：`cached: true`

**对应 `guardrails` 字符串（节选，均在 `final.guardrails`）**：`paper_cap`、`doc_scope_pruned`、`timeout`、`graph_error:<类型>`、`bookkeeping_error:<类型>`、`user_stopped`、`stream_interrupted`、`compare_coverage_low:{f}/{t}`、`compare_conflict:{n}`、`compare_one_sided:{c}/{n}`、`answer_conflict:{n}`、`memory_conflict:{n}`、`memory_timeline_conflict:{n}`、`readout_guardrail:{n}`、`time_window_mismatch:<E#…>`、`number_not_in_evidence`、`refusal_with_citations`、`resume_exhausted`、`diagram_rule_fallback` 等。

---

## 8. 端点参考（按域）

> 约定：每个端点条目列出「方法 + 路径、用途、请求参数 / body 字段（类型、必填）、响应要点、错误情形」。请求体未标「必填」的字段即 Pydantic 默认值可省。详细语义口径见 §9。

### 8.1 文献库与解析（17 路径 / 22 操作）

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/families` | 族视图（同源版本族分组） |
| POST | `/api/papers` | 上传单篇 PDF |
| POST | `/api/papers/batch` | 批量上传（≤20 文件） |
| GET | `/api/papers` | 文献列表 |
| GET | `/api/papers/{paper_id}` | 文献详情 |
| PATCH | `/api/papers/{paper_id}` | 改名 |
| DELETE | `/api/papers/{paper_id}` | 硬删除（级联） |
| POST | `/api/papers/{paper_id}/restore` | 归档恢复 |
| POST | `/api/papers/{paper_id}/reparse` | 重新解析 |
| POST | `/api/papers/{paper_id}/dedup-decision` | 去重三态决策 |
| POST | `/api/papers/{paper_id}/version-diff` | 启动 DiffLens 版本差异任务 |
| GET | `/api/papers/{paper_id}/version-diff` | 读取版本差异结果缓存 |
| GET | `/api/papers/{paper_id}/docir` | DocIR JSON（整篇 / 分页 / 大纲） |
| GET | `/api/papers/{paper_id}/search` | 单篇全文检索（FTS5） |
| GET | `/api/papers/{paper_id}/pdf` | 原始 PDF 文件流 |
| GET | `/api/papers/{paper_id}/figure/{figure_id}` | 图注关联裁图 |
| GET | `/api/papers/{paper_id}/ref-quality` | 参考文献含金量 |
| GET | `/api/jobs/{job_id}` | 解析 / 差异任务状态 |
| POST | `/api/jobs/{job_id}/cancel` | 协作式取消任务 |
| GET | `/api/annotations` | 某篇文献的划线批注列表 |
| POST | `/api/annotations` | 新增划线 / 批注 |
| DELETE | `/api/annotations/{aid}` | 删除划线（仅本人） |

**`GET /api/families`** — 族视图（union-find 传递闭包 + 版本链）
- 请求：无参数。
- 响应：`{families:[{family_id, canonical_id, canonical_title, canonical_version, pending_alerts, versions:[{id, title, version, arxiv_id, status, page_count, pending_alerts, created_at}]}], cached, cache_age}`；`versions` 按版本号升序（`_ver_int`，再 `created_at`），`archived` 成员保留（前端折叠）；`canonical = 族内最新 active`（无 active 取最新成员）；`pending_alerts` 为该族关联的双向 pending 预警数；族边 = 确定性同源（arXiv 基 / DOI）∪ 人工已决策对，pending 分数对不入边。ETag / 304。
- 错误：无业务错误（空族 `{"families":[]}`）。

**`POST /api/papers`** — 上传单篇 PDF
- 请求：`multipart/form-data`：`file`（UploadFile，**必填**，文件名 `.pdf`）；`doc_type`（form，`paper`|`general`，默认 `paper`）。
- 校验：`%PDF-` 魔数且 ≥1KB（`library/upload.py`）；>200MB 413；完全同文件（同 `doc_type`）命中 `file_hash` 唯一索引 → 复用不落盘。
- 响应：`{paper_id, job_id, dedup: null}`；完全同文件命中：`{paper_id, dedup: "exact_file", existing_title, job_id: null}`。
- 错误：`400` 非 `.pdf` / `doc_type` 非法 / 魔数不符（`not_a_pdf:…`）；`413` 超过 200MB。

**`POST /api/papers/batch`** — 批量上传
- 请求：`multipart/form-data`：`files`（UploadFile 列表，**必填**，≥1，≤`BATCH_UPLOAD_MAX` 默认 20）；`doc_type`（form，默认 `paper`）。
- 响应：`{results:[{filename, paper_id?, job_id?, dedup?, error?}], ok_count}`；逐文件独立处理，单文件失败不影响其他（错误写进该条 `error`）。
- 错误：`400` `doc_type` 非法 / 未提供文件；`413` 超过批量上限。

**`GET /api/papers`** — 文献列表
- 请求 query：`include_archived`（bool，默认 `false`；`true` 全量含 archived）；`doc_type`（可选，`paper`|`general`，缺省不过滤）。
- 响应：`{papers:[{id, title, arxiv_id, page_count, version, supersedes, superseded_by, family_id, status, created_at, abstract, authors[], meta_source, doc_type, parsed(bool), dedup_alerts?[], dedup_alert?, last_job?{id,status,progress,message}}], cached, cache_age}`；不含 `docir_path` 等服务器路径字段；`dedup_alerts[]` 为双向 pending 预警（含 `score/breakdown/direction/other_paper_id/other_title/other_version` 与旧口径别名）。ETag / 304。
- 错误：`400` `doc_type` 非法。

**`GET /api/papers/{paper_id}`** — 文献详情
- 请求：路径 `paper_id`。
- 响应：papers 表行（去掉 `meta_json`、`content_sig`、`paper_vec`、`docir_path`、`file_path` 等 BLOB / 路径字段）+ `references_count` + `authors[]` + 命中时 `dedup_alerts/dedup_alert` + `cached/cache_age`。ETag / 304。
- 错误：`404` `not found`。

**`PATCH /api/papers/{paper_id}`** — 改名
- 请求 body：`{title: str}`（**必填**，去首尾空白后 1..300 字符）。
- 响应：`{id, title, family_id}`；同步 DocIR `meta.title`（原子写）、`family` 重算（普通文档不改 family）。
- 错误：`400` 标题为空 / 超过 300 字符；`404` `not found`。

**`DELETE /api/papers/{paper_id}`** — 硬删除（级联）
- 请求：路径 `paper_id`。
- 响应：`{deleted: paper_id, title}`；级联删除文件、DocIR、chunks / 三张 FTS、references、translations、图描述 / 公式读法 / 上下文句 / 引用意图 / 划线 / 导出审计、双向 dedup_alerts、相关 version_diffs、jobs、graph_adj，并清版本链指针；archived 同样可删。
- 错误：`404` `not found`。

**`POST /api/papers/{paper_id}/restore`** — 归档恢复
- 请求：路径 `paper_id`。
- 响应：`{id, status: "active"}`（清 `superseded_by`，保留 `supersedes`）。
- 错误：`404` `not found`；`400` 普通文档不支持（学术专属）。

**`POST /api/papers/{paper_id}/reparse`** — 重新解析
- 请求：路径 `paper_id`。
- 响应：`{paper_id, job_id}`（旧 chunks / references 由解析流程自清）。
- 错误：`404` `not found`；`409` 该文献已有进行中任务（`queued/running/cancel_requested`）。

**`POST /api/papers/{paper_id}/dedup-decision`** — 去重三态决策
- 请求 body：`{decision: str, target_id: str}`（均**必填**；`decision` ∈ `cover` | `keep` | `coexist`）。
- 语义：`cover`=旧版 archived + `superseded_by`→新版；`keep`=新版 archived；`coexist`=双方 active + 同族关联；新 / 旧按上传时间判定（不依赖实参顺序）；非同一族或同篇 / 非法决策 400；幂等。
- 响应：`{decision, new:{id,title,status,supersedes,superseded_by,family_id}, target:{…}, diff_available(bool)}`（`new` / `target` 对应两个实参）。
- 错误：`400` 非法决策 / 同篇 / 非同族；`404` 论文不存在；`400` 普通文档不支持。

**`POST /api/papers/{paper_id}/version-diff`** — 启动版本差异任务
- 请求 body：`{base_id: str}`（**必填**，旧版本 paper_id）。
- 响应：`{cached: false, job_id}`；已有缓存：`{cached: true, diff_id, job_id: null, stats}`。
- 错误：`404` target / base 不存在；`400` 普通文档不支持。

**`GET /api/papers/{paper_id}/version-diff`** — 读取版本差异缓存
- 请求 query：`base_id`（str，**必填**）。
- 响应：`{diff_id, stats, payload}`（对齐 sections / 段落 diff / 数值变化 / LLM 要点）。
- 错误：`404` 暂无缓存（`先 POST 启动任务`）。

**`GET /api/papers/{paper_id}/docir`** — DocIR JSON
- 请求 query：`page`（int，可选，**0 基**页码）；`outline`（bool，默认 `false`）。
- 响应：整篇为 DocIR（`meta / toc / blocks / tables / figures / references` 等）；`page=N` 时为浅拷贝并按页过滤 `blocks/tables/figures`；`outline=true` 时为大纲级：`{meta, toc, references, figures, pages[], block_count, tables_count}`。ETag / 304。
- 错误：`404` 未解析或不存在（数据目录回退未命中）。

**`GET /api/papers/{paper_id}/search`** — 单篇全文检索
- 请求 query：`q`（str，**必填**，去空白后 ≥2 字符）；`top_k`（int，默认 10，钳制 1..50）。
- 响应：`{results:[{chunk_id, page(0 基), section_path, snippet(首个命中词 ±60 字符纯文本窗口，前 / 后加省略号), score, block_ids[]}], total}`；无命中返回空列表。
- 错误：`404` 未解析或不存在；`400` 查询过短。

**`GET /api/papers/{paper_id}/pdf`** — 原始 PDF
- 请求：路径 `paper_id`。
- 响应：`application/pdf` 文件流；DB 宿主路径缺失时回退 `uploads/{paper_id}.pdf`。
- 错误：`404` `not found` / `PDF 文件不存在`。

**`GET /api/papers/{paper_id}/figure/{figure_id}`** — 裁图
- 请求：路径 `paper_id`、`figure_id`。
- 响应：图片文件流（MinerU 解析产物 `figures[].image_path`，校验必须落在解析输出目录内）。
- 错误：`404` 未解析或不存在 / `figure 无裁图` / `裁图文件不存在`。

**`GET /api/papers/{paper_id}/ref-quality`** — 参考文献含金量
- 请求：路径 `paper_id`。
- 响应：引用句明细 + 每条 `quality`（含 `intent` 出向意图五档）+ `mention_count`、`coverage`、`covered_refs/total_refs`、`class_stat`、`guardrails[]`（无引用句条目不出现=中性态）；支持 `[n]` / `[n, m]` / `[DGM06]` / author-year 四种引用样式。
- 错误：`404` 论文不存在；`400` 普通文档不支持。

**`GET /api/jobs/{job_id}`** — 任务状态
- 请求：路径 `job_id`。
- 响应：`{id, paper_id, kind, status, progress(0..1), message, payload, created_at, updated_at}`；`status` ∈ `queued` | `running` | `cancel_requested` | `done` | `error` | `cancelled`；`message` 已脱敏路径。
- 错误：`404` `not found`。

**`POST /api/jobs/{job_id}/cancel`** — 取消任务（协作式）
- 请求：路径 `job_id`。
- 响应：任务行；仅 `queued` / `running` 会置 `cancel_requested`（阶段边界终止；MinerU 子进程 terminate；终态 `cancelled`），其他状态原样返回。
- 错误：`404` `not found`。

**`GET /api/annotations`** — 划线批注列表
- 请求 query：`paper_id`（str，**必填**）；头 `X-User-Id`（缺省 `local`）。
- 响应：`{items:[{id, block_id, page(1 基), quote, note, bbox[], created_at}], n}`（仅当前用户分桶，按 `created_at` 升序）。
- 错误：缺 `paper_id` → `422`。

**`POST /api/annotations`** — 新增划线 / 批注
- 请求 body：`{paper_id: str(必填), block_id: str="", page: int=1(1 基), quote: str="", note: str="", bbox: list[float]=[]}`；`quote/note` 各截 400 字符落库并回显；`bbox` ≤4 个有限浮点（`[x0,y0,x1,y1]`）。
- 响应：`{id, paper_id, block_id, page, quote(截断后), note(截断后), bbox}`。
- 错误：`400` `paper_id 为空` / `bbox 最多 4 个值` / `bbox 必须是有限浮点数`。

**`DELETE /api/annotations/{aid}`** — 删除划线
- 请求：路径 `aid`；头 `X-User-Id`。
- 响应：`{deleted: aid}`。
- 错误：`404` `划线不存在`（含非本人）。

---

### 8.2 问答与会话（10 路径 / 11 操作）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/chat` | SSE 溯源问答（主入口） |
| POST | `/api/chat/{thread_id}/stop` | 停止生成（协作式） |
| POST | `/api/chat/{thread_id}/resume` | 断点续跑（SSE） |
| GET | `/api/threads` | 会话线程列表 |
| GET | `/api/threads/{thread_id}` | 线程详情（含待执行节点） |
| GET | `/api/conversations` | 会话列表 |
| GET | `/api/conversations/{conversation_id}/turns` | 会话内轮次 |
| PATCH | `/api/conversations/{conversation_id}` | 重命名会话 |
| DELETE | `/api/conversations/{conversation_id}` | 删除会话（级联清理） |
| GET | `/api/qa/recent` | 最近问答轻列表 |
| GET | `/api/qa/{trace_id}` | 回放一次问答的完整事件流 |

**`POST /api/chat`** — SSE 溯源问答
- 请求 body（`ChatBody`，`api/app/services/chat.py`）：
  - `question`：str，**必填**，≤8000 字符，去空白后非空；
  - `paper_ids`：list[str]，默认 `[]`（缺省 = 当前 `doc_mode` 下全部 active 文档；>3 篇且未显式指定时自动按相关度收窄，>8 篇截断并先发 `guardrail`）；最多 64 个；混选 paper 与 general → 400；
  - `conversation_id`：str，默认 `""`（空则后端生成 32 位 hex 并经 `meta` 返回）；
  - `agent`：str，默认 `auto`；paper 模式白名单 `auto/reader/compare/graph/writer/viz`，general 模式 `auto/reader/compare/viz`；
  - `doc_mode`：str，默认 `paper`（`paper` | `general`）；
  - `thinking`：bool，默认 `true`（旧客户端兼容）；
  - `thinking_effort`：str，默认 `""`（`auto` | `off` | `low` | `deep`；空串由 `thinking` 推导 `true→deep`、`false→off`；`auto` 按题面分档）；
  - `use_memory`：bool，默认 `true`（记忆注入 + 开场简报 + 轮末抽取）；
  - `eval_run`：bool，默认 `false`（评测 / 跑批请求：artifacts 照写，claims 不入 V2 图谱）。
- 响应：SSE 流（协议与事件见 §7）；答案级缓存（`ANSWER_CACHE_*`）命中时 `meta → cache_hit → final(cached:true) → done`，0 次 LLM。
- 错误：`400` `doc_mode` 非法 / 问题为空 / `agent` 越界 / `paper_ids` 过多 / 混选两类文档 / 文献库为空；`429` 并发闸满（`chat_saturated`）/ 令牌桶；`422` 字段类型或长度超限。

**`POST /api/chat/{thread_id}/stop`** — 停止生成
- 请求：路径 `thread_id`。
- 响应：`{stopped: bool}`（置位取消标志，responder 流式循环逐 piece 检查后以已生成部分收尾，`guardrail=user_stopped`）；幂等。
- 错误：`404` `线程不存在`。

**`POST /api/chat/{thread_id}/resume`** — 断点续跑（SSE）
- 请求：路径 `thread_id`。
- 响应：SSE 事件协议同 `/api/chat`（不发 `meta` 与 `memory_brief`）；从最近 checkpoint 续跑，已完成节点不重跑；SSE 前先原子占位（并发续跑只有一个成功）。
- 错误：`404` `not found`；`409` 该轮已完成 / 仍在执行中 / 超出恢复预算（最多 3 次）/ 已在恢复中；`429` 并发闸满（线程回滚 `failed`）。

**`GET /api/threads`** — 线程列表
- 请求 query：`conversation_id`（str，默认 `""`）、`status`（str，默认 `""`：`running` | `done` | `failed`）、`limit`（int，默认 50，钳制 1..200）。
- 响应：`{threads:[{thread_id, conversation_id, turn, question, paper_ids[], status, error, answer, doc_mode, resume_attempts, created_at, updated_at}]}`，按 `updated_at` 倒序。
- 错误：无业务错误。

**`GET /api/threads/{thread_id}`** — 线程详情
- 请求：路径 `thread_id`。
- 响应：线程行 + `paper_ids[]` + `pending[]`（checkpoint 视角下一个待执行节点列表；查询失败为空数组）。
- 错误：`404` `not found`。

**`GET /api/conversations`** — 会话列表
- 请求 query：`limit`（int，默认 50，钳制 1..200）、`doc_mode`（str，默认 `""`：`paper`|`general` 过滤；空=全量；legacy 空标记行两模式均可见）。
- 响应：`{conversations:[{id, turns, updated_at, last_question, title(自定义标题优先，否则首问，截 40 字)}]}`，按最后活跃倒序。
- 错误：无业务错误。

**`GET /api/conversations/{conversation_id}/turns`** — 会话轮次
- 请求：路径 `conversation_id`。
- 响应：`{turns:[{thread_id, turn, question, answer, status, created_at}]}`，`turn` 升序（最多 100 行，内部钳制 1..500）。
- 错误：无业务错误（不存在返回空列表）。

**`PATCH /api/conversations/{conversation_id}`** — 重命名会话
- 请求 body：`{title: str}`（**必填**，非空，落库截 80 字符）。
- 响应：`{ok: true, title}`。
- 错误：`400` `标题不能为空`。

**`DELETE /api/conversations/{conversation_id}`** — 删除会话
- 请求：路径 `conversation_id`。
- 响应：`{ok: true, removed: n}`；先对运行中线程置取消，再删 `chat_threads`/`chat_conversations`、关联 `trace_events`/`trace_event_rows`，并 best-effort 清各线程 checkpoint。
- 错误：`404` `会话不存在`。

**`GET /api/qa/recent`** — 最近问答轻列表
- 请求 query：`limit`（int，默认 3，钳制 1..10）。
- 响应：`{items:[{thread_id, question, status, ts, elapsed, claims:{supported, needs_check, unsupported, absent}}]}`，按 `updated_at` 倒序；`claims` 计数从 `final` 事件聚合（`events_json` 基座 + 未合并追加行）。
- 错误：无业务错误。

**`GET /api/qa/{trace_id}`** — 问答回放
- 请求：路径 `trace_id`（= `thread_id`）。
- 响应：`{trace_id(= thread_id), conversation_id, turn, question, status, events:[{kind, data}], n_events, updated_at, truncated?, truncated_dropped?}`（`events_json` base + `trace_event_rows` 追加行按序合并；超 2000 条时 `truncated: true` 并给 `truncated_dropped`）。
- 错误：`404` `trace 不存在`。

---

### 8.3 翻译与导出（8 路径 / 9 操作）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/papers/{paper_id}/translate` | 块级翻译（SSE） |
| GET | `/api/papers/{paper_id}/translation` | 读取已缓存译文 |
| GET | `/api/papers/{paper_id}/export` | 译文导出（PDF / MD / HTML） |
| POST | `/api/translate/selection` | 划词翻译 |
| GET | `/api/terminology` | 术语表列表 |
| POST | `/api/terminology` | 新增 / 更新术语 |
| DELETE | `/api/terminology/{term}` | 删除术语 |
| GET | `/api/terminology/export` | 术语表导出（CSV） |
| POST | `/api/terminology/import` | 术语表批量导入（CSV 文本） |

**`POST /api/papers/{paper_id}/translate`** — 块级翻译（SSE）
- 请求 body：`{lang: str="zh"（旧客户端兼容，等价 target_lang）, target_lang: str|null, source_lang: str="auto"（auto|zh|en）, mode: str="academic"（academic|literal）, page: int|null（0 基）, section: str|null（章节前缀）, block_ids: list[str]|null, include_extras: bool=false（纳入表格 md 与图注，伪块 id t#/f#）}`。
- 校验：`target_lang ∈ {zh,en}`、`mode ∈ {academic,literal}`、`source_lang ∈ {auto,zh,en}`；检测到源语言与目标语言相同 → 400；`load_docir_for` 为空 → 404。
- 响应：SSE `t_delta`（每块）→ `final {done, total, cached, failed, format_bad, stopped}` → `done`；`error` 为异常路径；缓存键 `target_lang|mode`（`zh|academic` 兼容 legacy `zh` 行）；只使用 `src_hash` 与当前 DocIR 一致的译文。
- 错误：`404` `论文未解析或不存在`；`400` 方向 / 参数非法；`422` 类型错误。SSE 内错误以 `error` 事件给出。

**`GET /api/papers/{paper_id}/translation`** — 读取译文缓存
- 请求 query：`lang`（默认 `zh`）、`mode`（默认 `academic`）。
- 响应：`{lang, mode, blocks: {<block_id>: {text, format_ok, fidelity_ok(null|bool), fidelity_warnings(null|list), alignment(null|obj)}}}`（只返回 `src_hash` 与当前 DocIR 一致的块）。ETag / 304。
- 错误：无业务错误（未解析返回空 `blocks`）。

**`GET /api/papers/{paper_id}/export`** — 译文导出
- 请求 query：`fmt`（`pdf`|`md`|`html`，默认 `pdf`）；`target_lang`（`zh`|`en`，默认 `zh`）；`mode`（`academic`|`literal`，默认 `academic`）；`layout`（`overlay`|`bilingual`，默认 `overlay`，仅 PDF 有效）；`view`（`mono`|`bilingual`，默认 `mono`，仅 MD/HTML 有效）。
- 响应：文件流（`application/pdf` / `text/markdown` / `text/html`）；PDF 响应头 `X-Export-Pages`、`X-Export-Replaced`、`X-Export-Overflow`、`X-Export-Coverage`（`translated_pages/source_pages`）；过期译文：MD/HTML 块回落原文，PDF 全部过期 → 400（`no_translations`，提示先重译）。
- 错误：`400` `fmt` / `target_lang` / `mode` / `layout` 非法、无译文（`LookupError`）；`404` 论文不存在 / DocIR 损坏或不可读（`ValueError` 兜底）。

**`POST /api/translate/selection`** — 划词翻译
- 请求 body：`{text: str(必填), context: str="", target_lang: str="zh"(zh|en), mode: str="academic"(academic|literal)}`。
- 响应：`{translation, term_hit, ok}`；LLM 不可用或失败时 `translation` 为占位文案「（翻译不可用：LLM 未配置或调用失败）」，`term_hit: null`。
- 错误：`400` `text 为空` / `target_lang/mode 参数不合法`；`413` `text/context` 超过 8000 字符。

**`GET /api/terminology`** — 术语表列表
- 响应：`{terms:[{id, term, translation, source}]}`（按 `term` 排序）。
- 错误：无。

**`POST /api/terminology`** — 新增 / 更新术语
- 请求 body：`{term: str, translation: str}`（均**必填**，非空）。
- 响应：`{ok: true, terms:[…]}`（按 `term` upsert，`source=manual`）。
- 错误：`400` `term/translation 均不能为空`。

**`DELETE /api/terminology/{term}`** — 删除术语
- 请求：路径 `term`。
- 响应：`{ok: true, terms:[…]}`（不存在也返回 `ok`）。
- 错误：无。

**`GET /api/terminology/export`** — 术语表导出
- 响应：CSV 文本（`text/csv; charset=utf-8`，`Content-Disposition: attachment; filename=terminology.csv`），表头 `term,translation,source`，逐格做公式注入中和（`neutralize_formula`）。
- 错误：无。

**`POST /api/terminology/import`** — 术语表导入
- 请求 body：`{csv: str}`（**必填**，CSV 文本；分隔符自动嗅探制表符 / 分号 / 逗号；首行 `term` / `术语` 跳过）。
- 响应：`{ok: true, imported, skipped, terms:[…]}`（整批在一个写事务里落库，`source=import`）。
- 错误：`400` `csv 为空`；`413` >256K 字符或 >5000 条。

---

### 8.4 发现、追踪与推荐（12 路径 / 13 操作）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/discover` | 方向一句话自动发现闭环（SSE） |
| POST | `/api/discover/search` | 多源检索（SSE，四选一入口） |
| POST | `/api/discover/download` | 下载并入库 + 等解析 |
| GET | `/api/discover/repro` | GitHub 复现风险分（懒加载） |
| GET | `/api/sandbox/figure/{name}` | python_sandbox 产物图 |
| GET | `/api/tracking/subscriptions` | 订阅列表（含新条目数） |
| POST | `/api/tracking/subscriptions` | 新建订阅 |
| DELETE | `/api/tracking/subscriptions/{sub_id}` | 删除订阅（连带条目） |
| POST | `/api/tracking/refresh` | 手动刷新（全部或单个） |
| GET | `/api/tracking/items` | 追踪条目列表 |
| POST | `/api/tracking/items/{item_id}/dismiss` | 忽略条目 |
| GET | `/api/recommendations` | 推荐流（X-User-Id 隔离） |
| POST | `/api/recommendations/{rec_id}/feedback` | 赞 / 踩反馈 |

**`POST /api/discover`** — 方向发现闭环（SSE）
- 请求 body：`{query: str(必填), auto: bool=false, max_results: int=6}`。
- 响应：SSE `status`（`stage=search` / `download` / `parse`）→ `discover_results {query, entries, source}` →（`auto=true` 且命中）下载 top1 → 等解析 → `final {paper_id?, job_id?, hits?:[{chunk_id, page(1 基), text≤300}], entries?, note}` → `done`；异常 `error`。
- 错误：`400` `query 为空`。

**`POST /api/discover/search`** — 多源检索（SSE）
- 请求 body：`{query: str="", title: str="", doi: str="", arxiv_id: str="", references_text: str="", sources: list[str]|null（默认 ["arxiv","s2","openalex"]）, max_results: int=8}`——五个入口字段至少一个非空。
- 响应：SSE `status`（逐源 / 阶段）→ `discover_results {query, entries, source}`（`source` 为 `multi` / `s2-batch` / 解析来源）→ `final {entries, resolved?, note}` → `done`；异常 `error`。
- 错误：`400` 五个入口全空；`413` `references_text` >256K 字符。

**`POST /api/discover/download`** — 下载入库
- 请求 body：`{arxiv_id: str="", pdf_url: str=""}`（二选一必填）。
- 校验：`arxiv_id` 必须匹配 arXiv 编号 / 旧式分类编号正则；`pdf_url` 须为公网可达 http(s)（SSRF 护栏 `ensure_public_http_url`）。
- 响应：`{paper_id, dedup?: "exact_file", existing_title?, job_id: null}`（重复文件复用）或 `{paper_id, job_id, parse}`（下载并等待解析 ≤180 s）。
- 错误：`400` 二者都空 / `arxiv_id 格式不合法` / `pdf_url 不可用`；`502` `下载失败：…`。

**`GET /api/discover/repro`** — 复现风险分
- 请求 query：`title`（str，**必填**）。
- 响应：GitHub 仓库搜索结果 `{ok, query, repos:[{repo, stars, pushed_at, license, url, repro_score}], source}`（失败 `ok:false, error`；离线回退 `source: "cache_offline"`）；`repro_score = 0.4×stars 档位 + 0.4×活跃度 + 0.2×许可证`（启发式，不代表代码可复现）。
- 错误：无业务错误（缺 `title` → 422）。

**`GET /api/sandbox/figure/{name}`** — 沙箱产物图
- 请求：路径 `name` 必须匹配 `[0-9a-f]{12}\.png`。
- 响应：`image/png`。
- 错误：`400` `非法文件名`；`404` `图不存在`。

**`GET /api/tracking/subscriptions`** — 订阅列表
- 响应：`{subscriptions:[{id, name, query_type, value, enabled, created_at, last_run, new_count}]}`，按 `created_at` 倒序；`new_count` 为该订阅 `status='new'` 条目数。
- 错误：无。

**`POST /api/tracking/subscriptions`** — 新建订阅
- 请求 body：`{name: str(必填, ≤80), query_type: str="keyword"（keyword|author|category）, value: str(必填, ≤200)}`。
- 响应：`{ok: true, subscription:{id, name, query_type, value}}`。
- 错误：`400` `query_type` 非法 / `name/value 不能为空`；`413` 订阅总数 ≥50；`422` 超长。

**`DELETE /api/tracking/subscriptions/{sub_id}`** — 删除订阅
- 请求：路径 `sub_id`。
- 响应：`{ok: true}`（连带删 `tracked_items`）。
- 错误：`404` `订阅不存在`。

**`POST /api/tracking/refresh`** — 手动刷新
- 请求 query：`sub_id`（可选；缺省刷新全部启用订阅）。
- 响应：`{results:[{sub_id, channel(sickle|atom), fetched, added, deduped}]}`。
- 错误：`404` 订阅不存在；`502` `刷新失败：…`；`422` 非法。

**`GET /api/tracking/items`** — 追踪条目
- 请求 query：`sub_id`（可选）、`status`（可选：`new` | `known` | `dismissed`）、`limit`（int，默认 100，钳制 1..500）。
- 响应：`{items:[{id, sub_id, arxiv_id, title, published, authors[], status, added_at, abstract, citation_count, venue}]}`，按 `added_at` 倒序。
- 错误：无。

**`POST /api/tracking/items/{item_id}/dismiss`** — 忽略条目
- 请求：路径 `item_id`。
- 响应：`{ok: true}`（`status='dismissed'`）。
- 错误：`404` `条目不存在`。

**`GET /api/recommendations`** — 推荐流
- 请求 query：`limit`（int，默认 10）、`refresh`（bool，默认 `false`）；头 `X-User-Id`（可选，规整口径见 §2）。
- 响应：`{user_id, recommendations:[{id, title, arxiv_id, scores, reason, my_vote}]}`；`refresh=true` 时重新打分生成（五分量打分 + 理由）；同用户刷新并发进行中返回 `{"note":"refresh_in_progress：…","recommendations":[…]}`；生成结果含 `profile_keywords`。
- 错误：无业务错误。

**`POST /api/recommendations/{rec_id}/feedback`** — 赞 / 踩
- 请求 body：`{vote: 1|-1}`（**必填**）；头 `X-User-Id`（可选）。
- 响应：`{ok: true, rec_id, vote}`（落 `recommend_feedback`，画像关键词增量 +2 / -1，下限 0）。
- 错误：`400` `vote 只支持 1(赞) | -1(踩)`；`404` `recommendation_not_found`。

---

### 8.5 图谱、综述与实体图（8 路径 / 8 操作）

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/graph` | 引用图谱（指标 + 社区 + 角色 + 含金量加权边 + 动态化） |
| GET | `/api/graph/sky` | 参考文献星野（背景星聚合，只读） |
| GET | `/api/kg` | GraphRAG 实体图载荷（只读） |
| GET | `/api/kg/entity/{entity_id}` | 实体卡（只读） |
| POST | `/api/graph/summary` | 社区综述（SSE） |
| POST | `/api/graph/survey` | 整批领域综述（SSE，可命中缓存） |
| POST | `/api/future-checks` | 外部最新进展核查（SSE） |
| POST | `/api/ideas` | 库内 Future Work 去重过滤（SSE） |

**`GET /api/graph`** — 引用图谱
- 请求 query：`paper_ids`（逗号分隔；缺省 = 全库 active）、`weighted`（bool，默认 `true`；引用含金量加权边）。
- 响应：`{nodes:[…], edges:[{source, target, weight, examples, match?{kind,score}, year?, …}], communities, metrics, insights{cornerstone, peripheral, class_stat?, mention_count?}, class_stat?, mention_count?, dynamics{status, sub_status, evolution, lineage, bursts, caveats}, cached, cache_age}`；节点含 `paper_id/id, title, year, year_source, community, role, degree, …`；未判引用意图交后台线程补判（不阻塞本次响应）。ETag / 304。
- 错误：`400` `文献库为空`。

**`GET /api/graph/sky`** — 参考文献星野
- 请求 query：`paper_ids`（可选，缺省全库 active）、`min_cited`（int，默认 2）、`limit`（int，默认 800）。
- 响应：`{refs:[{k, title, year, arxiv_id, doi, n, cited_by[]}], stats:{papers, total_refs, multi_cited, unresolved, min_cited}, cached, cache_age}`；聚合键：有 arXiv 基 id 优先按基 id 合并，否则按 `title_norm` 去空格合并；`refs` 按 `-n, k` 排序并截 `limit`；无 `title_norm` 且无 arXiv id 的条目计入 `stats.unresolved`。ETag / 304。
- 错误：`400` `文献库为空`。

**`GET /api/kg`** — 实体图载荷
- 请求 query：`paper_ids`（可选，逗号分隔；缺省全库）、`top_n`（int，默认 150，钳制 1..1000）、`type`（可选，逗号分隔：`method|model|dataset|task|metric|other`，非法值忽略）。
- 响应：`{nodes[{id, name, type, aliases[], description, source, paper_count, mention_count, degree, community}], edges[{src, dst, relation, weight, evidence[], source}]（≤4000）, communities[{id, label, member_count, papers, year_span[], summary_status, summary, anchors, members[]}], stats{…, entities_total, entities_in_scope, isolated_dropped}, types[], cached, cache_age}`；孤立实体（无任何边）不进载荷；数据来自后台构建，端点只读、缓存 300 s。ETag / 304。
- 错误：无业务错误（未构建时 `nodes/edges` 为空）。

**`GET /api/kg/entity/{entity_id}`** — 实体卡
- 请求：路径 `entity_id`。
- 响应：实体字段（`id, name, type, aliases[], description, source, paper_count, mention_count, degree, community`）+ `papers[{id, title, pub_year, mentions}]` + `neighbors[]`（≤20）+ `chunks[{chunk_id, paper_id, page(1 基), section_path, kind, n, block_ids[], text≤240}]`（≤6）+ `community_info{community_id, label, summary, summary_status, member_count}|null`；ETag。
- 错误：`404` `实体不存在（或尚未构建实体图）`。

**`POST /api/graph/summary`** — 社区综述（SSE）
- 请求 body：`{paper_ids: list[str]（必填，最大 64）, community_id: int（必填）}`。
- 响应：SSE `status {stage:"evidence", note}` → `delta {text}`（按句切分流式）→ `final {summary, claims, anchors, guardrails}` → `done`；失败 `error`。
- 错误：`422` 缺参 / 超长。

**`POST /api/graph/survey`** — 整批领域综述（SSE）
- 请求 body：`{paper_ids: list[str]（必填，2..50）, refresh: bool=false}`。
- 响应：SSE `status {stage:"section", note}` → `delta {section, text}` → `final {sections, stats, guardrails}` → `done`；命中 `survey_reports` 缓存（`refresh=false`）时 `status{stage:"cache"}` → `delta` → `final{sections, stats, cached:true}` → `done`；失败 `error`。
- 错误：`400` 少于 2 篇 / 超过 50 篇；`422`。

**`POST /api/future-checks`** — 外部最新进展核查（SSE）
- 请求 body：`{paper_ids: list[str]（必填，最大 64）}`。
- 响应：SSE `status {stage:"check", note}` → `final {items:[{idea_text, source_paper, verdict(solved|partial|open|open_unverified), confidence, external[], …}], total}` → `done`；结果落 `future_checks`；失败 `error`。
- 错误：`400` `paper_ids 为空`；`422`。

**`POST /api/ideas`** — Future Work 去重过滤（SSE）
- 请求 body：`{paper_ids: list[str]（必填，最大 64）}`。
- 响应：SSE `status {stage:"extract"|"judge", note}` → `final {solved, open, total}` → `done`；失败 `error`。
- 错误：`400` `paper_ids 为空`；`422`。

---

### 8.6 Copilot（10 路径 / 11 操作）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/copilot/writing` | 论文框架写作（SSE，一次性） |
| POST | `/api/copilot/writing/plan` | 可验证写作步骤 1：提纲规划（只落库） |
| GET | `/api/copilot/writing/{draft_id}` | 草稿读回 |
| POST | `/api/copilot/writing/{draft_id}/draft` | 可验证写作步骤 2：确认后起草（SSE） |
| POST | `/api/copilot/writing/{draft_id}/resume` | 可验证写作：断点续跑（SSE） |
| GET | `/api/copilot/datasets` | CSV 数据集列表 |
| POST | `/api/copilot/datasets` | CSV 数据集上传 |
| GET | `/api/copilot/datasets/{ds_id}` | 数据集预览（前 50 行） |
| POST | `/api/copilot/chart` | 图表 spec + 确定性图注 |
| POST | `/api/copilot/diagram` | 拓扑图脚本（Mermaid / DOT / TikZ + PNG） |
| POST | `/api/copilot/translate` | 中→英学术翻译 |

**`POST /api/copilot/writing`** — 论文框架写作（SSE）
- 请求 body（`WritingBody`）：`{idea: str(必填), paper_ids: list[str](必填, 最大 64), sections: list[str]|null, target_words: int|null(100..20000)}`。
- 响应：SSE `status {stage:"section", note}` → `final {outline, sections, references, guardrails}` → `done`；落 `writing_drafts`（`status` 默认 `'done'`）；失败 `error`。
- 错误：`400` `idea 为空` / `paper_ids 为空（框架必须基于库内证据）`；`422` 超长 / 范围。

**`POST /api/copilot/writing/plan`** — 可验证写作：提纲规划
- 请求 body：同 `WritingBody`（含可选 `target_words`）。
- 响应：`{draft_id, status: "planned", idea, sections:[{title, questions[], evidence[], evidence_count}], perspectives, guardrails, target_words}`（**只落库 `status=planned`，不起草**；每节证据池 `chunk_id` 去重 ≤8）。
- 错误：`400` `idea 为空` / `paper_ids 为空（框架必须基于库内证据）`；`422`。

**`GET /api/copilot/writing/{draft_id}`** — 草稿读回
- 请求：路径 `draft_id`。
- 响应：`{id, idea, status, topic, prompt_version, model, created_at, updated_at, outline, plan_sections, guardrails, steps, claims_by_section, coverage}`。
- 错误：`404` `draft 不存在：…`。

**`POST /api/copilot/writing/{draft_id}/draft`** — 确认后起草（SSE）
- 请求：路径 `draft_id`（无 body）。
- 状态机：原子领取起草租约（`status` → `drafting`；仅 `planned` / `partial` 可领取；租约 15 分钟）。
- 响应：SSE `status {stage:"section", note}` → `final`（`sections, references, guardrails, claims_by_section, coverage, prompt_version`）→ `done`；每节完成即落库 `status=partial`，全部完成 `status=done`；失败 `error`（状态回 `partial` 以便续跑）。
- 错误：`404` `draft 不存在：…`；`409` 状态不可起草（并发起草或已在进行）。

**`POST /api/copilot/writing/{draft_id}/resume`** — 可验证写作：断点续跑（SSE）
- 请求：路径 `draft_id`（无 body）。
- 语义：已完成节字节不变、0 次 LLM；只补未完成节；允许接管 `status='drafting'` 且租约超 15 分钟的草稿；计划存 `steps` 列可跨轮恢复。
- 响应：SSE 同 `/draft`。
- 错误：`404` `draft 不存在：…`；`409` 状态不可续跑 / 正在起草中（租约未过期）。

**`GET /api/copilot/datasets`** — 数据集列表
- 响应：`{datasets:[{id, name, columns, row_count, created_at}]}`（最近 50 个，`columns` 为解析后的 JSON 列定义）。
- 错误：无。

**`POST /api/copilot/datasets`** — CSV 上传
- 请求：`multipart/form-data`：`file`（UploadFile，**必填**，`.csv` 文本）；≤5MB（读取前先判大小 / 分块多读 1 字节判超限），行数 >10 万截断保留前 10 万行（响应 `note` 如实标注）；编码嗅探、列类型推断、公式注入清洗。
- 响应：`{id, name, columns:[{name, dtype}], row_count, truncated, stored_rows, storage_truncated, note?}`（CSV 解析产物，落 `csv_datasets`；行数超 10 万截断时路由追加 `note`）。
- 错误：`413` `文件超过 5MB`；`400` 解析失败（`ValueError`）。

**`GET /api/copilot/datasets/{ds_id}`** — 数据集预览
- 请求：路径 `ds_id`。
- 响应：`{id, name, columns, row_count, rows}`（`rows` 截前 50 行作预览）。
- 错误：`404` `数据集不存在`。

**`POST /api/copilot/chart`** — 图表 spec
- 请求 body：`{dataset_id: str(必填), chart_type: str(必填：table|line|bar|radar|radar3d|scatter3d), x: str|null, y: list[str]|null, title: str="", with_caption: bool=true}`。
- 响应：`{id(va_…), spec, caption}`；`scatter3d` 需 ≥3 数值维 + 第 4 维 visualMap；`radar3d` 为 2D radar + 前端 3D 透视层叠（`spec.variant="radar3d"`，如实标注 ECharts 无原生 radar3D）；`bar` 类别 >60 时 Top60 + 其他聚合并带 `downsampled` 元信息；`caption` 数字可回溯数据集；落 `viz_artifacts`。
- 错误：`404` `数据集不存在`；`400` `chart_type` 非法 / 列不存在 / y 非数值 / 指标不足（`ValueError`）；`422`。

**`POST /api/copilot/diagram`** — 拓扑图脚本
- 请求 body：`{description: str(必填), fmt: str="all"（all|mermaid|dot|tikz|matplotlib）}`。
- 响应：`{spec, sources:{mermaid, dot, tikz}, matplotlib:{ok, image_url?|error?}, validation:{mermaid, dot, tikz, matplotlib}, guardrail?}`（DiagramSpec 四格式渲染 + 语法校验；LLM 不可用 / 解析失败走确定性规则图并标 `guardrail: "diagram_rule_fallback"`）。
- 错误：`400` `description 为空` / `spec 无效：…`；`502` 未知异常（路径脱敏）；`503` LLM 与规则回退均不可用（`RuntimeError`）。

**`POST /api/copilot/translate`** — 中→英学术翻译
- 请求 body：`{text: str="", paper_id: str="", scope: str="selection"（selection|abstract|full）}`（`text` 与 `paper_id` 至少一个）。
- 响应：按 `paper_id`：`{stats, blocks:{block_id: text}}`（整篇或 `abstract` 前 6 块，`lang="en"`、`mode="academic"`）；按 `text`：划词管线结果 `{translation, term_hit, ok}`。
- 错误：按 `paper_id`：`404` `论文未解析或不存在` / `论文无可译块`；按 `text`：`400` `text 与 paper_id 至少一个` / 非中文输入；`413` `text 过长（最多 20000 字符）`。

---

### 8.7 记忆（4 路径 / 5 操作）

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/memory/timeline` | 记忆事件流（含因果边） |
| GET | `/api/memory/hypotheses` | 假设 FSM 状态板 |
| POST | `/api/memory/brief` | 按需构建研究简报 |
| GET | `/api/memory/events/{event_id}` | 单条记忆事件详情 |
| PATCH | `/api/memory/events/{event_id}` | 人工修正（append-only / FSM 转移） |

**`GET /api/memory/timeline`** — 记忆时间线
- 请求 query：`start`（ISO 8601，可选）、`end`（ISO 8601，可选）、`kind`（可选：`hypothesis|experiment_result|finding|decision|preference|topic`）、`status`（可选）、`conversation_id`（可选）、`expr`（自然语言时间表达式，如「上季度 / 最近两周 / last month」，解析为区间并与 `start/end` 互斥，`expr` 优先）、`limit`（int，默认 200，`ge=1, le=500`）。
- 响应：`{events:[{…事件字段, origin(user|literature), ts_iso, t_valid_from_iso, t_valid_to_iso, last_access_iso}], edges[]（返回事件集内部 active 边）, meta:{n_events, n_edges, start_iso, end_iso, time_range}}`；时间输出 ISO 8601（+08:00）。
- 错误：`400` `start/end 不是合法 ISO 8601 时间` / 无法解析时间表达式；`422` `limit` 越界。

**`GET /api/memory/hypotheses`** — 假设状态板
- 请求 query：`status`（可选，过滤状态）。
- 响应：`{hypotheses:[{…事件公开字段, transitions[], legal_next[]}], meta:{n}}`；只列**本人**假设（`user_id=local`），附 FSM 合法下一态（`store.HYPOTHESIS_TRANSITIONS`）。
- 错误：无业务错误。

**`POST /api/memory/brief`** — 研究简报
- 请求 body：`{conversation_id: str="", use_judge: bool=true}`（`use_judge=false` 强制走规则 / 图谱边判定，确定性口径）。
- 响应：`{generated_at, engine(rule|judge), items:[{hypothesis:{…}, verdict, verdict_source, reasoning, confidence, evidence[], transitions_applied[], evidence_freshness?{n_papers, years, newer_cited[], superseded[]}}], past_hypotheses[], drift_hint, meta:{n_hypotheses, n_items}, artifact_id?}`；`VERIFICATION_MANIFEST=1`（默认）且简报非空时封存 `memory_brief` 轻量契约产物并返回 `artifact_id`（封存失败不阻断简报）。
- 错误：`422` 类型错误。

**`GET /api/memory/events/{event_id}`** — 记忆事件详情
- 请求：路径 `event_id`。
- 响应：事件公开形态（同 timeline `events[]`，`origin` 单列，不返回 `vec`）。
- 错误：`404` `记忆事件不存在：…`。

**`PATCH /api/memory/events/{event_id}`** — 人工修正
- 请求 body：`{content: str="", status: str="", note: str=""}`（至少提供 `content` 或 `status` 之一）。
- 语义：
  - 内容修正（`content` 非空且与原内容不同）：**不原地改**——新建 `source=manual` 事件（`meta.corrected_from` 指向旧 id）+ 旧事件 superseded（append-only 审计链）；返回 `{mode:"corrected", new_event, superseded}`；
  - 状态修正（`status` 非空）：仅 `hypothesis` 支持，走 FSM 合法转移表（非法转移 400），返回 `{mode:"transition", event}`。
- 错误：`404` `记忆事件不存在：…`；`400` 至少提供 `content` 或 `status` 之一 / 仅 hypothesis 支持状态修正 / 非法 FSM 转移 / `content 与原内容相同，无需修正`。

---

### 8.8 论断图谱（3 路径 / 3 操作）

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/claims` | 论断清单 |
| GET | `/api/claims/conflicts` | 冲突面（`contradicts` 边 + 双方论断） |
| GET | `/api/claims/{claim_id}` | 论断节点详情 |

**`GET /api/claims`** — 论断清单
- 请求 query：`paper_id`（可选）、`q`（可选关键词）、`limit`（int，默认 50，`ge=1, le=200`）。
- 响应：`{claims:[{id, text_norm, polarity, paper_id, support_count, conflict_count, last_seen}]}`，`last_seen` 倒序（`q` 走 `text_norm LIKE`）。
- 错误：`422` `limit` 越界。
- 注：静态路径 `/conflicts` 在 `/api/claims/{claim_id}` 之前注册，避免被参数路径吞掉。

**`GET /api/claims/conflicts`** — 冲突面
- 请求 query：`limit`（int，默认 50，`ge=1, le=200`）。
- 响应：`{conflicts:[{src_claim_id, dst_claim_id, confidence, relation_source, src_text, dst_text, src_paper, dst_paper}]}`（`contradicts` 边 + 双方论断文本；`relation_source=rule` 如实标）。
- 错误：`422`。

**`GET /api/claims/{claim_id}`** — 论断详情
- 请求：路径 `claim_id`。
- 响应：`claims` 行 + `evidence:[{chunk_id, paper_id, page, quote, status, artifact_id, seen_at}]` + `edges_out:[{dst_claim_id, relation, confidence, relation_source}]` + `edges_in:[{src_claim_id, relation, confidence, relation_source}]` + `aliases:[alias_hash]`（论断 + 稳定 `chunk_id` 证据链 + 关系边 + 近似合并账本）。
- 错误：`404` `claim 不存在：…`。

---

### 8.9 证据清单（1 路径 / 1 操作）

**`GET /api/artifacts/{artifact_id}/manifest`** — 产物证据清单
- 请求：路径 `artifact_id`。
- 响应：确定性 manifest（归一化 SHA256、键排序、无时间戳、`E#`→`chunk_id` 映射）+ `manifest_sha256` 指纹；落库表 `artifacts`。
- 错误：`404` `artifact 不存在：…`。

---

### 8.10 透明度、健康与指标（4 路径 / 4 操作）

**`GET /api/audit/prompts`** — 调用审计
- 请求 query：`limit`（int，默认 50，钳制 1..200）。
- 响应：`{logs:[qa_logs 行…], prompt_versions:[{version, n}], prompt_catalog:[…17 份 YAML 版本目录…], prompt_variant, llm_configured, llm_available, dense_enabled, daily_limit}`；`qa_logs` 含 `module/model/question/answer/prompt_tokens/completion_tokens/latency_ms/guardrail/prompt_version/run_tag/doc_mode/ts`。
- 错误：无业务错误。

**`GET /api/health`** — 健康检查
- 响应：`{status:"ok", llm:{configured, available, available_age_s, available_stale, budget:{daily, bg, probe}, provider, model}, dense, tempdir, answer_cache, chat_gate:{limit, inflight, queued_wait_s, rejected}, papers}`；LLM 连通性走缓存 + 后台刷新（不阻塞请求，真实 ping）；`tempdir` 为临时目录自检。
- 错误：无业务错误。

**`GET /api/health-report`** — 结果健康评分卡
- 响应：按日聚合 + `health_snapshots` upsert 的健康报告：7 个固定权重子分（可靠性 20 / 回答可信 20 / 弃权质量 10 / 检索 15 / 解析 15 / 性能 10 / 数据卫生 10），含 `samples / coverage / caps / alerts / history / change / calibration / trend / retrieval_health / qa_perf / scores / trace` 等（口径见 §9.5 与 `api/app/services/health.py`）。
- 错误：无业务错误（聚合失败内部降级）。

**`GET /api/metrics`** — 运行指标
- 响应：`{uptime_s, rate_limit_per_min, requests:{total, rate_limited, in_flight, by_status{…}}, llm:{calls, prompt_tokens, completion_tokens, avg_latency_ms}, jobs:{done, error, queued}, papers(active 数), translations(行数), process:{rss_mb, cpu_percent}, storage:{free_gb, total_gb, free_pct, scholar_db_mb, scholar_wal_mb, checkpoints_db_mb, checkpoints_wal_mb}}`；请求计数为进程内内存累计。
- 错误：无业务错误。

---

## 9. 语义补充与口径（字段 / 判定 / 边界）

> 以下为跨端点共享的深层契约，原有文档内容保留并按代码核对修正。

### 9.1 溯源问答、校验与证据清单（V1–V9）

- **引用格式**：`[E#]`（Evidence Pack 显式编号；多论文自动分配 P1/P2 代号）；引用后验校验失败会剔除无效锚点并记 guardrail。页面锚点 1 基。
- **`mode=extractive`**：无可用 LLM 时降级为原文摘录（逐句仍挂锚点）。
- **拒答**：模型整条回答就是一句带 `[E#]` 的「未找到依据」时按拒答收尾（`mode=refusal`、guardrail `refusal_with_citations`）。
- **断点续跑**：仅真实可恢复中断（图级异常且 checkpoint 已落盘）标 `final.resumable=true`，`POST /api/chat/{thread_id}/resume` 从 checkpoint 续跑（SSE 同协议）；用户输入错误（空问题 / 混选 / agent 越界）入口即 400，不产生轨迹。
- **LLM 瞬时故障重试**：429/5xx/网络异常退避（1s/3s），`qa_logs.guardrail=llm_retry:n` 可审计。
- **V1 证据清单**：`GET /api/artifacts/{artifact_id}/manifest`；`artifacts` 表记录 `answer/survey/writing_section/translation/memory_brief/community_summary/future_check`（逐产物级校验一行）。`translation` 每块 `extra.translation`（`fidelity_ok` 三态 / `fidelity_warnings_n` / `fidelity_high_n` / `src_hash` / `lang` / `mode` / `block_id`），`memory_brief` 一次简报一段 `extra.memory_brief`（`m_refs`、`memory_refs`、`engine`、`verdicts` 分布）；两者 `claims=[]`，不写 `claims` 表。`POST /api/memory/brief` 返回 `artifact_id`；翻译每块 `artifact_id` 记在 `stats.artifact_ids`。开关 `VERIFICATION_MANIFEST=1`（默认开；0 = 不写行、final 无 `artifact_id`）。
- **V2 论断图谱**：answer 产物校验完成后经 V1 总线入图（`CLAIMS_GRAPH` 默认开；评测跑批 `eval_run=true` 不入图）；**图谱只做展示 / 审计 / 冲突分析，不进检索通道**。
- **V3 充分性与冲突**：`final.sufficiency`（多跳题恒发；单跳题只在答案自述「未能回答的部分」时发——`single_hop=true` + `missing_source=answer_declared`）与 `final.conflicts`；冲突规则：两条论断模板完全相同（数值换成 `#` 后逐字一样）且恰好一个数值位不同才判 `contradicts`；纯规则，LLM 语义冲突档未启用；`ANSWER_CONFLICT_DETECT` 默认开。
- **V4 Agent 轨迹评测**：`failure` / `recover` 事件；`api/scripts/goldset_trace.json`（28 条任务）、`verify_trace_goldset.py`、`eval_trace.py`；基线 tool F1 0.835、first-tool 0.857、unnecessary 0.25、recovery 0.833（真实 LLM，见 `api/scripts` 与 `docs/acceptance/`）。
- **V5 独立判卷与校准**：以 `docs/acceptance/eval-calibration/activation.json`（2026-12-26 21:10:12）为准——`judge_in_gates: true`，**判卷器已激活进门禁**；激活判据「κ(判卷, 标注) ≥0.60 且 95%CI 下界 ≥0.40 且人工标注 ≥20 条」。判卷 vs 标注 κ = 0.69（95%CI [0.529, 0.839]，对拍计人工标注 60 条）；校准集 n = 90（人工标注 60 条、其余 30 条为模型预标，标注者 1 人）；管线 vs 标注 κ = 0.5（95%CI [0.356, 0.64]）；`eval_gold.py::_judge_gates_activated()` 读取该文件决定判卷指标是否进门禁。
- **V6 可验证写作**：`plan`（只落库 `planned`）→ `draft`（每节 `[E#]` 生成 → V1 总线校验 → 未支持句定向改写 1–2 轮 → 仍无支撑的句子移出正文进 `sections[].pending_review[]`；coverage 增 `pending_review_n` / `rewritten_n`）→ `resume`（已完成节字节不变、0 次 LLM；计划存 `steps` 列；起草租约 15 分钟）。旧的 `POST /api/copilot/writing` 一次性框架路径原样保留。
- **V7 多模态证据校验**：compare_table 格级字段 `cell_row`/`cell_col`（**0 基**，前端显示 +1）/`cell_text`；表头无命中回退表体并标 `cell_anchor_fallback`；`readout_guardrail:n`（图说明中的模型读数未经图注/正文佐证进入答案时触发，相关论断降 `needs_check`、`unverified_readout`）；`anchors` 每条带 `source_label`（`vlm_readout` / `table_cell` / 普通…）与 `has_readout`。**不做视觉检索**。格子定位实测形态（32 条金标）：列对 20/32、行对 8/32、行列全对 3/32——按「列大致可信、行不可信」读。
- **V8 记忆冲突治理**：`final.memory_conflicts`（时间线记忆 × 论文论断的确定性冲突对）+ `memory_conflict:n`；规则 = 记忆文本先剥引导语，再走 V3 同一保守规则；`MEMORY_CONFLICT_DETECT` 默认开；`MEMORY_CONFLICT_LLM` 默认关（置 1 开启时规则检不出才批量送一次 LLM，`source=llm`、`confidence=null`、带 `reason`）。记忆问答路径的时间线内部矛盾（反驳 / 取代边）在回答后追加并列清单，`memory_timeline_conflict:n`。
- **V9 译文保真**：翻译流水内嵌纯规则保真检查（数字多重集 / 否定出现性 / 实体集合 / 引用计数 / 术语覆盖 → `warnings` + `fidelity_ok`；≤20ms/块；**警告不阻断交付**）；读侧每块字典带 `fidelity_ok`（有 high 级警告为 false；未测或旧行为 null）与 `fidelity_warnings`（`[{code, detail, severity}]` 或 null）；`alignment`（句级对齐：`pairs` 带字符区间与置信度，未对齐句标 unmatched）；`check_term_consistency` 只标「待核对」。`TRANSLATION_FIDELITY_CHECK` 默认开。

### 9.2 DocIR 细粒度字段

- `toc[]`：`{level(1-3), title, page(0 基), id("s{n}"), parent_id, appendix?}`——`id/parent_id` 由 `backfill_sections` 入口统一派生（书签 / 字号树 / 标题平铺三条路径共享）；
- `blocks[]`：`{id, type(heading|paragraph|formula), text, latex, page, bbox(归一化), section_path, section_id, appendix?}`；VLM 通道块级 bbox 来自 PROMPT v2 grounding 标记（`<<bbox:x0,y0,x1,y1>>` 0-1000），解析失败回退全页占位并标 `bbox_estimated: true`（meta 记 `vlm_bbox_mode: grounding|placeholder`、`vlm_prompt`）；
- `tables[]`：`{id, page, bbox, markdown, headers?, rows?, title?(表题), number?(表号)}`；跨页续表按「相邻页 + 同列数 + 归一表头相同 + 前表近页底 / 后表近页顶」自动合并；
- `meta.raw_orders`（模块三）：`{"<0基页码>": [perm]}`——PyMuPDF 阅读顺序重排的真实置换；前端阅读顺序可视化三级还原：demo 素材 → 解析记录（红，真实）→ x0 启发（黄，标「模拟」）；
- `meta.quality`：`{text_coverage, toc_depth, heading_rate, title_ok, formula_count, table_count, reference_parse_rate, scanned_ratio, overall}`——`overall` 权重：覆盖率 .35 / 层级 .10 / heading 命中 .15 / 结构化 .20 / 文献 .10 / title_ok .10；
- 元数据链：arXiv Atom（含 title）→ 首页正则 / 合成 DOI `10.48550/arXiv.<id>` → Crossref 按题名兜底（相似度 ≥0.6，`meta_source` 追加 `crossref`）→ LLM → 启发式；stem 退化标题（`p_xxx/seg_xxx/fx_*`）由权威层 title 回填。

### 9.3 语义去重与三态决策（9 层升级）

- **blocking**：MinHash 32×4 LSH band ∪ family / arXiv 基 / DOI 确定性同源 ∪ 标题 token Jaccard≥0.6 ∪ 向量 cos≥0.85；候选外零特征成本。
- **加权精判**（8 特征，缺失按剩余权重归一化——缺失是「无证据」不是 0 分）：
  `score = Σ w_k·f_k / Σ w_k`，`w = {vector .30, title .20, author .10, minhash .20, rerank .10, ngram .05, containment .05, year .05}`。
  - `vector`=标题+摘要 BGE-M3 余弦；`minhash`=正文 MinHash（boilerplate 滤除后）；`containment`=|A∩B|/min；`ngram`=字符 3-gram 余弦（摘要缺失时跳过）；`rerank`=bge-reranker 成对精判（≤10 对/扫描）；
  - **确定性同源（arXiv 基 / DOI）直接抬到底线判定分 0.90**；
  - **LLM 灰区复核**（默认开，`dedup_llm_judge`）：阈值下方 `dedup_gray_zone`(0.10) 带宽内的近失对、或过阈但正文指纹弱（minhash<0.5）的对，LLM 成对判断「同族 / 异族」并给理由；id 同源不受 veto；
  - `score ≥ dedup_threshold`（默认 0.85，见 `api/scripts/calibrate_dedup.py` 校准表）落 `dedup_alerts`，双向对称补警；breakdown 分量键：`title/vector/author/minhash/containment/ngram/rerank/llm/year` + 旗标 `same_arxiv_id/same_family/same_doi/reverse`。
- **三态决策**：`cover` / `keep` / `coexist`（软归档语义，不物理删除；决策后双向 pending alert 落终态；决策对成为族边）；家族视图由 union-find 传递闭包构建。

### 9.4 抗幻觉修订口径（`verify.py` 逐字修订）

- **L2 逐 support**：每个 support 的 quote 对**它自己引用的证据**算覆盖率，全部 ≥0.85 才 `verified`；claim 带 `quote_coverages[]` 数组，重抽回填到覆盖率最低的 support；
- **L4 unchecked**：`semantic_judge` 关闭 / LLM 不可用 / 判定失败 → 候选 claim 一律 `semantic_status="unchecked"` + guardrail `semantic_judge_off`/`semantic_judge_skipped`——绿色「已验证」自此仅代表 L2/L3 通过；
- **support 原句块锚点**：responder 对每个 support 的 quote 在其引用 chunk 的 DocIR 块中定位来源块，命中写 `support.block_id / block_bbox`；未命中不写字段（诚实）；
- **compare_table 格级**：cell 增 `eid` 与行级 `conflict`；三条 guardrail：`compare_coverage_low:{f}/{t}`、`compare_conflict:{n}`、`compare_one_sided:{c}/{n}`；
- **评测口径**（`eval_gold`）：Recall@5 宽口径（gate）+ `strict_recall_at5`/`mrr_at5`；`anchor_precision`（≥0.7 gate）；`rubric8`（≥0.75 gate）；`compare_ok`。

### 9.5 透明度 / 健康 / 指标口径

**`GET /api/audit/prompts`**：`qa_logs` 按 `ts` 倒序（`limit` 夹 1..200）+ `prompt_versions` 分布 + `prompt_catalog`（`api/app/prompts/` 下 17 份 YAML 版本化目录）+ `prompt_variant` / `llm_configured` / `llm_available` / `dense_enabled` / `daily_limit`。

**`GET /api/health-report`**（2026-12-22 口径修订）：7 个固定权重子分（可靠性 20 / 回答可信 20 / 弃权质量 10 / 检索 15 / 解析 15 / 性能 10 / 数据卫生 10）；仅统计最近 7 天本机运行轨迹（排除 `kappa_`/`gold_`/`bench_`/`e2e_` 等评测前缀），样本 <30 不出总分。**可靠性** = min(问答成功率, 任务成功率)，失败线程是否「可恢复中断」（`samples.resumable`）以最后一个 final 的 `resumable` 为准——恢复重试耗尽（`resume_exhausted`）计入失败。**弃权质量 / 检索质量只吃离线金标**（`core_answer.abstain_rule_rates.abstain_ood/abstain_in_corpus` 取弱者，优先核心题库 `recall_at5`），自检 verifier 通过率降为 `scores.retrieval.raw.self_check`；运行时拒答不进任何分母，只披露 `samples.refusals / refusal_rate / answer_rate`。**回答可信** = supported / 判定论断；`semantic_status=unchecked`（L4 缺席）的论断状态不变，占比在 `trace.unchecked_ratio` 披露。**解析** = 页数加权质量 × 解析成功率，质量元数据覆盖率只披露。**性能** = SLO 达标率 `0.5·P(整轮≤20s) + 0.5·P(≤60s)`（`qa_perf.slo_ms / attainment`）。缺测按 0 计不重归一化，`coverage` / `q_obs` / `sensitivity`（±5% 权重扰动最大偏移）如实披露。**金标选择**按文件内 `time` 排序：门禁取最新全量轮次（`profile≠fast` 且 `generative` 非空），检索 / 弃权各取拥有该指标的最新轮次；`offline.validation ∈ full|partial|none`。**封顶取最小值**并逐条列入 `caps`：全量 gates 未全过 0.90 / 只有窄口径轮次 0.90 / 无金标 0.75 / 回答可信 <0.70 → 0.80 / `abstain_in_corpus` <0.80 → 0.85 / unchecked 占比 >0.20 → 0.90；窗口内或金标出现非法引用 → `greyed=true`、不出总分。`alerts` 只标警不改数。**`history`**（近 30 天 `health_snapshots`）与 **`change`**（最近一条有总分快照 vs ≥7 天前最近一条，跌幅 >0.05 标 `regression` 并按权重×Δ值归因）。Round6-P1 增量：`calibration`（judge-only / pipeline 双 κ + n + bootstrap 95%CI + 「非独立人工标注」口径声明）、`trend`（近 6 轮金标 recall/hall/anchor + `scope`）、`retrieval_health`（dense 向量覆盖率 <95% 标 unhealthy）、`qa_perf.by_mode`（专业 / 普通文档延迟分列 p50/p95）。

**`GET /api/metrics`**：见 §8.10；`requests.by_status` 记录各状态码计数（含 500 与 429），`storage` 读取两个库文件及其 WAL 体积。

### 9.6 翻译与导出细节

- 翻译请求 body 与读侧口径见 §8.3；缓存键 `target_lang|mode`（`zh|academic` 兼容 legacy `zh` 行）；只返回 `src_hash` 与当前 DocIR 一致的译文——源文本被修复 / 重解析后的旧译文不下发，界面暂显原文。
- 导出口径与 `/translation` 一致：MD / HTML 过期块回落原文，PDF 全部过期时 400（`no_translations`，提示先重译）；PDF 响应头 `X-Export-Pages` / `Replaced` / `Overflow` / `Coverage`。
- Agent 工具 `translate_block` 同口径：读回译文时按当前 DocIR 的 `src_hash` 过滤；DocIR 缺失时返回 `translation: null` 不抛异常。
- 术语表：`terminology` 表全局唯一 `term`；导入 / 导出做公式注入中和；整批导入单事务。

### 9.7 检索、发现、追踪与推荐

- `GET /api/papers/{id}/ref-quality`：支持四种正文引用样式映射（数字 `[n]`、分组 `[n, m]`、字母键 `[DGM06]`、author-year `(Surname et al., 2019)`）；`mention_count`、`coverage`、`covered_refs/total_refs`、`class_stat`、`guardrails`；每条 quality 带 `intent` 五档（`background/uses/compares/critiques/perfunctory`），意图按 `(paper_id, idx, prompt_version)` 落库 `citation_intents`，同版本重复打开零 LLM 调用。
- `GET /api/discover/repro`：`repro_score = 0.4×stars 档位（≥1000/≥100/≥10）+ 0.4×活跃度（pushed_at ≤90/≤365 天）+ 0.2×许可证（MIT/Apache-2.0/BSD）`（`api/app/agents/tools/impls.py` `_github_repro`）；在推荐总分中只占 0.15（`api/app/agents/recommend.py`）。
- 订阅 / 追踪：Sickle OAI-PMH 主通道，Atom 回退；每条订阅有水位线 `last_run`；条目 `status ∈ new|known|dismissed`；后台 worker 按 `TRACKING_INTERVAL_S` 轮询。
- 推荐：五分量打分 + 理由，按 `X-User-Id` 隔离；赞踩增量改写画像（👍+2 / 👎-1，下限 0）；刷新单飞（同用户并发刷新返回 `refresh_in_progress`）。
- 检索命中（`hybrid_search`）新增字段 `section_hier`、`pages`、`has_formula`；图块 `kind=figure` 带 `figure_id`；图提示词触发图块 ×2.0 加成与保位注入；公式提示词对含公式块 ×2.0 加成。
- 四通道检索与 GraphRAG 默认口径见 `docs/四通道检索与GraphRAG-改造清单.md`（86 题金标：基线 recall@5 0.849 / MRR@5 0.660；加图 / 视觉通道均未过预注册线 → 默认关；重排默认 `RERANK_MODE=deep`）。

### 9.8 图谱动态化（2026-12-21：社区演化 / 研究谱系 / 主题爆发）

纯增量：无新端点 / 表 / Settings；在 `build_graph` 内计算并随 `graph_cache` 缓存，异常只降级 `dynamics` 块，图谱主载荷不受影响。

- `GET /api/graph` 可选块 `dynamics: {status: ok|partial|error, sub_status, evolution, lineage, bursts, caveats}`——三块都是**计算结果而非文献证据**，各自带 `status` 与 `caveat`：
  - `evolution`：`snapshots[{year, nodes, edges, insufficient, modularity, communities}]`、`threads[{id, first_year, last_year, peak, size, members, final_community, color_index, terms}]`、`events[{year, type: birth|join|split|merge|death, thread, papers, threads, children}]`、`trends{paper_id:{trend, first_rank, last_rank, peak_rank}}`；
  - `lineage`（主路径分析；知识流 = 被引→引用，SPNC/SPNP 遍历权重）：`paths[{id, kind: global|local|key_route, papers, hops, weight, weight_norm, years, labels, pivot, root, front, terms}]`、`network{nodes, edges}`、`generations`、`front`、`roots`、`max_generation`、`cycles_removed`；库内边 <15 → `status:"sparse"`；
  - `bursts`（Kleinberg 多阶爆发检测）：`items[{term, start, end, weight, level 1–3, hits, docs, base, share, series, still_active, related}]`、`timeline[{year, docs, terms}]`、`corpus{docs, years, terms}`。
- 新工具 `graph_dynamics`（第 15 个；`allowed_agents={"graph"}`）：Graph Agent 的 `final.graph_data.dynamics` 与 artifact 事件带精简投影；
- `POST /api/graph/survey` 的「时间线与演进」「方法族（社区）」两节、`POST /api/graph/summary` 的提示词注入 `<dynamics>` 数据块；`POST /api/ideas` 的 open 想法带可选 `topic_burst`。

### 9.9 实体图 / GraphRAG（2026-12-22）

两个**只读**端点；数据来自后台构建（解析完成 / 续建完成 / 启动 drain / `api/scripts/build_kg.py`），不触发任何写操作。缓存 300 s TTL，键含 `data_revision`。检索通道开关（`KG_SEARCH_ENABLED` 等）与这两个端点无关。

- `GET /api/kg`：`nodes[]`、`edges[]`（relation: `cooccur|uses|evaluated_on|compares|proposes|improves|instance_of`）、`communities[]`（Louvain 社区 + 摘要状态 `pending|done|unavailable|failed`）、`stats`、`types[]`；详见 §8.5。
- `GET /api/kg/entity/{entity_id}`：实体卡；不存在 404。

### 9.10 时序生态（feat/time-ecosystem）

- `GET /api/graph` 增量字段：节点 `year_source`（`arxiv|pub_year|created|unknown`——created=入库年，时间语义按未知）；边 `year`（引用方年份）。其余键不变。
- `POST /api/chat`（SSE）`final` 增量字段：
  - `time_window`：`{expr, mode: since|until|range|recent, y_from, y_to, label, papers:{in, outside, undated}}`（问题带发表时间窗时下发；general 模式不解析；`SCHOLAR_DISABLE_TIME_WINDOW=1` 关闭）；
  - `time_check`：`{outside: [E#], undated: [E#]}`；有窗外引用时 `guardrails` 增 `time_window_mismatch:E2,E5`；
  - `anchors[E#]` 增可选键：`year / in_window / version / superseded_by / cited_by_newer`。
- `POST /api/memory/brief`（研究简报）`items[]` 增可选 `evidence_freshness`：`{n_papers, years:[min,max]|null, newer_cited:[{title, cited_by_newer}]≤3, superseded:[{title}]≤3}`——依据论文年份范围与库内引用边陈述事实，不参与判定、不推进假设状态机。
- `plan` SSE 事件增可选 `time_window`。
- 旧版本文档曾写 `GET /api/memory/brief`——现行代码与 OpenAPI 快照中不存在该 GET 端点（简报只有 `POST /api/memory/brief`），以本节为准。

### 9.11 Copilot 细节

- `POST /api/copilot/writing`：论文框架 SSE（`status` 分节进度 → `final {outline, sections, references, guardrails}`）；规则「References 白名单后验」。
- `POST /api/copilot/writing/plan`：提纲规划（LLM 视角 + 子问题、证据池 `chunk_id` 去重每节 ≤8）；**只落库 `status=planned` 不起草**。
- `POST /api/copilot/chart`：`chart_type` ∈ `table|line|bar|radar|radar3d|scatter3d`；`scatter3d` 真 3D 散点（≥3 数值维 + 第 4 维 visualMap，echarts-gl 渲染）；`radar3d` 为 2D radar + 前端 3D 透视层叠（如实标注「ECharts 无原生 radar3D」）；`bar` 类别 >60 时 Top60 + 其他聚合（spec 带 `downsampled` 元信息）；`caption` 数字可回溯数据集；`with_caption` 默认 `true`。
- `POST /api/copilot/diagram`：DiagramSpec → Mermaid / DOT / TikZ 源码 + matplotlib PNG + 各格式语法校验；LLM 不可用 / 解析失败时走确定性规则图（`guardrail=diagram_rule_fallback`），不再 503。
- `POST /api/copilot/translate`：中→英学术翻译（模块六学术翻译 Tab，复用模块三双向管线）。

### 9.12 深挖工程（2026-11-30）

- `GET /api/graph`：每条边新增 `match: {kind: arxiv|title|title_norm|fuzzy, score}`（引用连边消歧档位 `citation_match_mode`，默认 `fuzzy`）；`/api/graph/sky` 背景星聚合键升级（arXiv 基 id 优先、`title_norm` 去空格合并）。
- `GET /api/papers/{id}/docir?outline=true`：references 条目附 `intent`（已落库时）。
- 配置开关（`api/app/config.py`，默认值）：

| 配置 | 取值 | 默认 |
|---|---|---|
| `CITATION_MATCH_MODE` | legacy / strict / fuzzy | fuzzy |
| `CHUNK_CONTEXT_MODE` | none / title_section / llm | llm（未重建索引的库需先跑 `api/scripts/reindex_chunks.py --with-context`） |
| `FIGURE_VECTOR_MODE` | none / desc / image / fused | desc |
| `FIGURE_INDEX_ENABLED` / `FORMULA_READ_ENABLED` | 布尔 | 开 |
| `EVAL_JUDGE_THINKING` / `EVAL_JUDGE_MODEL` | | 关 / 同问答模型 |

- 相关脚本（`api/scripts/`）：`report_citation_coverage.py`、`rebuild_references.py`、`backfill_ref_meta.py`、`backfill_figure_desc.py`、`build_calibration_set.py`、`eval_kappa.py`、`verify_goldset.py`、`diagnose_misses.py`、`eval_chunk_ctx_ab.py`、`eval_gold.py`（`--profile fast|full`、`--only`、`--variant`、`--isolated`、`--goldset-core`）。

### 9.13 纵向拓展开关一览（修复一轮后，2026-12-25）

| 开关（`.env`） | 默认 | 关掉时的行为 |
|---|---|---|
| `VERIFICATION_MANIFEST` | 开 | 不写 `artifacts`、final 不发 `artifact_id`（旧行为逐字节复现） |
| `CLAIMS_GRAPH` | 开 | 问答 claims 不入图；`/api/claims*` 仍可读历史 |
| `ANSWER_CONFLICT_DETECT` | 开 | 不跑回答内冲突检测：final 无 `conflicts`、无 `answer_conflict:n` |
| `MEMORY_CONFLICT_DETECT` | 开（修复四轮起） | 不跑记忆×论断检测：final 无 `memory_conflicts`、无 `memory_conflict:n` |
| `MEMORY_CONFLICT_LLM` | 关（性能优先；置 1 开启） | 记忆×论断只剩规则档；规则检不出时不送 LLM，带记忆的回答少 1 次调用 |
| `TRANSLATION_FIDELITY_CHECK` | 开 | 不算保真 / 对齐、不写 `fidelity_json/fidelity_ok/alignment_json` |
| `QUOTE_LOCAL_ALIGN_V2` | 开（修复四轮） | 引文本地对齐回退 1.0（只按句窗口裁剪），模型重抽触发率回到 ~49% |
| `OOS_SHORTCIRCUIT_ENABLED` | 开（修复四轮） | 范围外短路不生效，短输入照走 Router LLM |
| `MEMORY_EVENT_WARM_ENABLED` | 开（修复四轮） | 回到每轮全量预热 |
| `CLAIMS_RELATION_LLM` | **关** | 关 = 关系只有确定性规则档（supports/extends/contradicts/replicates）；开 = 规则判不出的对才批量调一次 LLM，`relation_source=llm`。问答链路不触发 |
| `CELL_PICK_LLM` | **关** | 关 = 对比表选格只用规则；开 = 规则不确定（平票 / 兜底 / 无命中）时补一次 LLM 挑格，该格带 `cell_pick_source=llm` |

### 9.14 修复轮次追加的契约（2026-12-25 / 26）

- **证据卡**：`anchors` 每条带 `source_label` 与 `has_readout`；表格锚点带 `cell_row` / `cell_col`（**0 基**）；`final.sufficiency` 多跳题恒发、单跳题只在答案自述「未能回答的部分」时发（`single_hop=true` + `missing_source=answer_declared`）。
- **记忆冲突**：`/api/chat` 的 `final` 带 `memory_conflicts`；记忆问答路径时间线内部矛盾在回答后追加并列清单（`memory_timeline_conflict:n`）。
- **译文**：翻译 SSE / 读侧每块带 `alignment`（句对字符区间 + 置信度；未对齐句标 unmatched）；中英对照 MD/HTML 导出附「⚠ 待核对：…」报告行。
- **写作**：`plan` 增可选 `target_words`（100–20000）；每节完成即落库（`status=partial`），未支持句进 `sections[].pending_review[]`（`text / reason / evidence / rewritten / removed`），coverage 增 `pending_review_n` / `rewritten_n`。
- **论断图**：`/graph` 增「论断」视图（节点 = 论断、边 = supports / contradicts / extends / replicates）；接口仍是 `GET /api/claims`、`/api/claims/{id}`、`/api/claims/conflicts`。
- **请求级标记**：`POST /api/chat` 的 `eval_run`（默认 `false`）——评测跑批用，claims 不入图谱。

### 9.15 其他口径

- 批量上传：≤`BATCH_UPLOAD_MAX`（默认 20）文件；单文件 ≤200MB；`%PDF-` 魔数校验；逐文件独立处理。
- `X-Export-*` 响应头与 `X-RateLimit-*` 仅在对应响应出现；`X-Data-Revision` 随 ETag 类 GET 响应返回。
- 普通文档（`doc_type=general`）不参与版本族 / 去重决策 / 软件复现等学术专属能力（`require_paper_doc` 400）。
- 本文件中的测试 / 评测数字以 `docs/acceptance/latest-verify/summary.md` 等封存证据为准；本文不重复手写测试条数。
