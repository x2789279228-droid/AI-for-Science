# Meridian · 产品需求文档（PRD）

| 项 | 内容 |
|---|---|
| 用途 | 定义 Meridian 做什么、给谁做、做成什么样：信息架构、功能需求（FR）、业务流程、异常流程、非功能需求与「赛题命题 → 实现 → 证据」追溯矩阵 |
| 读者 | 评审专家、参赛者、后续维护者与新成员；与 [BRD](./01-BRD-MRD-商业与市场需求.md) 配套阅读 |
| 更新日期 | 2026-12-27 |
| 对应代码版本 | `main @ d8495bdc`（2026-12-27；代码与 CI 的最后一次提交，当日提交日的在途改动已含在其中，其后仅文档提交） |

> 配套文档：[商业与市场需求（BRD/MRD）](./01-BRD-MRD-商业与市场需求.md) · [项目路线图](./03-项目路线图.md) · [README](../../README.md) · [api.md](../api.md) · [如何运行](../如何运行.md) · [测试用例库](../testing/02-测试用例/) · [缺陷与登记事项](../testing/03-缺陷与登记事项.md) · [latest-verify/summary.md](../acceptance/latest-verify/summary.md)

## 0. 结论先行

1. Meridian **已实现**赛题六大模块与自增模块七；前端 14 个页面路由（含 2 个重定向）、后端 18 个路由模块 / 13 个挂载 Router、OpenAPI 3.1.0 共 77 个路径 / 87 个操作（2026-12-27 10:45 导出时点）；SQLite 含 45 张常规表 + 3 张 FTS5 虚表（各带 5 张影子表）+ `sqlite_sequence`（结构清单由全新临时库 `init_db()` 导出）。
2. 共 **82 条功能需求（FR）**：P0 = 赛题硬性要求且有验收证据；P1 = 增强；P2 = 规划。**80 条为 ✅ 已实现、1 条为 🟡 部分实现（FR-M7-10）、1 条为 ❌ 规划（FR-M4-09）**（逐条见 §2）。
3. 业务主链路为：**上传 → 解析 → 索引 → 溯源问答 / 阅读翻译 / 检索追踪 / 图谱综述 / 写作可视化 / 记忆演化**，全部共用 DocIR 与 SQLite 底座。
4. 关键体验指标：官方 3 用例 3/3（密闭 2026-12-27 09:17、真引擎 2026-12-26）；抗幻觉评测 23/23 gates（2026-12-26，`docs/acceptance/eval-20261226-r1/`）；自动化门禁见 [latest-verify/summary.md](../acceptance/latest-verify/summary.md)（2026-12-27 09:28:04 封存）。
5. 本文的「验收标准」均可落到测试文件、用例编号（TC-*）或验收归档；**未实现的能力不做 P0、不写成 ✅**。

### 0.1 编号、优先级与状态口径

| 项 | 口径 |
|---|---|
| FR 编号 | `FR-M1-01` … `FR-M7-10` 对应模块一至模块七；`FR-X-01` … `FR-X-12` 为横切能力 |
| 优先级 | **P0** = 赛题硬性要求且有验收证据；**P1** = 增强能力（不改变赛题硬性要求成立）；**P2** = 规划中（未实现或仅部分实现） |
| 实现状态 | **✅ 已实现**（有自动化测试或验收证据）；**🟡 部分实现**（写明缺什么）；**❌ 未实现 / 规划中** |
| 验收标准 | 可逐条执行的判据；能对应到 `api/tests/`、`web/**/__tests__/`、`web/e2e/`、`docs/testing/02-测试用例/` 或 `docs/acceptance/` |
| 用例编号 | `TC-xxx-yyy` 来自 [docs/testing/02-测试用例/](../testing/02-测试用例/)；引用时保留原文编号 |

> 计数口径：M1 10 条、M2 14 条、M3 10 条、M4 9 条、M5 8 条、M6 9 条、M7 10 条、X 12 条，合计 **82 条**；其中 ✅ **80**、🟡 **1**（FR-M7-10）、❌ **1**（FR-M4-09）。以 §2 逐条表为准。

---

## 1. 产品概述与信息架构

### 1.1 产品定位与设计原则

**Meridian — 科研助手 Agent**：以 PDF 深度解析（DocIR）为统一数据底座，把文献库、溯源问答、双语阅读、检索发现、引用图谱、写作 Copilot 与时间感知记忆串成一条可验证的科研工作流。

| 设计原则 | 含义 | 落地位置 |
|---|---|---|
| **证据优先** | 无证据不生成；回答必须带 `[E#]`；不支持则拒答 | `api/app/agents/nodes/responder.py`、`api/app/rag/verify.py` |
| **如实降级** | 外部模型/引擎/数据源不可用时降级并标注，不冒充 | README「诚实边界」、`api/app/agents/nodes/recover.py` |
| **全程可审计** | Prompt 版本、LLM 调用、guardrail、trace 全落库 | `qa_logs`、`trace_events`、`/audit`、`/api/audit/prompts` |
| **单机可复现** | SQLite 单文件 + FTS5；Docker Compose；离线演示数据；可离线运行门禁 | `docker-compose.yml`、`Makefile`、`docs/如何运行.md` |

### 1.2 页面路由表（信息架构）

前端为 Next.js 14 App Router；页面源文件在 `web/app/**/page.tsx`。导航分「主导航」与「更多」折叠组（`web/components/AppShell.tsx`）。

| 路由 | 页面 / 作用 | 核心页面能力 | 主要 API |
|---|---|---|---|
| `/` | 对话首页（Kimi 式 hero + 溯源问答） | 提问、SSE 流式回答、ClaimTrace 徽标、TracePanel、证据包、导出证据清单 | `POST /api/chat`、`POST /api/chat/{thread_id}/resume`、`POST /api/chat/{thread_id}/stop`、`GET /api/threads`、`GET /api/conversations`、`GET /api/qa/{trace_id}`、`GET /api/qa/recent`、`GET /api/artifacts/{artifact_id}/manifest` |
| `/chat` | 重定向到 `/`（308，保留 query） | 兼容旧入口 | —— |
| `/library` | 文献库 | 上传、解析进度、取消任务、同族预警、三态决策、版本族、归档恢复、重命名 | `GET/POST /api/papers`、`POST /api/papers/batch`、`GET /api/jobs/{id}`、`POST /api/jobs/{id}/cancel`、`POST /api/papers/{paper_id}/dedup-decision`、`GET /api/families`、`POST /api/papers/{paper_id}/restore`、`PATCH/DELETE /api/papers/{paper_id}` |
| `/reader` | 阅读器书架（全部论文书卡 + 续读进度） | 书卡、版本 chip、续读 | `GET /api/papers` |
| `/reader/[id]` | 阅读器（五视图） | PDF/文本/双语对照/原版对照/PDF↔译文联动、标题树、`[n]`↔References、划词/悬停/整篇翻译、术语表、批注、全文搜索、导出 | `GET /api/papers/{paper_id}/docir`、`/pdf`、`/figure/{figure_id}`、`/search`、`/translation`、`/export`；`POST /api/papers/{paper_id}/translate`、`/api/translate/selection`、`/api/terminology`；`GET/POST/DELETE /api/annotations` |
| `/diff/[id]` | DiffLens 版本差异 | 段落着色、数值变化、摘要、任务轮询 | `GET/POST /api/papers/{paper_id}/version-diff` |
| `/graph` | 引用图谱（`#ideas` 研究缝隙） | 引用图 / 实体图 / 论断图切换、时间机、动态分析、综述、Future Work 核查、研究缝隙、PNG/JSON 导出 | `GET /api/graph`、`GET /api/graph/sky`、`POST /api/graph/summary`、`POST /api/graph/survey`、`POST /api/future-checks`、`POST /api/ideas`、`GET /api/kg`、`GET /api/kg/entity/{entity_id}`、`GET /api/claims`、`GET /api/claims/conflicts`、`GET /api/claims/{claim_id}` |
| `/ideas` | 重定向到 `/graph#ideas` | 兼容旧入口 | —— |
| `/discover` | 检索发现（四区） | 多源搜索、参考文献下钻、arXiv 追踪订阅、个性化推荐、赞踩反馈、复现风险 | `POST /api/discover`、`POST /api/discover/search`、`POST /api/discover/download`、`GET /api/discover/repro`、`/api/tracking/*`、`GET /api/recommendations`、`POST /api/recommendations/{rec_id}/feedback` |
| `/copilot` | 学术写作与可视化 Copilot（四 Tab） | 无幻觉写作、CSV 出图与 Figure Caption、中→英学术翻译、拓扑图脚本 | `POST /api/copilot/writing`、`/writing/plan`、`/writing/{draft_id}/draft`、`/writing/{draft_id}/resume`、`GET /api/copilot/writing/{draft_id}`、`POST /api/copilot/chart`、`GET/POST /api/copilot/datasets`、`POST /api/copilot/diagram`、`POST /api/copilot/translate` |
| `/memory` | 研究时间线 | 记忆事件流、时间知识图谱、假设 FSM 状态板、自然语言时间筛选 | `GET /api/memory/timeline`、`GET /api/memory/hypotheses`、`POST /api/memory/brief`、`GET/PATCH /api/memory/events/{event_id}` |
| `/health` | 健康中心 | 7 个固定权重子分、封顶规则、每日快照与趋势 | `GET /api/health-report` |
| `/audit` | 透明度中心 | Prompt 版本分布、qa_logs 审计列表、guardrail 徽章 | `GET /api/audit/prompts` |
| `/judge` | 评审导览 | 8 步演示路线 + 工程证据（`web/lib/evidence.ts`，脚本生成） | 静态页面 |
| 其它 | `error.tsx` / `not-found.tsx` | 错误边界、404 页面 | —— |

> 后端路由模块：`api/app/api_routes/` 下 18 个模块文件，`api/app/main.py` 挂载 13 个 Router（`routes` 内部再展开 papers/jobs/chat/audit）；OpenAPI 3.1.0 快照 77 paths / 87 operations（2026-12-27 10:45 导出）。

---

## 2. 功能需求清单

> 说明：以下每条含编号、需求描述、优先级、用户故事、验收标准、实现状态与依据。表格较宽，建议在支持横向滚动的 Markdown 查看器中阅读。

### 2.1 模块一：PDF 文件管理与细粒度解析

| 编号 | 需求描述 | 优先级 | 用户故事 | 验收标准 | 实现状态与依据 |
|---|---|---|---|---|---|
| FR-M1-01 | 单篇/批量 PDF 上传、`%PDF-` 魔数校验、解析任务进度与取消 | P0 | 作为研究者，我希望一次上传一篇或多篇 PDF 并看到解析进度、必要时取消，以便快速把文献纳入知识库。 | 非 `%PDF-` 拒绝（400）；批量 ≤20 文件逐文件返回 `results[]`；job 状态含 queued/running/done/error/cancelled 并可轮询；取消在阶段边界生效。 | ✅ 页面 `/library`；API `POST /api/papers`、`POST /api/papers/batch`、`GET /api/jobs/{job_id}`、`POST /api/jobs/{job_id}/cancel`；测试 `api/tests/test_m1_batch.py`、`test_e2e.py::test_1_upload_and_parse`、`test_prod_hardening.py::test_upload_rejects_fake_pdf_magic`、`test_upload_gaps.py`；TC-LIB-F001/F002/F016/F020 |
| FR-M1-02 | 解析路由 `native / scanned / gray / long` 四分支与引擎兜底 | P0 | 作为研究者，我希望系统自动识别 PDF 类型并选择解析通道，在引擎不可用时仍能完成解析，以便不同 PDF 都不被卡住。 | `meta.parse_router` 与素材类型一致；`meta.parse_engine` 如实记录；MinerU 关闭/失败走 PyMuPDF 兜底；全段兜底时 `parse_engine` 记 `pymupdf` 而非 `mixed`。 | ✅ 代码 `api/app/parsing/`（`longdoc.py`、`mineru_engine.py`、`vlm_engine.py`）；测试 `test_parsing_router.py`、`test_fixparse_mineru.py`、`test_longdoc_paths.py`；TC-LIB-F003/F005/F022；`docs/testing/03-缺陷与登记事项.md` A4 |
| FR-M1-03 | DocIR 细粒度结构化：标题树 / 块 / 表格 / 图注 / 公式 / 参考文献 / 附录 / 作者机构 | P0 | 作为研究者，我希望解析结果保留页面位置、标题层级、公式与参考文献等结构，以便后续问答可回到原文、阅读器可还原版式。 | DocIR 含 `blocks(page/bbox/section_path)`、`toc(level 1–3)`、`tables`、`figures`、`references`、`meta.appendix`、`meta.quality`；公式 LaTeX 可渲染；References 三通道切分（行内 `[n]` / 字母键 / author-year）；作者机构抽取不出时留空不编造。 | ✅ 页面 `/reader/[id]`；API `GET /api/papers/{paper_id}/docir`、`GET /api/papers/{paper_id}/figure/{figure_id}`；测试 `test_parsing_structure.py`、`test_m1_metadata.py`、`test_mineru_geometry.py`、`test_parsing_round4.py`、`test_parsing_authoryear.py`、`test_ref_year.py`；契约 `api/tests/contract/test_pipeline_golden.py`；TC-LIB-F004/F017/F018/F023 |
| FR-M1-04 | 超长书分级索引（前段同步 + 全书目录层 + 后段 `index_tail` 续建） | P0 | 作为研究者，我希望 500 页级教材上传后先快速可用、后段索引在后台补齐，以便不被长文档阻塞。 | 前 120 页同步建索引 + 目录层；后段后台续建且可取消；界面显示「建索引 k/M 批」；密闭：537 页 UDL 417s / 峰值 733.3MB（toc 181）；真引擎：1539s / 715.1MB（toc 181、目录层 132、正文块最大页 119、750 chunks）。 | ✅ 代码 `api/app/parsing/longdoc.py`、`api/app/rag/indexing/`；测试 `test_tiered_index.py`、`test_longdoc_paths.py`、`test_indexing_tail.py`；官方 3.2b（`docs/testing/01-测试计划.md` §十二；`docs/acceptance/latest-verify/official_cases.log`）；TC-LIB-F006/F007 |
| FR-M1-05 | 文件 hash 精确去重 | P0 | 作为研究者，我希望重复上传同一个文件不产生重复文献，以便知识库保持干净。 | 文件 hash 已存在时返回 `dedup=exact_file` 复用原记录，不新增 paper 行。 | ✅ API `POST /api/papers`；测试 `test_m1_batch.py::test_batch_exact_file_reuse`；TC-LIB-F008 |
| FR-M1-06 | 基于内容的语义去重预警与「建议保留」方向 | P0 | 作为研究者，我希望上传同一论文旧版本时系统按内容识别相似并建议保留较新版本，以便避免版本混淆。 | 综合分 ≥0.85 落双向 `dedup_alerts`，带分量 breakdown 与方向；先 v7 后 v1 触发预警；arXiv 基/DOI 同源直接抬到底线分；LLM 灰区复核可撤销误报；v7 vs v1 实测 score=0.94（密闭）/0.97（真引擎）。 | ✅ 页面 `/library`；代码 `api/app/library/dedup.py`；API `GET/POST /api/papers`；测试 `test_m1_dedup_semantic.py`、`test_m1_dedup_upgrade.py`、`test_ingest_dedup_tail.py`；官方 3.1；TC-LIB-F009/F011 |
| FR-M1-07 | 去重三态决策 `keep / coexist / cover` | P0 | 作为研究者，我希望对重复/同族论文选择「保留」「共存」「覆盖」之一，以便按我的版本策略处理。 | `keep`=新上传归档；`coexist`=双方 active + 版本族；`cover`=旧版归档且 `superseded_by` 指向新版；幂等；响应带 `diff_available`；决策后双向 pending alert 落终态。 | ✅ 页面 `/library`（三态决策）；API `POST /api/papers/{paper_id}/dedup-decision`；测试 `test_e2e.py::test_3_semantic_dedup`、`test_m1_dedup_semantic.py`；官方 3.1（三态全 ok）；TC-LIB-F010 |
| FR-M1-08 | 版本族视图与归档恢复 | P1 | 作为研究者，我希望按版本族查看同一论文多个版本，并能恢复被归档的版本。 | `GET /api/families` 返回 union-find 传递闭包族（versions 按版本号升序，archived 成员保留）；`POST /api/papers/{paper_id}/restore` 恢复 active；列表默认过滤 archived，`?include_archived=1` 全量。 | ✅ 页面 `/library`；API `GET /api/families`、`POST /api/papers/{paper_id}/restore`；测试 `test_ingest_dedup_tail.py`、`test_routes_gaps.py`；TC-LIB-F012/F015 |
| FR-M1-09 | DiffLens 版本差异（段落对齐 / 数值变化 / 摘要） | P1 | 作为研究者，我希望对比两个版本的修订差异，以便快速了解 v1 到 v7 改了什么。 | `POST /api/papers/{paper_id}/version-diff {base_id}` 启动任务；`GET` 返回 sections 对齐、段落 diff、数值变化与 LLM 摘要；已有缓存返回 `cached=true`；官方 3.1 密闭数值变化 1037 / 摘要 2 条。 | ✅ 页面 `/diff/[id]`；API `GET/POST /api/papers/{paper_id}/version-diff`；测试 `test_m1_version_diff.py`、`test_freshness_newer.py`、`web/app/__tests__/diff-page.test.tsx`；官方 3.1；TC-LIB-F013/F029 |
| FR-M1-10 | 文献管理 CRUD：重命名 / 重解析 / 删除级联 / 归档过滤 | P0 | 作为研究者，我希望在文献库里纠正标题错误、重新解析、删除不需要的论文，以便知识库保持准确。 | PATCH 重命名同步 DocIR 标题并重算版本族；DELETE 级联清理文件/DocIR/chunks/FTS/refs/预警/diff/jobs/translations；reparse 并发时 409；列表软归档过滤。 | ✅ 页面 `/library`；API `PATCH/DELETE /api/papers/{paper_id}`、`POST /api/papers/{paper_id}/reparse`；测试 `test_upload_gaps.py`、`test_pipeline_gaps.py`、`test_review_api_hardening.py`、`test_e2e.py`；TC-LIB-F014/F015/F020 |

