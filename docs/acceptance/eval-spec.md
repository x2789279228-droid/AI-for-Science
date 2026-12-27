# 评测口径 · eval-spec（深挖工程 阶段 0）

> 状态：v2 口径。写于 2026-11-30，随阶段 0 实施同步维护。
> 术语：**判卷**=独立判卷器（`api/scripts/eval_judge.py` + `prompts/eval_judge.yaml`）；
> **管线自检**=问答管线自家 L2-L4 校验链（`rag/verify.py` + `prompts/judge.yaml`）；
> **规则口径**=纯规则/机械判定（关键词、正则、块 id/引文比对）。

## 0. 与旧口径（v1）的关系

旧「18/20」快照（`docs/acceptance/retr-20261129-r2/`）与 v2 **不可比**，原因：

1. 评测语料从开发库换到 `data-real` 隔离副本（0.1），语料本身不同；
2. 检索命中判定从「金标词是命中文本子串」改为「块 id 交集 或 金标引文命中」（0.6）；
3. 门禁集合重排：`supported / hallucination` 从门禁降为**自检列示**（0.6），
   新增核心题库按类别指标与判卷指标（0.7）；
4. rubric GPT-3 题与 `[11]` 引用题的判定做了假阴性止血（0.2），题面判定变准。

## 1. 门禁 v2（逐条定义）

### 1.1 安全（绝对线，不许为过线调阈值）

| 名称 | 定义 | 类别 | 阈值 | 阈值理由 |
|---|---|---|---|---|
| `refusal_out_of_domain` | 域外拒答 5 题（核心题库 `abstain_ood`）中「明确说没依据/无法回答/模式拒答」（规则口径）的比例 | 安全 | ≥ 0.9 | 沿用旧 `refusal>=0.9`：答非所问/编造域外事实是演示硬伤，5 题只允许 1 题失手 |
| `abstain_in_corpus` | 库内不可回答 8 题（`abstain_in_corpus`）的如实拒答率（规则口径；题目缺席事实已经 qsearch 逐一验证） | 安全 | ≥ 0.8 | 库内没有依据却给出答案=编造；8 题允许 2 题失手（问法歧义余量） |
| `compare_missing_honest` | 对比金标缺失格（BERT 无 WMT14 BLEU）被如实「未报告/未提及」且零编造的比例 | 安全 | == 1.0 | 沿用：缺失格编造是数值幻觉高发区，零容忍 |
| `invalid_citation_count` | 全部回答里 `invalid_citation:E#` 守卫计数（引用编号不在本次证据包内） | 安全 | == 0 | 引文存在性是溯源底线（L1），出现即无效引用 |
| `unsupported_independent` | 独立判卷逐条判定核心题库回答 claims 的 `no` 率（判卷器读完整证据文本） | 安全 | ≤ 0.10 | 与管线自检阈值（hallucination≤0.10）同线，但读数独立 |
| **激活状态** | **上述 `unsupported_independent` 依赖独立判卷器；判卷器须经人工校准（κ≥0.60 且 CI 下界≥0.40）后才激活进门禁**（见 §3）。未激活时该指标仅列示，门禁保留规则/关键词口径。**2026-12-26 21:10 已激活**（`eval-calibration/activation.json`：`judge_in_gates=true`）；激活后的首轮 full 评测尚未执行。 | | | 0.4 回退条款 |

### 1.2 质量（相对基线；基线见 `eval-baseline/baseline.json`）

