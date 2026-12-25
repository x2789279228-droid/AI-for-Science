# 纵向拓展修复一轮 · SUMMARY（脚本渲染，数字不手写）

- 生成时间：2026-12-25 11:43:44
- 渲染器：`api/scripts/render_vfix_summary.py`
- 输入：`before.json`、`after.json` 及各评测 JSON（缺失如实标「未生成」）

## 1. 修前 / 修后对照（只引用 before.json、after.json）

| 指标 | 修前（before.json） | 修后（after.json） |
|---|---|---|
| conflicts 对数 / 被标题数 | 102 对 / 9 题 | 1 对 / 1 题 |
| polarity negative 占比 | 195/716 (0.272) | 176/716 (0.246) |
| 仅因常见非否定词被判 negative | 3 | 0 |
| claim_id 数值不同但归一 ID 相同 | 0 | 0 |
| compare cell_quote_provenance（归档） | 0.8 | 0.8 |
| 两个失败格离线重放覆盖率 | `c_4e67f81e13de` 0.282 / `c_143f895c794e` 0.202 | `c_4e67f81e13de` 1.0 / `c_143f895c794e` 1.0 |
| number_not_in_evidence 题 / 数字 | 34 题 / 47 个 | 34 题 / 47 个 |

注：after.json 的 conflicts 只剩 1 对（同主体同指标同模板、单数值位不同），其余 101 对不再误报；逐对清单见 after.json 的 conflicts.per_question。

## 2. 阶段 2 金标与评测（G1–G5）

| 项 | 产物 | 状态 |
|---|---|---|
| G1 conflicts | `g1_conflicts/eval_conflicts.json` | 已生成 |
| G2 cell anchor | `g2_cell_anchor/eval_cell_anchor.json` | 已生成 |
| G3a translation block | `g3a_translation_block/eval_translation_block.json` | 已生成 |
| G3b translation align | `g3b_translation_align/eval_translation_align.json` | 已生成 |
| G4 memory conflict | `g4_memory_conflict/eval_memory_conflict.json` | 已生成 |
| G5 human_labels_v5 | `human_labels_v5.csv` | 已生成 |

金标标签来自两名**模型**标注员（阿里云 deepseek-v4.1-flash + ZCode 会话内标注），不是人工真值；`api/scripts/verify_goldset_vfix.py` 静态自检全过。

## 3. 阶段 3/4 定向验证（S / R）

| 项 | 产物 | 状态 |
|---|---|---|
| S2 claims eval | `claims/eval_claims.json` | 已生成 |
| S2 sufficiency eval | `sufficiency/eval_sufficiency.json` | 已生成 |
| S5 number_not_in_evidence 归因 | `s5_number_guard/s5_number_guard.json` | 已生成 |
| S6 artifacts SHA256 重放 | `s6_artifact_replay/s6_artifact_replay.json` | 已生成 |
| S7 readout guardrail 重放 | `s7_readout_guard/s7_readout_guard.json` | 已生成 |
| R2 e2e | `e2e/e2e_result.json` | 已生成 |
| R3 compare 定向真跑 | `r3_compare/eval_compare_cells.json` | 已生成 |
| R4 子集真跑 | `subset/r4_summary.json` | 已生成 |

## 4. 金标上的实测数字（全部读自评测 JSON；标签是模型标注，非人工）

| G1 冲突规则（同一批对上跑修前/修后规则） | 精确率 | 召回 | F1 | tp / fp / fn |
|---|---|---|---|---|
| 修前（2e210fa8^ 的 relations.py） | 0.295 | 0.75 | 0.424 | 18 / 43 / 6 |
| 修后（保守版） | 1.0 | 0.125 | 0.222 | 3 / 0 / 21 |

金标 74 对（归档 32 + 构造 42），真冲突 24（模板相同 3、模板不同 21）；两名模型标注员原始一致 1.0、κ 1.0。
修后正例召回：模板相同 1.0、模板不同 0.0（修前分别为 1.0 / 0.714）。