### 2.2 模块二：抗幻觉知识问答（RAG & 多文推理）

| 编号 | 需求描述 | 优先级 | 用户故事 | 验收标准 | 实现状态与依据 |
|---|---|---|---|---|---|
| FR-M2-01 | SSE 流式问答与事件协议 v1.1 | P0 | 作为研究者，我希望提问后立刻看到流式处理进度与回答，以便不用等待整段返回。 | `POST /api/chat` 返回 `text/event-stream`；事件覆盖 trace / plan / tool_call / tool_result / evidence / verifier / claim / final / done；空问题 400 不产生失败轨迹；协议向后兼容。 | ✅ 页面 `/`；API `POST /api/chat`；测试 `test_e2e.py`、`test_react_orchestration.py`、`api/tests/contract/test_sse_protocol_contract.py`、`test_review_api_hardening.py`；TC-CHT-F001/F016 |
| FR-M2-02 | 混合检索：BM25（FTS5，CJK bigram）+ 可选 Dense → RRF(k=60) | P0 | 作为研究者，我希望系统既能命中英文精确术语也能跨语言检索，以便中文提问也能找到英文论文。 | FTS5 BM25 为必选通道；Dense 可配 `api` / `local` / `off`，不可用时 BM25 单路降级；表格、公式、图注块可被检索；RRF 融合结果带通道与分数。 | ✅ 代码 `api/app/rag/indexing/`、`api/app/rag/retrieve*`；测试 `test_retrieval_layer.py`、`test_retrieval_edges.py`、`test_reliability.py::test_embed_backend_off_returns_none_not_crash`；TC-CHT-F002/F017/F018/F040 |
| FR-M2-03 | 按档重排与降级标注 | P1 | 作为研究者，我希望深度思考档得到更精细的证据排序，同时普通档保持更快。 | 默认 `RERANK_MODE=deep`：普通档跳过重排、深度档走 `RERANK_THINKING_MODEL`；`RERANK_MODE=on` 时非深度档走快通道；未配 key 或失败降级为 RRF 融合序并写 guardrail；trace 记录重排模型/候选数/耗时。 | ✅ 代码 `api/app/config.py`、`api/app/rag/`、`api/app/agents/nodes/fuse.py`；测试 `test_rerank_routing.py`；`docs/acceptance/perf-closeout-20261224/SUMMARY.md`；TC-CHT-F020、TC-CHT-E010 |
| FR-M2-04 | Evidence Pack `[E#]` 与块级锚点（page / bbox） | P0 | 作为研究者，我希望每条证据都能点击回到原文的具体页与位置，以便核对。 | Evidence Pack 显式编号 E1..En，带块级 page/bbox/章节；`final.anchors` 下发 `E#→块` 映射；前端点击引用弹 PDF 对应页 + bbox 红框高亮；支持原句级/块级定位。 | ✅ 页面 `/`（回答引用 chip / 证据包）；API `POST /api/chat`（evidence / final 事件）；测试 `test_e2e.py::test_2_qa_with_citations`、`test_ah_pipeline.py`、`test_table_cell_anchor.py`；评测 `anchor_precision=0.87`（`eval_gold.json`）；TC-CHT-F003/F039、TC-CHT-E004 |
| FR-M2-05 | 强制 `[E#]` 引用、无效编号剔除与定向重生成 | P0 | 作为研究者，我希望回答只引用真实存在的证据编号，不会出现编造引用。 | 回答中的 `[E#]` 必须在 Evidence Pack 内且格式合法；无效编号被剔除并记 guardrail；引用格式非法时触发定向重生成（预算内）；评测 `invalid_citation_count=0`。 | ✅ 代码 `api/app/agents/nodes/responder.py`；测试 `test_ah_pipeline.py`、`test_react_orchestration.py`；评测 `docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json`；TC-CHT-F005/F038、TC-CHT-E005 |
| FR-M2-06 | L1–L4 Claim-Citation 校验与 ClaimTrace 四态（标注式不回写） | P0 | 作为研究者，我希望回答中每条论断都标出「已验证 / 需核对 / 未验证 / 缺失声明」，以便知道哪些可直接采信。 | L1 编号存在性；L2 引文原文覆盖率 ≥0.85（失败重抽）；L3 数值/型号逐字比对（未命中标「需核对」）；L4 语义 judge（no→未验证，失败/关闭→`unchecked`）；不通过只标注不回写；四态徽标 + 「语义未核」灰徽章。 | ✅ 代码 `api/app/rag/verify.py`、`api/app/agents/nodes/responder.py`；测试 `test_ah_pipeline.py`、`test_verify_local_align.py`、`test_verify_goldset.py`、`test_eval_core.py`；TC-CHT-F004/F005/E003 |
| FR-M2-07 | 拒答策略（无证据 / 寒暄 / 范围外）与最近证据 | P0 | 作为研究者，我希望系统在证据不足时明确说「不知道」并给出最接近的证据，而不是编造。 | 无证据 → 明确拒答 + 最接近 3 条证据；寒暄/范围外拒答（`refusal_chitchat`）；无 LLM 时抽取式降级 `mode=extractive`；评测 `refusal_out_of_domain≥0.9` 与 `abstain_in_corpus≥0.8` 通过（实测 `refusal_accuracy=1.0`）。 | ✅ 代码 `api/app/agents/nodes/responder.py`；测试 `test_security.py`、`test_agents.py`、`test_eval_core.py`、`test_agent_nodes_tail.py`；`eval_gold.json`；TC-CHT-F006、TC-CHT-E002 |
| FR-M2-08 | 多篇跨文献对比与维度对齐表 | P0 | 作为研究者，我希望同时选中多篇论文并对比方法、参数量、数据集等维度，以便看清承袭与差异。 | Compare 专家输出维度×论文对齐表；格级带 `eid` 与行级 `conflict`；低覆盖/单侧告警 guardrail；评测 `compare_ok=True`（`gold_cell_acc=1.0`、`missing_honest=1.0`、`cell_quote_provenance=1.0`、`unsupported_ratio=0.03`）。 | ✅ 页面 `/`（Compare / 对比表）；代码 `api/app/agents/specialists/compare.py`；测试 `test_review_llm_agents.py`、`test_e2e.py`、`test_table_cell_anchor.py`、`test_sufficiency.py`；评测 `eval_gold.json`；TC-CHT-F011、TC-CHT-E003 |
| FR-M2-09 | 时间窗问答 | P1 | 作为研究者，我希望问「2019 年及以后」这类问题时只采用时间窗内证据，以便做时序比较。 | 解析中英文时间窗 → 检索降权 → 排序后稳定划分/窗内回捞 → 证据标签带年份；窗外引用 guardrail 如实提示；否定/裸年份不误触发。 | ✅ 代码 `api/app/rag/timewindow.py`；测试 `test_timewindow.py`、`test_retrieve_time_window.py`、`test_graph_temporal.py`；评测 temporal 三 gate 通过；TC-CHT-F012/F013/F014、TC-CHT-E006 |
| FR-M2-10 | 专业 / 普通双模式与五专家 Agent 路由 | P1 | 作为研究者，我希望能切换「学术文献 / 普通文档」模式并在需要时指定专家，以便按场景使用。 | `doc_mode=paper / general`；混选两类文档 400；agent 超出模式白名单 400；Router → Planner → Executor（Send 并行子图）→ Verifier → Responder；五类专家含 reader/compare/graph/writer/viz。 | ✅ 页面 `/`（模式切换、专家选择）；API `POST /api/chat`；测试 `test_doc_mode.py`、`test_agents.py`、`test_architecture_layers.py`、`test_react_orchestration.py`；TC-CHT-F010/F011/F025 |
| FR-M2-11 | Function Calling / ReAct 工具调用（15 个注册工具） | P0 | 作为研究者，我希望模型能自主调用检索、图谱、表格、下载、沙箱等工具，以便完成多步任务。 | 15 个工具经 OpenAI `tools` 协议下发；`SCHOLAR_TOOL_CALLING=auto` 默认，端点不支持 tools 时自动回退 legacy JSON；外部工具 `SCHOLAR_REACT_EXTERNAL` 默认 1 开放、置 0 关闭；按 Agent 白名单。 | ✅ 代码 `api/app/agents/nodes/react.py`、`api/app/agents/tools/registry.py`；测试 `test_react_orchestration.py`（含 `test_openai_tools_wraps_all_15_in_openai_protocol`、`test_planner_unsupported_tools_falls_back_to_legacy_json`）、`test_tools44.py`、`test_tool_arg_coercion.py`；TC-CHT-F021~F025 |
| FR-M2-12 | 中断恢复、断点续跑、停止与 Trace 回放 | P1 | 作为研究者，我希望长任务中断后可恢复、可停止，并能回放每次问答的执行轨迹。 | LangGraph + SqliteSaver 落盘；`POST /api/chat/{thread_id}/resume` 与 `/stop`；`GET /api/qa/{trace_id}` 完整回放（含断点续跑并入）；恢复预算耗尽如实失败。 | ✅ 测试 `test_checkpoint.py`、`test_checkpoint_writer.py`、`test_e2e.py::test_7_qa_trace_replay`、`test_threads_chat_routes.py`、`test_review_api_hardening.py::test_resume_*`；TC-CHT-F007/F008/F009、TC-SYS-R004 |
| FR-M2-13 | 证据充分性评估与回答内冲突检测（V3） | P1 | 作为研究者，我希望知道当前证据是否覆盖问题、回答里的论断是否互相矛盾。 | `assess_sufficiency` 输出 SufficiencyReport；`detect_conflicts` 为保守规则（金标 P 1.0 / R 0.125）；final 超集带 `conflicts` / `sufficiency`；前端徽标「文献不一致 ×n / 充分性 partial」。 | ✅ 测试 `test_sufficiency.py`、`test_conflict_switches.py`、`test_claims_graph.py`；`docs/acceptance/v3-sufficiency-20261224/`；TC-CHT-F032 |
| FR-M2-14 | 校验总线与证据清单导出（V1） | P1 | 作为研究者，我希望导出可离线复核的证据清单（论断/引文/锚点哈希与 manifest），以便引用可验证。 | 产物校验经统一总线落 `artifacts`；`GET /api/artifacts/{artifact_id}/manifest` 导出 `.evidence.json`；manifest 确定性可重放；开关 `VERIFICATION_MANIFEST` 默认开。 | ✅ 测试 `test_verification_bus.py`、`test_artifact_manifest.py`、`web/lib/__tests__/`；`docs/acceptance/v1-verification-bus-20261224/`；TC-CHT-F033 |

### 2.3 模块三：版式感知阅读与双向联动翻译

