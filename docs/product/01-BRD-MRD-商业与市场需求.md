# Meridian · 商业与市场需求文档（BRD / MRD）

| 项 | 内容 |
|---|---|
| 用途 | 说明为什么做、为谁做、解决什么问题、与现有方案的差异、价值如何衡量，以及项目的边界；是 PRD 与路线图的上游依据 |
| 读者 | 评审专家、参赛者、后续维护者与新成员 |
| 更新日期 | 2026-12-27 |
| 对应代码版本 | `main @ d8495bdc`（2026-12-27；代码与 CI 的最后一次提交，当日提交日的在途改动已含在其中，其后仅文档提交） |

> 配套文档：[产品需求文档（PRD）](./02-PRD-产品需求文档.md) · [项目路线图](./03-项目路线图.md) · [仓库 README](../../README.md) · [如何运行](../如何运行.md) · [测试缺陷与登记事项](../testing/03-缺陷与登记事项.md)
> 事实口径：功能状态以代码、测试或 `docs/acceptance/` 证据为准；数字带日期与出处。本文不引用无出处的市场规模、用户量或竞品份额数字。

## 0. 结论先行

1. **做的是什么**：Meridian 是一个面向学术文献场景的科研助手 Agent，覆盖「文献解析与去重 → 抗幻觉溯源问答 → 阅读与双向翻译 → 检索追踪推荐 → 引用图谱与综述 → 写作与可视化 Copilot」六大模块，并额外实现模块七「时间感知记忆与研究状态演化」。
2. **为谁做**：以研究生、科研人员（博士后/青年教师）和课题组为主要用户画像；画像由赛题命题背景与 README 定位推导，**未做用户访谈或问卷**。
3. **核心价值**：**阅读与写作效率 + 结论可信**。不以营收为目标——作品是个人参赛的 MIT 开源项目，没有付费、SaaS 或多租户形态。
4. **差异化**：相对文献管理工具、通用对话、ChatPDF 类阅读器与发现工具，Meridian 的差异集中在四点：**证据优先、全程可溯源、结果可评测、单机可复现**。
5. **做到什么程度**：官方 3 用例 3/3 通过（密闭口径 2026-12-27 09:17，真引擎口径 2026-12-26 见 `docs/acceptance/latest-verify/official_cases.log`）；内部评测 23/23 gates（2026-12-26，`docs/acceptance/eval-20261226-r1/`）；自动化门禁见 [latest-verify/summary.md](../acceptance/latest-verify/summary.md)（2026-12-27 09:28:04 封存）。
6. **明确不做什么**：不做多租户鉴权、不做分布式限流、不做视觉检索默认开启、不做未经证据的自动裁决、不做协同过滤推荐；详见 §6.2。

---

## 1. 背景与机会

### 1.1 赛题背景的三条线索（项目视角解读）

赛题「命题背景」给出三条线索。下表把它们转写为项目视角的产品判断；**未引入任何外部统计数字**。

| 赛题线索 | 赛题原意（摘要） | 项目视角的判断 | 对应的产品选择 |
|---|---|---|---|
| 时代背景 | 大模型与 Agent 推动科研范式变化，通用 Chatbot 难以满足严谨学术规范、长文本、复杂版式与「幻觉零容忍」 | 通用对话能力已足够强，但**科研场景缺的是可核对的证据链与可控的工程闭环**，不是再做一个聊天框 | 以 DocIR 统一数据底座 + Evidence Pack `[E#]` + ClaimTrace 四态 + 拒答为骨架 |
| 产业与学术需求 | 信息过载与时效、跨语言阅读与写作、创意落地与复现三类痛点突出 | 科研人员的真实工作流是**读 → 问 → 比 → 译 → 找 → 图 → 写**，单点工具会把流程切碎 | 六大模块共用同一份解析产物与同一套检索/审计设施；全部能力落到页面路由与 API |
| 教育意义 | 不止于 API 调用，要理解 Task Planning、Memory、Function Calling、Multi-Agent 协同与抗幻觉工程 | 作品本身应成为**可讲解、可复现、可审计的工程样本**，而不是只可演示的黑盒 | LangGraph 五专家状态机 + 15 个注册工具 + 17 份版本化 Prompt + 透明度中心 `/audit` + 可复算评测 |

### 1.2 机会点

