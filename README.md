# Meridian — 科研助手 Agent

> 传智杯「AI 大模型创新应用挑战赛」全国总决赛参赛作品（个人赛）。Meridian 把科研助手做成一个**可审计的证据系统**，而不是一个会聊天的 PDF 阅读器：每句结论可点回原文（Evidence-First）· 每步决策可回放（Traceable）· 每个结论可评测（Evaluable）。
> 覆盖赛题六大模块——PDF 细粒度解析与语义去重 · 抗幻觉溯源问答 · 版式感知阅读与双向翻译 · 论文检索追踪与推荐 · 引用图谱挖掘与综述 · 写作与可视化 Copilot——并新增**模块七「时间感知记忆与研究状态演化」**（[实现说明](docs/模块七-实现说明.md)）。六大模块共用一套 **DocIR** 数据底座。

**三分钟了解作品**：[作品介绍](docs/作品介绍.md)（定位 · 亮点 · 关键技术 · 截图）· [国赛技术文档（PDF，≤30 页）](docs/competition/Meridian-技术文档.pdf) · [需求追溯矩阵](docs/product/02-PRD-产品需求文档.md)（赛题逐条 → 实现 → 证据）· 启动后看评审导览页 `/judge`（`make web` 直跑在 [localhost:3005/judge](http://localhost:3005/judge)，Docker Compose 在 [localhost:3000/judge](http://localhost:3000/judge)）

## 作品一览

| 科研人员的真实痛点 | Meridian 的做法 | 入口 |
|---|---|---|
| 论文太多、版本混乱 | 内容级语义去重（arXiv v1 / v7）、版本族与差异对比 DiffLens、百页长文档分级索引 | `/library` · `/diff/{id}` |
| 通用对话会「编」 | 四层抗幻觉：混合检索 + 按档重排 → Evidence Pack `[E#]` → 强制引用 → L1–L4 论断校验（ClaimTrace 四态）；证据不足明确拒答 | `/`（对话首页） |
| 跨语言阅读效率低 | 五视图阅读器、`[n]` ↔ References 双向跳转、英↔中学术翻译（公式 / 代码保留）、双语联动滚动、PDF 原位替换导出 | `/reader/{id}` |
| 找文献、追前沿靠手工 | 多源检索（arXiv / Semantic Scholar / OpenAlex）、参考文献下钻、引用含金量过滤、arXiv 追踪订阅、可解释推荐 | `/discover` |
| 读不懂领域脉络 | 引用图谱（Louvain / PageRank / 介数）、基石与边缘论文、时间机与动态分析、自动综述、Future Work 外部核查 | `/graph` |
| 从 idea 到成稿难 | 无幻觉论文框架（References 白名单）、CSV → 图表 → 图注、拓扑图脚本（Mermaid / Graphviz / TikZ）、中→英学术翻译 | `/copilot` |
| 跨会话记不住研究状态 | 记忆事件流 / 时间知识图谱 / 假设 FSM 三层分离；记忆与论文冲突如实并列、裁决权交给用户 | `/memory` |

> 所有量化结论（测试、评测、性能）都由脚本从日志生成并封存在 [`docs/acceptance/latest-verify/`](docs/acceptance/latest-verify/summary.md)，README 与页面都不手写数字。

### 界面一览

| 溯源问答：Agent 执行链、深度思考与 `[E#]` 证据引用 | 引用图谱：时间机、基石论文与含金量加权边 |
|---|---|
| ![溯源问答](docs/assets/screenshots/home_answer.png) | ![引用图谱](docs/assets/screenshots/graph.png) |
| 双语对照阅读器：原文 / 译文 block 级对齐、标题树、图表索引 | 健康中心：运行时健康分与七项子分 |
| ![双语对照阅读器](docs/assets/screenshots/reader_bilingual.png) | ![健康中心](docs/assets/screenshots/health.png) |

界面有月之亮面 / 月之暗面两套主题（令牌见 [DESIGN.md](docs/design/DESIGN.md)）；更多截图与逐页说明见[关键页面与交互流程](docs/design/02-关键页面与交互流程.md)与[作品介绍](docs/作品介绍.md)。

## 功能模块（对应赛题六大模块 + 模块七）

✅ = 端到端可用且带自动化测试；每条的实现依据见[需求追溯矩阵](docs/product/02-PRD-产品需求文档.md)。

| 模块 | 状态 | 说明 |
|---|---|---|
| 一 PDF 解析 | ✅ | **解析路由**：probe→native(MinerU 2.5.4)/scanned(Qwen-VL 逐页)/gray(逐页 VLM 救援)/long(50 页/批流式解析 + 分级索引：前 120 页同步建索引 + 全书目录层，后段 index_tail 后台续建至全书；**方舟嵌入同步段实测约 26–46 分钟（2026-12-26 3.2b UDL 真素材 1539s≈26 分钟，限流高峰曾 2790s≈46 分钟；官方用例总耗时 2762s），界面逐批进度「建索引 k/M 批」可见**，见 `docs/acceptance/vfix-round5-20261226/`）；失败→PyMuPDF 兜底；公式 LaTeX→KaTeX；**References 三通道切分**（行内 [n] / 字母键 [ABC+18] / author-year 作者头 + 标题粘连兜底，Appendix 边界截断；authors/year/venue/title_norm 富字段落库）——BERT 56 / PreLN 101 / **GPT-3 118** / ScalingLaws 43 / **UDL 991** 条（round6 重解析；断行碎片/41 anomaly 如实标注），零脏巨块；`ref_count_consistency` 质量探针 |
| 二 溯源问答 | ✅ | BM25(中文 bigram)+可选 Dense→RRF→按档重排（默认档跳过；深度思考档走 Qwen3-Reranker-8B；`RERANK_MODE=on` 全量开）；Evidence Pack `[E#]`；L1-L4 Claim-Citation 校验（标注式，不回写）；ClaimTrace 四态；引用点击跳 PDF bbox；SSE 流式 |
| 三 阅读与双向翻译 | ✅ | 五视图（PDF/文本/双语对照/原版对照/**PDF↔译文联动**）；**[n]↔References 双向无损跳转**（含跨页回退）；**PDF 连续滚动（当前页 ±1 渲染 + 占位撑高）**；滚动翻页同步右栏译文；右栏可翻页定位左栏；双语 IntersectionObserver 防回环同步（页内块级）；**双向翻译**：英→中 + 中→英学术体（target_lang/mode，复合缓存键 `zh\|academic`，legacy 缓存兼容命中）；划词/悬停（可开悬停即译）/整篇（含表格+图注）翻译；**导出**：MD/HTML（对照/单栏）+ **PDF 原位替换 overlay**（redaction 保图保矢量、公式不动、溢出进补遗页）+ 双语交替版；术语表 CRUD+导入导出 |
| 四 检索追踪推荐 | ✅ | **多源检索**（arXiv Atom + Semantic Scholar + OpenAlex，DOI→arXiv→title_norm 三索引去重）；**参考文献列表下钻**（BibTeX/RIS/纯文本→S2 batch 补全，未解析如实标注）；**引用含金量**（实质/背景/凑数；正文引用支持数字 `[n]`、分组 `[n, m]`、字母键 `[ABC+18]`、author-year 四种样式；默认自动剔除凑数、可逆；附 `coverage` 口径）→ References 面板可逆过滤；**arXiv 追踪**（Sickle OAI-PMH 主通道+Atom 回退、订阅表、后台 worker、last_run 水位线续跑、库内已知标记）；**个性化推荐**（本地库画像打分 local/recency/citation/github/keyword 五分量+可解释理由，👍👇 反馈重加权，X-User-Id 多用户隔离）；`/discover` 四区 UI |
| 五 图谱与综述 | ✅ | Louvain 社区+PageRank+介数（networkx 介数 + scipy 缺失时纯 Python PageRank 回退，backend 如实标注）+基石🪨/边缘衍生🌿+含金量加权边；G6 交互图谱（画布下「动态分析」卡：社区演化 / 研究谱系 / 主题爆发，点主线画布高亮）+ **批量选择 5–20 篇** + PNG/JSON 导出；**整批领域综述**（五节结构：背景/时间线/方法族/基石边缘/开放问题，每节 [E#]+ClaimTrace，survey_reports 缓存）；**Future Work 外部核查**（尾章 heading 抽取→CJK 语义去重→S2/OpenAlex/arXiv 三源证据→solved/partial/open/**open_unverified** 诚实态+置信度+证据链；LLM 离线时规则初判标 `verdict_source=rule`）；/ideas 两栏 |
| 六 写作与可视化 Copilot | ✅ | `/copilot` 四 Tab：**① 无幻觉论文框架**（固定章节 Abstract→…→References；References 白名单=选中论文 references+库内条目按篇配额（每篇≤20/总≤60，每篇保底 5），正文 [R#] 白名单外自动剔除；used<3 时一次补引重试，仍不足如实 `refs_underused`；导出只列被引条目，未引用单列不编号；guardrails 审计）**② CSV 可视化**（≤5MB/10 万行护栏+编码嗅探+公式注入清洗+按行预算截断防烂 JSON；table/line/bar/radar（多维，轴语义修正）/radar3d（3D 透视层叠，如实标注 ECharts 无原生 radar3D）/scatter3d 真 3D 散点；bar 类别>60 时 Top60+其他聚合且图注仍用全量统计；Figure Caption 数字全部可回溯数据集，LLM 润色数字越界自动回退模板）**③ 中→英学术翻译**（复用模块三管线）**④ 拓扑图脚本**（LLM 只产 DiagramSpec→确定性渲染 Mermaid/Graphviz DOT/TikZ + matplotlib sandbox PNG；LLM 不可用时规则图降级 `guardrail=diagram_rule_fallback`；幽灵边剔除+语法校验） |
| 翻译底座 | ✅ | 占位符保护（公式/代码/[n]）+术语表优先+缓存续译+2 并发限流；SSE；导出审计 translation_exports |
| 横切生产化（Round4） | ✅ | 重端点 POST 令牌桶限流（30/min/匿名用户，429+Retry-After）· X-Request-Id · `GET /api/metrics`（请求/LLM 聚合/进程资源）· 上传 %PDF- 魔数护栏 · 匿名多用户画像隔离（**非多租户鉴权，如实口径**）· bench 性能基准（数字见下方区块，由 `api/scripts/bench.py` → `write_evidence.py` 自动渲染） |
| Prompt 审计 | ✅ | `api/app/prompts/*.yaml` 17 份全部版本化（qa 2.7.1 / writer 2.1.0 / judge 2.1.0 / insights 1.3.0 / copilot 1.1.0 / translate 1.1.0 …）；qa_logs.prompt_version；`/audit` 版本分布 |

模块七：[时间感知记忆与研究状态演化](docs/模块七-实现说明.md)

## 技术架构

```mermaid
flowchart LR
  subgraph WEB["Web 前端 · Next.js 14 / React 18 / TypeScript"]
    UI["对话 · 文献库 · 阅读器 · 图谱 · 发现 · Copilot · 记忆 · 健康"]
  end
  subgraph API["API · FastAPI（HTTP + SSE）"]
    RT["api_routes → services"]
    AG["Agent 编排 · LangGraph 状态机<br/>ReAct Function Calling · 15 个工具"]
    RAG["检索 · FTS5 BM25 + Dense → RRF → 分档重排"]
    PAR["解析 · MinerU / Qwen-VL / PyMuPDF → DocIR"]
    VER["校验 · Evidence Pack · L1–L4 · 验证总线"]
    MEM["记忆 · 事件流 / 时间图谱 / 假设 FSM"]
  end
  DB[("SQLite 单文件库 + FTS5")]
  EXT["外部模型与数据源（全部可降级）<br/>LLM · Embedding · Rerank · VLM · arXiv / S2 / OpenAlex / GitHub"]
  WEB -- "HTTP / SSE" --> RT
  RT --> AG
  AG --> RAG
  AG --> VER
  PAR --> DB
  RAG --> DB
  MEM --> DB
  AG -- "OpenAI 兼容 / tools 协议" --> EXT
  PAR -- "MinerU（宿主机增强）/ VLM" --> EXT
```

| 层 | 选型 |
|---|---|
| 前端 | Next.js 14（App Router）· React 18 · TypeScript · AntV G6（图谱）· ECharts + echarts-gl（图表）· pdf.js（PDF 渲染）· KaTeX（公式）· Mermaid；Vitest + Playwright |
| 后端 | Python 3.11+ · FastAPI · Pydantic v2 · LangGraph（Agent 状态机 + SqliteSaver 断点续跑）· PyMuPDF · fastembed（本地 BGE-M3）· networkx · loguru |
| 数据 | SQLite 单文件库（WAL）+ FTS5 全文索引；DocIR 文档中间表示；没有 Redis / Postgres / 独立向量库 |
| 模型与数据源 | LLM 走 OpenAI 兼容端点（火山方舟 doubao / DeepSeek / MiniMax…）· Embedding（API / 本地 BGE-M3 / 纯 BM25）· Rerank 分档 · 扫描件 VLM（Qwen-VL）· MinerU 2.5.4（宿主机增强）· arXiv / Semantic Scholar / OpenAlex / GitHub |
| 部署 | docker compose 两服务（api + web）或 `make api` / `make web` 直跑；Nginx / Caddy 反代 |

更多：[系统架构](docs/tech/01-系统架构.md) · [AI 技术方案](docs/tech/02-AI技术方案.md) · [API 文档](docs/api.md) · [数据库 Schema](docs/tech/03-数据库Schema.md) · [开发指南](docs/tech/05-开发指南.md)

### 核心机制

| 机制 | 说明 |
|---|---|
| **DocIR 统一底座** | PyMuPDF 解析 → blocks(page,bbox 锚点) / 标题树 / 表格 / 图注 / References，六大模块共用 |
| **混合检索** | SQLite FTS5(BM25，CJK bigram 中文可命中) + 可选 Dense(OpenAI 兼容 embeddings) → RRF(k=60) → **按档重排**：默认 `RERANK_MODE=deep` 下普通/默认档跳过重排，仅显式深度思考档走 `RERANK_THINKING_MODEL`；`RERANK_MODE=on` 可全量开（失败静默降级融合排序 + guardrail），表格单独成块支撑数值类问题 |
| **四层防御** | ① 混合检索+按档重排（默认档不重排；深度思考档 Qwen3-Reranker-8B；`RERANK_MODE=on` 时非深度档走 bge 快通道；未配 RERANK_API_KEY/失败降级 RRF 融合排序+guardrail 如实标注） ② Evidence Pack（块级 page/bbox/章节，显式编号 E1..En）③ 强制 `[E#]` 引用生成（无效编号剔除+定向重生成环）④ **Claim-Citation 校验器（标注式，不回写）**：L1 编号存在性 / L2 引文原文覆盖率≥0.85（失败重抽）/ L3 数值·型号逐字比对（未命中标「需核对」）/ L4 语义 judge（LLM 批量判定，no→未验证，失败兜底跳过）；claim 不过不放回重写，只标注状态 |
| **校验总线/证据清单（V1）** | 产物级校验经统一总线落 `artifacts` 表（answer/survey/future_check/community_summary 已接）；manifest 确定性可重放（归一化 SHA256/键排序/无时间戳/E#→chunk_id）；`GET /api/artifacts/{id}/manifest` 导出 `.evidence.json`（前端「导出证据清单」徽标）；final 超集字段 `artifact_id`；开关 `VERIFICATION_MANIFEST`（默认开） |
| **论断图谱（V2）** | 问答 claims 沉淀可查询图（claims/claim_evidence/claim_edges/claim_aliases；确定性 ID、否定句不合并、embedding≥0.90 近似合并走 alias 账本可追溯；规则口径 contradicts/replicates）；`GET /api/claims/{id}` / `/api/claims` / `/api/claims/conflicts` 只读；**不进检索通道**（实体图四次 A/B 不过线教训）；开关 `CLAIMS_GRAPH`（默认开） |
| **充分性与冲突（V3）** | `assess_sufficiency`（planner aspects 覆盖面→SufficiencyReport，单跳恒充分不造假不充分）+ `detect_conflicts`（回答内 claims 数值冲突，复用 V2 规则关系，source=rule 如实标，LLM 语义档未启用）；final 超集 `conflicts`/`sufficiency`；开关 `ANSWER_CONFLICT_DETECT`（默认开）；qa.yaml 2.6.0 规则 3.5（证据间冲突并列双方+各自 [E#]，不得静默取一边，新旧差异不算冲突）；前端「文献不一致 ×n / 充分性 partial」徽标。**冲突规则是保守版**（修复一轮 F1）：两句模板完全相同且恰好一个数值位不同才报——金标上 P 1.0 / R 0.125，换种说法的冲突抓不到 |
| **轨迹评测与自愈（V4）** | 工具选择金标 28 条（`goldset_trace.json` + `verify_trace_goldset.py`）+ `eval_trace.py`（tool P/R/F1、first-tool、无效调用率、恢复率、p50/p95；`--fast` 缓存重放 0 次 LLM）；协议事件补 `failure`/`recover`（超集）；TracePanel 每轮工具统计条。基线 tool F1 0.835；单变量改进后 +0.007，**未达 +0.05 线**（如实记） |
| **独立判卷与校准（V5）** | 校准集重建（论断三档各 20、回答负例先抽满）+ `eval_kappa.py` 防伪（模型预标不再与判卷器自对拍；带 prevalence）+ 风险-覆盖 `eval_risk_coverage.py`；跨家族 κ=0.716（n=59，模型 vs 模型）。**判卷器已于 2026-12-26 激活进门禁**（`docs/acceptance/eval-calibration/activation.json`：κ(判卷,标注) 0.69、95%CI [0.529, 0.839]、人工标注 60 条，满足「κ ≥0.60 且 CI 下界 ≥0.40 且人工标注 ≥20 条」；n=90，其余为模型预标）。激活晚于最近一次封存 full 评测（2026-12-26 15:00），该轮 23/23 gates 不含判卷门禁；激活后的首轮 full 评测待重跑，结果无论过线与否都如实登记。修复三轮（O1）补齐 `/copilot` 写作页前端：`/api/copilot/writing/plan` → 确认提纲并起草 `/draft`（SSE）→ 每节状态徽标（已校验 / 证据不足 / LLM 不可用）与论断覆盖（支持 / 未支持 / 待核对）→ 断点续跑 `/resume` → 导出 MD/HTML |
| **可验证写作（V6）** | 提纲确认制：`writing_plan`（LLM 视角+子问题→证据池去重，status=planned 不起草）→ `POST /writing/{id}/draft`（[E#] 生成→V1 总线 llm_claims/verify_claims→未支持句定向改写 1-2 轮，只动未支持句）→ 跨节重复/冲突只标记不合并；`/resume` 断点续跑（已完成节字节不变+0 次 LLM）；writing_drafts 迁移 status/steps/claims/coverage；旧一次性框架路径原样保留 |
| **多模态证据（V7）** | 表格 cell 级引文修正（剥 `[表格 t…]` 合成前缀——compare_cell_quote 败因口径；quote=原行文本逐字）+ cell_row/cell_col/cell_text 溯源（表头列定位，回退如实标 cell_anchor_fallback）+ L2 按 cell 文本校验 + 读数护栏 `figure_readout_guard`（VLM 读数未经佐证不得进入答案，命中降 needs_check，纯规则零 LLM）；**不做视觉检索**（四次 A/B 不过线教训）。**格子定位实测**（修复一轮 G2，32 条金标）：列对 20、行对 8、行列全对 3——`find_cell` 只区分列不区分行，`cell_row` 不可信 |
| **译文保真（V9）** | `check_fidelity`（数字多重集/否定出现性/实体集合/引用计数/术语覆盖 → warnings+fidelity_ok，纯规则零 LLM ≤20ms/块，引用标记数字排除；**不阻断交付**，format_ok 口径不动）+ `align_sentences`（句级对齐不强行 1:1，多余句落 unmatched）+ `check_term_consistency`（术语覆盖率）；translations 迁移 fidelity_json/fidelity_ok/alignment_json；读侧字段 `fidelity_ok`/`fidelity_warnings`；开关 `TRANSLATION_FIDELITY_CHECK`（默认开）。**实测**（修复一轮 G3）：删/改数字检出 0.92，但正常译文上专名误报 37/50、数值误报 9/50——警告只供「待核对」，不代表译文有错；句级对齐 F1 0.90。修复二轮后自然块误报 0/49、现行真实译文 high 块 5/5 属实。**修复三轮（O2）**阅读器双语右栏 / PDF↔译文右栏 / 悬停浮窗显示「待核对」小标（只在 fidelity_ok=false），导出附保真报告；SSE t_delta 服务端下发时带 fidelity 字段 |
| **记忆冲突（V8）** | `detect_memory_conflicts`（时间线记忆×论文论断确定性冲突：剥引导语后走与 V3 相同的保守规则，M#/E# 定位+时间戳+origin 如实入册；改述同数值结构性不误报）；final 超集 `memory_conflicts` + 徽标「记忆与论文不一致 ×n」；开关 `MEMORY_CONFLICT_DETECT`（**默认开**）；qa.yaml 2.7.0 记忆例外条款追加冲突并列规则——**裁决权在用户，不静默取一边**；LLM 语义档已实现、`MEMORY_CONFLICT_LLM` **默认关**（开启后规则未检出时对候选对多 1 次 LLM 调用，置 1 启用）。合成金标 P 1.0 / R 0.54 |
| **ClaimTrace 四态** | 已验证（绿）/ 需核对（黄：数值或引文待人工核对）/ 未验证（红）/ 缺失声明 absent（诚实负向，不计失败）；`final.anchors` 携带 E#→块级锚点，前端点击弹 PDF 对应页 + bbox 红框高亮 |
| **拒答策略** | 查无依据明确拒答并附「最接近的 3 条证据」；寒暄/范围外拒答；无 LLM 抽取式降级（停用词过滤防噪声命中） |
| **页码口径** | SSE 对外统一 1 基人读页码；DB/DocIR 内部 0 基 |
| **语义去重** | 文件 hash 精确去重 + 标题内容级匹配（官方用例：先 v7 后 v1 触发预警） |
| **后台任务** | 解析走线程队列 + 逐批进度条（建索引 第 k/M 批），541 页超长文档不阻塞请求线程；嵌入同步段实测约 26–46 分钟（2026-12-26 3.2b 1539s；限流高峰 2790s） |
| **透明度中心** | `/api/audit/prompts`：每次 LLM 调用的 token/耗时/guardrail 事件全落库 |

页面：`/` 对话首页（`/chat` 重定向落回此处）· `/library` 文献库（上传 + 进度条 + 去重预警）· `/reader/{id}` DocIR 阅读器（标题树 + 五视图）· `/graph` 引用图谱（时间机 + 动态分析 + 综述 + 研究缝隙）· `/discover` 检索发现 · `/copilot` 写作与可视化 · `/memory` 记忆时间线 · `/diff/{id}` 版本差异 · `/health` 健康中心 · `/audit` 透明度中心 · `/judge` 评审导览。界面规范见 [设计文档](docs/design/01-UI交互设计规范.md)。

### 诚实边界（如实标注，不冒充）

- PDF overlay 导出**保留原表格**（避免破坏版式），表格译文进 MD/HTML 与双语文本视图；
- S2/OpenAlex 无 key 有共享限速：适配器缓存+退避，断网时 `source=cache_offline` 如实回放；
- Future Work 外部核查无证据时标 `open_unverified`（≠确认没人做）；LLM 离线时 `partial` 为**规则初判**（`verdict_source=rule`、confidence 0.4），不当强结论；引用含金量只对能匹配到 references 的引用句计数，未匹配保持中性态（不硬猜）；正文引用四种样式（数字/分组/字母键/author-year），字母键只映射 raw 开头带键的条目；
- Copilot 「3D 雷达」为 **ECharts 2D radar + 前端 3D 透视层叠**（ECharts 无原生 radar3D，UI/文档如实标注）；真 3D 数据用 scatter3d；
- LLM 不可用时：综述出图谱客观数据骨架、写作节标「待补：证据不足」、图注回退确定性模板、拓扑图走规则降级——均不冒充生成；
- 限流/隔离是**单机单进程匿名多用户画像**口径（X-User-Id 分桶），非多租户鉴权/分布式治理；
- 中文查询→英文语料的检索依赖 Dense 多语向量桥接（BM25 无法跨语言）——embedding 配额限速时如实降级（Round4 实测记录于 docs/acceptance/round4-20261110/）。
- **已知边界**：双语同步指示线（§6.2）、统一 Tooltip（§8.1）、快捷键 cheatsheet（§8.3）为可选项未实施；节点标签 canvas 文本不可 DOM 断言（⑬ 由视觉截图人工核）

## 快速开始（安装运行指南）

环境要求：Python ≥ 3.11 + [uv](https://docs.astral.sh/uv/)、Node.js ≥ 20 + pnpm；可选 MinerU 2.5.4（独立环境，高精度解析增强）与 Docker。**没有任何 API Key 也能运行**（抽取式降级闭环：BM25 检索 + 无 LLM 的降级回答，检索管线不变）。逐步说明见[开发指南](docs/tech/05-开发指南.md)。

```bash
git clone https://github.com/x2789279228-droid/AI-for-Science.git scholar-agent && cd scholar-agent
make install          # api: uv sync · web: pnpm install（含 sickle / bibtexparser 可选依赖）
cp .env.example .env  # 填 LLM / Embedding key（密钥绝不入仓库；不填也能跑）
make api              # 终端 1：API http://localhost:8100（启动即挂 arXiv 追踪 worker，间隔 TRACKING_INTERVAL_S）
make web              # 终端 2：前端 http://localhost:3005（:3000 留给 docker；本机如占用可改）
```

就绪验证：`curl http://localhost:8100/api/health`（含 LLM 连通性真实 ping）→ 浏览器打开 `http://localhost:3005` → `make smoke`（真 HTTP 冒烟：health → 上传 → 解析 → SSE 溯源 → 翻译 → 图谱）。
演示语料：`make demo-data DEMO_DATA_ZIP=<本地 zip>`（`data-real/` 与 `downloads/` 不入 git；交付包离线导入，自动校 sha256）。
Docker 一键：`cp .env.example .env && docker compose up --build` → `http://localhost:3000`（API 健康检查通过后 web 才启动）。云上端口、公网反代与故障排查见[部署文档](docs/ops/01-部署文档.md)与[运维手册](docs/ops/02-运维手册.md)。

### 配置（模型端点与代理）

环境变量全表见[环境变量清单](docs/ops/03-环境变量清单.md)；键位与注释见 [`.env.example`](.env.example)。

**本机开着代理时**（环境变量 `HTTP_PROXY` / `HTTPS_PROXY`，例如 `127.0.0.1:7890`）：LLM、重排、Embedding
的域名必须走直连，否则 TLS 握手会被代理直接断开——表现为重排降级（护栏 `rerank_degraded`）、超时、
`llm_call_failed`，评测整轮作废。把 provider 域名加进 `NO_PROXY`（逗号分隔，可写域名后缀）：

```bash
NO_PROXY=localhost,127.0.0.1,::1,.siliconflow.cn,.dashscope.aliyuncs.com,.aliyuncs.com,.volces.com,.deepseek.com
```

Windows 设成用户级：`[Environment]::SetEnvironmentVariable('NO_PROXY', '<上面这串>', 'User')`，改完要重启
终端 / IDE 才对新进程生效。改完跑一次 R0 连通性冒烟确认（直连探测 LLM 与重排端点 + 3 道单跳题真跑）：

```bash
cd api && python scripts/eval_r0_smoke.py --out ../docs/acceptance/<round>/r0
```

当前接入：**火山方舟 Agent Plan**——LLM `doubao-seed-2.1-lite` 与 Embedding
`doubao-embedding-vision` 走订阅专属 OpenAI 兼容面 `/api/plan/v3`（model 直填模型名，
无需 ep 接入点；QA 关闭思考模式提速）。也支持 DeepSeek/MiniMax/任意 OpenAI 兼容端点，
`.env` 换三项即可。Embedding 向量在**索引时**计算落库（方舟单批限 10，代码按 8 分批+退避），
查询时零重算；无 key 时 `EMBEDDING_BACKEND=local` 走 fastembed 本地 BGE-M3，
或纯 BM25 单路降级，检索管线不变。

**Agent 工具调用**：模型经 OpenAI `tools` 协议自主选工具（`SCHOLAR_TOOL_CALLING=auto` 默认，端点不支持 tools 时自动回退 legacy JSON）；外部工具 `arxiv_search` / `github_repro` 默认开放，置 `SCHOLAR_REACT_EXTERNAL=0` 关闭（外部 API 时延与可用性不可控）；`/discover` 页「查复现风险」走 REST，不受此开关影响。

### 一键演示与验收

> `data-real/` 与 `downloads/` 不入 git；全新克隆先取演示数据：`make demo-data DEMO_DATA_ZIP=<本地 zip>`
> （交付包离线导入，自动校 sha256；当前未发布公开 GitHub Release）；
> 缺失时 `make demo` 会非 0 退出并打印指引（不再静默空库启动）。

```bash
make demo-data DEMO_DATA_ZIP=<本地 zip>  # 交付包离线导入 → data-real/ + downloads/（若已发布 Release 也可不带 DEMO_DATA_ZIP）
make demo             # docker compose 起全栈（api 健康检查通过后 web 才启动）
make cases            # 官方 3 用例断言式验收（进程内，无需起服务）
make smoke            # 真 HTTP 冒烟（需栈已起）：health→上传→解析→SSE 溯源→翻译→图谱
make test             # 全量门禁：api ruff+pytest · web tsc+lint+build
```

### 部署（两档）

- **局域网演示档**：评委机同网段直连 `http://<演示机IP>:3000`（http 即可）。
- **线上演示档**：Nginx 反代（`deploy/nginx.conf`，**SSE 必须关缓冲**——
  `proxy_buffering off` 三件套已标红）或 Caddy 自动 HTTPS（`deploy/Caddyfile`）。
- **定时备份**：`scripts/backup.ps1`（data/ + checkpoints → `backup-{date}/`，保留 7 份；
  schtasks 注册命令见脚本头注释）。
- **容器口径**：api 镜像不含 MinerU（torch 过重）——`MINERU_ENABLED=off` 时解析路由自动走
  PyMuPDF 兜底 + 扫描件 VLM 通道，闭环不中断；MinerU 为宿主机增强通道（`MINERU_CMD` 指向
  宿主机 venv）。

### 工程规范

- **密钥安全**：全部走环境变量（`.env` 不入仓库，`.gitignore` 已封）；`.env.example` 为键位清单；
  `pre-commit install` 后每次提交跑 **gitleaks**（配置 `.gitleaks.toml`）+ ruff。
- **结构化日志**：loguru 双 sink——控制台彩色 + `data/logs/app.log`（JSON 序列化，10MB×5 轮转）；
  uvicorn/fastapi 标准日志统一接管；每次 LLM 调用另落 `qa_logs` 审计（含 prompt 版本号，
  透明度中心 `/audit` 页可看版本分布）。
- **Trace 回放**：每次问答事件流落盘，`GET /api/qa/{trace_id}` 可完整回放（断点续跑并入）。

## 验证与测试

| 命令 | 作用 |
|---|---|
| `make verify` | 一键验证：后端 ruff + pytest、前端 tsc（`-Full` 加 build） |
| `make test-fast` | 后端并行 pytest 全量（免 xdist，多进程切片） |
| `make test` | 全量门禁：后端 ruff + pytest、前端 tsc + lint + vitest + build + 双主题对比度 |
| `make cov` | 后端覆盖率报告与总量门槛 |
| `make cases` | 官方 3 用例断言式验收（去重 / 扫描件 / 超长书；进程内，无需起服务） |
| `make gates-local` | 本机全套门禁 + 引擎密闭自证 + 官方用例 |
| `make e2e` | Playwright UI 验收（自起 api:8100 + web:3005） |
| `make eval-fast` | 检索档金标评测（不调 LLM） |

测试是**密闭**的：不需要任何密钥，HTTP / DNS 默认拦截（回环放行，需联网的用例显式 `@pytest.mark.allow_network`），CI 无 secrets。测试条数、覆盖率与门禁结果**不手写**——下面的区块由 `api/scripts/write_evidence.py` 从日志渲染，同一份快照也是 `/judge`、`/health` 页面的数据源。

证据的时点要说清楚：门禁证据封存于 2026-12-27 09:28:04（当时 HEAD 为 `534dfaf7`、工作区含未提交改动，这些改动其后全部入库）；封存之后入库的三个提交（`9fb25874` / `f4d7feae` / `d8495bdc`）各自有干净检出的完整验证记录（[`docs/acceptance/inflight-20261227/`](docs/acceptance/inflight-20261227/)，未重跑 e2e / 金标评测 / 官方用例）。最新一轮的测试结论见[测试报告](docs/testing/03-测试报告/测试报告-2026-12-27-夜间补测与阶段4终验.md)；判卷器激活后的首轮金标 full 评测尚未执行（见[评测口径](docs/acceptance/eval-spec.md) §3）。

- **门禁（自动生成，详见 `docs/acceptance/latest-verify/`）**：下列数字由 `api/scripts/write_evidence.py` 渲染（含 TOC 跨页/分组引用/大纲错误态/TextLayer scale/图谱含金量 chip 五条新回归；全部离线可跑，无 LLM 依赖）

<!-- EVIDENCE:BEGIN gates_recent -->
ruff 0 error · tsc 绿 · build 绿 · pytest **2670 passed** · vitest **1181/1181** · Playwright e2e **73 条**（pytest 2026-12-27 09:12 · vitest 2026-12-27 08:49 · e2e 2026-12-27 08:59，详见 `docs/acceptance/latest-verify/`）（生成时工作区有未提交改动）
<!-- EVIDENCE:END gates_recent -->

> 页面上所有测试/评测/语料数字不再手写：先跑门禁把日志落到 `docs/acceptance/latest-verify/`，
> 再执行 `cd api && uv run python scripts/write_evidence.py` 生成
> `web/lib/evidence.ts`（`/judge`、`/health` 直接 import）与
> `docs/acceptance/latest-verify/summary.md`。当前快照：见该 summary。

### 测试命令与数字来源


```bash
# EVIDENCE:BEGIN test_numbers
cd api && uv run pytest -q          # 后端全量：单元 + API + 进程内 E2E（2674 用例；HTTP/DNS 默认拦截，回环放行，需联网显式 `@pytest.mark.allow_network`）
cd web && pnpm test:unit            # 前端单测（vitest，1181 条）
cd web && pnpm e2e                  # Playwright UI 验收 73 条
# 抗幻觉金标评测（需真实 LLM）：scripts/eval_gold.py --profile full --out ../docs/acceptance/<round>/
#   门禁 v2（口径见 docs/acceptance/eval-spec.md）——最新 round full-auto：23/23 gates（profile full）
#   基线冻结：docs/acceptance/eval-baseline/baseline.json（2026-12-13）
#   κ 校准：判卷 vs 标注 0.69 / 管线 vs 标注 0.5（n=90，人工（60/90，其余模型预标）；判卷器激活判据见 eval-spec.md §3）
EVIDENCE:END test_numbers
cd web && pnpm test:unit            # vitest（lib/features/components 的 __tests__，jsdom 环境）：
                                    #   纯函数（流式累积/时间机统计/SSE 解析/API 面/存储降级）+ 组件与 hook
# e2e 用例明细：双语滚动同步 / [n]→References / CSV 出图+图注 / 多源搜索 / G6 /
#   PDF↔译文 bbox 双向（⑦反向）/ discover 含金量可逆过滤 / 滚动同步中线块锚定量化 /
#   拓扑四格式渲染 / 首页工作台 / Chat 空态演示卡 / 图谱舞台 / 评审导览 / 健康中心 /
#   标题树跨页定位 / [n,m] 分组引用 / 大纲失败重试 / TextLayer scale / 图谱含金量 chip
# 一键验收：python scripts/accept_round.py --round round4-<date>（quick 门禁 + 全套真实证据链）
# 数据快照：scripts/fetch_corpus.py --snapshot（19 篇 arXiv + UDL = 20 篇同领域语料固化 data-real；
#   官方去重演示口径：快照只含 v7，上传 v1 即触发语义去重预警；2026-11-15 重固化：chunks 向量 100% 覆盖）
# dense 向量回填：scripts/backfill_embeddings.py（幂等，只补 vec IS NULL；入库时 embedding 失败的
#   论文 dense 通道会静默缺席——中文检索劣化的隐形根因，健康页 dense_vec_coverage 可监控）
```

> 当前测试条数与门禁结果以 `docs/acceptance/latest-verify/summary.md`（`write_evidence.py` 脚本渲染，不手写）为准。

### 演示语料（`data-real` 快照 20 篇，references 健康）

基线六篇：Attention(40) · BERT(56) · **GPT-3(118)** · PreLN(101) · ScalingLaws(43) · UDL(**991**，541 页 MinerU 全书重解析+跑页头簇首定位)；
Round4 扩充十四篇 transformer 家族：RoBERTa · ALBERT · ELECTRA · XLNet · BART · Longformer ·
BigBird · Reformer · DeBERTa · ViT · LoRA · FlashAttention · Megatron-LM · T5。
边界如实：Reformer(24)/BART(34) 条 refs（解析层块内无边界标记，BART 待重解析）、ELECTRA anomaly 11/59、UDL anomaly 41/991=4%。
勘误：2001.08361 是 Kaplan 缩放律（旧脚本误标 "GPT2"）；UDL 旧基线 "245/59 条" 为序言散文假阳性（round6 已全书重解析为 991 条真书目，41 条 anomaly 如实保留）；GPT 系原文以 GPT-3 论文代表
（GPT-2 原文无 arXiv 版，OpenAI 技术报告 PDF 不在 arXiv 通道——如实注明）。

测试文档：[测试文档中心](docs/testing/README.md)（测试计划 · TC-01~14 用例库 · 按轮次的测试报告 · 缺陷与登记事项 · 评分点追溯矩阵）。

## 证据区块（自动生成，勿手改）

以下三个区块由 `api/scripts/write_evidence.py` 渲染：性能基准（`api/scripts/bench.py`）、检索重排的 A/B 结论、时序金标门禁。采纳规则写在这些区块旁边——不过线就保持默认。

<!-- EVIDENCE:BEGIN bench -->
- 建图（24 篇全库）：**12.5s**（nodes=24，edges=81）
- 100k CSV：parse **0.69s** / serialize 0.54s（json_valid=True）
- 10 并发问答（LLM off）：p50 **1280.0ms** / p95 **1320.0ms** / errors=0
- PDF overlay：跳过（该论文无缓存译文（先翻 2-3 页再跑；如实跳过））
<!-- EVIDENCE:END bench -->

检索层小改（2026-11-29，方案见 `docs/检索层小改-方案.md`）：dense 向量矩阵按论文
TTL 缓存（零行为变化，重索引 bump 版本即失效）；重排 A/B 工具 `api/scripts/eval_rerank_ab.py`
把重排变成可度量环节（55 题金标池 × 模型/前缀/截断矩阵 + RRF k/dense 权重/概览块降权扫描，
候选深度 `--depth` 默认 10 对齐生产每步深度）。A/B 实测（收尾轮由代码重跑生成
`docs/acceptance/retr-20261130-r3/rerank_ab.json`，同深度同候选配对统计；与 r2 记录数字一致）：

<!-- EVIDENCE:BEGIN rerank_ab -->
- `rerank_doc_context=None`：MRR +0.003、配对 5/4/46 p=1.0 → 采纳=False（最优候选 rerank::rerank::ctx=on::chars=1200 MRR +0.003 低于 0.03 有效性门槛，配对 差异不显著（p ≥ 0.05），保持默认）
- `rerank_doc_chars=600`：证据 MRR 0.719、无配对统计 → 采纳=False（）
- `summary_rrf_weight=0.25`：MRR +0.012、配对 2/0/53 p=0.5 → 采纳=False（最优档 sw=0.25 MRR +0.012 低于 0.03 有效性门槛，配对 差异不显著（p ≥ 0.05），保持默认）
- 重排型号探测：rerank-pro=unavailable；现重排 vs 不重排对照配对 5/6/44 p=1.0、RR 差均值 -0.002（95% CI [-0.071, 0.0662]）——差异未证实，维持现配置
（采纳门槛：同模型/同融合基线下 MRR@5 绝对提升 ≥ 0.03、Recall@5 与严格@5 不降、且对基线配置的配对符号检验显著（p < 0.05）才打开；前缀与截断分开比较、取最优 MRR 档（评审 F2.3/F2.4）；否则保持默认（方案 §三.3「A/B 证明有效才打开」））
<!-- EVIDENCE:END rerank_ab -->

2026-12-24 同池配对 A/B 复测（n=86，bge 快通道）：不重排 recall@5 0.849 / MRR 0.689，
重排 0.802 / 0.671——bge 快通道对不重排为负，故默认档 `RERANK_MODE=deep` 只在显式深度思考档
调用 `RERANK_THINKING_MODEL`（详见 `docs/acceptance/perf-closeout-20261224/SUMMARY.md`）。
可调开关与判定口径见 `.env.example` 注释。

<!-- EVIDENCE:BEGIN temporal_gates -->
`temporal_window_pipeline_acc==1.0`、`temporal_negative_no_window==1.0`、`temporal_in_window_evidence_ratio>=0.8`（含 `SCHOLAR_DISABLE_TIME_WINDOW=1` 改动前基线对照）
<!-- EVIDENCE:END temporal_gates -->
（时序金标三门禁：时间窗问答；背景与设计见 [开发历程](docs/开发历程.md)「时序生态」）

## 文档导航

文档按「产品与需求 → 设计 → 技术 → 测试 → 运维与交付」组织，总索引见 [docs/README.md](docs/README.md)。

| 类别 | 文档 | 回答什么问题 |
|---|---|---|
| 竞赛提交件 | [作品介绍](docs/作品介绍.md) · [国赛技术文档 PDF](docs/competition/Meridian-技术文档.pdf) · [开发历程](docs/开发历程.md) | 这是什么、亮点是什么、怎么一路做出来的 |
| 产品与需求 | [BRD / MRD](docs/product/01-BRD-MRD-商业与市场需求.md) · [PRD](docs/product/02-PRD-产品需求文档.md)（含需求追溯矩阵） · [路线图](docs/product/03-项目路线图.md) | 做什么、为什么做、做到什么程度、怎么验收 |
| 设计 | [DESIGN.md](docs/design/DESIGN.md)（设计令牌源文件） · [UI 交互设计规范](docs/design/01-UI交互设计规范.md) · [关键页面与交互流程](docs/design/02-关键页面与交互流程.md) · [组件文档](docs/design/03-组件文档.md) · [设计令牌](docs/design-tokens.md) | 长什么样、怎么用、令牌与组件规格 |
| 技术 | [系统架构](docs/tech/01-系统架构.md) · [AI 技术方案](docs/tech/02-AI技术方案.md) · [API 文档](docs/api.md) · [数据库 Schema](docs/tech/03-数据库Schema.md) · [开发指南](docs/tech/05-开发指南.md) · [Agent 图](docs/agent-graph.md) | 怎么实现、系统如何运转 |
| 测试 | [测试文档中心](docs/testing/README.md) · [测试计划](docs/testing/01-测试计划.md) · [用例库 TC-01~14](docs/testing/02-测试用例/) · [测试报告](docs/testing/03-测试报告/) · [缺陷与登记事项](docs/testing/03-缺陷与登记事项.md) · [自动生成的门禁快照](docs/acceptance/latest-verify/summary.md) | 测什么、怎么测、结果如何、还欠什么 |
| 运维与交付 | [部署文档](docs/ops/01-部署文档.md) · [运维手册](docs/ops/02-运维手册.md) · [环境变量清单](docs/ops/03-环境变量清单.md) · [用户操作手册](docs/ops/04-用户操作手册.md) · [升级与回滚](docs/ops/05-升级与回滚方案.md) | 怎么部署、怎么运维、怎么升级回滚、怎么用 |
| 专题口径 | [模块七实现说明](docs/模块七-实现说明.md) · [译文缓存新鲜度](docs/译文缓存新鲜度.md) · [阅读器行内公式链路](docs/阅读器-行内公式链路.md) · [如何运行](docs/如何运行.md) · [演示脚本](docs/演示脚本-纵向拓展.md) · [评测口径](docs/acceptance/eval-spec.md) | 某个具体机制怎么界定 |

## AI 协同开发说明

本作品为个人参赛。参赛者主导架构设计、技术选型、需求拆解、代码评审与验收门禁，提交与合并均在参赛者授权下进行；实现过程中使用 AI 编码助手（代码补全、测试补充、缺陷修复、文档撰写）。所有 AI 产出与人工产出走同一道门禁（pytest、vitest、e2e、ruff、tsc、gitleaks、诚实评测），未过门禁的产出不进入主干——例如 2026-12-26 / 27 的测试补充由「AI 主指挥 + 多个 AI 子 agent」协作完成，逐项复核后才提交。Prompt 全部版本化（`api/app/prompts/*.yaml`），调优以评测为准；策略与迭代例见 [AI 技术方案](docs/tech/02-AI技术方案.md)。

## 开发历程与 Git 记录

2026-11-07 首次提交，`main` 分支持续提交至今（300+ 次，`git log` 可查）。阶段、里程碑与每阶段的证据目录见 [开发历程](docs/开发历程.md)：

| 阶段 | 时间 | 做了什么 |
|---|---|---|
| 启动与主线打通 | 11-07 ~ 11-10 | DocIR 解析、混合检索、溯源问答（SSE）、语义去重、审计日志；六模块补齐；Round4 横切生产化（限流 / 指标 / 上传护栏） |
| 检索与评测体系 | 11-11 ~ 11-15 | 前端 v1；金标评测与 judge 校准；dense 回填；健康中心 |
| 前端重构与时序生态 | 11-21 ~ 12-05 | 记忆消融 A/B；子午星图 v2；时间窗检索；深挖工程；对话优先 v3；月面 v5 设计系统 |
| 评测 v2 与工程化 | 12-12 ~ 12-21 | 评测口径 v2 与基线；分级索引；图谱动态化；四通道检索与 GraphRAG；重排分档；CI 全分支门禁 |
| 纵向拓展与收口 | 12-22 ~ 12-27 | 验证总线 / 论断图谱 / 可验证写作 / 多模态证据 / 译文保真 / 记忆冲突；性能收口；评审整改修复轮；夜间补测与阶段 4 收口 |

## 团队信息

**谢仁帆**（个人参赛 · B 组 · 参赛编号 2131172）

- 所属院校：湖南科技大学 · 信息安全专业 · 本科 2024 级
- 联系电话：13026852707
- 联系邮箱：2789279228@qq.com
- 指导老师：文吉刚（初赛 / 省赛 / 国赛）

## License 与致谢

- 本项目基于 [MIT License](LICENSE) 开源。
- 感谢以下开源项目与云服务生态：MinerU（PDF 解析）、fastembed / BGE-M3（本地向量）、
  networkx（图谱算法）、AntV G6 / ECharts（可视化）、FastAPI、Next.js，
  以及火山方舟（doubao 系列模型与 Embedding 服务）。