| 编号 | 需求描述 | 优先级 | 用户故事 | 验收标准 | 实现状态与依据 |
|---|---|---|---|---|---|
| FR-M3-01 | 阅读器五视图、标题树导航与公式/表格渲染 | P0 | 作为研究者，我希望在 PDF、文本、双语对照、原版对照、PDF↔译文联动五种视图间切换，并按标题树跳转。 | 五视图分段切换；标题树（1–3 级）跨页定位；PDF.js 原生渲染；公式 KaTeX 渲染（含行内公式）；表格/图注可见；全文检索高亮。 | ✅ 页面 `/reader/[id]`；API `GET /api/papers/{paper_id}/docir`、`/pdf`、`/search`；测试 `web/features/reader/__tests__/`、`web/components/reader/__tests__/`、`test_reader_features.py`、`test_reader_math_pipeline.py`；e2e `acceptance.spec.ts`（双语视图组 / 标题树跨页定位）；TC-RDR-F001/F006/F013/F023/F028/F036 |
| FR-M3-02 | 正文引用 `[n]` ↔ References 双向无损跳转 | P0 | 作为研究者，我希望点击正文引用 `[n]` 跳到 References 条目，也能从条目跳回引用位置，以便核对。 | 支持数字 `[n]`、分组 `[n,m]`、字母键与 author-year 映射；跨页回退；跳转不丢阅读位置；References 面板可过滤。 | ✅ 页面 `/reader/[id]`（References 面板）；测试 `web/features/reader/__tests__/use-ref-nav.test.ts`、`test_ref_year.py`、e2e `acceptance.spec.ts`（`[n]→References` / 分组引用）；TC-RDR-F003/F004 |
| FR-M3-03 | PDF 连续滚动与页码同步 | P1 | 作为研究者，我希望连续滚动长 PDF 并让页码与译文栏同步跟随，以便阅读 500 页级文档。 | 当前页 ±1 渲染 + 占位撑高；中线页判定；`?page=` 同步；右栏译文可翻页定位左栏；宽高比到位时按中线页重定位。 | ✅ 测试 `web/features/reader/__tests__/pdf-scroller.test.ts`、e2e（PDF 连续滚动）；`docs/acceptance/vfix-round5-20261226/SUMMARY.md` P2-2；TC-RDR-F024/F030 |
| FR-M3-04 | 划词 / 悬停 / 整篇翻译与术语表 | P0 | 作为研究者，我希望划词或悬停即可翻译、整篇可一键翻译，并能维护术语表，以便跨语言阅读。 | 划词/悬停（可开悬停即译）/整篇（含表格+图注）；术语表 CRUD + 导入导出；占位符保护公式/代码/`[n]`；缓存续译；2 并发限流；SSE 进度；失败降级。 | ✅ 页面 `/reader/[id]`；API `POST /api/papers/{paper_id}/translate`、`GET /api/papers/{paper_id}/translation`、`POST /api/translate/selection`、`GET/POST /api/terminology`、`GET /api/terminology/export`、`POST /api/terminology/import`、`DELETE /api/terminology/{term}`；测试 `test_translate.py`、`test_translate_split_numbers.py`、`test_translate_math_edges.py`、`test_translate_routes_tail.py`；TC-RDR-F007/F008/F009/F021/F031 |
| FR-M3-05 | 中英对比阅读与联动滚动 | P0 | 作为研究者，我希望双语对照阅读时两侧滚动自动同步，以便逐段对照。 | 双语双栏 IntersectionObserver 防回环同步（页内块级）；中线块锚定；句级对齐不切公式；未译块显示原文使两栏等高。 | ✅ 页面 `/reader/[id]`（双语对照）；测试 `web/features/reader/__tests__/alignment.test.ts`、`use-pane-sync.test.ts`、e2e `acceptance.spec.ts`（双语滚动同步 / 中线块锚定量化）；TC-RDR-F002/F026/F030 |
| FR-M3-06 | 双向翻译：英→中、中→英学术体 | P1 | 作为研究者，我希望英文论文可译为中文，中文摘要/全文也可译为符合学术规范的英文。 | `target_lang / mode` 支持 `zh` 与 `zh + academic`；复合缓存键与 legacy 兼容；SSE 流式；`/copilot` 复用同管线。 | ✅ 页面 `/reader/[id]`、`/copilot`；API `POST /api/papers/{paper_id}/translate`、`POST /api/copilot/translate`；测试 `test_translate.py::test_zh2en_direction_prompt_and_cache_key`、`test_selection_zh2en`、`test_translate.py::test_literal_mode`；TC-RDR-F007/F008、TC-CPL-F005 |
| FR-M3-07 | 导出 Markdown / HTML / PDF overlay / 双语交替版 | P0 | 作为研究者，我希望把译文导出为 Markdown/HTML 或保持原排版的 PDF，以便离线阅读与分享。 | MD/HTML（对照/单栏）；PDF overlay（redaction 保图保矢量、公式不动、溢出进补遗页）；双语交替版；HTML 转义防注入；导出审计 `translation_exports`；表格译文只进 MD/HTML 与双语文本视图（overlay 保留原表格，如实标注）。 | ✅ 页面 `/reader/[id]`（导出菜单）；API `GET /api/papers/{paper_id}/export`；测试 `test_export_pdf.py`、`test_pdf_export_tail.py`、`test_reader_features.py`、`test_security.py`；TC-RDR-F010/F011/F033、TC-RDR-S001 |
| FR-M3-08 | 译文缓存新鲜度（`src_hash`）与过期译文治理 | P1 | 作为研究者，我希望原文重解析或修改后旧译文不会混进阅读器、导出或 Agent 工具的结果。 | `translations.src_hash` 与当前 DocIR 源文本比对；`/translation`、导出、`translate_block` 只返回一致译文；不一致回退原文并标未译；批量重译脚本默认干跑、体检脚本只读；e2e 72 覆盖。 | ✅ 代码 `api/app/translate.py`、`api/app/export/pdf_export.py`；API `GET /api/papers/{paper_id}/translation`、`GET /api/papers/{paper_id}/export`；测试 `test_translation_freshness.py`、`test_export_pdf.py`、`test_retranslate_stale_cli.py`、`test_audit_translation_freshness.py`；TC-RDR-F016/F032/F035/F039；[译文缓存新鲜度](../译文缓存新鲜度.md) |
| FR-M3-09 | 译文保真检查与句级对齐（V9） | P1 | 作为研究者，我希望译文丢数字、改否定或实体不一致时被提示，以便知道哪里需要人工核对。 | `check_fidelity`（数字/否定/实体/引用/术语）→ warnings + `fidelity_ok`，纯规则零 LLM ≤20ms/块；句级对齐不强行 1:1；不阻断交付；阅读器/悬停/导出显示「待核对」小标；实测删/改数字检出 0.92、句级对齐 F1 0.90。 | ✅ 测试 `test_translate_fidelity.py`、`test_translation_v9_eval.py`、`web/features/reader/__tests__/fidelity.test.ts`；`docs/acceptance/v9-translation-20261224/`；TC-RDR-F020/F027 |
| FR-M3-10 | 行内公式链路、全文搜索与划线批注 | P1 | 作为研究者，我希望能正确渲染行内公式、搜索全文并划线批注，以便精读。 | Pandoc 行内公式规则（转义 `\$`、货币不误判、空公式块过滤）；行内公式回填 CLI（`--paper` 同受页数保护、`--apply` 跳过退出码 2）；FTS5 全文检索高亮；批注 CRUD 按 `X-User-Id` 分桶。 | ✅ 页面 `/reader/[id]`；API `GET /api/papers/{paper_id}/search`、`GET/POST /api/annotations`、`DELETE /api/annotations/{aid}`；测试 `test_translate_math_edges.py`、`test_mineru_geometry.py`、`test_backfill_inline_math_cli.py`、`test_backfill_inline_math.py`、`test_reader_math_pipeline.py`、`test_reader_features.py`、`test_annotations.py`；TC-RDR-F012/F013/F017/F018/F019/F023；[阅读器-行内公式链路](../阅读器-行内公式链路.md) |

### 2.4 模块四：论文自动检索、追踪与智能推荐

| 编号 | 需求描述 | 优先级 | 用户故事 | 验收标准 | 实现状态与依据 |
|---|---|---|---|---|---|
| FR-M4-01 | 多源检索与去重（arXiv + Semantic Scholar + OpenAlex） | P0 | 作为研究者，我希望输入关键词后一次看到三源合并去重后的结果与来源，以便快速发现论文。 | 三源聚合；按 DOI → arXiv → `title_norm` 去重；每条带 sources / citation_count / venue；Discover SSE 流；断网回放缓存并标 `source=cache_offline`。 | ✅ 页面 `/discover`（搜索区）；API `POST /api/discover`、`POST /api/discover/search`；测试 `test_discovery.py`、`test_discovery_providers.py`、`test_discover_sse_gaps.py`、`test_tool_cache.py`；TC-DSC-F001/F002/F003/F010 |
| FR-M4-02 | 参考文献列表下钻与标识符解析 | P0 | 作为研究者，我希望粘贴 BibTeX/RIS/纯文本参考文献列表后自动补全并可勾选入库，以便快速收集文献。 | 解析 BibTeX/RIS/纯文本；`resolve_identifier` 处理 arXiv 各写法 / DOI / 标题（安全剥离版本后缀；仅 arXiv id 且 S2 失败不拿 OpenAlex 无过滤首条冒充）；未解析项如实标注。 | ✅ 页面 `/discover`（参考文献下钻区）；API `POST /api/discover`；测试 `test_resolve_identifier.py`、`test_reimport_refs.py`、`test_discovery_providers.py`；TC-DSC-F004/F011 |
| FR-M4-03 | 智能下钻下载（论文名 / 链接 → 自动抓取入库） | P0 | 作为研究者，我希望给定论文名或 arXiv 链接就能下载 PDF 并入库，以便不用手动找文件。 | `/api/discover/download` 与 `paper_download` 工具；主源+备源；>100MB 拒绝；内容类型校验；SSRF 内网地址拦截；复用精确去重。 | ✅ 页面 `/discover`；API `POST /api/discover/download`；测试 `test_tools44.py`、`test_review_api_hardening.py::test_download_*`、`test_security.py`；TC-DSC-S001/S002、TC-CHT-F024 |
| FR-M4-04 | 引用含金量分类（实质 / 背景 / 凑数）与可逆过滤 | P0 | 作为研究者，我希望系统区分实质引用、背景引用与凑数引用，并可按需隐藏凑数引用，以便筛出真正有含金量的引用。 | 三类分类；正文四种引用样式（数字/分组/字母键/author-year）；默认自动剔除凑数但可逆；附 `coverage` 口径；未匹配保持中性不硬猜。 | ✅ 页面 `/discover`、`/reader/[id]`（References 面板）；API `GET /api/papers/{paper_id}/ref-quality`；测试 `test_insights.py`、`test_graph_metrics_quality.py`、`web/features/reader/__tests__/`；e2e（含金量可逆过滤 / 含金量 chip）；TC-DSC-F005/F006 |
| FR-M4-05 | arXiv 追踪订阅与水位线续跑 | P0 | 作为研究者，我希望订阅关键词/作者/分类，让系统定期追踪新论文，以便不错过领域进展。 | 订阅 CRUD；Sickle OAI-PMH 主通道 + arXiv Atom 回退；后台 worker（启动即挂）；`last_run` 水位线续跑；库内已知标记；新论文可忽略/下载。 | ✅ 页面 `/discover`（追踪订阅区）；API `GET/POST /api/tracking/subscriptions`、`DELETE /api/tracking/subscriptions/{sub_id}`、`POST /api/tracking/refresh`、`GET /api/tracking/items`、`POST /api/tracking/items/{item_id}/dismiss`；测试 `test_tracker.py`、`test_tracker_tail.py`、`test_tracking_routes.py`；TC-DSC-F007/F012/F013 |
| FR-M4-06 | 个性化推荐（五分量 + 推荐理由 + 赞/踩反馈） | P0 | 作为研究者，我希望系统基于本地文献库推荐相关论文，并说明理由、允许我点赞或踩，以便越用越准。 | 分项权重 local 0.35 / recency 0.20 / citation 0.20 / github 0.15 / keyword 0.10；每条带可解释理由；👍/👎 反馈重加权并持久化；`X-User-Id` 分桶隔离。 | ✅ 页面 `/discover`（推荐流）；API `GET /api/recommendations`、`POST /api/recommendations/{rec_id}/feedback`；测试 `test_recommend.py`（含 `test_multi_user_isolation`）、`test_prod_hardening.py::test_user_isolation_profiles_and_recommendations`；TC-DSC-F008 |
| FR-M4-07 | 复现风险分（启发式）与 GitHub 复现工具 | P1 | 作为研究者，我希望在推荐与详情里看到复现风险提示并能查 GitHub 复现，以便优先读可复现的工作。 | `GET /api/discover/repro` 与 `github_repro` 工具；启发式分（stars 档 0.4 + 活跃度 0.4 + 许可证 0.2；推荐权重 0.15）；查询失败该分量记 None 不计权、不冒充。 | ✅ 页面 `/discover`（卡片复现风险分）；API `GET /api/discover/repro`；测试 `test_tools44.py`、`test_discovery.py`；`docs/acceptance/vfix-round5-20261226/SUMMARY.md` P2-1；TC-DSC-F009 |
| FR-M4-08 | 匿名多用户画像隔离（非多租户鉴权） | P1 | 作为共用一套部署的多人，我希望各自的推荐与反馈互不干扰，以便演示与试用互不影响。 | `X-User-Id` 分桶：用户画像、推荐列表、反馈互相隔离；未带该头时落 `anonymous`；限流也按该键分桶；**不是鉴权**，文档与代码明确标注。 | ✅ 代码 `api/app/api_routes/recommend_routes.py`、`api/app/agents/recommend.py`；测试 `test_recommend.py::test_multi_user_isolation`、`test_prod_hardening.py::test_user_isolation_profiles_and_recommendations`；README「诚实边界」；TC-DSC-F008 |
| FR-M4-09 | 跨用户协同推荐算法（规划） | P2 | 作为研究者，我希望未来能从同领域其他用户的反馈中获得推荐（如协同过滤），以便发现我所在库外的论文。 | 规划中：当前 `recommend.py` 明示「不做协同过滤」；仅单用户画像 + 反馈重加权。需先定义隐私边界与多用户样本口径。 | ❌ 未实现（规划）；现状依据 `api/app/agents/recommend.py` 文件头注释 |

### 2.5 模块五：局域引用图谱挖掘与学术综述生成