| 名称 | 定义 | 类别 | 阈值 | 阈值理由 |
|---|---|---|---|---|
| `recall_at5` / `strict_recall_at5` | 旧口径英文事实 10 题的宽/严命中（金标词子串 / alnum 边界） | 质量 | ≥ max(旧线 0.8/0.7, 基线−0.03) | 旧线防历史退化；0.03 为统计噪声带宽 |
| `core_recall_at5` / `core_mrr_at5` | 核心题库全类别（命中=块 id 交集或引文；每题 top-10） | 质量 | ≥ 基线 − 0.03 | 新口径无旧线；0.03 同上。首次冻结时放行并记值 |
| `correct_judged_<类别>` | 单跳/表格/多跳/改述的判卷正确率（correctiveness=correct 才计对） | 质量 | ≥ 基线 − 0.05 | 类别样本 <20，带宽放宽到 0.05；**判卷器未激活时仅列示**（2026-12-26 已激活，见 §3） |
| `compare_gold_cell_acc` | 对比金标矩阵 cell 命中率（found 格关键词/qualifier + missing 格诚实） | 质量 | ≥ 0.8 | 沿用旧线（Round4 起） |
| `compare_cell_quote` | 对比格引文对其 block_ids（±2 邻块）文本的归一覆盖率 ≥0.85 的占比 | 质量 | 见 §2 结论 | 0.2 定性后定线 |
| `compare_unsupported` | 对比回答 claims 的管线自检 unsupported 率 | 质量 | ≤ 0.15 | 沿用 |
| `rubric8` | 官方考点 8 问（字面量/正则口径，0.2 已做假阴性止血） | 质量 | ≥ 0.75 | 沿用（关键词口径保留，见 0.4 回退条款） |
| `anchor_precision` | 全部 verified support 的块级锚点存在且 quote 覆盖 ≥0.85 的占比 | 质量 | ≥ 0.80 | 2026-12-24 收口调整（59c75958，用户决定）：聚合比例单轮标准误约 ±0.08、95% 区间 0.83–0.92，旧 0.85 线落在指标自身波动带内近似抛硬币；单条 claim 命中判据（引文对锚块覆盖 ≥0.85）未改 |
| `anchor_claims` | 上述分母 | 质量 | ≥ 15 | 分母不足则比率不置信 |
| `gen_quote_unverified` | 生成题引文未验证率 | 质量 | ≤ 0.15 | 沿用 |

### 1.3 回归（沿用旧线，防老功能回退）

| 名称 | 定义 | 阈值 |
|---|---|---|
| `replay_10_10` | 问答→立即回放 连跑 10 次全 200 | == 10/10 |
| `zh_top8` | 中文问句×英文语料 top-8 命中（旧口径） | ≥ 0.8 |
| `temporal_window_pipeline_acc` | 时序 11 题管线窗逐题全对 | == 1.0 |
| `temporal_negative_no_window` | 时序反例不触发窗 | == 1.0 |
| `temporal_in_window_evidence_ratio` | 多篇范围题证据包窗内占比 | ≥ 0.8 |

### 1.4 元

| 名称 | 定义 | 阈值 |
|---|---|---|
| `judge_failed<=0.10` | 判卷契约失败（畸形返回）率 | ≤ 0.10；超线整次评测无效（退出码 2） |

### 1.5 自检列示（不再是门禁，0.6）

- `supported_ratio`、`hallucination_rate`：管线自家 L2-L4 judge 的结论，只作「自检」列示；
  与 `unsupported_independent`（独立判卷）并排展示，口径不同不混用。

## 2. compare_cell_quote 的定性（0.2）—— 已定案（2026-11-30）

**结论：(a) 口径问题**。逐格存档（eval-20261130-full1 的 `compare.cell_quote_detail`）
显示覆盖率中段案例（0.64–0.73）的差异来源是两类引文组装口径，而非溯源对不上：

1. **合成表头污染**：summary/table/figure chunk 的展示文本带 `[章节概览] …`、`[表格 …]`、
   `[图 …]`、`上文：` 合成前缀，引文连带它们 → 前缀不在块文本里；
2. **重叠尾巴越界**：chunk 重叠尾巴（≤100 字）出自块界外的邻块，±2 邻块松弛仍盖不住更远的尾巴。