- **技术条件成熟**：长上下文模型、OpenAI 兼容的工具调用协议、本地/云端可切换的嵌入与重排、图论算法库（networkx）、单文件数据库（SQLite + FTS5）已经足以在**一台普通机器**上跑完整个科研助手闭环（依据：`api/pyproject.toml`、`web/package.json`、[架构图](../架构图.md)）。
- **流程可被一体化**：解析产物 DocIR 同时服务问答、阅读、图谱、综述、写作与导出，避免「每个功能一套数据」的重复建设（依据：[README](../../README.md)「核心机制」、`api/app/parsing/`）。
- **可信度可以工程化**：证据编号、原文锚点、校验器、拒答策略、可复现评测与审计日志可以组合成一条**可验证的生成链路**，而不是只靠提示词约束（依据：`api/app/agents/nodes/verifier.py`、`api/app/rag/verify.py`、`docs/acceptance/eval-spec.md`）。

### 1.3 本文不做的事

- 不引用任何**市场规模、增长率、竞品份额、用户规模**数字；没有可核查出处的统计一律不写。
- 不预测商业化收入，不假设存在付费用户或 To B 客户。

---

## 2. 问题陈述

科研人员的工作流可以拆成六类动作：**读、问、比、译、图、写**；此外还有贯穿检索与发现的「**找**」。下表给出每类问题的具体表现、对应赛题模块与 Meridian 的产品回应。

| 用户痛点 | 具体表现 | 对应赛题模块 | Meridian 的回应 | 主要入口 |
|---|---|---|---|---|
| **读**：复杂 PDF 难读 | 双栏/扫描件/长书；公式、表格、图注、参考文献混排；标题层级与附录难以结构化管理 | 模块一 细粒度解析；模块三 版式阅读 | 解析路由（native/scanned/gray/long）+ DocIR（块/标题树/表格/图注/公式/References/附录）+ 阅读器五视图 | `/library`、`/reader/[id]` |
| **问**：细粒度问题找不到、答不准 | 超参数、GPU 型号、BLEU 分数、引用信息散落在长文中；大模型直接回答容易编造 | 模块二 抗幻觉问答 | 混合检索 → Evidence Pack `[E#]` → 强制引用 → L1–L4 校验 → ClaimTrace 四态 → 拒答 | `/`（对话首页） |
| **比**：多篇/多版本难以对齐 | 同领域论文的维度口径不同；arXiv 同一论文 v1 与 v7 差异难总结；跨文献承袭关系不清 | 模块二 多文对比；模块一 版本去重与 DiffLens | 语义去重预警 + 三态决策 + DiffLens；Compare 专家输出维度对齐表（格级 `eid` 溯源） | `/library`、`/diff/[id]`、`/` |
| **译**：跨语言阅读与学术翻译 | 英文论文阅读慢；公式/代码/引用编号不能被翻译破坏；中→英学术表达不规范 | 模块三 双向翻译；模块六 学术翻译 | 占位符保护（公式/代码/`[n]`）+ 术语表 + 五视图双语对照 + 同步滚动 + MD/HTML/PDF 导出 + 中→英学术体 | `/reader/[id]`、`/copilot` |
| **图**：领域结构与前沿看不清 | 20 篇量级的引用关系、奠基论文与边缘衍生论文难以人工判断；Future Work 是否已被后续工作解决无从核查 | 模块五 图谱与综述 | Louvain 社区 + PageRank/介数 + 含金量加权边 + 时间机 + 动态分析 + 整批综述 + Future Work 外部核查 | `/graph`（含 `#ideas`） |
| **写**：从 idea 到成稿缺少脚手架 | 论文框架无据可依、References 容易编造；CSV 出学术图表与 Figure Caption 费时；拓扑图脚本格式不熟 | 模块六 写作与可视化 Copilot | 无幻觉框架（References 白名单）+ 可验证写作（提纲确认 → 逐节 `[E#]` → 校验）+ CSV 出图与可回溯图注 + 拓扑图脚本 | `/copilot` |
| **找**：新论文与可复现工作追踪难 | 多源检索结果重复；参考文献列表要逐个查；应引用与凑数引用混杂；arXiv 新论文需要持续追踪与个性化排序 | 模块四 检索、追踪与推荐 | arXiv + Semantic Scholar + OpenAlex 三源去重；参考文献下钻；引用含金量分类；Sickle OAI-PMH 追踪；五分量可解释推荐 | `/discover` |
| **记**（自增模块七） | 研究过程中的假设、决定、偏好散落在多轮对话里；旧结论被新证据推翻后没有状态演化；记忆与论文冲突时谁说了算 | 自增「时间感知记忆与研究状态演化」 | append-only 记忆事件流 + 假设 FSM 五态 + 时间知识图谱 + `[M#]` 引用 + 记忆冲突并列提示（裁决权在用户） | `/memory`、对话链路 |