| 编号 | 需求描述 | 优先级 | 用户故事 | 验收标准 | 实现状态与依据 |
|---|---|---|---|---|---|
| FR-M5-01 | 引用图构建、G6 交互可视化与批量选择（5–20 篇） | P0 | 作为研究者，我希望批量选择 5–20 篇论文后看到可交互的引用图谱，并能导出 PNG/JSON，以便理解领域结构。 | 从 references 元数据建库内引用图（仅真实数据建边）；节点大小=PageRank、颜色=Louvain 社区、边粗细=含金量加权；批量选择 5–20；导出 PNG/JSON；G6 加载失败有降级路径；画布空数据降级。 | ✅ 页面 `/graph`；API `GET /api/graph`；测试 `test_graph_build_node.py`、`test_graph_metrics_quality.py`、契约 `api/tests/contract/test_graph_topology_contract.py`；TC-GRP-F001/F002/F007/F008、TC-GRP-R002 |
| FR-M5-02 | 基石论文 / 边缘衍生论文挖掘 | P0 | 作为研究者，我希望系统标出领域里的「基石论文」和「边缘衍生论文」，以便知道先读什么。 | Louvain 社区 + PageRank + 介数（networkx；依赖缺失时纯 Python PageRank 回退并如实标注 backend）；基石🪨/边缘衍生🌿角色；含金量加权边；指标质量门回归通过。 | ✅ 页面 `/graph`（角色徽章）；API `GET /api/graph`；测试 `test_graph_metrics_quality.py`、`test_graph_build_node.py`；TC-GRP-F003/F004、TC-GRP-E001 |
| FR-M5-03 | 时间机、背景星野与图谱时序 | P1 | 作为研究者，我希望用年份滑窗/播放查看引用网络的演化，并区分库内与库外背景星，以便看时间线。 | 节点带 `year_source`（arxiv/pub_year/created/unknown），边带引用方年份；双滑块年份窗 + 播放（420ms/年）+ 重置 + 统计行；`GET /api/graph/sky` 背景星野；抽屉「谱系」块。 | ✅ 页面 `/graph`（时间机 / StarMap）；API `GET /api/graph`、`GET /api/graph/sky`；测试 `test_graph_temporal.py`、`test_graph_sky.py`、`web/lib/__tests__/tm-stats.test.ts`、`web/features/graph/__tests__/`；TC-GRP-F004/F005/F006 |
| FR-M5-04 | 图谱动态分析（社区演化 / 研究谱系 / 主题爆发） | P1 | 作为研究者，我希望看到领域社区如何演化、主线脉络与主题爆发词，以便做趋势判断。 | 累计快照 + Louvain（节点 <5 或边 <3 的年份标 `insufficient`）；主路径分析（SPNC/SPNP）；Kleinberg 多阶爆发检测；结果作为「计算结果而非文献证据」标注；`graph_dynamics` 工具供 Graph Agent 引用。 | ✅ 页面 `/graph`（「动态分析」卡）；API `GET /api/graph` 的 `dynamics` 块；测试 `test_graph_dynamics.py`；TC-GRP-F021 |
| FR-M5-05 | 实体图与 GraphRAG 资产（默认不进检索） | P1 | 作为研究者，我希望能以实体视角浏览论文关系（可选），同时默认检索行为不受影响。 | 实体抽取（规则 + LLM 二档，每篇 1 次并缓存）+ 原文接地校验；共现 / 类型化关系边；实体社区与摘要走抗幻觉链（`[E#]` + ClaimTrace）；`GET /api/kg`、`GET /api/kg/entity/{entity_id}`；图/视觉通道默认关（`KG_SEARCH_ENABLED=0`、`VISUAL_CHANNEL_ENABLED=0`）；开关全关时检索行为不变。 | ✅ 页面 `/graph`（实体图视图）；API `GET /api/kg`、`GET /api/kg/entity/{entity_id}`；测试 `test_kg_extract.py`、`test_kg_build.py`、`test_kg_routes.py`、`test_kg_summary.py`、`test_kg_channel.py`、`test_visual_channel.py`、`test_engine_split.py`；`docs/acceptance/channels-2026-12-22/`；TC-GRP-F012~F016、TC-CHT-F019 |
| FR-M5-06 | 整批领域综述（五节结构，带证据与 ClaimTrace） | P0 | 作为研究者，我希望选中一批论文后一键生成领域综述，以便快速了解背景、时间线、方法族、基石与开放问题。 | SSE 五节：背景 / 时间线 / 方法族 / 基石边缘 / 开放问题；每节 `[E#]` + ClaimTrace；`survey_reports` 缓存；LLM 离线出图谱客观数据骨架、不冒充生成。 | ✅ 页面 `/graph`（综述卡）；API `POST /api/graph/survey`、`POST /api/graph/summary`；测试 `test_insights.py`、`test_insights_tail.py`、`test_endpoints_gap.py`；TC-GRP-F009 |
| FR-M5-07 | Future Work 外部核查与时间线去重 | P0 | 作为研究者，我希望系统抽取多篇论文的 Future Work 并核查是否已被后续工作解决，以便找到真正值得做的方向。 | 尾章 heading 抽取 → CJK 语义去重 → S2 / OpenAlex / arXiv 三源证据 → solved / partial / open / `open_unverified` + 置信度 + 证据链；LLM 离线时规则初判标 `verdict_source=rule`；不把 `open_unverified` 当「确认没人做」。 | ✅ 页面 `/graph#ideas`；API `POST /api/future-checks`、`POST /api/ideas`；测试 `test_insights.py`、`test_insights_tail.py`、`test_graph_dynamics.py`；TC-GRP-F010/F011/F024 |
| FR-M5-08 | 论断图视图（只读） | P1 | 作为研究者，我希望在图谱页切到「论断图」查看论断、证据与冲突关系，以便追踪结论。 | 视图切换「引用图｜实体图｜论断图」，默认引用图不变；只读 API；节点抽屉显示证据 / 关系 / 冲突；不新增写端点。 | ✅ 页面 `/graph`；API `GET /api/claims`、`GET /api/claims/{claim_id}`、`GET /api/claims/conflicts`；测试 `test_claims_query.py`、`test_claims_graph.py`、`test_claims_quotes.py`、`test_claims_relations.py`、`web/features/graph/__tests__/`；TC-GRP-F018、TC-GRP-F025 |

### 2.6 模块六：学术写作辅助与数据可视化 Copilot

| 编号 | 需求描述 | 优先级 | 用户故事 | 验收标准 | 实现状态与依据 |
|---|---|---|---|---|---|
| FR-M6-01 | 无幻觉论文框架（固定章节 + References 白名单） | P0 | 作为研究者，我希望给定 idea 后得到包含 Abstract、Introduction、Related Work 等章节与真实 References 的论文框架。 | 固定章节 Abstract → Introduction → Related Work → Method → Experiments → Conclusion；References 白名单 = 选中论文 references + 库内条目（每篇 ≤20 / 总 ≤60 / 每篇保底 5）；正文 `[R#]` 白名单外自动剔除并记 guardrails；`used<3` 补引重试 1 次，仍不足如实 `refs_underused`；导出只列被引条目。 | ✅ 页面 `/copilot`（写作 Tab）；API `POST /api/copilot/writing`；代码 `api/app/agents/copilot.py`、`api/app/prompts/copilot.yaml`；测试 `test_copilot.py`、`test_copilot_tail.py`、`web/app/__tests__/copilot-page.test.tsx`；TC-CPL-F001/F012 |
| FR-M6-02 | 可验证写作（V6）：提纲确认制 → 分节起草 → 校验 → 断点续跑 | P1 | 作为研究者，我希望先确认提纲再逐节起草，每节都有依据与校验状态，中断后可继续而不重复花费。 | `POST /writing/plan` 生成 `status=planned` 提纲（不起草、不花起草调用）；确认后 `POST /writing/{id}/draft`（SSE 分节）；每节 `[E#]` → 总线校验 → 未支持句定向改写 1–2 轮（只动未支持句）；节状态徽标与覆盖计数；`POST /resume`：已完成节字节不变、0 次 LLM；导出 MD/HTML。 | ✅ 页面 `/copilot`（写作 Tab，含 V6 流程）；API `/api/copilot/writing/plan`、`/writing/{draft_id}`、`/writing/{draft_id}/draft`、`/writing/{draft_id}/resume`；测试 `test_writing_resume.py`、`test_copilot_verify.py`、`test_copilot_routes_gaps.py`、`web/features/copilot/__tests__/use-writing-v6.test.ts`；`docs/acceptance/v6-writing-20261224/`；TC-CPL-F009/F010/F011/F013 |
| FR-M6-03 | CSV 上传护栏与数据集管理 | P0 | 作为研究者，我希望上传 CSV 原始数据时系统能拦住过大或恶意内容并安全解析，以便后续出图可靠。 | ≤5MB / 10 万行上限（超限 400，先看大小再读体）；编码嗅探；公式注入字符清洗；按行预算截断防超长 JSON；数据集可查询与复用。 | ✅ 页面 `/copilot`（数据可视化 Tab）；API `GET/POST /api/copilot/datasets`、`GET /api/copilot/datasets/{ds_id}`；测试 `test_copilot.py`、`test_csv_viz_tail.py`、`test_review_api_hardening.py::test_dataset_upload_*`；TC-CPL-F003/F004/F014 |
| FR-M6-04 | CSV → 学术图表（表格 / 折线 / 柱状 / 多维雷达 / 3D） | P0 | 作为研究者，我希望把原始 CSV 变成符合学术规范的表格与图表，以便直接用于论文或汇报。 | 支持 table / line / bar / 多维 radar / radar3d / scatter3d；bar 类别 >60 时 Top60 + 其他聚合且统计仍用全量；3D 雷达如实标注为 ECharts 2D radar + 前端 3D 透视层叠（真 3D 用 scatter3d）；图表 artifact 带 provenance。 | ✅ 页面 `/copilot`；API `POST /api/copilot/chart`；测试 `test_copilot.py`、`test_csv_viz_tail.py`、e2e `acceptance.spec.ts`（CSV 出图+图注）；README「诚实边界」；TC-CPL-F002/F004 |
| FR-M6-05 | Figure Caption 自动提炼（数字可回溯） | P0 | 作为研究者，我希望系统自动写出说明核心趋势、且数字可回溯数据集的图注，以便直接引用。 | 图注数字全部可回溯数据集；LLM 润色出现越界数字时自动回退确定性模板；空列/非数值容错。 | ✅ 页面 `/copilot`；API `POST /api/copilot/chart`；测试 `test_copilot.py`、`test_csv_viz_tail.py`；e2e（CSV 出图+图注）；TC-CPL-F002 |
| FR-M6-06 | 学术翻译：中文摘要 / 全文 → 英文学术语体 | P0 | 作为研究者，我希望把中文摘要或全文一键翻译成符合学术规范的英文。 | 复用模块三翻译管线（占位符保护 + 术语表 + 缓存 + 流式）；中文 + 学术体裁复合缓存键；不丢公式/引用编号。 | ✅ 页面 `/copilot`（学术翻译 Tab）；API `POST /api/copilot/translate`；测试 `test_copilot.py`、`test_translate.py`；TC-CPL-F005 |
| FR-M6-07 | 拓扑图脚本生成（DiagramSpec → Mermaid / Graphviz DOT / TikZ + matplotlib） | P0 | 作为研究者，我希望根据架构描述生成 TikZ / Graphviz / Mermaid / Matplotlib 拓扑图脚本或图片，以便用于论文。 | LLM 只产 `DiagramSpec` → 确定性渲染 Mermaid / Graphviz DOT / TikZ 源码 + matplotlib sandbox PNG；幽灵边剔除 + 语法校验；LLM 不可用时规则图降级并标 `guardrail=diagram_rule_fallback`。 | ✅ 页面 `/copilot`（拓扑图 Tab）；API `POST /api/copilot/diagram`；测试 `test_copilot.py`、`test_copilot_tail.py`；e2e（拓扑四格式渲染）；TC-CPL-F006/F007、TC-CPL-R001 |
| FR-M6-08 | Python 沙箱与路径安全 | P1 | 作为研究者，我希望代码执行只在受限沙箱里进行，以免影响本机或泄露数据。 | 子进程 `-I` 隔离 + 30 s 超时 + Agg 离线出图；`GET /api/sandbox/figure/{name}` 路径穿越拒绝；matplotlib 缺省时如实失败；上传/CSV 注入清洗。 | ✅ 代码 `api/app/agents/tools/impls.py`（`python_sandbox`）；测试 `test_security.py`、`test_prod_hardening.py::test_sandbox_figure_path_traversal_rejected`、`test_copilot.py`；TC-CPL-S001/S002 |
| FR-M6-09 | Copilot 四 Tab 页面与写作导出 | P1 | 作为研究者，我希望在同一个页面完成写作、数据可视化、学术翻译与拓扑图四类任务，并能导出写作结果。 | 四 Tab：① 无幻觉写作 ② 数据可视化 ③ 学术翻译 ④ 拓扑图；写作支持导出 MD/HTML；页面空态/错误态/选文约束完备。 | ✅ 页面 `/copilot`；API `POST /api/copilot/writing`、`GET /api/copilot/writing/{draft_id}`；测试 `web/app/__tests__/copilot-page.test.tsx`、`test_copilot_routes_gaps.py`；e2e `pages.spec.ts`（copilot 四 Tab）；TC-CPL-F008/F015 |

### 2.7 模块七（自增）：时间感知记忆与研究状态演化

> 依据：`docs/模块七-实现说明.md`、`api/app/memory/`、`api/app/prompts/memory_*.yaml`、`api/tests/test_memory_*.py`。模块七**不是赛题硬性要求**，全部为增强（P1）或规划（P2）。

| 编号 | 需求描述 | 优先级 | 用户故事 | 验收标准 | 实现状态与依据 |
|---|---|---|---|---|---|
| FR-M7-01 | append-only 记忆事件流与时间线 API | P1 | 作为研究者，我希望系统记住我在对话中提出的假设、决定与偏好，并按时间线展示，以便回看研究过程。 | `memory_events` 只增不删（(event,time) 二元组）；`GET /api/memory/timeline` 支持自然语言时间筛选；`/memory` 左列事件流 + 右列因果图与 FSM 状态板。 | ✅ 页面 `/memory`；API `GET /api/memory/timeline`、`GET /api/memory/events/{event_id}`、`PATCH /api/memory/events/{event_id}`；测试 `test_memory_store.py`、`test_memory_routes.py`、`web/app/__tests__/memory-page.test.tsx`；TC-MEM-F001/F017/F025 |
| FR-M7-02 | 时间表达式解析 | P1 | 作为研究者，我希望用「上季度 / 最近两周 / last month」等自然语言筛选记忆，以便按时间检索。 | 54 例时间表达式全口径通过；时间窗检索与记忆检索共用解析口径。 | ✅ 代码 `api/app/memory/` 时间解析模块；测试 `test_memory_timeparse.py`；TC-MEM-F002 |
| FR-M7-03 | 记忆抽取、来源纪律与 `memory_save` 工具 | P1 | 作为研究者，我希望只有我自己说的话会成为假设/决定/偏好，文献里的结论只作为文献摘录，以免记忆越滚越大。 | 事件带 `meta.origin ∈ {user, literature}`；假设/决定/偏好仅从用户问题抽取（线索词 + 二元重合 ≥0.30）；回答中抽取需本轮有引用且只记被引 E#；`memory_save` 白名单 `{reader, compare, writer, graph}` 可调；同轮同内容去重。 | ✅ 代码 `api/app/memory/`、`api/app/agents/tools/impls.py`（`memory_save`）；测试 `test_memory_extract.py`、`test_memory_save_tool.py`、`test_memory_responder_path.py`；TC-MEM-F003/F013/F016 |
| FR-M7-04 | 假设 FSM 五态与手动修正审计链 | P1 | 作为研究者，我希望假设的状态按「提出→验证中→已支持/已推翻→被取代」合法流转，并能手动修正且留下审计记录。 | 合法转移表强制（非法转移 400）；转移历史 append-only 记入 `meta.transitions[]`；`PATCH /api/memory/events/{event_id}` 的 content 修正不原地改（新事件 `source=manual` + `meta.corrected_from` → 旧事件 superseded）。 | ✅ 代码 `api/app/memory/store.py`（`HYPOTHESIS_TRANSITIONS`）；API `GET /api/memory/hypotheses`、`PATCH /api/memory/events/{event_id}`；测试 `test_memory_store.py`、`test_memory_routes.py`；TC-MEM-F004/F012 |
| FR-M7-05 | 时间知识图谱与记忆检索 | P1 | 作为研究者，我希望系统把记忆组织成带时间与因果边的图谱，并能按相关性、时间与强度检索，以便找到相关旧事件。 | `entities` 实体消解 + `memory_edges` 因果/时序边（UNIQUE 三元组 + UPSERT 确认计数；翻转/升级旧边标 superseded）；三信号（相关性/时近/重要度）min-max 等权 × FadeMem 强度 × 时间窗 × 多跳 BFS；「当前不为真」降权 ×0.3。 | ✅ 测试 `test_memory_graph.py`、`test_memory_graph_tail.py`、`test_memory_retrieve.py`、`test_memory_relations.py`、`test_memory_freshness.py`；TC-MEM-F005/F006/F022 |
| FR-M7-06 | `[M#]` 引用注入与记忆问答分流 | P1 | 作为研究者，我希望问到自己历史时答案给出 `[M#]` 锚点可回放，而文献问题不会被记忆干扰。 | 走记忆问答须同时满足「问句线索」与「本人记忆相关度阈值」；注入 `[M#]` 引用；`final.memory_anchors` 覆盖时间线全部事件并统一编号；越界 `[M#]` 剔除并记 `invalid_memory_citation`；记忆路径不再检索文献（硬分流，如实标注）。 | ✅ 测试 `test_memory_inject.py`、`test_memory_qa.py`、`test_memory_responder_path.py`；[模块七-实现说明](../模块七-实现说明.md) §六·补；TC-MEM-F007/F011/F013/F015 |
| FR-M7-07 | 研究简报与漂移提示 | P1 | 作为研究者，我希望跨会话得到一份研究简报，并在近期与早期主题偏离较大时得到提示。 | `POST /api/memory/brief` 生成简报（`cached_brief` 预热 + 后台回填）；`drift_hint` 为**文字提示**（近期与更早假设/决定主题词面重叠 <15% 触发），明确标注「借思想，非隐层干预」。 | ✅ API `POST /api/memory/brief`；测试 `test_memory_briefing.py`、`test_memory_drift.py`；[模块七-实现说明](../模块七-实现说明.md) §四；TC-MEM-F009 |
| FR-M7-08 | FadeMem 衰减与巩固 worker | P1 | 作为研究者，我希望记忆强度随时间衰减、重要事件被巩固，并在后台异步维护，以便长期记忆不过载。 | `worker.py` daemon 线程（`memory_worker_interval_s` 默认 600s、≤0 关闭）：强度重算 + 滞回层迁移 + 假设 FSM 复核（不代行终态判定）+ 简报缓存预热；参数（β=0.8/1.2、μ、θ=0.7/0.3）经 `config.py` 暴露为 env 可覆盖；FadeMem 为 arXiv 预印本，引用如实标注。 | ✅ 代码 `api/app/memory/worker.py`、`api/app/config.py`；测试 `test_memory_worker.py`、`test_memory_freshness.py`、`test_memory_drift.py`；TC-MEM-F010/R001 |
| FR-M7-09 | 记忆冲突检测（V8，规则默认开、LLM 语义档默认关） | P1 | 作为研究者，我希望论文里的新结论与我的记忆冲突时，系统把两边并列给我看，而不是静默覆盖。 | `detect_memory_conflicts` 确定性规则（与 V3 同源保守规则）；`M#`/`E#` 定位 + 时间戳 + origin 入册；final 超集 `memory_conflicts` + 徽标「记忆与论文不一致 ×n」；`MEMORY_CONFLICT_DETECT` 默认开，`MEMORY_CONFLICT_LLM` 默认关；合成金标 P 1.0 / R 0.54。 | ✅ 测试 `test_memory_conflict.py`、`test_conflict_switches.py`、`test_memory_responder_path.py`；`docs/acceptance/v8-memory-conflict-20261224/`；TC-MEM-F018/F019 |
| FR-M7-10 | 记忆能力增强（跨语言对照 / 混合问题分流 / 旧数据治理） | P2 | 作为研究者，我希望英文提问也能抽取中文记忆里的假设，混合问题能同时回答文献与记忆两侧，并能清理旧口径数据。 | 规划 / 待办：① 跨语言对照（当前字面重合为 0 时漏记，保守方向）；② 记忆问答与文献问答硬分流（混合问题只答一侧）；③ 来源纪律上线前的旧事件没有 `origin`，需确认处置清单后再动数据；④ 更大语料验证 FadeMem 参数敏感性。 | 🟡 部分实现：现有边界已如实写明（[模块七-实现说明](../模块七-实现说明.md) §六·补）；跨语言对照、混合问题分流、旧数据治理、更大语料验证 FadeMem 参数敏感性均未实现 |