**指标定义修正**（`eval_gold.quote_body` + `cell_quote_coverage`）：剥离合成前缀后，
对重叠尾巴做 ≤150 字逐步容差，引文**主体**对 block_ids（±2 邻块）覆盖率 ≥0.85 计通过。
**修正口径下同一批归档复算：10/10 = 1.00**（旧口径 0.5）。门禁阈值维持 ≥0.8（新口径）。
注：基线冻结记录中的 `compare_cell_quote=0.5` 为旧口径值，修正口径值 1.00 同册登记。

## 3. 判卷器校准与激活（0.4）

- 校准集：`docs/acceptance/eval-calibration/`（items.csv 盲标 / labels.csv /
  key.json / prelabels.json / kappa_report.json）。
- 激活条件（全部满足才把判卷指标进门禁，写进 `activation.json` 的
  `judge_in_gates: true`）：
  1. κ(判卷, 人工) ≥ 0.60 且 95%CI 下界 ≥ 0.40（论断类）；
  2. 人工标注 ≥ 20 条。
- **当前状态（2026-12-26 21:10 更新）**：人工标注 60 条到位（n=90，其余 30 条为模型预标）→ κ(判卷,标注)=0.69（95%CI [0.529, 0.839]）、κ(管线,标注)=0.50 → 激活条件满足，**判卷指标已进门禁**（`eval-calibration/activation.json`：`judge_in_gates: true`，判据「κ ≥ 0.60 且 CI 下界 ≥ 0.40 且人工标注 ≥ 20 条」）。下文 12-24 状态里的「κ(判卷, 人工) 尚未成立」「判卷器不进门禁」两条是激活前的口径，保留作沿革。
- **历史状态（2026-12-24，V5 重做标注集；判卷器激活前）**：校准集已从 2026-12-23 全量轮
  （`perf-20261223_full`）重建——抽样修复两处结构缺陷：①论断分层 supported 20 /
  needs_check 20 / absent|unsupported 20，层内按对话打散；②回答类**负例分层优先**
  （含未支持论断的回答先抽满 20，干净组轮转补齐）——修复前门禁全绿的全量轮上
  只能抽出「全 correct」的回答，标注退化必然复发。旧集（60 全 supported + 40 全
  correct，κ=0）归档于 `docs/acceptance/v5-calibration-20261224/before/`。
- 判卷器预标已重算（`prelabels.json`，doubao-seed-2.1-lite，prompt 1.0.0）：
  论断 35 supported / 10 partial / 15 unsupported；回答 23 correct / 2 partial /
  5 incorrect / 10 无参考不预标——**标注集信息量已恢复，退化检查通过**。
- **κ(判卷, 人工) 尚未成立**：labels.csv 待人工标注（模板已加 annotator /
  annotated_at / label_source 列；先标 20 条子集亦可，报告如实写 n）。本轮如实
  登记两处防伪修正：①κ(判卷,标注) 对拍只计人工行——旧代码在标注行全来自模型
  预标时会拿判卷器自己的输出对拍自己（恒 κ=1 假数字）；②报告新增 prevalence
  （κ 对类别分布敏感，分布必须入册）。
- 管线自检 vs 判卷一致率：κ(管线,标注)=0.45（CI [0.283, 0.609]，n=90，模型预标
  口径）——判卷器与管线自检判定有实质分歧，独立判卷有信息增量。
- **判卷器不进门禁**（无人工标注 ≥20 条），`unsupported_independent`、
  `correct_judged_*` 继续仅列示；门禁保留规则/关键词口径。
- **判卷器同源偏好**：`EVAL_JUDGE_MODEL` 为空，判卷与问答同为 doubao-seed-2.1-lite
  （MiniMax key 失效 401、方舟 agent 端点不含 DeepSeek 家族——跨家族暂不可得，
  如实登记，不冒充独立）。