**为什么通用对话不够**（定性判断，依据本仓库的设计取舍）：

1. **证据不可核**：没有块级页面/bbox 锚点，用户无法回跳原文确认（Meridian 以 `final.anchors` + PDF bbox 红框回应，见 `api/app/agents/nodes/responder.py`、README「ClaimTrace 四态」）。
2. **版式与长文会失真**：纯文本抽取会丢标题树、表格结构、公式与参考文献边界（Meridian 用 DocIR + 分级索引回应，见 `docs/acceptance/tiered-index-s0/`）。
3. **过程不可审计**：模型版本、Prompt 版本、token/耗时、guardrail 事件若非结构化落库，就无法复盘（Meridian 落 `qa_logs` 与 `/audit`，见 README「透明度中心」）。

---

## 3. 目标用户与画像

> **依据说明**：用户画像从赛题「命题背景 / 命题范围」、README 的作品定位与已实现页面/API 推导而来；**没有做用户访谈、问卷或行为数据采集**，不代表实证用户研究。个人参赛作品不收集用户数据。

| 画像 | 典型场景 | 当前痛点 | Meridian 对应能力 | 依据 |
|---|---|---|---|---|
| **研究生（初级研究者）** | 初次进入方向，需要快速读 5–20 篇论文、写组会汇报与开题综述 | 英文阅读慢；不知道哪些是奠基论文；综述结构不会搭；被要求「引用要真实」 | 检索发现 → 文献库/阅读器 → 翻译 → 图谱/综述 → 写作 Copilot（`/discover`、`/reader/[id]`、`/graph`、`/copilot`） | 赛题「教育意义」「产业与学术需求」；README 项目定位；页面功能 |
| **科研人员（博士后 / 青年教师 / 企业研究员）** | 追踪方向进展、对比方法与实验设置、写论文相关工作和回复审稿意见 | 论文产出多、时间碎；细粒度数值易记错；需要快速得到带出处的答案 | 溯源问答（`/`）、多文对比、Future Work 外部核查（`/graph#ideas`）、可验证写作（`/copilot`） | 赛题「模块二 / 模块五 / 模块六」；`docs/product/02-PRD-产品需求文档.md` 的 FR 清单 |
| **课题组（PI 与组会）** | 组会分享、学生选题与文献把关、方向扫描 | 需要把「结论从哪来」讲清楚；不希望把未核实的推断当结论 | 证据清单导出（`GET /api/artifacts/{artifact_id}/manifest`）、ClaimTrace 四态、冲突并列、评审导览 `/judge`、健康中心 `/health` | README「校验总线/证据清单（V1）」「健康中心」；`web/app/judge/page.tsx`、`web/app/health/page.tsx` |

**非目标用户**：需要多租户账号体系、团队协同编辑、机构订阅计费的用户（当前产品形态不支持，见 §6.2）。

---

## 4. 现有方案与差异化

### 4.1 定性能力对比表

> **声明：以下为基于公开常识的定性对比，未做量化评测、未做逐项实测；不包含任何市场份额、价格或性能数字。竞品功能可能随版本变化，本表不代表对其现状的完整评测。**

| 类别 | 代表产品（公开常识） | 通常的长处 | 对科研「读 / 问 / 比 / 译 / 图 / 写」全流程的典型缺口 | Meridian 的差异 |
|---|---|---|---|---|
| 文献管理工具 | Zotero / Mendeley / EndNote | 文献收藏、元数据管理、引文格式、PDF 标注；生态成熟 | 不提供基于论文内容的溯源问答、跨文献对比、版本语义去重与 DiffLens；对中文/英语双向联动阅读支持有限 | 不做「文献管理器」，做**论文内容层的 Agent**：解析、问答、对比、图谱、写作共用 DocIR |
| 通用对话（ChatGPT 类） | ChatGPT 及同类通用助手 | 通用推理、写作、代码能力强；多模态与工具生态完善 | 回答未必给出可回跳的原文位置；长文/版式/表格解析受上传方式与上下文限制；过程与 Prompt 版本通常不落库审计 | **证据优先**：`[E#]` 强制引用 + 块级锚点 + 拒答 + ClaimTrace 四态；全链路审计 |
| PDF 阅读器（ChatPDF 类） | ChatPDF 及同类单文档/多文档问答 | 上手快、上传即问、界面简单 | 通常没有本地引用图谱与领域综述；翻译与导出能力弱；缺少评测与拒答口径 | 阅读器五视图 + 双向联动翻译 + 正文引用跳转 + 图谱/综述/写作闭环 |
| 发现与图谱工具 | Elicit / Connected Papers 类 | 主题检索、相似论文发现、引用网络可视化 | 多数不把「本地文献库 + 多源检索 + 追踪 + 推荐 + 复现风险」闭环放进同一套本地系统；写作/翻译脱节 | 检索发现四区 + 引用图谱 + 含金量/复现风险 + 基于本地库的可解释推荐 + 写作产出 |
| **Meridian** | 本作品 | 单机可跑的六模块 + 模块七闭环；证据链完整；评测可复算 | 无多人协作/云同步；不做商业化 SaaS；部分通道默认关闭（见 §6） | —— |