### 2.8 横切能力（治理、安全、评测、运维）

| 编号 | 需求描述 | 优先级 | 用户故事 | 验收标准 | 实现状态与依据 |
|---|---|---|---|---|---|
| FR-X-01 | Prompt 版本化与透明度中心 | P1 | 作为评审 / 研究者，我希望查看每次调用的 Prompt 版本、token、耗时与 guardrail，以便审计回答为何产生。 | `api/app/prompts/` 下 17 份 YAML 带版本号；`qa_logs.prompt_version` 记录每次调用；`GET /api/audit/prompts` 返回版本目录与分布；`/audit` 页面展示。 | ✅ 页面 `/audit`；API `GET /api/audit/prompts`；测试 `test_prompts.py`、`test_endpoints_gap.py`（audit 组）、`web/app/__tests__/`；TC-OBS-F006 |
| FR-X-02 | Guardrails 与提示注入防御 | P1 | 作为研究者，我希望语料里的恶意指令不能越权调工具或污染回答，以便安全使用外部 PDF。 | 语料内指令不会触发工具注册或越权调用；引用守卫拒绝劫持答案；响应/trace 不泄漏 API key；guardrail 事件结构化落库。 | ✅ 测试 `test_security.py`（`test_injection_does_not_register_tools`、`test_corpus_injection_hijacked_answer_rejected_by_citation_guard`、`test_api_key_absent_from_response_surfaces`）；TC-CHT-S001/S002、TC-SYS-S007/S008/S009/S010 |
| FR-X-03 | 限流、`X-Request-Id` 与 `/api/metrics` | P1 | 作为运维者，我希望重端点有速率限制、每次响应能带请求 ID、能查看请求与 LLM 聚合指标，以便定位问题。 | 重端点 POST 令牌桶 `RATE_LIMIT_PER_MIN=30`（按 `X-User-Id`/host 分桶），超限 429 + `Retry-After` + `X-RateLimit-*`；`X-Request-Id` 透传/生成；`GET /api/metrics` 返回请求计数、LLM 聚合、进程资源。 | ✅ 代码 `api/app/main.py`、`api/app/ratelimit.py`；测试 `test_prod_hardening.py`（`test_token_bucket_*`、`test_heavy_post_rate_limited_429`、`test_request_id_echo_and_generation`、`test_metrics_endpoint_counts`）；TC-SYS-S014/F011/S017 |
| FR-X-04 | 安全边界：上传 / 路径 / SSRF / 密钥 | P1 | 作为评审，我希望系统对上传、路径穿越、内网访问与密钥泄漏有明确防线与测试。 | 上传 `%PDF-` 魔数与大小上限；图片/导出/沙箱路径不越出数据目录；`netguard` 拦截内网地址；`.env` 不被静态服务；gitleaks 全历史 0 泄漏；密钥只走环境变量。 | ✅ 测试 `test_security.py`、`test_prod_hardening.py`、`test_review_api_hardening.py`（CORS/Host/redirect）；README「工程规范」；TC-SYS-S001~S012、TC-SYS-S021 |
| FR-X-05 | 健康中心（7 个固定权重子分 + 封顶 + 每日快照） | P1 | 作为评审 / 维护者，我希望看到系统健康度的可解释评分与趋势，而不是一句「运行正常」。 | 7 子分固定权重（可靠性 20% / 回答可信 20% / 弃权质量 10% / 检索质量 15% / 解析质量 15% / 性能 10% / 数据卫生 10%）；样本 <30 不出总分；评测前缀排除；拒答不进任何分母；每日快照 `health_snapshots` + 环比/归因；工程快照不计入健康分。 | ✅ 页面 `/health`；API `GET /api/health-report`；测试 `test_health_report.py`、`test_health_snapshots.py`、`test_health_snapshots` 相关；TC-OBS-F001~F020 |
| FR-X-06 | 评测门禁与金标（诚实评测） | P1 | 作为评审，我希望关键能力有可复算的金标与阈值，未达线项如实登记。 | `eval_gold.py --profile full` 门禁 v2 23/23；官方 3 用例断言；判卷器已按激活判据进门禁（`judge_in_gates=true`，κ(判卷,标注)=0.69，95%CI [0.529, 0.839]，n=90 人工 60/90；判据：κ≥0.60 且 CI 下界≥0.40 且人工标注≥20 条）；激活晚于最近一次封存 full 评测（2026-12-26 15:00:36，23/23 gates）：该轮不含判卷门禁（`judge_gates_activated=false`，`unsupported_rate=0.117` 仅列示、未按门禁口径判定），激活后的首轮 full 评测待重跑（TC-EVAL-E008）；基线 `eval-baseline/baseline.json`（2026-12-13）；不手改阈值。 | ✅ `docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json`、`docs/acceptance/eval-calibration/activation.json`、[latest-verify/summary.md](../acceptance/latest-verify/summary.md)、[eval-spec.md](../acceptance/eval-spec.md)；测试 `test_eval_core.py`、`test_eval_scoring_rules.py`、`test_verify_goldset.py`；TC-EVAL-E001~E022 |
| FR-X-07 | 可观测：结构化日志、审计表、Trace 回放 | P1 | 作为维护者，我希望所有请求、LLM 调用与 trace 都可查询回放，以便排障与复盘。 | loguru 双 sink（控制台 + JSON 文件 10MB×5 轮转）；`qa_logs` 记录调用；`trace_events` 可回放；`GET /api/qa/{trace_id}`；写记忆有审计。 | ✅ 代码 `api/app/log.py`、`api/app/trace_store.py`；测试 `test_audit_memory_write.py`、`test_e2e.py::test_7_qa_trace_replay`、`test_trace_ledger.py`；README「工程规范」；TC-OBS-F007 |
| FR-X-08 | 备份恢复与数据保留策略 | P1 | 作为维护者，我希望数据可备份、可演练恢复，并按保留策略清理旧日志与孤儿数据。 | `scripts/backup.ps1`（`data/` + checkpoints → `backup-{date}/`，保留 7 份）；`scripts/restore_drill.py` 恢复演练 31 表一致；保留策略 `QA_LOG_RETENTION_DAYS`、`TRACE_RETENTION_DAYS`、`CHECKPOINT_PRUNE`、`PRUNE_ORPHAN_FEEDBACK`。 | ✅ 脚本与测试 `test_review_runtime.py`（`test_checkpoint_prune_vacuum_check_runs`）；TC-SYS-R013/D007；README「部署」 |
| FR-X-09 | 部署与可复现：Docker Compose / Makefile / CI / 离线演示数据 | P1 | 作为评审或新成员，我希望按文档一条命令起栈、导入演示数据并复跑门禁。 | `docker-compose.yml` 两服务（api/web，healthcheck + `service_healthy`）；`deploy/` 反代与直跑脚本；`Makefile` 目标齐全；`make demo-data DEMO_DATA_ZIP=<zip>` 离线导入并校验 sha256；CI 覆盖 api / official-cases / web / docker / smoke / web-unit / e2e / gitleaks 8 个 job；`data-real/` 与 `downloads/` 不入 git。 | ✅ `docker-compose.yml`、`Makefile`、`deploy/`、`.github/workflows/acceptance.yml`、[如何运行](../如何运行.md)；TC-SYS-D003/D004/D007/D008/D009/D011；`docs/acceptance/vfix-round5-20261226/SUMMARY.md` P0-3 |
| FR-X-10 | 数据库迁移与一致性 | P1 | 作为维护者，我希望旧库升级幂等、失败可回滚，不出现「部分提交 + FTS 缺失」的中间态。 | 迁移包在 `BEGIN IMMEDIATE` 事务内，失败整批回滚并重抛；FTS 一次性重同步（`user_version` 标记）；重复组归档并改挂；FTS 虚表不直接 UPDATE；回滚失败记日志并保留原异常；真实库副本复核 67 张表行数一致、`integrity_check ok`。 | ✅ 代码 `api/app/db/`；测试 `test_db_migration_risks.py`（7 条）、`test_db_migrations_paths.py`、`test_migration_schema_parity.py`；TC-SYS-R019/R020、TC-SYS-D018；`docs/testing/03-缺陷与登记事项.md` F1–F5 |
| FR-X-11 | 测试密闭性（全局出网拦截）与证据生成 | P1 | 作为维护者，我希望测试不需要密钥、不访问外网，测试数字由脚本从日志生成而不是手写。 | `api/tests/_network_guard.py` 全局拦截（默认拒绝、回环放行、`@pytest.mark.allow_network` 显式放行）；`_net_stubs.py` 固定桩；全量 0 次真实外部请求；`write_evidence.py` 生成 `web/lib/evidence.ts` 与 `latest-verify/summary.md`；守护测试禁止入口文档手写测试条数。 | ✅ 测试 `test_conftest_network_guard.py`、`test_write_evidence.py`、`test_no_handwritten_test_counts.py`；`docs/testing/01-测试计划.md` §十二；TC-SYS-D019/D020、TC-OBS-F010/F018 |
| FR-X-12 | 运维脚本：译文新鲜度体检与过期重译 | P1 | 作为维护者，我希望一键体检译文缓存是否过期，并能安全地批量重译。 | `audit_translation_freshness.py`（只读、按论文计数、退出码、`--json`）；`retranslate_stale.py` 默认干跑、`--apply` 复用阅读器翻译路径、续跑、报告；2026-12-27 实测 226 行过期 → 225 行中文 + 1 行（b190）校验正确拦截保留英文回退；体检 after 939 / fresh 939 / stale 0 / orphan 0。 | ✅ 脚本 `api/scripts/audit_translation_freshness.py`、`api/scripts/retranslate_stale.py`；测试 `test_translation_freshness.py`、`test_retranslate_stale_cli.py`、`test_audit_translation_freshness.py`；TC-RDR-F032/F039；`docs/testing/03-缺陷与登记事项.md` E1 |

---

## 3. 业务流程图（Mermaid）

> 以下流程根据代码与测试的实际路径绘制；与实现不符之处已在 §4 异常流程中说明。

### 3.1 上传 → 解析 → 索引 → 去重决策

```mermaid
flowchart TD
    A["上传 PDF（单篇 ≤1 / 批量 ≤20）"] --> B{"%PDF- 魔数 / 大小 / 数量校验"}
    B -- "不通过" --> B1["400 拒绝，不入库"]
    B -- "通过" --> C{"文件 hash 已存在？"}
    C -- "是" --> C1["复用已有记录 dedup=exact_file"]
    C -- "否" --> D["建 paper + 解析 job（queued）"]
    D --> E{"probe 解析路由"}
    E -- "native / long" --> F["MinerU（失败则 PyMuPDF 兜底）"]
    E -- "scanned" --> G["VLM 逐页识别（不可用则诚实降级）"]
    E -- "gray" --> H["PyMuPDF + VLM 救援"]
    F --> I["DocIR：blocks / toc / tables / figures / references / appendix"]
    G --> I
    H --> I
    I --> J["语义去重扫描（内容级，阈值 0.85）"]
    J -- "命中" --> K["写双向 dedup_alert（含建议保留方向）"]
    J -- "未命中" --> L["切块 + FTS5 索引 + 可选 Dense 向量 → paper active"]
    K --> M["/library 三态决策 keep / coexist / cover"]
    M --> N["归档 / 共存 / 版本族；DiffLens 可用"]
    L --> O["可检索、可问答、可翻译"]
    J --> P["长文档：前 120 页同步索引 + 目录层；后段 index_tail 后台续建"]
```

### 3.2 溯源问答（含证据不足 → 补检索 → 仍不足 → 拒答）

```mermaid
flowchart TD
    Q["用户在 / 提问"] --> R{"问题是否空白 / 寒暄 / 范围外？"}
    R -- "空白" --> R1["400 空问题"]
    R -- "寒暄或范围外" --> R2["拒答 refusal_chitchat"]
    R -- "正常" --> P["Router 选专家 → Planner 生成检索面"]
    P --> T["混合检索 BM25（+Dense）→ RRF → 按档重排"]
    T --> S["组装 Evidence Pack（E1..En，块级 page/bbox）"]
    S --> V{"Verifier：是否充分？"}
    V -- "不足且预算未尽" --> RC["Recover：改写缺失检索面 + 放宽 top_k"]
    RC --> T2["Executor 重检索（re_retrieve_count + 1）"]
    T2 --> V
    V -- "仍不足且预算耗尽" --> REF["Responder：明确拒答【未找到依据】+ 最接近 3 条证据"]
    V -- "充分" --> G["生成：强制 [E#] 引用"]
    G --> C{"引用编号 / 格式合法？"}
    C -- "否" --> G2["定向重生成 retry_prompt（预算内）"]
    G2 --> C
    C -- "是" --> L["L1–L4 Claim-Citation 校验（标注式，不回写）"]
    L --> OUT["SSE 流式输出：ClaimTrace 四态 + final.anchors"]
    OUT --> CLK["点击 [E#] → PDF 对应页 bbox 红框高亮"]
```