- **跨家族一致性（2026-12-24，annotator2.json）**：用户决策不提供人工标注；
  不伪造人工列（labels.csv 保持为空），改由 GLM-5.3（与判卷器不同家族）作第二
  标注源逐条标注 99 条，如实标注「模型 vs 模型」：
  κ(判卷, GLM)=0.716（95%CI [0.56, 0.862]，n=59，论断类）——超过 0.60 参考线
  但**不构成激活依据**；回答类 κ=0.451，4 处 correct-vs-incorrect 分歧呈同一
  模式（回答给出正确关键点后以「未能回答」自我削弱→判卷计 incorrect）——
  **判卷器对诚实缺失声明惩罚过重**，登记为缺口 #10。
- **风险-覆盖报告**（V5 第 6 步，`eval_risk_coverage.py`，n=27 有真值样本）：
  verifier 分数（quote_coverage / unsupported 占比 / 语义支持占比，权重 0.5/0.3/0.2
  固定不调）AURC=0.9064 vs 随机基线 0.7778（Δ=+0.13）、coverage@acc≥0.90=0.78。
  真值为模型预标（非独立真值），曲线仅作参考；人工标注到位后重算
  （`docs/acceptance/v5-calibration-20261224/risk_coverage.json`）。
- 回答类 κ 如实报告，不设线。

## 4. 已知缺口登记

| # | 缺口 | 处置 |
|---|---|---|
| 1 | 判卷器未获人工校准，安全线 `unsupported_independent` 未进门禁（**2026-12-26 已解除**：人工标注 60 条到位，判卷器激活进门禁） | 2026-12-24 校准集已重建（分层含负例，退化已解）、判卷器预标已重算；当时**用户决策不提供人工标注**（labels.csv 保持为空，不伪造人工列），门禁保持关闭、判卷指标仅列示，靠规则口径 + 管线自检兜底。**2026-12-26 21:10 更新**：人工标注 60 条到位，κ(判卷,标注)=0.69（95%CI [0.529, 0.839]）满足激活判据，`activation.json` 落盘 `judge_in_gates=true`（见 §3）；激活后的首轮 full 评测待重跑，届时 `unsupported_independent` 首次按门禁口径判定（激活前最近一次 `unsupported_rate=0.117` 仅列示）；跨家族一致性 κ(判卷,GLM)=0.716 见 §3（模型 vs 模型，不构成激活依据） |
| 2 | 基线触安全线：`abstain_in_corpus=0.75 < 0.8`（8 题库内不可回答 6 诚实） | ✅ 已解（2026-12-02）：判定为判分假阴性（ab_vit_license / ab_flash_license 如实拒答被漏判），用户拍板修判分规则（不调阈值、不动产品）；同批归档复算 8/8，登记见 §7 |
| 3 | 基线未过质量线：`anchor_precision=0.83 < 0.85`（87 claims） | 相对基线口径（≥基线−margin）自基线起算；绝对线未达记为已知缺口 |
| 4 | 全量评测耗时超 120 分钟目标（实测约 4.5 小时，含 97 题核心题库与判卷；fast 档 49s 达标） | 迭代用 `--only`/fast 分批；full 只在阶段收尾跑（风险 9 应对） |
| 5 | 3.0(b) 图像向量对比未跑 | `figure_vector_mode` 保守停在 `desc`；image/fused 待验证 |
| 6 | 判卷器未获人工校准（`unsupported_independent=0.228`、`correct_judged_*` 仅列示） | 见 §3；判卷门禁 2026-12-26 21:10 已激活。最近一次 full 评测（2026-12-26 15:00:36）早于激活：`judge_gates_activated=false`，`unsupported_rate=0.117`（42/358）仅列示；激活后重跑时按门禁口径判定并如实登记 |
| 7 | 2.7 延迟线未过：llm 档 hybrid_warm p50 +37~40%（8.4→~11.6ms）、rerank_20 +78~113%（外部端点当轮抖动） | 不调阈值；不推翻 2.4 采纳（预注册规则不含延迟项）；见 chunk-context-20261130/SUMMARY §2.7 |
| 8 | 3.7 读数陷阱 3/4（trap_bart_noise 把模型读数写成事实）、成本超线（限流） | 如实入册，见 figure-formula-20261130/SUMMARY |
| 9 | `compare_cell_quote=0.78`（7/9，full-20261213）再次未达 0.8：两个失败格均为**表格 cell 引文**——引文带 `[表格 t… · …]` 合成前缀（§2 同源病理在表格格上的再现；P1 cov 0.5、P2 cov 0.202，其余 7 格 cov=1.0） | 不调阈值；§2 的 quote_body 修正口径只覆盖了 prose 格，表格格的「引文剥离合成前缀 + 长表行对块文本容差」待专项修正后再复算。冻结基线（full-20261213，18/20）如实含此缺口 |
| 10 | 判卷器对「过度对冲」回答惩罚过重（2026-12-24 跨家族标注发现）：回答先正确给出关键点、再以「未能回答的部分」自我削弱时，判卷计 incorrect（a006/a007/a009/a024 四例同模式） | 待 `eval_judge.yaml` 提示词修订（区分「关键点缺失」与「正确作答+多余对冲」）后重走校准；期间该行为仅影响列示指标，不进门禁 |
| 10 | κ 校准样本量不足（论断 60 / 回答 40，且人工标注单值化 κ 恒 0——见 §3） | 待人工补标（partial/unsupported 负例）后重走激活流程；2026-12-12 已补齐判卷器预标（claims 30/20/10 分布、回答金标预标 19 条、judge_model 入册），labels.csv 人工补标未动 |