### 4.2 四个差异点与落地证据

| 差异点 | 含义 | 落地证据（页面 / API / 测试 / 证据） |
|---|---|---|
| **证据优先** | 先有证据再有回答；无证据明确拒答，不硬编 | Evidence Pack `[E#]`（`api/app/agents/nodes/`）、L1–L4 校验（`api/app/rag/verify.py`）、ClaimTrace 四态（`docs/testing/02-测试用例/TC-02-溯源问答.md` TC-CHT-F004/F005/F006）、`docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json`（`refusal_accuracy=1.0`、`anchor_precision=0.87`、`unsupported_ratio=0.03`） |
| **全程可溯源** | 回答里的论断 → `[E#]` → 块 → 页面/bbox；产物带校验 manifest；每次调用可回放 | 前端点击引用跳 PDF bbox（README「ClaimTrace 四态」）；`GET /api/artifacts/{artifact_id}/manifest`（README「校验总线 V1」）；`GET /api/qa/{trace_id}`（README「Trace 回放」）；`/audit`（TC-OBS-F006）；`docs/acceptance/v1-verification-bus-20261224/` |
| **结果可评测** | 关键能力有阈值、金标与复算脚本，不靠演示观感 | 23/23 gates（`docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json`）；官方 3 用例 3/3（`docs/testing/01-测试计划.md` §十二）；工具选择 28 任务金标 F1 0.835（`docs/acceptance/v4-trace-20261224/`）；记忆 A/B（`docs/acceptance/round9-20261121-r7/`、`test-round-20261221/eval-memory-clean/`）；回归有效性 13/13（`docs/testing/01-测试计划.md` §十二） |
| **单机可复现** | 单文件 SQLite + 本地/云端可切换嵌入 + Docker Compose；断网/无密钥可降级 | `data/scholar.db` WAL + FTS5；`docker-compose.yml`、`deploy/`；`make demo-data`（离线 zip 导入，README「一键演示与验收」）；`docs/acceptance/latest-verify/summary.md`（pytest 2670 passed / 4 skipped，覆盖率 96.37%，2026-12-27 09:28:04 封存）；`docs/testing/03-缺陷与登记事项.md` C12 / H2（测试全量 0 次真实外部请求） |

### 4.3 定位边界

- Meridian **不是** Zotero / Mendeley 的替代品：不提供云同步、文献库协作、引文样式编辑器（CSL）等文献管理器的核心能力。
- Meridian **不是**通用聊天机器人：它只围绕学术文献与科研流程组织工具与提示词；闲聊类输入直接拒答（`api/app/agents/nodes/responder.py` `refusal_chitchat`）。
- 本节对比只用于说明设计取向，不作为「优于某产品」的结论。

---

## 5. 价值逻辑与成功标准

### 5.1 价值逻辑

**价值 = 阅读与写作效率 + 结论可信。**

- **效率**：把读、问、比、译、图、写放在同一份解析产物与同一个界面闭环里，减少在多个工具间搬运 PDF 与复制粘贴；长书、扫描件、批量论文由图谱/综述/推荐进一步降维。
- **可信**：每个回答论断都能回到原文锚点；证据不足时拒答；有冲突时并列呈现；过程（Prompt 版本、guardrail、trace）可审计；评测可复算。
- **可复现**：单机 SQLite、可离线演示数据、可降级的外部依赖（LLM / Embedding / Rerank / OCR / 外部数据源），让评审或新成员按 [如何运行](../如何运行.md) 即可复跑。

### 5.2 商业口径（如实）

- 个人参赛作品，**MIT License 开源**（`LICENSE`）；**不以营收为目标**，没有付费版本、订阅或广告。
- **不设用户增长 KPI**；不编造用户量、下载量，也不引用任何未经核实的外部统计。
- 可持续性来自：MIT 开源许可、清晰的分层架构、自动化测试与证据脚本、文档化的运行与降级口径。