### 3.3 翻译与导出

```mermaid
flowchart TD
    A["/reader/[id] 选择文本块 / 划词 / 整篇"] --> B{"translate 请求"}
    B --> C["术语表占位（命中术语） + protect（公式/代码/[n] → ⟦n⟧）"]
    C --> D{"translations 缓存命中且 src_hash 一致？"}
    D -- "是" --> E["直接返回缓存（零 LLM）"]
    D -- "否" --> F["LLM 翻译（SSE 流式，2 并发限流）"]
    F --> G{"restore：占位符完整？"}
    G -- "否" --> G1["format_ok=0，回退原文该块"]
    G -- "是" --> H["check_fidelity：数字/否定/实体/引用/术语"]
    H --> I["落库 translations（含 src_hash / fidelity / alignment）"]
    E --> J["阅读器双语对照 / 悬停 / 整篇视图"]
    I --> J
    J --> K{"导出请求"}
    K -- "MD / HTML" --> L["对照 / 单栏 / 双语交替版（HTML 转义）"]
    K -- "PDF overlay" --> M["redaction 原位替换：公式不动、表格保留、溢出进补遗页"]
    L --> N["导出审计 translation_exports"]
    M --> N
```

### 3.4 图谱 → 综述 → Future Work 核查

```mermaid
flowchart TD
    A["/graph 批量选择 5–20 篇"] --> B["从 references 元数据建库内引用图"]
    B --> C["Louvain 社区 + PageRank + 介数（含金量加权边）"]
    C --> D["基石🪨 / 边缘衍生🌿 角色 + 时间机 + 动态分析"]
    D --> E{"触发洞察"}
    E -- "整批综述" --> F["POST /api/graph/survey（SSE 五节）"]
    F --> G["每节 [E#] + ClaimTrace → survey_reports 缓存"]
    E -- "Future Work 核查" --> H["抽取尾章 Future Work → CJK 语义去重"]
    H --> I["S2 / OpenAlex / arXiv 三源证据"]
    I --> J{"已有后续工作解决？"}
    J -- "有证据" --> K["solved / partial + 置信度 + 证据链"]
    J -- "无证据" --> L["open_unverified（≠ 确认没人做）"]
    J -- "LLM 离线" --> M["规则初判 partial，verdict_source=rule，confidence 0.4"]
    G --> N["/graph 综述卡"]
    K --> O["/graph#ideas 研究缝隙"]
    L --> O
    M --> O
    D --> P["/api/ideas 研究缝隙 → /graph#ideas"]
```

### 3.5 检索 → 追踪 → 推荐

```mermaid
flowchart TD
    A["/discover 输入关键词 / 粘贴参考文献列表"] --> B["多源检索：arXiv Atom + Semantic Scholar + OpenAlex"]
    B --> C["按 DOI → arXiv → title_norm 去重合并"]
    C --> D["结果卡片：来源徽章 / 被引 / 引用含金量 / 复现风险分"]
    D --> E{"用户动作"}
    E -- "下载入库" --> F["POST /api/discover/download → 复用精确去重 → 解析入库"]
    E -- "添加订阅" --> G["/api/tracking/subscriptions（关键词 / 作者 / 分类）"]
    G --> H["后台 worker：Sickle OAI-PMH 主通道 + Atom 回退"]
    H --> I["last_run 水位线续跑 → 新论文候选（库内已知标记）"]
    I --> J["用户下载 / 忽略"]
    E -- "生成推荐" --> K["本地库画像（标题词频）+ 单用户反馈增量"]
    K --> L["五分量打分：local 0.35 / recency 0.20 / citation 0.20 / github 0.15 / keyword 0.10"]
    L --> M["推荐理由 + 👍/👎 反馈 → 重加权画像（X-User-Id 分桶）"]
    M --> N["/discover 推荐流"]
```

### 3.6 写作 Copilot

```mermaid
flowchart TD
    A["/copilot 写作 Tab：idea + 选中论文"] --> B{"写作路径"}
    B -- "一键框架（旧路径保留）" --> C["固定章节 Abstract→…→Conclusion"]
    C --> D["References 白名单：选中论文 refs + 库内条目按篇配额（每篇 ≤20 / 总 ≤60 / 每篇保底 5）"]
    D --> E["正文 [R#] 白名单校验；白名单外自动剔除并记 guardrails"]
    E --> F["used<3 → 一次补引重试；仍不足如实 refs_underused"]
    F --> G["导出只列被引条目；未引用单列不编号"]
    B -- "可验证写作 V6" --> H["POST /writing/plan → status=planned（不起草）"]
    H --> I["用户确认提纲 → POST /writing/{id}/draft（SSE 分节）"]
    I --> J["每节 [E#] 生成 → 总线校验 → 未支持句定向改写 1–2 轮"]
    J --> K["节状态徽标 + 覆盖计数（supported / unsupported / needs_check）"]
    K --> L["POST /resume：已完成节字节不变、0 次 LLM"]
    G --> M["导出 MD / HTML"]
    L --> M
    N["CSV 上传（≤5MB / 10 万行护栏）"] --> O["编码嗅探 + 公式注入清洗 + 预算截断"]
    O --> P["table / line / bar / radar / radar3d / scatter3d"]
    P --> Q["Figure Caption：数字可回溯；LLM 越界回退模板"]
    R["拓扑图 Tab：DiagramSpec"] --> S["确定性渲染 Mermaid / DOT / TikZ + matplotlib PNG；幽灵边剔除"]
    T["学术翻译 Tab：中文摘要 / 全文"] --> U["复用模块三管线 → 英文学术语体"]
```

---

## 4. 异常流程

> 下表逐条列出触发条件、系统实际行为、用户可见结果与依据（代码 / 测试 / 验收证据）。未经验证的说法不写。

| 异常场景 | 触发条件 | 系统实际行为 | 用户看到什么 | 依据（代码 / 测试 / 证据） |
|---|---|---|---|---|
| **解析引擎不可用** | `MINERU_ENABLED=off`、MinerU 未安装/超时/失败；或扫描件 VLM 不可用 | 路由回退 PyMuPDF；`meta.parse_engine` 如实记 `pymupdf`/`vlm`/`mixed`（全段兜底记 `pymupdf`，A4）；VLM 全页失败走「诚实兜底」，不伪造文本；质量指标落 `meta.quality`；job 仍可完成 | 任务到 done 或 error；解析质量/引擎字段可见；扫描件识别质量低时如实体现 | `api/app/parsing/longdoc.py`、`api/app/parsing/vlm_engine.py`；`test_fixparse_mineru.py`、`test_longdoc_paths.py`、`test_parsing_router.py`；`run_official_cases.py` 3.2a 诚实兜底分支；`docs/testing/01-测试计划.md` §十二 |
| **LLM 不可用** | 无密钥 / ping 失败 / 调用失败 / 日额度用尽 | 对话降级为抽取式回答（`mode=extractive`，guardrail `llm_unavailable_fallback`）；拒答/寒暄仍走规则；综述输出图谱客观数据骨架；写作节标「待补：证据不足」；Figure Caption 回退确定性模板；拓扑图走规则降级 `guardrail=diagram_rule_fallback`；L4 语义判定记 `unchecked`；embedding/judge 等各自降级不 500 | 回答仍返回但标注「抽取式」；综述/写作/图注/拓扑图明确标降级；不显示为模型生成 | `api/app/agents/nodes/responder.py`（`llm.available()`、`extractive_answer`）；README「诚实边界」；`test_review_llm_agents.py`、`test_copilot.py`、`test_prod_profile.py`；TC-CHT-R002、TC-CPL-R001 |
| **证据不足** | Verifier 判定 `insufficient`（某检索面无命中 / 零覆盖 / compare 篇缺失） | **先补检索**：进入 `recover`（改写缺失检索面 + 放宽 `top_k`）→ `executor` 重检索；预算（`MAX_RECOVER` / `MAX_RE_RETRIEVE`）耗尽后交 `responder`：无证据 → 明确拒答 + 最接近 3 条证据；compare 仍出部分对比表并如实呈现缺额；不编造 | 界面出现拒答文案「【未找到依据】」+ 最近证据列表；TracePanel 可见「恢复·重检索」卡片；评测拒答门禁通过 | `api/app/agents/graph.py::_after_verifier`、`api/app/agents/nodes/recover.py`、`api/app/agents/nodes/responder.py`；`test_sufficiency.py`、`test_agents.py`、`test_eval_core.py`；`eval_gold.json`（`refusal_accuracy=1.0`）；TC-CHT-F006、TC-CHT-E002 |
| **限流 429** | 重端点 POST 超过令牌桶（默认 30 次/分钟，按 `X-User-Id` / client host 分桶） | 返回 HTTP 429 + `Retry-After` + `X-RateLimit-*`；`/api/metrics` 累加 `rate_limited`；不进入业务处理；前端统一 `httpError` 展示 `detail`；嵌入批失败为另一层的逐批降级（不会整篇报废向量） | 前端显示错误提示（含 detail / 状态码），稍后重试即可 | `api/app/main.py`（限流中间件）、`api/app/ratelimit.py`、`web/lib/api/http-error.ts`；`test_prod_hardening.py::test_heavy_post_rate_limited_429`、`test_token_bucket_*`；`test_reliability.py::test_embed_partial_batch_failure_degrades_not_discards`；TC-SYS-S014、TC-SYS-R001 |
| **去重预警三态** | 上传的 PDF 与库内论文综合分 ≥0.85（或 arXiv 基/DOI 同源）→ 双向 pending 预警 | `/library` 显示同族预警与建议保留方向；用户选择 `keep`（新归档）/ `coexist`（双方 active + 建立版本族）/ `cover`（旧版归档 + `superseded_by` 指向新版）；幂等；决策后 pending alert 落终态；`diff_available` 指示可做 DiffLens；`keep` 不丢记录，可恢复 | 预警卡片 + 三态按钮 + 版本族视图；决策后可查看 DiffLens | `api/app/library/dedup.py`、`api/app/api_routes/papers_routes.py`、`api/app/services/`；`test_e2e.py::test_3_semantic_dedup`、`test_m1_dedup_semantic.py`；官方 3.1；TC-LIB-F009/F010 |
| **扫描件降级** | 路由判定 `scanned`（无原生文本层）；VLM 未配置/关闭（`VLM_ENABLED=0`）或全部页识别失败 | VLM 逐页识别并带 grounding bbox（失败回退全页占位并标 `bbox_estimated: true`）；VLM 不可用时尝试 MinerU OCR（若可用）；仍不可用 → **诚实兜底**并如实标注，不伪造识别文本；`meta.quality.text_coverage` 等指标如实反映 | 文献仍进入库；解析质量低时如实显示；官方 3.2a 在密闭环境以「诚实兜底」作为验收对象 | `api/app/parsing/vlm_engine.py`、`api/app/parsing/`；`run_official_cases.py` 3.2a 分支；`test_parsing_router.py`；`docs/testing/01-测试计划.md` §十二；TC-LIB-F003、TC-EVAL-E010 |
| **译文过期** | DocIR 源文本变化（重解析 / 行内公式回填等）导致 `translations.src_hash` 与当前源文本不一致 | `/api/papers/{id}/translation` 过滤过期行；导出（MD/HTML/PDF）遇到过期行回退原文并标未译（全过期时 PDF 导出如实报错）；`translate_block` 返回 `translation: null` 或重译；阅读器双语显示原文（e2e 72）；批量重译脚本默认干跑、体检脚本只读 | 过期块显示原文或重译；导出不混入旧译文；维护者可用体检脚本查看 stale/orphan 计数 | `api/app/translate.py`（`src_hash` / `current_src_hashes`）、`api/app/export/pdf_export.py`、`api/app/agents/tools/impls.py`；`test_translation_freshness.py`、`test_export_pdf.py`、`test_retranslate_stale_cli.py`；[译文缓存新鲜度](../译文缓存新鲜度.md)；TC-RDR-F016/F035/F039 |
| **外部数据源断网** | arXiv / Semantic Scholar / OpenAlex 请求超时、连接失败或 429（S2 单次退避重试后仍失败） | 各 provider 读 `tool_cache` 上次成功结果，返回 `ok=true` 但 `source=cache_offline` 并附 `live_error`；无缓存时如实返回 `ok=false, entries=[], source=none`；arXiv 检索工具同理回放缓存；S2 引用数缓存 TTL 过期后失败降级；不伪造实时结果 | 结果卡片/接口响应显示来源为离线缓存；无缓存时显示空/失败而非编造条目 | `api/app/rag/discovery.py`（`_s2_provider`、`_openalex_provider`）、`api/app/agents/tools/impls.py`、`api/app/agents/insights/common.py`；`test_tool_cache.py`、`test_discovery.py`、`test_insights_citation_cache.py`；TC-DSC-R001/F002、TC-GRP-F027 |

---

## 5. 非功能需求与实测证据

