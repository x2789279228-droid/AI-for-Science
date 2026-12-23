# V5 · 独立判卷与校准 —— 重做标注集 + 防伪修正（2026-12-24）

纵向拓展方针 V5 的本轮增量：**修好尺子**（校准集结构 + κ 报告防伪），判卷器门禁
仍未激活（差人工标注一步），如实登记。

## 1. 做了什么

| 项 | 内容 | 产物 |
|---|---|---|
| 校准集重建 | 从 `perf-20261223_full/eval_gold.json`（全量 20/20 门禁全绿轮）分层抽样 | `eval-calibration/{items,key,labels}.*` |
| 负例分层（回答） | 含未支持论断的回答（管线真实失败信号，58 条候选）先抽满 20，干净组轮转补齐 | `build_calibration_set.py::sample_answers` |
| 层内打散（论断） | supported/needs_check/absent|unsupported 各 20，按对话轮转——不再连取头部 | `build_calibration_set.py::_diversify` |
| 判卷器预标重算 | doubao-seed-2.1-lite，prompt 1.0.0，100 条（90 有标） | `eval-calibration/prelabels.json` |
| κ 报告防伪 ① | **模型预标行不再与判卷器自对拍**（旧代码恒产出假 κ=1） | `eval_kappa.py::judge_pairs_from` |
| κ 报告防伪 ② | 报告新增 prevalence（truth/pred 分布+率） | `eval_kappa.py::prevalence` |
| 风险-覆盖（新） | verifier 分数选择性预测：AURC / coverage@0.90 / SVG 曲线 | `eval_risk_coverage.py` + `risk_coverage.{json,svg}` |
| 标注模板 | labels.csv 加 annotator / annotated_at / label_source 列 | `eval-calibration/labels.csv` |
| 基线归档 | 旧退化集 + 旧 κ 报告 | `before/` + `before.json` |

## 2. 数字（全部脚本产物，不手写）

- 论断分层（key.json meta.actual）：supported 20 / needs_check 20 / absent|unsupported 20。
- 判卷预标分布：论断 35 supported / 10 partial / 15 unsupported；回答 23 correct /
  2 partial / 5 incorrect / 10 无参考不预标（如实标 None）——**退化检查通过**
  （旧集：60 全 supported + 40 全 correct）。
- κ(管线, 标注)=0.45，95%CI [0.283, 0.609]，n=90（模型预标口径）——判卷器与
  管线自检有实质分歧，独立判卷有信息增量。
- κ(判卷, 标注)=无（n=0，防伪剔除后的如实结果）；**激活判定：不进门禁**
  （人工标注 0 条 < 20 条底线）。
- 风险-覆盖：n=27（有真值样本），AURC=0.9064 vs 随机基线 0.7778（Δ=+0.13），
  coverage@acc≥0.90=0.78——verifier 分数有排序能力（真值为模型预标，曲线仅参考）。

## 3. 已知缺口（不调阈值，如实入册）

1. **人工标注缺失**：labels.csv 的 human_label 列待填（annotator/annotated_at 如实）。
   先标 20 条子集即可起评 κ；κ≥0.60 且 CI 下界≥0.40 后写 `activation.json`
   `judge_in_gates: true`，判卷指标才进门禁。
2. **判卷器同源偏好**：EVAL_JUDGE_MODEL 空 → 判卷与问答同为 doubao（MiniMax key
   401、方舟 agent 端点不含 DeepSeek 家族，跨家族暂不可得）。报告已如实标注，
   人工标注到位后该偏好影响自动被 κ 校准吸收。
3. 风险-覆盖真值为模型预标：非独立真值，曲线不构成质量主张；人工标注后重算。

## 4. 复现

```bash
cd api
python scripts/build_calibration_set.py --eval ../docs/acceptance/perf-20261223_full/eval_gold.json --prelabel
python scripts/eval_kappa.py
python scripts/eval_risk_coverage.py --eval ../docs/acceptance/perf-20261223_full/eval_gold.json --out ../docs/acceptance/v5-calibration-20261224
python -m pytest tests/test_calibration_sampling.py tests/test_eval_kappa_degenerate.py tests/test_eval_judge.py -q
```

测试：`test_calibration_sampling.py` 6 例（负例分层/层内打散/自对拍防伪/prevalence）
+ 既有 `test_eval_kappa_degenerate.py` 4 例全绿。