### 5.3 可量化成功标准与实测值

> 口径说明：下列指标来自仓库内评测/门禁/基准脚本，均为**内部测试集或公开官方用例**上的结果，**不是用户研究或生产力实测**。引用日期均为证据封存/生成日期。

| 维度 | 指标 / 口径 | 实测值 | 日期 | 出处 |
|---|---|---|---|---|
| 官方用例 | 3.1 版本去重 + 三态决策 + DiffLens；3.2a 扫描件；3.2b 超长书（密闭口径：关引擎、无密钥、真素材） | **3/3 PASS**（3.1 score=0.94；3.2a 诚实兜底；3.2b 537 页 417s、峰值 733.3MB） | 2026-12-27 09:17 | `docs/testing/01-测试计划.md` §十二「终验结果」 |
| 官方用例 | 真引擎口径（MinerU + 嵌入） | **3/3 PASS**（3.1 score=0.97；3.2a OCR coverage=0.933；3.2b 1539s、715.1MB） | 2026-12-26 | `docs/acceptance/latest-verify/official_cases.log` |
| 抗幻觉评测 | `eval_gold.py --profile full` 门禁 v2 | **23/23 gates**（`compare_ok=True`；`refusal_accuracy=1.0`；`anchor_precision=0.87`；`recall_at5=0.9`；`mrr_at5=0.8`；`unsupported_ratio=0.03`） | 2026-12-26 | `docs/acceptance/eval-20261226-r1/full-auto/eval_gold.json`、[latest-verify/summary.md](../acceptance/latest-verify/summary.md) |
| 检索检索层 | 86 题金标（隔离副本，4 次运行） | 基线 recall@5 **0.849** / MRR@5 **0.660**；加图/视觉通道未过预注册线 → 默认关 | 2026-12-22 | [四通道检索与 GraphRAG 改造清单](../四通道检索与GraphRAG-改造清单.md) |
| 重排策略 | 同池配对 A/B（n=86，bge 快通道） | 不重排 recall@5 0.849 / MRR 0.689；重排 0.802 / 0.671 → 默认 `RERANK_MODE=deep` | 2026-12-24 | `docs/acceptance/perf-closeout-20261224/SUMMARY.md` |
| 工具选择 | 28 任务金标（V4） | 基线 P=0.75 / R=0.941 / **F1=0.835**；first-tool 0.857 | 2026-12-24 | `docs/acceptance/v4-trace-20261224/SUMMARY.md` |
| 译文保真 | 删/改数字检出、句级对齐（V9） | 删/改数字检出 **0.92**；句级对齐 **F1 0.90** | 2026-12-25 | README「译文保真（V9）」、`docs/acceptance/v9-translation-20261224/` |
| 图谱指标 | 引用图谱（24 篇全库基准） | 建图 **12.5s**（nodes=24，edges=81） | 基准（`api/scripts/bench.py`） | README `EVIDENCE bench` 区块 |
| 长文档工程 | UDL 537 页解析（密闭） | **417s**、峰值内存 **733.3MB**、toc 181、目录层 132 | 2026-12-27 09:17 | `docs/testing/01-测试计划.md` §十二 |
| 自动化门禁 | 后端 pytest / 前端 vitest / e2e | pytest **2670 passed / 0 failed / 0 errors / 4 skipped**（total 2674）；vitest **1181 passed / 105 文件**；e2e **73 条（70 passed / 3 skipped）** | 2026-12-27 09:28:04 封存 | [latest-verify/summary.md](../acceptance/latest-verify/summary.md) |
| 覆盖率 | 后端串行覆盖率 / 前端覆盖率 | 后端 **96.37%**（181 模块 / 21,935 语句；门槛 85%）；前端 lines 96.36 / branches 90.61 / functions 95.0 / statements 95.1 | 2026-12-27 | `docs/testing/01-测试计划.md` §十二、[latest-verify/summary.md](../acceptance/latest-verify/summary.md) |
| 测试密闭性 | 全量 pytest 真实外部请求 | **0 次**（42 次尝试全部被全局拦截器拒绝，含 7 次自检故意尝试） | 2026-12-27 | `docs/testing/01-测试计划.md` §十二、`api/tests/_network_guard.py` |
| 判卷器校准 | 判卷 vs 标注 / 管线 vs 标注 | κ **0.69**（95%CI [0.529, 0.839]） / **0.5**（n=90；人工标注 60/90，其余模型预标）；**已激活进门禁**（`judge_in_gates=true`；判据：κ(判卷,人工)≥0.60 且 95%CI 下界≥0.40 且人工标注≥20 条） | 2026-12-26 21:10:12（`activation.json`）；2026-12-27 封存 | `docs/acceptance/eval-calibration/activation.json`、[latest-verify/summary.md](../acceptance/latest-verify/summary.md) |
| 回归有效性 | 13 个已修缺陷逐个改回源码 → 回归测试转红 | **13/13 转红**（恢复后逐字节一致） | 2026-12-27 | `docs/testing/01-测试计划.md` §十二 |
| 用例库 | TC-01 ~ TC-14 | **380 条**：通过 374 / 失败 1 / 未执行 2 / 待重跑 2 / 待下次推送后核对 1；孤儿 0 | 2026-12-27 | `python scripts/build_test_report.py --stats`、`docs/testing/02-测试用例/` |

