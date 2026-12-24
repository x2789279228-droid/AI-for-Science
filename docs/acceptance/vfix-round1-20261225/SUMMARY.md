# 纵向拓展修复一轮 · SUMMARY（脚本渲染，数字不手写）

- 生成时间：2026-12-25 07:42:15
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
| 两个失败格离线重放覆盖率 | [('c_4e67f81e13de', 0.282), ('c_143f895c794e', 0.202)] | [('c_4e67f81e13de', 1.0), ('c_143f895c794e', 1.0)] |
| number_not_in_evidence 题 / 数字 | 34 题 / 47 个 | 34 题 / 47 个 |

注：after.json 的 conflicts 只剩 1 对（同主体同指标同模板、单数值位不同），其余 101 对不再误报；逐对清单见 after.json 的 conflicts.per_question。

## 2. 阶段 2 金标与评测（G1–G5）

| 编号 | 产物 | 状态 |
|---|---|---|
| G1 conflicts | 未生成 | 未生成（超出 06:30 停止线） |
| G2 cell anchor | 未生成 | 未生成（超出 06:30 停止线） |
| G3 translation | 未生成 | 未生成（超出 06:30 停止线） |
| G4 memory conflict | 未生成 | 未生成（超出 06:30 停止线） |
| G5 human_labels_v5 | 未生成 | 未生成（超出 06:30 停止线） |

## 3. 阶段 3/4 定向验证（S5–S7 / R3 / R4）

| 项 | 产物 | 状态 |
|---|---|---|
| S5 number_not_in_evidence 离线 | 未生成 | 未生成（超出 06:30 停止线） |
| S6 20 artifacts SHA256 | 未生成 | 未生成（超出 06:30 停止线） |
| S7 readout guardrail 离线 | 未生成 | 未生成（超出 06:30 停止线） |
| R3 compare 定向真跑 | 未生成 | 未生成（超出 06:30 停止线） |
| R4 子集真跑 | 未生成 | 未生成（超出 06:30 停止线） |

## 4. 判定

- 阶段 1 五项修复（F1–F5）已实现并各带单测、本地提交（见 git log）。
- 阶段 2/3 与阶段 4 的 LLM 真跑（R3/R4）未做：到达 06:30 停止线时仅完成阶段 0/1 与 after.json；金标产物未生成，不能冒充达标。
- 门禁阈值未改；`docs/acceptance/eval-spec.md` 未编辑（待同步条目见 HANDOFF.md）。