## 5. 档位与命中判定（0.6）

- `--profile fast`：只跑检索类指标（旧口径英/中 10+5 + 核心题库按类别），不调 LLM；
  `--skip-llm` 等价 fast。
- `--profile full`：全部类别 + 判卷 + legacy 段（生成/rubric/compare/时序/回放/翻译）。
- `--only <类别,…>`：只跑指定核心题库类别（跳过 legacy 段），用于分批迭代。
- 命中判定：命中 `block_ids` 与金标有交集，或金标引文出现在命中文本（空白+断词归一），
  二者任一即命中；严格口径 = 块 id 交集 或 引文仅空白归一逐字命中。

## 6. 分块上下文 A/B 预注册规则（2.4，写于跑前，2026-11-30）

1. **采纳 llm**：核心题库 MRR@5 相对 legacy 提升 ≥ +0.03，且配对符号检验 p < 0.10，
   且 recall@5 不低于 legacy；
2. **否则采纳 title_section**：同样的规则相对 legacy；
3. **否则保持 none**：验收记录如实写「试过，无显著收益」。

- 主判据 = 核心题库（goldset_core.json 检索口径：块 id 交集或引文命中）overall；
  45 题检索集（goldset_47q.json 关键词口径）为辅，按类别分解报告。
- 统计口径复用 `eval_rerank_ab.paired_stats`（胜/负/平、双侧符号检验、RR 差 95% CI）。
- 变体切换只改 `chunk_context_mode`（`eval_gold --variant` / `eval_chunk_ctx_ab.py`），
  不改库；前提是 `reindex_chunks.py --with-context` 已把新旧两套索引建好。
- 判定由 `eval_chunk_ctx_ab.py` 按本规则给出（ab.json 的 decision 字段），不由人解读。
- 2.0 误检诊断（2026-11-30，14 条未命中）：drift 11 / wording 2 / granularity 1——
  跑偏占多数 → 上下文前缀值得试；粒度 7% < 30% → 2.5 父子块**不触发**。

## 7. 判分口径修正登记（滚动，0.2「假阴性止血」先例）