| 类别 | 需求 / 口径 | 实测值 / 证据 | 出处 |
|---|---|---|---|
| **性能 · 图谱** | 24 篇全库建图可接受 | **12.5s**（nodes=24，edges=81） | `api/scripts/bench.py` → README `EVIDENCE bench` |
| **性能 · CSV** | 10 万行 CSV 解析与序列化可接受 | parse **0.69s** / serialize **0.54s**（json_valid=True） | 同上 |
| **性能 · 并发问答** | 10 并发（LLM off）不报错、时延可控 | p50 **1280.0ms** / p95 **1320.0ms** / errors=0 | 同上 |
| **性能 · 解析** | 537 页 UDL 长书可控 | 密闭：**417s** / 峰值 **733.3MB**；真引擎：**1539s** / **715.1MB**（toc 181、目录层 132、正文块最大页 119、750 chunks） | `docs/testing/01-测试计划.md` §十二；`docs/acceptance/latest-verify/official_cases.log` |
| **性能 · 对话时延基线** | 只记录基线，不虚构 SLO | LLM 调用总时长（非首字）p50 **29.8s** / p95 **90.5s**（30 天，doc_mode=paper，n=829；2026-12-21） | TC-SYS-P003（`docs/testing/02-测试用例/TC-12-性能.md`） |
| **性能 · 前端** | 首屏体积、阅读器打开 | next build 共享包首屏 **88.9 kB**（2026-12-21）；541 页阅读器打开 e2e 7/8 passed / 1 skipped | TC-SYS-P007/P005 |
| **可靠性 · 中断恢复** | 解析/问答中断后可恢复 | SqliteSaver 断点续跑；恢复 worker；`test_checkpoint.py`、`test_checkpoint_writer.py`、`test_review_api_hardening.py::test_resume_*`；故障注入 `SCHOLAR_FAIL_AT`（README「核心机制」） | README、测试 |
| **可靠性 · 嵌入降级** | 嵌入批失败不整篇报废 | 逐批降级 + 重试退避：`test_reliability.py`（partial batch / 429 / backend off） | `api/tests/test_reliability.py` |
| **可靠性 · 数据一致性** | SQLite WAL + 迁移原子性 + 备份恢复 | WAL 模式；迁移整批事务（失败回滚重抛）；真实库副本 67 表行数一致、`integrity_check ok`、`foreign_key_check` 0；恢复演练 31 表一致 | `docs/testing/03-缺陷与登记事项.md` F1–F5；TC-SYS-R010/R013/D007 |
| **安全 · 鉴权口径** | 如实声明：无登录鉴权；匿名多用户分桶 | README「诚实边界」、`api/app/main.py` 注释；`X-User-Id` 隔离测试 `test_prod_hardening.py::test_user_isolation_profiles_and_recommendations` | 代码与测试 |
| **安全 · 限流** | 重端点令牌桶 30/min；429 + `Retry-After` | `test_prod_hardening.py`（token bucket burst/refill、429）；TC-SYS-S014 | 代码与测试 |
| **安全 · 输入与路径** | 上传魔数、路径穿越、SSRF、密钥泄漏 | `test_security.py`、`test_prod_hardening.py`、`test_review_api_hardening.py`；gitleaks 全历史 0 泄漏（事实包/round5 记录）；沙箱 `-I` + 30s | 测试；README「工程规范」 |
| **安全 · Prompt 注入** | 语料内恶意指令不越权 | `test_security.py`（`test_injection_does_not_register_tools` 等） | 测试 |
| **可复现 · 环境** | 一键安装、起栈、演示数据、门禁 | `Makefile` 目标 install/api/web/demo/demo-data/corpus/verify/test/test-fast/cov/lint/cases/smoke/clean/e2e/hooks/gates-local/eval-fast；`docker-compose.yml`；`deploy/nginx.conf`（SSE `proxy_buffering off`）、`deploy/Caddyfile`；CI 8 job 清单（api / official-cases / web / docker / smoke / web-unit / e2e / gitleaks） | `Makefile`、`docker-compose.yml`、`.github/workflows/acceptance.yml`、[如何运行](../如何运行.md) |
| **可复现 · 依赖** | 依赖锁定、Python/Node 版本 | Python ≥3.11（venv 3.12.13）；Node 本机 v24.16、CI 22；uv `--frozen` 与 pnpm `--frozen-lockfile` 在容器内通过 | `api/pyproject.toml`、`web/package.json`、`.github/workflows/acceptance.yml`；TC-SYS-D008 |
| **可复现 · 测试密闭** | 不依赖密钥、不出网 | 全量 pytest 真实外部请求 **0 次**（42 次尝试全部被拦截，含 7 次自检故意尝试） | `docs/testing/01-测试计划.md` §十二；`api/tests/_network_guard.py` |
| **可复现 · 演示数据** | 全新克隆可导入演示语料 | `make demo-data DEMO_DATA_ZIP=<zip>` 离线导入并校验 sha256（交付 zip 577 文件 / 183.1MB，sha256 见 `docs/acceptance/vfix-round5-20261226/SUMMARY.md`）；`data-real/` 与 `downloads/` 不入 git | README、[如何运行](../如何运行.md) |
| **兼容性 · 浏览器** | Chromium / Edge / Firefox / WebKit 冒烟 | Chromium（e2e，2026-12-27）；Edge 48/49（单条重跑过，2026-12-21）；Firefox 44/44；WebKit 44/44（2026-12-21，`docs/acceptance/test-round-20261221/compat/`） | TC-SYS-C001~C004 |
| **兼容性 · 视口与主题** | 1440×900 / 768×1024 / 390×844；亮/暗双主题 | 1440×900 e2e 通过；390×844 e2e 7/8 passed / 1 skipped；平板子集 42/44（2 条为桌面断言在平板下的响应式差异，关键页可渲染）；亮/暗主题 e2e 各 6/6；对比度门禁 FAIL=0 / WARN=6 | TC-SYS-C005~C010；`docs/acceptance/latest-verify/contrast.log` |
| **兼容性 · 运行形态** | 本地 dev、生产 build、Docker Compose | dev 与 build 双形态一致性「未执行」（TC-SYS-C012）；docker 形态冒烟 9 PASS（2026-12-21）；2026-12-27 10:40 本机 Docker 守护进程未运行，本次提交日未重建镜像 | TC-SYS-C012、TC-SYS-C011；事实包 B6 |
| **可观测性** | 日志、审计、指标、健康分 | loguru 双 sink（JSON 10MB×5 轮转）；`qa_logs`、`trace_events`；`GET /api/health`（真实 ping）、`GET /api/metrics`、`GET /api/health-report`（7 子分 + 每日快照）；`/audit`、`/health` | 代码与测试；FR-X-01/05/07 |
| **质量门 · 自动化** | 测试数量与覆盖率（以封存为准） | pytest **2670 passed / 0 failed / 0 errors / 4 skipped**（total 2674；2026-12-27 09:12，并行 296s、顺序 297s、串行覆盖率 440.83s）；覆盖率 **96.37%**（181 模块 / 21,935 语句 / 未覆盖 797；门槛 85%；低于 85% 模块 0）；vitest **1181 passed / 105 文件**（lines 96.36 / branches 90.61 / functions 95.0 / statements 95.1）；e2e **73 条（70 passed / 3 skipped）**；ruff 0、tsc 0、ESLint 干净、build 绿 | [latest-verify/summary.md](../acceptance/latest-verify/summary.md)、`docs/testing/01-测试计划.md` §十二、`docs/acceptance/latest-verify/seal.json` |
| **质量门 · 模型评测** | 抗幻觉 / 检索 / 对比 / 时序 / 拒答 | **23/23 gates**（profile full，2026-12-26，`git_head=fb412ba2`，dirty=False）；`recall_at5=0.9`、`mrr_at5=0.8`、`refusal_accuracy=1.0`、`anchor_precision=0.87`、`unsupported_ratio=0.03`、`compare_ok=True`；κ 判卷 vs 标注 0.69（95%CI [0.529, 0.839]） / 管线 vs 标注 0.5（n=90，人工 60/90，其余模型预标）；判卷器已激活进门禁（`judge_in_gates=true`） | `docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json`、`docs/acceptance/eval-calibration/activation.json`、`docs/acceptance/eval-spec.md` §3 |
| **质量门 · 官方用例** | 3 用例（v7/v1 去重；扫描件；541 页长书） | 密闭 **3/3 PASS**（2026-12-27 09:17）；真引擎 **3/3 PASS**（2026-12-26） | `docs/testing/01-测试计划.md` §十二；`docs/acceptance/latest-verify/official_cases.log` |
| **质量门 · 回归有效性** | 缺陷修复是否真的被测试覆盖 | 13 个已修缺陷逐个改回源码 → 回归测试 **13/13 转红** | `docs/testing/01-测试计划.md` §十二 |

---

## 6. 需求追溯矩阵（赛题命题条目 → 实现 → 证据）

> 逐条照赛题「详细命题模块」与「测试数据集与验证用例」拆分；「实现状态」按 §0.1 口径；「页面 / API」与「自动化测试 / 验收证据」给出可核查锚点。**未完全实现或带边界的条目均在备注写明，不计为完全 ✅。**

### 6.1 模块一

| 赛题命题条目（原文要点） | 实现状态 | 页面 / API | 自动化测试或验收证据 |
|---|---|---|---|
| **M1-1** 单篇 / 批量 PDF 上传与基础 CRUD | ✅ | `/library`；`POST /api/papers`、`POST /api/papers/batch`、`PATCH/DELETE /api/papers/{paper_id}`、`POST /api/papers/{paper_id}/restore`、`POST /api/papers/{paper_id}/reparse` | TC-LIB-F001/F002/F014/F015/F016/F020；`test_e2e.py::test_1_upload_and_parse`、`test_m1_batch.py`、`test_upload_gaps.py` |
| **M1-2** 基于内容语义级去重、提示用户、建议保留最新版本 | ✅ | `/library`；`GET/POST /api/papers`、`POST /api/papers/{paper_id}/dedup-decision` | 官方 3.1（score 0.94 密闭 / 0.97 真引擎；keep/coexist/cover 全 ok）；TC-LIB-F009/F010/F011；`test_m1_dedup_semantic.py`、`test_m1_dedup_upgrade.py` |
| **M1-3** 多模态细粒度解析：标题、作者及机构、摘要、一/二/三级标题树、表格、图表、LaTeX 公式、参考文献、附录 | ✅（备注：机构依赖 LLM 层抽取，推不出时留空；图注/表格按解析器可用性产出，边界见 §7） | `/reader/[id]`；`GET /api/papers/{paper_id}/docir`、`GET .../figure/{figure_id}` | TC-LIB-F004/F017/F018/F023/F025；`test_parsing_structure.py`、`test_m1_metadata.py`、`test_mineru_geometry.py`、`test_ref_year.py`、`test_parsing_round4.py`；契约 `test_pipeline_golden.py` |
| **M1-4** 扫描件 OCR（无原生文本层）与结构化还原 | ✅（真引擎 2026-12-26：3.2a OCR coverage=0.933、公式 6、表格 4、refs 33；无 OCR 引擎环境为诚实兜底） | `/library`；`POST /api/papers`（路由 `scanned`） | 官方 3.2a；TC-LIB-F003、TC-EVAL-E010；`test_parsing_router.py`；`docs/acceptance/latest-verify/official_cases.log` |
| **M1-5** 超长篇幅书籍 / 教材（《Understanding Deep Learning》约 541 页）切块、索引、长上下文分级加载与内存控制 | ✅（赛题标称 541 页；解析页数实测 537；密闭 417s / 733.3MB；真引擎 1539s / 715.1MB；同步段嵌入耗时 26–46 分钟为已披露限制） | `/library`；`POST /api/papers`（路由 `long`）、`GET /api/jobs/{job_id}` | 官方 3.2b；TC-LIB-F006/F007、TC-EVAL-E011；`test_tiered_index.py`、`test_longdoc_paths.py`；`docs/testing/01-测试计划.md` §十二 |
| **M1-6** 官方用例 3.1：先 v7 后 v1 → 去重预警 → 覆盖 / 保留 → 高级：保留建议 + 版本差异总结 | ✅ | `/library`、`/diff/[id]`；`POST /api/papers/{paper_id}/dedup-decision`、`GET/POST /api/papers/{paper_id}/version-diff` | 官方 3.1（密闭：score 0.94、决策三态 ok、diff 数值变化 1037 / 摘要 2 条；真引擎：score 0.97、数值变化 618）；TC-LIB-F009/F010/F013、TC-EVAL-E009；`test_m1_version_diff.py` |
| **M1-7** 官方用例 3.2a：`1706.03762v1_img.pdf` 扫描版 | ✅（见 M1-4；密闭口径以诚实兜底为验收对象） | 同 M1-4 | 官方 3.2a；TC-EVAL-E010 |
| **M1-8** 官方用例 3.2b：UDL 541 页 | ✅（见 M1-5） | 同 M1-5 | 官方 3.2b；TC-EVAL-E011 |

### 6.2 模块二

| 赛题命题条目（原文要点） | 实现状态 | 页面 / API | 自动化测试或验收证据 |
|---|---|---|---|
| **M2-1** 单篇论文精准问答：作者与机构、超参数 β1/β2、GPU 型号与数量、BLEU 分数比对、指定文献完整引用信息 | ✅（备注：机构/数值类问题由元数据 + 证据包 + 校验链支撑；评测 rubric8 / 金标覆盖） | `/`；`POST /api/chat` | 评测 `rubric` / `core_answer`（`eval_gold.json`）；`test_eval_core.py`；TC-CHT-E003；`docs/acceptance/eval-20261226-r1/` |
| **M2-2** 回答必须提供原文参考出处 / 位置锚点以消除幻觉 | ✅ | `/`；`POST /api/chat`（evidence / final.anchors）、`GET /api/qa/{trace_id}` | TC-CHT-F003/F004/E004/E005；`test_e2e.py::test_2_qa_with_citations`、`test_ah_pipeline.py`；评测 `anchor_precision=0.87`、`invalid_citation_count=0` |
| **M2-3** 多篇跨文献对比：BERT 与 Transformer Encoder 承袭、GPT-1/2/3 参数量演化、LN 位置调整、Context Window 递增 | ✅（备注：演示语料中 GPT 系以 GPT-3 论文代表——GPT-2 无 arXiv 版，README 已注明；对比能力由 Compare 专家与对齐表实现） | `/`（Compare 专家）；`POST /api/chat`（`agent=compare`） | 评测 `compare`（`compare_ok=True`、`gold_cell_acc=1.0`、`missing_honest=1.0`、`cell_quote_provenance=1.0`）；TC-CHT-F011/E003；`test_review_llm_agents.py`、`test_sufficiency.py`、`test_table_cell_anchor.py` |

### 6.3 模块三

| 赛题命题条目（原文要点） | 实现状态 | 页面 / API | 自动化测试或验收证据 |
|---|---|---|---|
| **M3-1** 原生渲染单双栏 / 公式 / 表格，提取标题树状导航 | ✅ | `/reader/[id]`；`GET /api/papers/{paper_id}/docir`、`/pdf`、`/search` | TC-RDR-F001/F006/F013/F023；`test_reader_math_pipeline.py`、`web/features/reader/__tests__/inline-math.test.ts`；e2e `acceptance.spec.ts`（双语视图组 / 标题树跨页定位） |
| **M3-2** 正文引用标记（如 `[11]`）与 References 参考文献条目双向无损跳转 | ✅ | `/reader/[id]`（References 面板 + 正文引用） | TC-RDR-F003/F004；e2e（`[n]→References`、分组引用）；`web/features/reader/__tests__/use-ref-nav.test.ts`；`test_ref_year.py` |
| **M3-3** 局部划词 / 悬停翻译及整篇翻译（Markdown / HTML 或保持原位排版的 PDF，代码与公式保留英文） | ✅（备注：PDF overlay 保留原表格版式，表格译文只进 MD/HTML 与双语文本视图） | `/reader/[id]`；`POST /api/papers/{paper_id}/translate`、`POST /api/translate/selection`、`GET /api/papers/{paper_id}/export`、`/api/terminology*` | TC-RDR-F007/F008/F009/F010/F011/F021/F033；`test_translate.py`、`test_translate_split_numbers.py`、`test_export_pdf.py`、`test_reader_features.py` |
| **M3-4** 中英对比阅读模式，两侧页面拖动时自动同步滚动 | ✅ | `/reader/[id]`（双语对照） | TC-RDR-F002/F026/F030；e2e（双语滚动同步 / 中线块锚定量化）；`web/features/reader/__tests__/alignment.test.ts`、`use-pane-sync.test.ts` |

### 6.4 模块四