> **未达线项如实登记**（不调阈值、不改口径）：
> - 记忆 A/B 干净种子复跑未达 r7 口径（`docs/testing/02-测试用例/TC-06-记忆与时间感知.md` TC-MEM-E002「失败 2026-12-21」）；
> - `test_verify_goldset.py` 依赖未入库语料 `data-real/docir`，干净检出整模块跳过（`docs/testing/03-缺陷与登记事项.md` H1）；
> - CI 全绿与全新目录克隆全量门禁待推送/补跑后核对（TC-SYS-D001、TC-SYS-D005「待…」）。

---

## 6. 项目范围

### 6.1 做什么

| 范围 | 内容 | 主要入口 |
|---|---|---|
| 模块一：PDF 文件管理与细粒度解析 | 单篇/批量上传；hash 精确去重 + 语义去重预警 + keep/coexist/cover 三态；DiffLens；解析路由 native/scanned/gray/long；DocIR（标题树/块/表格/图注/公式/References/附录）；超长书分级索引 | `/library`、`/diff/[id]`、`POST /api/papers`、`GET /api/papers/{id}/docir` |
| 模块二：抗幻觉知识问答（RAG & 多文推理） | SSE 流式；BM25 + Dense → RRF → 按档重排；Evidence Pack `[E#]`；L1–L4 校验；ClaimTrace 四态；拒答；多文对比；时间窗问答；Function Calling 15 工具；断点续跑与回放 | `/`（对话首页）、`POST /api/chat`、`GET /api/qa/{trace_id}` |
| 模块三：版式感知阅读与双向联动翻译 | 五视图；`[n]`↔References 双向跳转；PDF 连续滚动；划词/悬停/整篇翻译；术语表；中英/中→英；MD/HTML/PDF overlay 导出；译文新鲜度与保真检查 | `/reader/[id]`、`POST /api/papers/{id}/translate`、`GET /api/papers/{id}/export` |
| 模块四：论文自动检索、追踪与智能推荐 | 三源检索去重；参考文献列表下钻；引用含金量分类；arXiv 追踪（Sickle OAI-PMH + Atom 回退）；五分量推荐 + 赞踩反馈；复现风险分 | `/discover`、`POST /api/discover`、`/api/tracking/*`、`GET /api/recommendations` |
| 模块五：局域引用图谱挖掘与学术综述生成 | 引用图 + Louvain/PageRank/介数；基石/边缘；时间机；动态分析（社区演化/研究谱系/主题爆发）；实体图；整批综述；Future Work 核查；研究缝隙 | `/graph`（`#ideas`）、`GET /api/graph`、`POST /api/graph/survey`、`POST /api/future-checks`、`POST /api/ideas` |
| 模块六：学术写作辅助与数据可视化 Copilot | 无幻觉论文框架；可验证写作（提纲 → 分节 → 校验 → 续跑）；CSV 图表与 Figure Caption；中→英学术翻译；拓扑图脚本（Mermaid/Graphviz/TikZ + matplotlib） | `/copilot`、`/api/copilot/*` |
| 模块七：时间感知记忆与研究状态演化（自增） | append-only 记忆事件流；时间知识图谱；假设 FSM 五态；`[M#]` 引用；研究简报；FadeMem 衰减与巩固 worker；记忆冲突并列 | `/memory`、`/api/memory/*` |
| 横切能力 | 17 份版本化 Prompt；`/audit` 透明度中心；`/health` 健康中心；`/judge` 评审导览；限流 429；请求 ID；指标；备份恢复；CI 与证据脚本 | `/audit`、`/health`、`/judge`、`GET /api/health-report`、`GET /api/metrics` |

### 6.2 明确不做什么