- **G4 记忆冲突**：28 个合成案例 / 84 对 / 真冲突 13。修后 P 1.0 · R 0.538 · F1 0.7（返回 7）；F6 之前（只剥冒号标签）返回 0、R 0.0。

- **G2 表格格子**（32 条 / 19 篇）：列对 0.625 · 行对 0.25 · **行列全对 0.094（3/32）** · 回退表体（fallback）0.062。

- **G3a 译文保真**（自然集 50 块）：数值：金标被破坏 1 · 误报 9 · 漏报 1 · P 0.0 · R 0.0；专名：金标被破坏 0 · 误报 37 · 漏报 0 · P 0.0 · R —；否定：金标被破坏 0 · 误报 5 · 漏报 0 · P 0.0 · R —。
  - 扰动集检出率（应报）：number_remove 0.919（n=37）；number_change 0.919（n=37）；entity_drop 0.955（n=22）；negation_drop 0.429（n=7）。
  - 等价写法误报率（不应报）：number_to_chinese 0.889（n=36）；hours_to_days 1.0（n=1）；percent_to_fraction 1.0（n=1）。
  - 同一批样本上的修前（`0f7b589b^` 的 check_fidelity）→ 修后：自然集误报 数值 9→9、专名 18→37、否定 0→5；扰动集检出率 number_remove 0.919→0.919、number_change 0.919→0.919、entity_drop 0.455→0.955、negation_drop 0.0→0.429。


- **G3b 句级对齐**（25 块 / 123 句对）：P 0.923 · R 0.878 · F1 0.9 · 块级全对 0.8 · 分段一致率 0.88。

- **S2 充分性判别力护栏**（归档 138 题）：模块对全部题输出 sufficient，acc 0.884 = 恒判 sufficient 的基线 0.884（增益 0.0）→ `acc_pass` = False（输出退化：模块对全部题输出同一 verdict，acc 等于恒判基线，无判别力；acc 未超过恒判 sufficient 基线）。

- **S5 number_not_in_evidence 归因**：被标题数 17 → 34（去掉重放副本后 25；重放把 1 道题复制出 10 份被标副本）；引用表格 chunk 的被标 claim 5 条，其中「只因剥前缀才缺失」的 token 0 个。结论：check_numbers 判定逻辑未变；V7 只改 _support_evidence_text。after 里引用表格 chunk 的被标 claim 中，因剥前缀才缺失的 token 数见 tokens_missing_only_because_prefix_stripped（为空即与 V7 无关）。升高来自两次运行答案与引用证据不同，重放集把单题波动放大 10 倍。

- **S7 读数护栏离线重放**：figure 类 20 题，引用读数块 6 题、答案用了读数数字 6 题，其中含未佐证读数 0 题，护栏触发 0 次。读法：n_with_uncorroborated_readout_numbers 为 0 → 护栏无事可做（答案没有用未佐证读数），不能据此声称护栏有效；大于 0 而 n_guard_fired_replay 为 0 → 护栏漏报。护栏「未佐证」的判定偏宽：数字串在任一被引块里出现即算佐证，不看单位与语境。

- **S6 证据清单重放**：库内 artifacts 63 行，重放 63 条，指纹一致 63，整条一致 63，证据项 504/504 → 通过。

- **R3 对比 3 题定向真跑**：cell_quote_provenance = 1.0（修前归档 0.80，线 ≥0.90）· 格 10/12 · gold_cell_acc 0.83 · unsupported_ratio 0.08 · missing_honest 1.0 · 整题通过 2/3（compare_ok=False）· 用时 68.6s。

- **R2 e2e**：54 passed / 0 failed / 0 skipped（51 条既有 + 3 条新增 `vertical.spec.ts`）。

