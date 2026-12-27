# Meridian — 科研助手 Agent

> 传智杯「AI 大模型创新应用挑战赛」参赛作品 —— PDF 深度解析 + 抗幻觉溯源问答 + 中英联动阅读 + arXiv 检索推荐 + 引用图谱挖掘 + 学术写作 Copilot，六大模块共用一套 **DocIR** 数据底座；v2 新增 **模块七「时间感知记忆与研究状态演化」**（记忆事件流 / 时间知识图谱 / 假设 FSM 三层分离，详见 [docs/模块七-实现说明.md](docs/模块七-实现说明.md)）。

## 项目结构

```
scholar-agent/
├─ api/    # FastAPI 后端：DocIR 解析管道 / 混合检索 / 溯源问答 / 后台任务
├─ web/    # Next.js 前端：文献库 / PDF阅读 / 溯源对话 / 图谱 / 写作
├─ docs/   # 技术文档与 Prompt 审计导出
└─ .env.example
```

## 快速开始

### 后端（FastAPI + uv）

```bash
cd api
uv sync                      # 安装依赖
uv run uvicorn app.main:app --reload --port 8100
```

- 健康检查：`GET http://localhost:8100/api/health`（LLM 连通性真实 ping 检测）
- 完整 API：见 [docs/api.md](docs/api.md)（上传 / 任务进度 / DocIR / SSE 溯源问答 / 审计）

### 前端（Next.js）

```bash
cd web
pnpm install
pnpm build && pnpm start     # http://localhost:3000
```

页面（v3 对话优先）：`/` 对话首页（Kimi 式 hero + 溯源问答，`/chat` 308 落回此处） ·
`/library` 文献库（上传+进度条+去重预警） · `/reader/{id}` DocIR 阅读器（标题树+结构块） ·
`/graph` 引用图谱（时间机+动态分析+综述+研究缝隙） · `/discover` 检索发现 · 更多模块见侧栏「更多」组

### 配置

```bash
cp .env.example .env         # 填入密钥（密钥绝不入仓库）
```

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

检索层小改（2026-11-29，方案见 `docs/检索层小改-方案.md`）：dense 向量矩阵按论文
TTL 缓存（零行为变化，重索引 bump 版本即失效）；重排 A/B 工具 `scripts/eval_rerank_ab.py`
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

## 当前模块状态（模块三~六已按赛题要求补齐；下列 ✅ = 端到端可用且带自动化测试）