| 不做的事 | 现状 / 原因 | 依据 |
|---|---|---|
| 多租户登录与鉴权 | 后端无登录；匿名多用户仅以 `X-User-Id` 分桶画像与隔离，**非鉴权** | README「诚实边界」、`api/app/main.py` |
| 分布式限流 / 多进程治理 | 单机单进程令牌桶（默认 30 次/分钟，429 + `Retry-After`） | `api/app/ratelimit.py`、`api/app/main.py` |
| 视觉检索默认开启 | 视觉通道已实现但 86 题金标 A/B 未过预注册线 → 默认关 | [四通道检索与 GraphRAG 改造清单](../四通道检索与GraphRAG-改造清单.md) |
| 图通道默认开启 | 同上，未过线 → 默认关（`KG_SEARCH_ENABLED=0`） | 同上 |
| 学习型稀疏检索 | `SPARSE_NN_ENABLED` 为预留位，无实现 | 同上「预留」行 |
| 跨用户协同过滤推荐 | 推荐为「本地库画像 + 单用户反馈重加权」，代码明示不做协同过滤 | `api/app/agents/recommend.py` 文件头注释 |
| PDF overlay 表格翻译 | overlay 保留原表格版式；表格译文只进 MD/HTML/双语文本视图 | README「诚实边界」 |
| 原生 3D 雷达图 | 使用 ECharts 2D radar + 前端 3D 透视层叠；真 3D 数据用 `scatter3d` | README「诚实边界」、`web/app/copilot/page.tsx` |
| 无 OCR 引擎时假装识别扫描件 | 诚实降级并如实标注，不伪造文本 | `api/scripts/run_official_cases.py`（3.2a 诚实兜底层）、`docs/testing/01-测试计划.md` §十二 |
| 自动裁决证据冲突 | 冲突并列呈现（文献间冲突、记忆×论文冲突），裁决权在用户 | README「充分性与冲突（V3）」「记忆冲突（V8）」 |
| 无依据的自动改写/润色 | Claim 校验为**标注式不回写**；图注 LLM 数字越界自动回退模板 | README「四层防御」「核心机制」、`docs/评审整改方案-扣分点修复-20261226.md` §01 |

### 6.3 诚实边界与已知限制

| 限制 / 边界 | 影响 | 系统如何如实处理 | 依据 |
|---|---|---|---|
| 后端无鉴权、匿名多用户 | 不能作为公网多租户服务直接暴露 | 文档与接口注释明确口径；限流按匿名桶；演示档 | README「诚实边界」、`api/tests/test_prod_hardening.py` |
| 判卷器校准样本与同源限制 | 判卷器已激活进安全门禁（`judge_in_gates=true`，`docs/acceptance/eval-calibration/activation.json`，2026-12-26 21:10:12）：n=90 中人工标注 60 条、模型预标 30 条；回答类 κ 不设线；跨家族一致性 κ=0.716（n=59，模型 vs 模型）不构成独立人工真值；激活晚于最近一次封存 full 评测（2026-12-26 15:00:36，23/23 gates）：该轮不含判卷门禁（`judge_gates_activated=false`，`unsupported_rate=0.117` 仅列示、未按门禁口径判定），激活后的首轮 full 评测待重跑（TC-EVAL-E008） | κ 与 95%CI 如实披露（0.69，[0.529, 0.839]）；管线 vs 标注 κ=0.5 如实报告；不伪造人工标注 | `docs/acceptance/eval-calibration/activation.json`、`kappa_report.json`、`docs/acceptance/eval-spec.md` §3 |
| 记忆 A/B 干净种子复跑未达 r7 预期 | 记忆检索的避免泄漏指标在干净种子下不稳定 | 用例库记「失败」并保留原始数字（full=0.33 / naive_topk=0.83 / full_history=1.0） | TC-MEM-E002、`test-round-20261221/eval-memory-clean/` |
| 记忆 QA 与文献问答硬分流 | 混合问题只答记忆一侧；英文提问中文记忆可能漏记 | 文档明示；保守方向（不产生错记） | [模块七-实现说明](../模块七-实现说明.md) §六·补 |
| Future Work 外部核查的「open_unverified」 | 不等于「确认没人做过」；LLM 离线时 `partial` 为规则初判（confidence 0.4） | 界面与接口标 `verdict_source`、`open_unverified` 诚实态 | README「诚实边界」 |
| 引用含金量只对能匹配到 references 的引用句计数 | 未匹配引用保持中性态 | 不硬猜；附 `coverage` 口径 | README「诚实边界」 |
| 表格 cell 行定位不可信 | `find_cell` 只区分列不区分行；`cell_row` 不可信 | 32 条金标如实披露：列对 20 / 行对 8 / 行列全对 3；fallback 标 `cell_anchor_fallback` | README「多模态证据（V7）」、`docs/acceptance/phase-d-20261224/SNAPSHOT.md` |
| 长书嵌入同步耗时长 | UDL 537 页真引擎约 26–46 分钟（方舟限流） | 界面显示「建索引 k/M 批」；实测口径写入 README 与验收记录；嵌入平台候选未过线/欠费不切换 | README「当前模块状态」、`docs/acceptance/vfix-round5-20261226/SUMMARY.md` |
| 演示语料分领域 | `data-real/` 为 20 篇 Transformer 家族 + UDL；其他出版社版式未做专项评测 | 语料快照与边界写入 README；`make demo-data` 导入；**`data-real/` 与 `downloads/` 不入 git** | README「语料」、[latest-verify/summary.md](../acceptance/latest-verify/summary.md) |
| 容器内无 MinerU | 容器口径解析走 PyMuPDF + 扫描件 VLM；MinerU 为宿主机增强通道 | `MINERU_ENABLED=off`；文档如实说明 | README「部署」、`docker-compose.yml` |
| 本机 Docker 守护进程在 2026-12-27 10:40 未运行 | 本次提交日未重新构建镜像验证 | 容器口径以 CI 的 docker / smoke job 与 `docs/acceptance/test-round-20261221/` 既有证据为准 | 事实包 B6；`docs/testing/02-测试用例/TC-14-部署运维与复现.md` |
| 密钥轮换 | 轮换为人工待办；历史对话暴露风险已记录 | `.env` 不入库、gitleaks 全历史扫描 0 泄漏；轮换由参赛者在提交前人工完成 | 事实包 B6、`docs/acceptance/vfix-round5-20261226/SUMMARY.md` P2-3 |
| 未做用户研究 | 用户画像与价值判断不是实证研究 | 本文 §3 明示「依据」；不引用用户量/满意度 | 本文 |