- **R4 子集真跑**（64 题：single_hop 30、table 6、multi_hop 8、figure 16、figure_trap 4；修前归档同批 64 题，只取核心题库问答段）：证据有效（rerank_degraded / timeout / llm_call_failed / graph_error 被标题数 {"rerank_degraded": 0, "timeout": 0, "llm_call_failed": 0, "graph_error": 0}）· 单题用时中位 42.75s、最大 103.6s · 门禁通过 8/8。
  - 同一批题上的护栏（被标题数，修前归档 → 修后）：answer_conflict 3→0 题、memory_conflict 0→0 题、number_not_in_evidence 15→13 题、readout_guardrail 0→0 题。
  - 冲突对数（同一把尺子重放）：修前归档 1 对 / 1 题 → 修后 0 对 / 0 题。修前归档被 `answer_conflict` 标的 3 题逐题核对：误报 2、真差异 1；修后新回答里未被报出的已知真差异 1 处（模板不同，保守规则按设计不判；见 answer_conflict_review）（核对由模型会话完成，非人工）。
  - `number_not_in_evidence`：修前归档 15 题 / 27 个 → 修后 13 题 / 17 个；`readout_guardrail` 修后 0 题。
  - 回答质量（判卷器未校准，仅列示）：correct_judged 修前 {"figure": 0.75, "figure_trap": 0.75, "formula": 0.875, "multi_hop": 1.0, "paraphrase": 0.909, "single_hop": 0.833, "table": 0.667, "temporal": 0.0} → 修后 {"figure": 0.812, "figure_trap": 0.75, "multi_hop": 1.0, "single_hop": 0.867, "table": 0.833}。

## 5. 判定

- 阶段 1 五项修复（F1–F5）已实现并各带单测；接手后另修 F6（记忆引导语剥离）、F7（`AgentState` 声明 final 超集字段）与 F8（表格前缀剥离对无合成头文本保持旧行为），见 git log。
- G1 冲突规则：精确率 1.0（线 ≥0.95，过线）；召回 0.125（方针线 ≥0.75，未达）——保守规则只抓模板完全相同的冲突，改述类结构性漏报，如实记缺口，不回头调规则凑线。
- G2 表格格子：行列全对 0.094（方针线 ≥0.9，未达）——`find_cell` 只区分列不区分行，如实记缺口。
- G3 译文保真：自然集上警告精确率 0.0（线 ≥0.8，未达）、召回 0.0（线 ≥0.7，未达）——51 条警告全部是误报。修前 → 修后（同一批样本，`0f7b589b^`）：删否定检出 0.0 → 0.429，删专名检出 0.455 → 0.955，自然集误报 27 → 51 条——修前在生产方向（英→中）否定检查从不触发，修后能触发，但正常译文上的警告仍几乎全是误报。警告只供「待核对」，如实记缺口。
- G4 记忆冲突：精确率 1.0（线 ≥0.8，过线）；召回 0.538（改述类漏报）。`memory_conflict_detect` 仍默认关，是否默认开由你定。
- R3 对比 3 题：`cell_quote_provenance` 1.0（修前归档 0.80，目标 ≥0.9，过线）；整题 `compare_ok` = False——层数/参数量题的 BERT 格引文取到表头行，与 G2 同源，如实记缺口。
- R2 e2e：54 passed / 0 failed / 0 skipped → 达标（51 条既有全过 + 3 条新增）。
- R4 子集真跑：64 题跑完，证据有效；门禁通过 8 / 8。`answer_conflict` 被标题数 3 → 0——修前的 3 题里 2 题是误报（已清掉）、1 题是真差异，修后新回答里未被报出（G1 召回缺口的真实一例）；`number_not_in_evidence` 被标题数 15 → 13；`readout_guardrail` 修后 0 题；`memory_conflict` 默认关且评测不带记忆，0 题。
- 门禁阈值未改；`docs/acceptance/eval-spec.md` 未编辑（待同步条目见 HANDOFF.md）。