| 赛题命题条目（原文要点） | 实现状态 | 页面 / API | 自动化测试或验收证据 |
|---|---|---|---|
| **M4-1** 给定论文名称 / 参考文献列表，调用 API 自动抓取入库 | ✅ | `/discover`；`POST /api/discover`、`POST /api/discover/download`；工具 `arxiv_search`、`paper_download` | TC-DSC-F001/F004/F010/F011/F012；`test_discovery.py`、`test_reimport_refs.py`、`test_resolve_identifier.py`、`test_tools44.py` |
| **M4-2** 引用「含金量」筛选机制，自动剔除应付式引用 | ✅（备注：只对能匹配到 references 的引用句计数，未匹配保持中性态；默认剔除可逆） | `/discover`、`/reader/[id]`；`GET /api/papers/{paper_id}/ref-quality` | TC-DSC-F005/F006；`test_insights.py`、`test_graph_metrics_quality.py`；e2e（含金量过滤 / 含金量 chip） |
| **M4-3** 利用 Sickle 等工具定期刷新追踪 arXiv 最新论文 | ✅ | `/discover`；`GET/POST /api/tracking/subscriptions`、`POST /api/tracking/refresh`、`GET /api/tracking/items` | TC-DSC-F007/F012/F013；`test_tracker.py`、`test_tracker_tail.py`、`test_tracking_routes.py`；`api/app/agents/tracker.py`（Sickle OAI-PMH 主通道 + Atom 回退） |
| **M4-4** 结合本地文献库计算相关性；优先推荐附带开源 GitHub 代码的论文；提供推荐理由、点赞/踩互动 | ✅（备注：GitHub 复现风险为启发式分；推荐权重 github 0.15） | `/discover`；`GET /api/recommendations`、`POST /api/recommendations/{rec_id}/feedback`、`GET /api/discover/repro` | TC-DSC-F008/F009；`test_recommend.py`、`test_tools44.py`、`test_discovery.py` |
| **M4-5** 多用户推荐算法拓展 | 🟡 部分实现 | `/discover`；`/api/recommendations`（`X-User-Id` 头） | 已实现：`X-User-Id` 分桶隔离与反馈重加权（`test_recommend.py::test_multi_user_isolation`、`test_prod_hardening.py::test_user_isolation_profiles_and_recommendations`）；**未实现**：跨用户协同过滤（`api/app/agents/recommend.py` 明示不做协同过滤）→ FR-M4-09（P2 规划） |

### 6.5 模块五

| 赛题命题条目（原文要点） | 实现状态 | 页面 / API | 自动化测试或验收证据 |
|---|---|---|---|
| **M5-1** 针对批量文献（如 20 篇）自动解析引用关系，前端渲染可视化图谱 | ✅ | `/graph`；`GET /api/graph` | TC-GRP-F001/F002/F005/F007；`test_graph_metrics_quality.py`、`test_graph_temporal.py`、契约 `test_graph_topology_contract.py`；e2e `acceptance.spec.ts`（G6 图谱） |
| **M5-2** 运用图论算法挖掘「基石论文」与「边缘衍生论文」 | ✅ | `/graph`；`GET /api/graph` | TC-GRP-F003/F004/E001；`test_graph_metrics_quality.py`、`test_graph_build_node.py` |
| **M5-3** 基于图谱自动生成领域简短综述 | ✅ | `/graph`；`POST /api/graph/survey`、`POST /api/graph/summary` | TC-GRP-F009；`test_insights.py`、`test_insights_tail.py`、`test_endpoints_gap.py` |
| **M5-4** 提取多篇论文 Future Work，结合时间线与最新进展，自动排除已被后续论文解决的旧 idea | ✅（备注：无证据标 `open_unverified`；LLM 离线时 `partial` 为规则初判 `verdict_source=rule`） | `/graph#ideas`；`POST /api/future-checks`、`POST /api/ideas` | TC-GRP-F010/F011/F024；`test_insights.py`、`test_insights_tail.py`、`test_graph_dynamics.py`；`docs/acceptance/`（Future Work 相关归档） |

### 6.6 模块六

| 赛题命题条目（原文要点） | 实现状态 | 页面 / API | 自动化测试或验收证据 |
|---|---|---|---|
| **M6-1** 根据给定 idea 输出含 Abstract、Introduction、Related Work 和真实无幻觉 References 的论文框架 | ✅ | `/copilot`；`POST /api/copilot/writing`（V6：`/writing/plan` → `/writing/{id}/draft` → `/resume`） | TC-CPL-F001/F009/F010/F011/F012；`test_copilot.py`、`test_copilot_tail.py`、`test_writing_resume.py`；`docs/acceptance/v6-writing-20261224/` |
| **M6-2** 生成 TikZ / Graphviz / Mermaid / Matplotlib 等架构拓扑图脚本 | ✅（备注：Mermaid / Graphviz DOT / TikZ 源码 + matplotlib sandbox PNG；LLM 不可用时规则降级并标注） | `/copilot`；`POST /api/copilot/diagram` | TC-CPL-F006/F007、TC-CPL-R001；`test_copilot.py`；e2e（拓扑四格式渲染） |
| **M6-3** 读取用户上传的原始 CSV，自动生成表格 / 折线图 / 柱状图 / 三维雷达图 | ✅（备注：3D 雷达为 ECharts 2D radar + 前端 3D 透视层叠，真 3D 用 `scatter3d`；均如实标注） | `/copilot`；`POST /api/copilot/chart`、`GET/POST /api/copilot/datasets` | TC-CPL-F002/F003/F004/F014；`test_copilot.py`、`test_csv_viz_tail.py`；e2e（CSV 出图+图注） |
| **M6-4** 自动提炼符合学术规范、能说明核心趋势结论的 Figure Caption | ✅ | `/copilot`；`POST /api/copilot/chart` | TC-CPL-F002；`test_copilot.py`；e2e（CSV 出图+图注） |
| **M6-5** 学术翻译：中文论文摘要或全文一键精准翻译为符合学术规范的英文 | ✅ | `/copilot`、`/reader/[id]`；`POST /api/copilot/translate`、`POST /api/papers/{paper_id}/translate` | TC-CPL-F005、TC-RDR-F007/F008；`test_copilot.py`、`test_translate.py` |

### 6.7 模块七（自增）

| 条目（自增，非赛题） | 实现状态 | 页面 / API | 自动化测试或验收证据 |
|---|---|---|---|
| 时间感知记忆与研究状态演化：事件流 / 时间知识图谱 / 假设 FSM / 简报 / 记忆冲突 | ✅（已知边界见 §7） | `/memory`；`/api/memory/timeline`、`/hypotheses`、`/brief`、`/events/{event_id}`；工具 `memory_save` | TC-MEM-F001~F025；`api/tests/test_memory_*.py`；`docs/acceptance/round9-20261121-r*`、`round9-20261219-ab/`；[模块七-实现说明](../模块七-实现说明.md) |

### 6.8 测试数据集与验证用例 3.3（基础与自定义测试集）

| 条目 | 实现状态 | 页面 / API | 自动化测试或验收证据 |
|---|---|---|---|
| 目录中其他预置 PDF 用于验证问答、阅读、图谱、写作等通用功能；鼓励导入更多领域/排版论文 | ✅（能力已实现；**边界**：验收语料为官方素材 + `data-real/` 20 篇 Transformer 家族 + UDL；IEEE / ACM / Springer / Nature 等其他版式**未做专项评测**；任意 PDF 均可上传走同一解析路由） | 全部六大模块页面与 API | `data-real/` 20 篇 active / 2391 条 references（[latest-verify/summary.md](../acceptance/latest-verify/summary.md)）；`docs/testing/01-测试计划.md` §五；README「语料」 |

### 6.9 补充：赛题评分表横向考察点（非「详细命题模块」，但为评审对照）

| 评分维度（赛题权重） | 实现状态 | 锚点 |
|---|---|---|
| Agent 与工作流编排（9%） | ✅ | LangGraph 五专家拓扑 + 14 个功能节点 + Executor Send 子图 + SqliteSaver + Retry + Recover；`docs/agent-graph.md`、`test_architecture_layers.py`、`test_agents.py`、`test_checkpoint.py`、`test_e2e.py` |
| 抗幻觉 RAG 与源头溯源（8%） | ✅ | Evidence Pack + L1–L4 + ClaimTrace 四态 + 拒答 + 锚点回跳；eval 23/23 gates（`anchor_precision=0.87`、`refusal_accuracy=1.0`、`invalid_citation_count=0`） |
| 多模态与细粒度文档解析（7%） | ✅ | 解析路由 + DocIR + 分级索引；官方 3/3（密闭与真引擎） |
| Function Calling 与工具集成（6%） | ✅ | 15 个注册工具 + OpenAI tools 协议 + 自动回退 legacy JSON + 按 Agent 白名单；`test_react_orchestration.py`、`test_tool_arg_coercion.py` |
| 大模型 Prompt 与 Guardrails（5%） | ✅ | 17 份版本化 YAML Prompt；`qa_logs.prompt_version`；`/audit`；注入/越权/密钥测试；`test_prompts.py`、`test_security.py`、`test_endpoints_gap.py` |
| 学术算法与图谱挖掘（10%） | ✅ | Louvain + PageRank + 介数 + 时间机 + 动态分析 + Future Work 外部核查；`test_graph_metrics_quality.py`、`test_graph_dynamics.py`、`test_insights.py` |
| 技术方案与 RAG 创新（8%） | ✅ | 语义去重 9 层 + 版本 DiffLens + 译文保真 + 校验总线/证据清单 + 论断图谱；`docs/acceptance/`（`v1`、`v2`、`v9`、`vfix-round*`） |
| 交互创新（7%） | ✅ | 五视图、`[n]`↔References、双向联动滚动、PDF↔译文 bbox 联动；e2e `acceptance.spec.ts` |
| 工程质量、可复现与部署（4%+3%+3%） | ✅（边界：无鉴权、Docker 本次未重建） | pytest 2670 / 覆盖率 96.37% / vitest 1181 / e2e 73；`docker-compose.yml`、`deploy/`、CI 8 job；TC-SYS-D003/D008/D009 |
| 学术价值与开源潜力（5%+5%） | ✅（无用户研究，不夸大效率提升） | MIT License；README / 运行手册 / 测试文档 / 证据目录；`make demo-data` 离线语料导入；[BRD](./01-BRD-MRD-商业与市场需求.md) §5 |

---

## 7. 诚实边界与已知限制

> 与 [BRD §6.3](./01-BRD-MRD-商业与市场需求.md) 同源；这里只列与「需求 / 验收」直接相关的边界。

1. **无登录鉴权**：匿名多用户仅 `X-User-Id` 分桶；限流为单机单进程令牌桶；不是多租户系统（README「诚实边界」）。
2. **判卷器已激活进门禁**（`docs/acceptance/eval-calibration/activation.json`，2026-12-26 21:10:12，`judge_in_gates=true`）：激活判据为 κ(判卷,人工)≥0.60 且 95%CI 下界≥0.40 且人工标注≥20 条；实测 κ(判卷,标注)=0.69（95%CI [0.529, 0.839]）、管线 vs 标注 κ=0.5；n=90，其中人工标注 60 条、其余 30 条模型预标。校准样本仍有限、回答类 κ 不设线，跨家族一致性（κ=0.716，n=59，模型 vs 模型）不构成独立人工真值。激活晚于最近一次封存 full 评测（2026-12-26 15:00:36，23/23 gates）：该轮不含判卷门禁（`judge_gates_activated=false`，`unsupported_rate=0.117` 仅列示、未按门禁口径判定），激活后的首轮 full 评测待重跑（TC-EVAL-E008）。
3. **记忆 A/B 干净种子复跑未达 r7 口径**：TC-MEM-E002 记「失败 2026-12-21」（avoid 泄漏：全功能 0.33 / naive_topk 0.83 / full_history 1.0）；不调阈值、不隐藏。
4. **记忆问答与文献问答硬分流**；英文提问中文记忆可能漏记假设（保守方向）；来源纪律上线前的旧事件未治理（[模块七-实现说明](../模块七-实现说明.md) §六·补）。
5. **Future Work 的 `open_unverified` ≠ 确认没人做**；LLM 离线时 `partial` 为规则初判（confidence 0.4）；引用含金量只对匹配到 references 的引用句计数。
6. **表格 cell 行定位不可信**：`find_cell` 只区分列；32 条金标：列对 20 / 行对 8 / 行列全对 3；回退标 `cell_anchor_fallback`（README「多模态证据 V7」）。
7. **PDF overlay 不改表格**：表格译文进 MD/HTML 与双语文本视图；跨语言 cell 匹配（中文维度 ↔ 英文表头）仍为已知缺口（`docs/acceptance/phase-d-20261224/SNAPSHOT.md`）。
8. **图 / 视觉通道默认关**：86 题金标 A/B 未过预注册线（加图 0.814 / 0.596，加视觉 0.826 / 0.594，基线 0.849 / 0.660）；学习型稀疏 `SPARSE_NN_ENABLED` 为预留位（[四通道检索与 GraphRAG 改造清单](../四通道检索与GraphRAG-改造清单.md)）。
9. **重排策略**：默认 `RERANK_MODE=deep`，仅深度思考档重排；bge 快通道 A/B 为负（0.802 / 0.671 vs 0.849 / 0.689）（`docs/acceptance/perf-closeout-20261224/SUMMARY.md`）。
10. **长书同步嵌入耗时**：方舟限流下 537 页 UDL 真引擎 1539s（26 分钟）；限流高峰 2790s（46 分钟）；平台候选（阿里云欠费、本地 fastembed 0.9 条/s）未切换（`docs/acceptance/vfix-round5-20261226/SUMMARY.md`）。
11. **CI / 克隆门禁状态**：TC-SYS-D001「待重跑」、TC-SYS-D005「待下次推送后核对」；截至 `dac244b5` 本地领先 `origin/main`（`534dfaf7`）6 个提交；写作时 `main` 已推进至 `d8495bdc`（2026-12-27 11:20），领先 9 个提交，均**尚未推送**。
12. **Docker**：2026-12-27 10:40 本机 Docker 守护进程未运行；提交日未重建镜像验证，容器口径引用 2026-12-21 既有证据与 CI job。
13. **演示语料范围**：`data-real/` 为 20 篇 Transformer 家族 + UDL（541 页标称 / 537 页实测），不含 GPT-2 原文（无 arXiv 版）；`data-real/`、`downloads/` 不入 git。
14. **未做用户研究**：用户画像、价值判断与「效率提升」均为产品设计目标，不是实证结论；不引用用户量/满意度。

---

## 8. 参考与出处

- [BRD/MRD](./01-BRD-MRD-商业与市场需求.md) · [项目路线图](./03-项目路线图.md)
- [README](../../README.md) · [api.md](../api.md) · [agent-graph.md](../agent-graph.md) · [架构图.md](../架构图.md) · [如何运行.md](../如何运行.md)
- [模块七-实现说明.md](../模块七-实现说明.md) · [演示脚本-纵向拓展.md](../演示脚本-纵向拓展.md) · [译文缓存新鲜度.md](../译文缓存新鲜度.md) · [阅读器-行内公式链路.md](../阅读器-行内公式链路.md) · [四通道检索与GraphRAG-改造清单.md](../四通道检索与GraphRAG-改造清单.md)
- [测试计划](../testing/01-测试计划.md) · [测试用例库 TC-01 ~ TC-14](../testing/02-测试用例/) · [缺陷与登记事项](../testing/03-缺陷与登记事项.md)
- [latest-verify/summary.md](../acceptance/latest-verify/summary.md) · [eval-spec.md](../acceptance/eval-spec.md) · [eval-20261226-r1/full-auto/eval_gold.json](../acceptance/eval-20261226-r1/full-auto/eval_gold.json) · [phase-d 证据快照](../acceptance/phase-d-20261224/SNAPSHOT.md)
- 页面源码：`web/app/**/page.tsx`；路由：`api/app/api_routes/`、`api/app/main.py`；OpenAPI 3.1.0 77 paths / 87 operations（2026-12-27 10:45 导出快照）