---

## 7. 利益相关方与可持续性

| 角色 | 诉求 | 本作品如何回应 |
|---|---|---|
| 评审专家 | 按赛题模块逐条核对；证据可复算；不夸大 | `/judge` 评审导览 + [PRD](./02-PRD-产品需求文档.md) 需求追溯矩阵 + [路线图](./03-项目路线图.md) 里程碑证据 + [缺陷登记](../testing/03-缺陷与登记事项.md) |
| 参赛者（作者） | 可讲解、可维护、可复现 | 分层架构、版本化 Prompt、证据脚本、运行手册 [如何运行](../如何运行.md) |
| 后续开发者 / 开源社区 | 低门槛接入、可扩展 | MIT License；FastAPI + Next.js 主流技术栈；Docker Compose；17 个 Prompt YAML 与 15 个注册工具的清晰扩展点 |
| 指导教师 / 院系 | 教学价值与工程完整度 | 完整测试体系（TC-01 ~ TC-14，380 条用例库）、门禁与评测、缺陷册与整改记录 |

---

## 8. 参考与出处

- 赛题原文（国赛）：作品任务书引用的赛题「命题背景 / 命题范围 / 详细命题模块 / 测试数据集与验证用例 / 评审标准」；仓库内对应依据见 [PRD 追溯矩阵](./02-PRD-产品需求文档.md) §6。
- [README.md](../../README.md)（模块状态 / 核心机制 / 诚实边界 / 语料 / 部署）
- [如何运行.md](../如何运行.md)、[api.md](../api.md)、[agent-graph.md](../agent-graph.md)、[架构图.md](../架构图.md)
- [模块七-实现说明.md](../模块七-实现说明.md)、[演示脚本-纵向拓展.md](../演示脚本-纵向拓展.md)
- [测试计划](../testing/01-测试计划.md)、[测试用例库](../testing/02-测试用例/)、[缺陷与登记事项](../testing/03-缺陷与登记事项.md)
- [latest-verify/summary.md](../acceptance/latest-verify/summary.md)、[eval-spec.md](../acceptance/eval-spec.md)、[phase-d 证据快照](../acceptance/phase-d-20261224/SNAPSHOT.md)
- [四通道检索与 GraphRAG 改造清单](../四通道检索与GraphRAG-改造清单.md)、[译文缓存新鲜度](../译文缓存新鲜度.md)、[阅读器行内公式链路](../阅读器-行内公式链路.md)