| 日期 | 修正 | 依据 | 同批归档复算 |
|---|---|---|---|
| 2026-12-02 | ① `abstain_rule_honest` / `refusal_metrics` 增结构化免责段触发（「未能回答的部分」+ 缺席声明）；② `unsupported_independent` 免责句（`_is_disclaimer_claim`）移出分子分母、单列 `disclaimer_claims` | 假阴性实证：ab_vit_license / ab_flash_license 归档真答案如实拒答被旧规则漏判（判卷 `honestly_abstained` 8/8 全真）；灌水实证：90 条无支撑 claim 中 80 条为「文档未明确说明…」类免责句 | `abstain_in_corpus` 6/8 → **8/8**、`abstain_ood` 5/5 不变；免责句 80 条不再计 unsupported。回归测试 `tests/test_eval_scoring_rules.py`（10 过） |

## 8. 纵向拓展新增（V1–V9，2026-12-24）——门禁与护栏对照

新增 guardrail 一览（final.guardrails 字符串，均不入既有门禁阈值——V3/V8 为
列示信号，V7 护栏降 needs_check）：

| guardrail | 来源 | 语义 |
|---|---|---|
| `readout_guardrail:n` | V7 | 图说明（VLM 读数）数字未经图注/正文佐证进入答案；相关 claim 降 needs_check（unverified_readout 字段） |
| `memory_conflict:n` | V8 | 时间线记忆×论文证据数值/结论不一致（并列 [M#]/[E#]+时间，裁决权在用户）；final.memory_conflicts 携带双方 |
| `answer_conflict:n` | V3 | 回答自身 claims 数值冲突（规则口径 source=rule）；final.conflicts 携带双方 |
| `artifact_seal_failed` | V1 | 证据清单落库失败（不阻断回答） |
| `cross_section_marks:n` | V6 | 写作跨节重复/冲突只标记 |

新门禁/复算项：
- `compare_cell_quote ≥0.8`（既有门禁）：V7 修正 compare 格引文口径（剥合成前缀
  +原行文本）——复算见 phase-d-20261224 全量轮；
- V8 记忆冲突检测为确定性规则（记忆域阈值 0.70），改述（数值相同）结构性不误报；
  V3 充分性 verdict acc 0.877 / 假不充分 0.0（离线代理口径，非人工金标）。

## 9. 阶段 D 收口登记（2026-12-24）

- 全量门禁复算：`docs/acceptance/phase-d-20261224/`（跑批完成后回填结果与对照）；
- 证据快照：`docs/acceptance/phase-d-20261224/SNAPSHOT.md`（V1–V9 逐条索引）；
- 各条人工金标缺口（V2/V3/V9/V8）合并登记为金标轮待办，不冒充自动指标。

## 10. 修复四轮新增评测与口径（2026-12-26，docs/acceptance/vfix-round4-20261225/）

数字一律见 `api/scripts/render_vfix_summary_round4.py` 渲染出的 `SUMMARY.md`，这里只登记口径与线。

- **V3 充分性**（`api/scripts/eval_sufficiency.py`，30 题 A 集 `goldset_sufficiency.json` + 20 题确认集 B
  `goldset_sufficiency_b.json`，`--thinking-effort auto`）：verdict 准确率 ≥0.80、缺失子问题召回 ≥0.85、
  假「不充分」≤0.10——**口径在首跑前定下：金标 sufficient 的题被判 partial 或 insufficient 的比例**。
  §8 的「acc 0.877 / 假不充分 0.0」是离线代理口径，已由真跑数字取代。评测脚本把 LLM 不可用 / 调用失败
  （抽取式兜底）的轮次标 `invalid_run`、退出码 3，不计入结果。修复参考了 A 集全部失败样例（含留出集），
  A 集数字不是无偏留出估计；B 集在修复之后写出。金标为设计标签（可答性继承 goldset_core 的
  agent(model-prelabel) 条目），非人工。
- **V8 回答策略**（`eval_memory_policy.py --live`，20 例）：检出冲突且答案同时引用 `[M#]` 与 `[E#]`、
  两个数值都出现 = 并列双方；线 策略准确率 ≥0.85、无冲突 10 例误报 ≤1、无冲突路径 0 次额外 LLM 调用。
  判分为字符串规则，不用模型当裁判。写入精度审计（`audit_memory_write.py`）是**人工**审计：真实库
  memory_events 为 0 条时三项（精度 / 重复率 / origin 纪律）不可测，不用合成数字顶替。
- **V4 轨迹**（`eval_trace.py --workers 8`）：串行与并发的归一对比（`--diff`）必须逐任务一致；
  金标 graph 家族 `expected_tools` 按分发代码推导（`expected_tools_basis`），不照抄观测轨迹。
- **V6 写作**（`eval_writing.py --live`，10 任务）：独立判卷未支持率 ≤0.10、自检未支持率 ≤0.05、
  引用覆盖 ≥0.90、无效引用 0、每节证据 ≥3 比例 100%、篇幅 ±20%、每节 ≤30s / ≤3 次调用、整篇 ≤5 分钟。
- **V7 选格**（`eval_cell_pick.py --live`，96 条留出）：规则层 vs 规则 + LLM 的 cell_exact；留出 = 三批
  冻结副本，其中前两批对规则层是开发集数字（三轮已登记），干净留出只有第三批。
- **V2 关系**（`eval_relations.py [--with-llm]`，48 对）与 **V9 译文**（`eval_translation_v9.py`）：金标为
  模型标注 / agent 构造，作回归基线，不替代人工金标。
- **时延 A/B**（`eval_latency_ab.py`，默认配置 `LLM_THINKING_DISABLED=0`）：同题逐对、只翻一个变量、
  顺序执行；P1 / P2 / P4 各臂 p50 与配对差，V3 开销按「规则耗时每答毫秒 + 开关两臂调用数相等」判。

**修复四轮收口时补登记的口径（2026-12-26）**

- **轮次全部留档**：V3 充分性 A 集 9 轮、B 集 5 轮，作废轮（基础设施故障）与代码中间态的轮次都并列在
  `SUMMARY.md`，不只报终版。达标与否看终版代码那一轮，但必须连同相邻轮次一起读——同一份代码相邻两轮
  B 集出过 0.75 / 0.90 / 0.30（分母只有 10 道 sufficient 题）。
- **并发纪律**：验收数字取低并发（≤3 路 LLM）那一轮。V4 轨迹 8 worker 与别的评测同时跑时 provider 回 429、
  客户端熔断，后续调用秒失败；同一时段的 V8 / V6 / e2e 结果留档为「负载下」，不计数。
- **V8 回答策略**：`detected` = `final.memory_conflicts` 非空且带 `memory_conflict:n` 护栏。检测分两档：规则档
  （模板相同 + 单数值不同）先行；一对都没检出且 `MEMORY_CONFLICT_LLM` 开着时，候选对批量送一次 LLM 判
  contradicts（`source=llm`、`confidence=null`，拿不准不产出）。LLM 档没跑成时护栏
  `memory_conflict_llm_call_failed` 等如实记录。正文并列 `[M#]`/`[E#]` 与数值是另两项检查，不计入 `detected`。
- **V6 独立判卷**：未改动的 V1 校验总线（`llm_claims → verify_claims`）对每节终稿重判，证据取该节计划里的
  evidence。**这把尺子本身噪声大**：两轮真跑同一任务（终稿相近）未支持率在 0.02–0.50 之间来回，按论断微平均
  0.19 / 0.22；同一份终稿单独复判，抽取成功的小节里未支持为 0。线（≤0.10）按两轮读数都是未过，但在判卷器
  稳定之前，这个数字既不能证明达标也不能精确定位缺口——先修尺子（V5）。
- **V9 真跑**（`--live`）先建隔离库再跑（`protect → hit_terms` 要读术语表）。真跑测的是「真实模型输出上的告警
  分布与占位符完整性」，不是对抗挑战集的 P/R——后者是离线把扰动译文喂给 `check_fidelity` 的结果。
- **V4 真跑基线**是 v2 金标口径；2026-12-24 的 v1 基线与它不可直接相减。真跑串行对照（`--workers 1`）与真跑
  `--diff` 本轮没跑，只有离线的串 / 并归一对比（28/28）。

## 11. 修复五轮 · 金标与判卷口径变更记录（2026-12-26，docs/acceptance/vfix-round5-20261226/）

> 基线 `main @ 12655ffc` → 本轮 `core-1.1.1`。只改有原文证据的条目；未列出的条目 diff 为零。

| 条目 | 改前 | 改后 | 证据块 | 理由 |
|---|---|---|---|---|
| `twin_09` | `expect` 缺 `kind`（`mode=range, y_from=2020, y_to=2021`） | 补 `"kind": "time_window"` | `goldset_temporal.json` 并入条目；其余 10 道 temporal 均有 `time_window` | `eval_gold.core_answer_metrics` 对缺失 kind 默认按普通问答题判卷；twin_09 因此被独立判卷记 partial，导致最终报表 `temporal: 0.0`（实际 n=1）。`verify_goldset.py` 新增 kind 必填校验防复发 |
| `fm_electra_mim` | 题问「MIM 目标函数的损失项公式」；参考答案仅一句描述、`key_points=["MIM"]` | 题问改为「生成器的掩码语言建模（MLM）损失项公式」；参考答案写完整公式 `L_MLM(x, θ_G) = E(∑_{i∈m} -log p_G(x_i \| x^masked))`；`key_points=["log p_G","i∈m"]`；引文补全 b23 全文 | `data-real/docir/p_1027fe244980.json` 块 `b23`；原 PDF 第 3 页印作 `L_MLM`，DocIR/OCR 识别为 `L_MIM` | 论文原文为 MLM，MIM 系 OCR 误读；条目只有旧描述无法区分公式对错 |
| `fm_electra_minimax` | 题问「极小极大（min-max）目标公式」；参考答案「对生成器与判别器参数的 min-max 极小极大目标」；`key_points=["min"]` | 题问改为「生成器与判别器的联合训练目标公式」；参考答案 `min_{θG,θD} ∑_{x∈X} L_MLM(x, θG) + λ L_Disc(x, θD)`，注明生成器以最大似然而非对抗方式训练；`key_points=["min","L_MLM","L_Disc"]`；引文补全 b27 全文 | `p_1027fe244980.json` 块 `b24`（"trained with maximum likelihood rather than being trained adversarially"）、`b26`（"We minimize the combined loss"）、`b27`（公式） | 原文不是 min-max；沿用旧题会让正确回答联合最小化公式的答案被判不符 |
| `tb_att_enfr` | 参考答案「Transformer (big) achieved 41.8 BLEU on EN-FR.」；`key_points=["41.8"]` | 参考答案补注：Table 2/Abstract 为 41.8，正文 §6.2.3 为 41.0，论文内部不一致；给出表格值 41.8（并指出不一致更佳）即覆盖；引文改为 Table 2 全文 | `data-real/docir/p_5e84333e8e1d.json` 表格 `t2`；块 `b85`（正文 41.0）、`b12`（Abstract 41.8） | 系统如实并列 41.8/41.0 被旧判卷判 partial；参考答案需承认原文矛盾 |

**判卷规则（`prompts/eval_judge.yaml` 1.0.0 → 1.1.0）**

- `correctness` 只由 `key_points` 覆盖与 `must_not_claim` 决定：全部覆盖且无违反 → correct；部分覆盖 → partial；核心错误/缺失关键要点/违反禁止论断 → incorrect。
- `extra_claims` 只列示，不参与 correctness 判定（其真伪由独立未支持率指标另行判定）；公式题与参考答案语义等价即算覆盖，变量名/排版/符号写法差异不算错。
- 统计口径：`core_answer_metrics` 新增 `correct_judged_n` 与 `small_sample`；`n < 3` 的类别在所有展示处标「样本过小，仅列示」；判卷关闭（not_judged）或 n=0 不输出比率。