| 模块 | 状态 | 说明 |
|---|---|---|
| 一 PDF 解析 | ✅ | **解析路由**：probe→native(MinerU 2.5.4)/scanned(Qwen-VL 逐页)/gray(逐页 VLM 救援)/long(50 页/批流式解析 + 分级索引：前 120 页同步建索引 + 全书目录层，后段 index_tail 后台续建至全书；**方舟嵌入同步段实测约 26–46 分钟（2026-12-26 3.2b UDL 真素材 1539s≈26 分钟，限流高峰曾 2790s≈46 分钟；官方用例总耗时 2762s），界面逐批进度「建索引 k/M 批」可见**，见 `docs/acceptance/vfix-round5-20261226/`）；失败→PyMuPDF 兜底；公式 LaTeX→KaTeX；**References 三通道切分**（行内 [n] / 字母键 [ABC+18] / author-year 作者头 + 标题粘连兜底，Appendix 边界截断；authors/year/venue/title_norm 富字段落库）——BERT 56 / PreLN 101 / **GPT-3 118** / ScalingLaws 43 / **UDL 991** 条（round6 重解析；断行碎片/41 anomaly 如实标注），零脏巨块；`ref_count_consistency` 质量探针 |
| 二 溯源问答 | ✅ | BM25(中文 bigram)+可选 Dense→RRF→按档重排（默认档跳过；深度思考档走 Qwen3-Reranker-8B；`RERANK_MODE=on` 全量开）；Evidence Pack `[E#]`；L1-L4 Claim-Citation 校验（标注式，不回写）；ClaimTrace 四态；引用点击跳 PDF bbox；SSE 流式 |
| 三 阅读与双向翻译 | ✅ | 五视图（PDF/文本/双语对照/原版对照/**PDF↔译文联动**）；**[n]↔References 双向无损跳转**（含跨页回退）；**PDF 连续滚动（当前页 ±1 渲染 + 占位撑高）**；滚动翻页同步右栏译文；右栏可翻页定位左栏；双语 IntersectionObserver 防回环同步（页内块级）；**双向翻译**：英→中 + 中→英学术体（target_lang/mode，复合缓存键 `zh\|academic`，legacy 缓存兼容命中）；划词/悬停（可开悬停即译）/整篇（含表格+图注）翻译；**导出**：MD/HTML（对照/单栏）+ **PDF 原位替换 overlay**（redaction 保图保矢量、公式不动、溢出进补遗页）+ 双语交替版；术语表 CRUD+导入导出 |
| 四 检索追踪推荐 | ✅ | **多源检索**（arXiv Atom + Semantic Scholar + OpenAlex，DOI→arXiv→title_norm 三索引去重）；**参考文献列表下钻**（BibTeX/RIS/纯文本→S2 batch 补全，未解析如实标注）；**引用含金量**（实质/背景/凑数；正文引用支持数字 `[n]`、分组 `[n, m]`、字母键 `[ABC+18]`、author-year 四种样式；默认自动剔除凑数、可逆；附 `coverage` 口径）→ References 面板可逆过滤；**arXiv 追踪**（Sickle OAI-PMH 主通道+Atom 回退、订阅表、后台 worker、last_run 水位线续跑、库内已知标记）；**个性化推荐**（本地库画像打分 local/recency/citation/github/keyword 五分量+可解释理由，👍👇 反馈重加权，X-User-Id 多用户隔离）；`/discover` 四区 UI |
| 五 图谱与综述 | ✅ | Louvain 社区+PageRank+介数（networkx 介数 + scipy 缺失时纯 Python PageRank 回退，backend 如实标注）+基石🪨/边缘衍生🌿+含金量加权边；G6 交互图谱（画布下「动态分析」卡：社区演化 / 研究谱系 / 主题爆发，点主线画布高亮）+ **批量选择 5–20 篇** + PNG/JSON 导出；**整批领域综述**（五节结构：背景/时间线/方法族/基石边缘/开放问题，每节 [E#]+ClaimTrace，survey_reports 缓存）；**Future Work 外部核查**（尾章 heading 抽取→CJK 语义去重→S2/OpenAlex/arXiv 三源证据→solved/partial/open/**open_unverified** 诚实态+置信度+证据链；LLM 离线时规则初判标 `verdict_source=rule`）；/ideas 两栏 |
| 六 写作与可视化 Copilot | ✅ | `/copilot` 四 Tab：**① 无幻觉论文框架**（固定章节 Abstract→…→References；References 白名单=选中论文 references+库内条目按篇配额（每篇≤20/总≤60，每篇保底 5），正文 [R#] 白名单外自动剔除；used<3 时一次补引重试，仍不足如实 `refs_underused`；导出只列被引条目，未引用单列不编号；guardrails 审计）**② CSV 可视化**（≤5MB/10 万行护栏+编码嗅探+公式注入清洗+按行预算截断防烂 JSON；table/line/bar/radar（多维，轴语义修正）/radar3d（3D 透视层叠，如实标注 ECharts 无原生 radar3D）/scatter3d 真 3D 散点；bar 类别>60 时 Top60+其他聚合且图注仍用全量统计；Figure Caption 数字全部可回溯数据集，LLM 润色数字越界自动回退模板）**③ 中→英学术翻译**（复用模块三管线）**④ 拓扑图脚本**（LLM 只产 DiagramSpec→确定性渲染 Mermaid/Graphviz DOT/TikZ + matplotlib sandbox PNG；LLM 不可用时规则图降级 `guardrail=diagram_rule_fallback`；幽灵边剔除+语法校验） |
| 翻译底座 | ✅ | 占位符保护（公式/代码/[n]）+术语表优先+缓存续译+2 并发限流；SSE；导出审计 translation_exports |
| 横切生产化（Round4） | ✅ | 重端点 POST 令牌桶限流（30/min/匿名用户，429+Retry-After）· X-Request-Id · `GET /api/metrics`（请求/LLM 聚合/进程资源）· 上传 %PDF- 魔数护栏 · 匿名多用户画像隔离（**非多租户鉴权，如实口径**）· bench 性能基准（数字见下方区块，由 `scripts/bench.py` → `write_evidence.py` 自动渲染） |
| Prompt 审计 | ✅ | `app/prompts/*.yaml` 版本化（translate 1.1.0 / insights 1.1.0 / copilot 1.0.0 新增）；qa_logs.prompt_version；`/audit` 版本分布 |

<!-- EVIDENCE:BEGIN bench -->
- 建图（24 篇全库）：**12.5s**（nodes=24，edges=81）
- 100k CSV：parse **0.69s** / serialize 0.54s（json_valid=True）
- 10 并发问答（LLM off）：p50 **1280.0ms** / p95 **1320.0ms** / errors=0
- PDF overlay：跳过（该论文无缓存译文（先翻 2-3 页再跑；如实跳过））
<!-- EVIDENCE:END bench -->

### 诚实边界（如实标注，不冒充）

- PDF overlay 导出**保留原表格**（避免破坏版式），表格译文进 MD/HTML 与双语文本视图；
- S2/OpenAlex 无 key 有共享限速：适配器缓存+退避，断网时 `source=cache_offline` 如实回放；
- Future Work 外部核查无证据时标 `open_unverified`（≠确认没人做）；LLM 离线时 `partial` 为**规则初判**（`verdict_source=rule`、confidence 0.4），不当强结论；引用含金量只对能匹配到 references 的引用句计数，未匹配保持中性态（不硬猜）；正文引用四种样式（数字/分组/字母键/author-year），字母键只映射 raw 开头带键的条目；
- Copilot 「3D 雷达」为 **ECharts 2D radar + 前端 3D 透视层叠**（ECharts 无原生 radar3D，UI/文档如实标注）；真 3D 数据用 scatter3d；
- LLM 不可用时：综述出图谱客观数据骨架、写作节标「待补：证据不足」、图注回退确定性模板、拓扑图走规则降级——均不冒充生成；
- 限流/隔离是**单机单进程匿名多用户画像**口径（X-User-Id 分桶），非多租户鉴权/分布式治理；
- 中文查询→英文语料的检索依赖 Dense 多语向量桥接（BM25 无法跨语言）——embedding 配额限速时如实降级（Round4 实测记录于 docs/acceptance/round4-20261110/）。

## 核心机制（对应参赛方案评分点）

| 机制 | 说明 |
|---|---|
| **DocIR 统一底座** | PyMuPDF 解析 → blocks(page,bbox 锚点) / 标题树 / 表格 / 图注 / References，六大模块共用 |
| **混合检索** | SQLite FTS5(BM25，CJK bigram 中文可命中) + 可选 Dense(OpenAI 兼容 embeddings) → RRF(k=60) → **按档重排**：默认 `RERANK_MODE=deep` 下普通/默认档跳过重排，仅显式深度思考档走 `RERANK_THINKING_MODEL`；`RERANK_MODE=on` 可全量开（失败静默降级融合排序 + guardrail），表格单独成块支撑数值类问题 |
| **四层防御** | ① 混合检索+按档重排（默认档不重排；深度思考档 Qwen3-Reranker-8B；`RERANK_MODE=on` 时非深度档走 bge 快通道；未配 RERANK_API_KEY/失败降级 RRF 融合排序+guardrail 如实标注） ② Evidence Pack（块级 page/bbox/章节，显式编号 E1..En）③ 强制 `[E#]` 引用生成（无效编号剔除+定向重生成环）④ **Claim-Citation 校验器（标注式，不回写）**：L1 编号存在性 / L2 引文原文覆盖率≥0.85（失败重抽）/ L3 数值·型号逐字比对（未命中标「需核对」）/ L4 语义 judge（LLM 批量判定，no→未验证，失败兜底跳过）；claim 不过不放回重写，只标注状态 |
| **校验总线/证据清单（V1）** | 产物级校验经统一总线落 `artifacts` 表（answer/survey/future_check/community_summary 已接）；manifest 确定性可重放（归一化 SHA256/键排序/无时间戳/E#→chunk_id）；`GET /api/artifacts/{id}/manifest` 导出 `.evidence.json`（前端「导出证据清单」徽标）；final 超集字段 `artifact_id`；开关 `VERIFICATION_MANIFEST`（默认开） |
| **论断图谱（V2）** | 问答 claims 沉淀可查询图（claims/claim_evidence/claim_edges/claim_aliases；确定性 ID、否定句不合并、embedding≥0.90 近似合并走 alias 账本可追溯；规则口径 contradicts/replicates）；`GET /api/claims/{id}` / `/api/claims` / `/api/claims/conflicts` 只读；**不进检索通道**（实体图四次 A/B 不过线教训）；开关 `CLAIMS_GRAPH`（默认开） |
| **充分性与冲突（V3）** | `assess_sufficiency`（planner aspects 覆盖面→SufficiencyReport，单跳恒充分不造假不充分）+ `detect_conflicts`（回答内 claims 数值冲突，复用 V2 规则关系，source=rule 如实标，LLM 语义档未启用）；final 超集 `conflicts`/`sufficiency`；开关 `ANSWER_CONFLICT_DETECT`（默认开）；qa.yaml 2.6.0 规则 3.5（证据间冲突并列双方+各自 [E#]，不得静默取一边，新旧差异不算冲突）；前端「文献不一致 ×n / 充分性 partial」徽标。**冲突规则是保守版**（修复一轮 F1）：两句模板完全相同且恰好一个数值位不同才报——金标上 P 1.0 / R 0.125，换种说法的冲突抓不到 |
| **轨迹评测与自愈（V4）** | 工具选择金标 28 条（`goldset_trace.json` + `verify_trace_goldset.py`）+ `eval_trace.py`（tool P/R/F1、first-tool、无效调用率、恢复率、p50/p95；`--fast` 缓存重放 0 次 LLM）；协议事件补 `failure`/`recover`（超集）；TracePanel 每轮工具统计条。基线 tool F1 0.835；单变量改进后 +0.007，**未达 +0.05 线**（如实记） |
| **独立判卷与校准（V5）** | 校准集重建（论断三档各 20、回答负例先抽满）+ `eval_kappa.py` 防伪（模型预标不再与判卷器自对拍；带 prevalence）+ 风险-覆盖 `eval_risk_coverage.py`；跨家族 κ=0.716（n=59，模型 vs 模型）。**人工标注 0 条，判卷器不进门禁**；待填表 `docs/acceptance/vfix-round1-20261225/human_labels_v5.csv`。修复三轮（O1）补齐 `/copilot` 写作页前端：`/api/copilot/writing/plan` → 确认提纲并起草 `/draft`（SSE）→ 每节状态徽标（已校验 / 证据不足 / LLM 不可用）与论断覆盖（支持 / 未支持 / 待核对）→ 断点续跑 `/resume` → 导出 MD/HTML |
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

## 前端 v5「月面设计系统」（2026-12-05 落地，已并入 main）

> 落地记录：`docs/前端重构方案-v5.md`；设计令牌 v4.0：`docs/design-tokens.md`；
> 设计稿：`../原型/方向C-月面/Meridian-方向C-月面.html`；
> 交付截图：`docs/acceptance/redesign-v5/`（亮 / 暗两面 × 1440×900，另有 390 手机与切换中间帧）。

- **月之亮面 / 月之暗面**：`<html data-theme>` 切换两套主题令牌，月相钮以按钮为圆心做圆形揭示；
  首屏前按存储偏好或系统设置定主题，无闪烁；`make contrast` 与 e2e 都按两套主题校验
- **取值基准换成 Kimi 网页版**：黑 / 白 + 透明度的单色系统；侧栏 240、内容列 800、输入框 768 / 圆角 24，
  按钮 32 / 圆角 10；界面字体走系统字体栈；印章 + 衬线斜体字标随月相反转
- **零回归**：后端零改动，e2e 契约（testid / 类名 / 文案）逐条保持，e2e 29 → 35

## 前端 v3「对话优先 · 极简壳」（2026-12-02 落地，分支 refactor/kimi-shell）

> 方案与逐阶段对照：`docs/前端重构方案-v3.md`；设计令牌 v2.0：`docs/design-tokens.md`；
> 交付截图：`docs/acceptance/v3-shell/`（hero / 对话+追溯 / 文献库 / 折叠态，1440×900）。

- **路由**：`/` = 对话优先首页（`/chat` 308 保留 query 落回）；`/library` 承接文献库；
  `/ideas` → `/graph#ideas`（同一 POST /api/ideas 两套 UI 收敛为一）；
- **Kimi 侧栏**：新建对话（Ctrl/⌘+K）+ 主导航 5 项 + 「更多」折叠组（6 学术模块）+
  底部专业|普通模式与 LLM 状态点；对话页挂最近对话、其余页挂文献树；
- **空态 hero**：居中 Space Grotesk 词标 + 一句话副题 + composer 上移居中
  （发问后贴底回归）+ 建议问法胶囊；composer = surface-2 填充 + radius-24 +
  聚焦柔环 + 17px 输入；
- **装饰层下线**：四皮肤（riso/majorelle/wuxia）/三套插画/品牌动画/动态岛/3D 星图/
  印章/⌘K 星门全部移除；依赖删 framer-motion · three · 3d-force-graph · tailwind
  （原 0 使用）；字体 -604KB（仅留 Space Grotesk + JetBrains Mono）；
- **令牌 v2.0**：锌灰阶单一浅色主题；tokens.css 379→133 行、globals 删约 800 行
  皮肤装饰块；对比度门禁改单主题（核心对 5 + 弱化对 3 + 时间机文字白名单）；
- **零回归**：流式问答机器（SSE/断点恢复/ClaimTrace）1:1 平移；e2e 25→29
  （⑪㉓ 重写、④⑧⑩⑯ main 限定、新增 ㉖-㉙），pytest 后端零改动。
- 历史方案存档：v1.0（2026-11-11）与子午星图 v2（2026-11-28）见 git 历史
  （redesign/starmap、feat/time-ecosystem 分支）与其时点文档。

## 前端改造方案 v1.0（2026-11-11 落地，已被 v3 收编）

> 方案全文：`docs/前端改造方案.md`；视觉验收截图：`docs/acceptance/round1/screenshots/`（7 张，1440×900）。

- **C1 品牌层收敛**：经典浅蓝=唯一工作皮肤，RISO 降级品牌层（intro/印章/`?theme=riso` 截图通道）；印章语义（证/基）tokens；字体语义三轨（--font-display-cn/en/--font-data）+ `--text-h1=26px`；排期徽章全下线；ClaimTrace 四态色收敛
- **C2 研究工作台**：首页 = 数据带（运行时取数：篇数 / 库内引用边 / 外部引用追踪 / LLM 状态）+ 最近问答卡（`GET /api/qa/recent` 唯一后端新增）+ 图谱只读缩略卡 + 文献库分区
- **C3 Chat 演示入口**：空态演示问题卡（按选中论文动态，点击即发送）；claim「证」章 Stamp；E# mono 脉冲；回答 15px/68ch
- **C4 图谱舞台化**：画布 ≥560px（实测 664）；标签词典零截断；社区 Hull 凸包（双降级路径）；基石「基」章 badges；图例；统计 popover；详情抽屉 340px+去问答
- **C8 健康中心(/health,导航第 10 项,2026-11-15 重写；2026-12-22 口径修订)**:结果健康评分卡——**7 个固定权重子分**(可靠性 20%/回答可信 20%/弃权质量 10%/检索质量 15%/解析质量 15%/性能 10%/数据卫生 10%),由最近 7 天**本机运行轨迹**(排除 kappa_/gold_/bench_/e2e_ 等评测/测试前缀;样本 <30 条不出总分)与最新离线金标计算。运行时口径:可靠性 = min(问答成功率, 任务成功率)——批量导入不稀释问答样本,恢复重试耗尽的失败如实计入;回答可信只看 claims 四态,L4 语义判定缺席(unchecked)的占比单列披露;解析 = 页数加权质量 × 解析成功率(解析失败只扣一次);性能 = 整轮耗时 SLO 达标率(≤20s / ≤60s 各半),p50/p95 只作明细;数据卫生只管去重积压。**拒答不进任何分母**——弃权质量与检索质量只吃离线金标(域外 / 库内不可答拒答率取弱者;核心题库 recall@5),自检(verifier 通过率)只披露不计分。缺失维度按 0 计**不重归一化**,覆盖率 / Q_obs / 权重敏感性同屏披露。**封顶取最小值并逐条列出**:最新**全量**轮次金标未全过 90 / 只有窄口径轮次 90 / 无金标 75 / 回答可信 <0.70 → 80 / 库内不可答拒答率 <0.80 → 85;窗口内或金标出现非法引用 → 置灰不出总分;金标按文件内时间排序(门禁只认全量轮次,`--profile fast` / `--only` 的窄口径轮次不再冒充最新全量)。返回 n/Wilson 95%CI/公式/原始计数/最差样本;judge 双 κ 校准（judge-only 0.856 / pipeline 0.928,n=28,bootstrap 95%CI,构造负类口径如实声明）与金标轮次趋势同页披露;**每日快照**(`health_snapshots`,带 git_head)给出近 30 天趋势线、环比与按维度的回归归因。工程快照(pytest/e2e,来自 `web/lib/evidence.ts`,由 `scripts/write_evidence.py` 自动生成)单独展示、**不计入健康分**;另含 ClaimTrace 四态/去重三态/外部校准明细;后端唯一增量 `GET /api/health-report`(只读聚合 + 当日快照 upsert)
- **C5/C6 一致性**：阅读器五视图分段控件+⋯菜单；EmptyState 空态规范；Ideas 栏头色块；Discover 示例词点击即搜；/judge 评审导览（8 步路线+工程证据）；Placeholder/排期徽章全下线
- **门禁（自动生成，详见 `docs/acceptance/latest-verify/`）**：下列数字由 `scripts/write_evidence.py` 渲染（含 TOC 跨页/分组引用/大纲错误态/TextLayer scale/图谱含金量 chip 五条新回归；全部离线可跑，无 LLM 依赖）

<!-- EVIDENCE:BEGIN gates_recent -->
ruff 0 error · tsc 绿 · build 绿 · pytest **2670 passed** · vitest **1181/1181** · Playwright e2e **73 条**（pytest 2026-12-27 09:12 · vitest 2026-12-27 08:49 · e2e 2026-12-27 08:59，详见 `docs/acceptance/latest-verify/`）（生成时工作区有未提交改动）
<!-- EVIDENCE:END gates_recent -->
- **Round6-P1 检索与校准加固（2026-11-15）**：dense 向量回填脚本（`scripts/backfill_embeddings.py`，实测修复 11/21 篇 vec 全缺的静默损伤——BM25 对纯中文查询零召回，dense 是中文检索唯一通道；健康页披露 `dense_vec_coverage`，当前 100%）；版权/许可样板块降级（检索尾部重排 + compare 格选让位）；`llm.chat` 瞬时故障重试（429/5xx/网络，1s/3s 退避——planner 不再单次 429 即掉规则兜底）；judge 提示词数值/实体严格化 + `semantic_status` 全量记录，构造真值双 κ 校准 **judge-only 0.856 / 全管线 0.928**（n=28，bootstrap 95%CI，健康页披露 + 「非独立人工标注」口径声明；**历史口径 2026-11-15，与现行 n=100 校准不可比**——现行口径见「测试」段：人工标注单值化 κ 退化、判卷器未激活，详见 eval-spec.md §3）；compare 金标评测 3 题并行化（每题耗时入证据）；`qa_logs.doc_mode` 每模式 SLO（健康页延迟分列）；`/api/chat` 空问题 400（不产生假中断轨迹）、可恢复中断与健康失败分列披露
- **已知边界**：双语同步指示线（§6.2）、统一 Tooltip（§8.1）、快捷键 cheatsheet（§8.3）为可选项未实施；节点标签 canvas 文本不可 DOM 断言（⑬ 由视觉截图人工核）

## 子午星图 v2（前端重构 2026-11-28 落地，分支 redesign/starmap；v3 已收编其数据能力）

> 设计样张：`../原型/`（可交互原型 + 无限画布）；设计令牌：`docs/design-tokens.md`。

- **P1 星图**：/graph 3D 星图（three + 3d-force-graph 惰性加载，确定性 3D 布局——
  社区方位环 + 黄金角螺旋 + 背景星钉引用质心，`fx/fy/fz` 钉死免收敛）；
  WebGL 不可用自动回落平面 G6；e2e 锚点全保留
- **P1 后端**：`GET /api/graph/sky`——references 按 title_norm 聚合成"被 ≥2 篇
  库内文献共同引用的外部条目"（背景星野，如实数据，无 title_norm 计 unresolved）
- **P2 首页**：观星台首屏（夜空星野 canvas + 品牌 + 三数字 + 三门闸）；
  图谱速览换 StarMapMini 零依赖 canvas（不再加载 G6）
- **P3 问天**：溯源面板「执行 / 证据包 / 论断」三分页（证据包点击直达原文浮层，
  与正文 [E#] 同链路）；执行管线星轨化；chart_spec → ECharts 真渲染
  （ChartCard，动态加载 + CANVAS 主题 + CSS 条兜底）
- **P4 叙事**：观星台首屏（ObservatoryHero）；/judge 星路图；/memory 星轨纪年
  （StarTrail 泳道时间线）；/health 浑天仪（OrbitDial 七行星入轨）
- **P5 注释层**：annotations 表 + `/api/annotations` CRUD（X-User-Id 分桶）；
  读书台划词浮窗「划线」按钮 → DocIR 块锚点入库；文本视图块级鎏金高亮 +
  删除 badge；PDF 视图淡金矩形
- **P0-lite**：⌘K 星门（CommandPalette：跳页面/打开文献）；舞台令牌组
  `--stage-*`（v1.7，classic/玄墨双组，画布组件随皮肤换装）
- 门禁：tsc 0 · lint 过 · NEXT_DIST_DIR=.next-prod build 绿 · e2e 22/22 ·
  pytest 全量过（+graph/sky 3 +annotations 3）；⚠ dev 运行期间生产构建必须
  走 `NEXT_DIST_DIR=.next-prod`（共写 .next 会导致 dev 全站 500）

## 时序生态（2026-11-29 落地，分支 feat/time-ecosystem）

> 把记忆层已有的时序能力延伸到文献检索 / 引用图谱 / 证据链 / 3D 星图；方案与逐项对照见
> `docs/时序生态-改造清单.md`。零新增依赖；无窗问题链路逐字节一致；默认视图与改造前一致。

- **参考文献年份修复（第 1 步）**：`_ref_year` arXiv 编号定年优先（`1907.11692`→2019，
  旧正则误记 1907 年）；`scripts/backfill_ref_years.py` 回填（dry-run 默认；live 库与
  data-real 演示库 1901–1912 误解析 151+ 条已清零）
- **时间窗问答（第 2 步）**：`rag/timewindow.py` 解析发表时间窗（`2019 年及以后`/
  `截至 2018 年`/`2019 到 2020 年间`/`近三年`/since/until/between…；裸年份与「最新/近期」
  不触发）→ 三层防线：检索分支降权 → 排序后稳定划分（有重排用重排结果，跳过/降级用 RRF 融合序）+ 窗内回捞 → 回答模型证据标签带
  年份 + `time_window_note` 提示词槽位（qa.yaml v2.4.0）；引用后验 `time_check` 与
  `time_window_mismatch` guardrail 如实提示窗外引用
- **图谱时序化（第 3 步）**：`/api/graph` 节点带 `year_source`（arxiv/pub_year/created/
  unknown，入库年按未知口径）、边带 `year`（引用方年份）
- **星图时间机（第 4 步）**：/graph 双滑块年份窗 + 播放（420ms/年，累计/区间）+ 重置 +
  统计行；`nodeVisibility/linkVisibility` 切换（不重建图、镜头不跳）；背景星无年份随
  最早引用它的论文出现；抽屉「谱系」块（更早的=它引用的 / 更晚的=引用它的）
- **证据时效（第 5 步）**：回答下方时效条（时间窗摘要 + 证据年份带，≥2 个年份才画带）；
  引用 chip 超窗/有新版 6px 圆点提示；跨会话简报 `evidence_freshness` 时效行
  （只陈述事实，不参与假设判定）
- **时序金标（第 2 步）**：`scripts/goldset_temporal.json`（9 正例 + 2 反例）+
  `eval_gold.py --goldset` 三门禁（门禁名单由 `scripts/write_evidence.py` 渲染）：

<!-- EVIDENCE:BEGIN temporal_gates -->
`temporal_window_pipeline_acc==1.0`、`temporal_negative_no_window==1.0`、`temporal_in_window_evidence_ratio>=0.8`（含 `SCHOLAR_DISABLE_TIME_WINDOW=1` 改动前基线对照）
<!-- EVIDENCE:END temporal_gates -->

## 图谱动态化（2026-12-21：社区演化 / 研究谱系 / 主题爆发）

把引用图谱从「一张静态快照」升级为时序动态分析。纯增量：无新端点 / 表 / Settings / 依赖，
默认视图不变；接口细节见 [`docs/api.md`](docs/api.md)「图谱动态化」。

- **社区演化**：累计快照 + 门槛——每个年份取「≤ 该年的节点 + 诱导边」，节点 <5 或边 <3 的年份
  不跑 Louvain、只报加入 / 生长（`insufficient` 如实下发）；相邻快照按重叠率做血缘匹配 →
  诞生 / 加入 / 分裂 / 并入 / 解散事件 + 库内 PageRank 相对名次趋势；活到末年的演化线颜色
  = 画布社区色，时间机拖到过去时节点按**当时快照的社区**着色
- **研究谱系**：主路径分析（知识流 = 被引→引用；SPNC/SPNP 遍历权重；全局主线 / 局部主线 /
  关键路线 + 代际）；库内边 <15 时 `sparse`、只列直接邻居
- **主题爆发**：Kleinberg 多阶爆发检测，语料 = 参考文献标题（去重）+ 库内论文标题摘要，出
  爆发词区间 / 等级 / 逐年主题词；当前库实测 1343 条有年份文献（2012–2026）
- **消费方**：`/api/graph` 的 `dynamics` 块；第 15 个工具 `graph_dynamics`（Graph Agent 的
  演进 / 谱系 / 爆发论断只许来自 `<graph_dynamics>` 数据块）；领域综述「时间线与演进 /
  方法族」与社区综述提示词注入 `<dynamics>`；研究缝隙的 open 想法带 `topic_burst` 标签
- **前端**：画布卡之下新增可收起的「动态分析」卡（演化线 / 事件时间线 / 主线路径 / 爆发词），
  点演化线或主线在画布上高亮（G6 元素状态，不重建不重排）；节点抽屉新增「主线谱系」与
  影响力趋势；聊天页零改动
- **成立条件（如实）**：当前库 24 篇 / 81 条库内引用边——研究谱系（12 篇的主线、12 代）与
  主题爆发（9 个爆发词）内容充实；社区演化的「分裂 / 并入」只在够大的快照出现（2017 / 2018
  快照不足，只记加入）。三块都是**计算结果而非文献证据**，提示词、卡片与接口 caveat 均如此标注；
  库变大后结果自动变详细

## 四通道检索与 GraphRAG（2026-12-22：实体图 / 文献关系 / 实体社区；图与视觉通道默认关）

检索从「BM25 + 稠密」扩成四通道（稀疏 / 稠密 / 图 / 视觉），并补上 GraphRAG 的三层资产。
**进检索链路的开关都要过预注册判定线才默认打开**；本轮图、视觉两通道都没过线，如实记
「已实现、默认关」。细节、数字与重采条件见 [`docs/四通道检索与GraphRAG-改造清单.md`](docs/四通道检索与GraphRAG-改造清单.md)，
接口见 [`docs/api.md`](docs/api.md)「实体图 / GraphRAG」。

- **实体图**（`api/app/rag/kg/`）：一档规则（种子词表 + 模式，确定性）+ 二档 LLM（每篇 1 次调用，
  按论文卡片签名缓存）；名字 / 别名回到原文做词边界匹配才算数（接地），关系边带证据块。
  20 篇评测快照：437 个实体（种子 147 / 规则 137 / 模型抽取 153）、7748 条边
- **文献关系**：引用 / 共引 / 共享实体 / 同社区四类近邻落 `graph_adj`，供论文先验使用
- **实体社区与摘要**：Louvain 划分；社区摘要走现有抗幻觉链（`[E#]` 强制引用 + 逐论断标注校验，标注式不回写），
  落 `kg_communities`，状态如实（LLM 未配置 = `unavailable`）；LLM 句子不进综述 prompt
- **四通道融合**：`rrf_fuse` 通道列表参数化，图 / 视觉各带开关与权重；开关全关时与原行为
  逐字节一致。视觉向量独立成表（`media_vecs`）与独立查询向量；文本 / 视觉嵌入引擎配置分开，
  向量按论文记账（`embed_ledger`），换模型 = 改 `.env` + `backfill_embeddings.py --reembed`
- **图谱页**：工具条「引用图｜实体图」切换（默认引用图不变）；实体模式 = 类型筛选 + 实体
  抽屉（别名 / 社区摘要锚点 / 出现论文 / 相邻实体 / 证据块直达阅读器）。画布只画共现骨干
  （每个实体最强 3 条边的并集 + 类型化关系），全量在 `GET /api/kg` 与 JSON 导出
- **评测**（86 题金标，隔离副本，4 次运行）：基线 recall@5 0.849 / MRR@5 0.660；加图通道
  0.814 / 0.596（2–3 题好转、15–22 题回退），加视觉通道 0.826 / 0.594——都不采纳。诊断：
  实体链接找得到实体，但金标块在该实体的提及块里排 18–131，图票反而稀释了词面 / 语义强票
- **文本引擎 A/B**：硅基流动 `Pro/BAAI/bge-m3` 与 `Qwen3-Embedding-8B` 先后对照方舟
  `doubao-embedding-vision`（86 题金标，隔离副本，同场配对）——检索层 recall@5 分别 −0.058 / −0.046，
  线上口径（重排后）recall@8 分别 −0.023 / −0.023。都不过预注册线，**未切换**；两套配置已验证可用，
  写在 `.env` 注释里
- **重排分档与多通道路由**（2026-12-23 A/B → 12-24 默认改 deep）：在位的智谱 `rerank` 比不重排还差
  −0.174（p<0.001）——它当年是「端点没有备选」的默认值，从未被验证。之后：默认档 `RERANK_MODE=deep`
  只在显式深度思考档用 `RERANK_THINKING_MODEL`（Qwen3-Reranker-8B，慢 ~2× 思考链路可接受），普通档
  跳过重排；`RERANK_MODE=on` 时非深度档走 `RERANK_MODEL`（bge 免费档，失败兜底 `RERANK_FALLBACK_MODEL`）；
  `RERANK_FALLBACK_MODEL` / `RERANK_THINKING_MODEL` 留空即回单模型旧行为。依据见
  `docs/acceptance/perf-closeout-20261224/SUMMARY.md`（bge 快通道 A/B 同向为负）
- **稀疏通道**维持 BM25：学习型稀疏子路等嵌入端点返回词权重再做（`SPARSE_NN_ENABLED` 是预留位）；
  硅基流动的 BGE-M3 接口也只返回稠密向量

## 证据与可复现（自动生成）

> 页面上所有测试/评测/语料数字不再手写：先跑门禁把日志落到 `docs/acceptance/latest-verify/`，
> 再执行 `cd api && uv run python scripts/write_evidence.py` 生成
> `web/lib/evidence.ts`（`/judge`、`/health` 直接 import）与
> `docs/acceptance/latest-verify/summary.md`。当前快照：见该 summary。

## 测试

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

### 语料（data-real 快照 20 篇同领域，references 健康）

基线六篇：Attention(40) · BERT(56) · **GPT-3(118)** · PreLN(101) · ScalingLaws(43) · UDL(**991**，541 页 MinerU 全书重解析+跑页头簇首定位)；
Round4 扩充十四篇 transformer 家族：RoBERTa · ALBERT · ELECTRA · XLNet · BART · Longformer ·
BigBird · Reformer · DeBERTa · ViT · LoRA · FlashAttention · Megatron-LM · T5。
边界如实：Reformer(24)/BART(34) 条 refs（解析层块内无边界标记，BART 待重解析）、ELECTRA anomaly 11/59、UDL anomaly 41/991=4%。
勘误：2001.08361 是 Kaplan 缩放律（旧脚本误标 "GPT2"）；UDL 旧基线 "245/59 条" 为序言散文假阳性（round6 已全书重解析为 991 条真书目，41 条 anomaly 如实保留）；GPT 系原文以 GPT-3 论文代表
（GPT-2 原文无 arXiv 版，OpenAI 技术报告 PDF 不在 arXiv 通道——如实注明）。

## 快速开始

```bash
# 本地开发（Windows / Git Bash）
cd scholar-agent
make install          # api: uv sync · web: pnpm install（含 sickle/bibtexparser 可选依赖）
cp .env.example .env  # 填 LLM/EMBEDDING key（无 key 也可跑：抽取式降级闭环）
make api              # 终端 1：API :8100（启动即挂 arXiv 追踪 worker，间隔 TRACKING_INTERVAL_S）
make web              # 终端 2：前端 dev :3005（:3000 留给 docker demo；本机如占用可改）
```

## 一键演示与验收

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

## 工程规范

- **密钥安全**：全部走环境变量（`.env` 不入仓库，`.gitignore` 已封）；`.env.example` 为键位清单；
  `pre-commit install` 后每次提交跑 **gitleaks**（配置 `.gitleaks.toml`）+ ruff。
- **结构化日志**：loguru 双 sink——控制台彩色 + `data/logs/app.log`（JSON 序列化，10MB×5 轮转）；
  uvicorn/fastapi 标准日志统一接管；每次 LLM 调用另落 `qa_logs` 审计（含 prompt 版本号，
  透明度中心 `/audit` 页可看版本分布）。
- **Trace 回放**：每次问答事件流落盘，`GET /api/qa/{trace_id}` 可完整回放（断点续跑并入）。

## 部署（两档）

- **局域网演示档**：评委机同网段直连 `http://<演示机IP>:3000`（http 即可）。
- **线上演示档**：Nginx 反代（`deploy/nginx.conf`，**SSE 必须关缓冲**——
  `proxy_buffering off` 三件套已标红）或 Caddy 自动 HTTPS（`deploy/Caddyfile`）。
- **定时备份**：`scripts/backup.ps1`（data/ + checkpoints → `backup-{date}/`，保留 7 份；
  schtasks 注册命令见脚本头注释）。
- **容器口径**：api 镜像不含 MinerU（torch 过重）——`MINERU_ENABLED=off` 时解析路由自动走
  PyMuPDF 兜底 + 扫描件 VLM 通道，闭环不中断；MinerU 为宿主机增强通道（`MINERU_CMD` 指向
  宿主机 venv）。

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
