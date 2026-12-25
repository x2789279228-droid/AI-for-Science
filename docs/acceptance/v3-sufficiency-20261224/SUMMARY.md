# V3 · 充分性与冲突推理 —— 确定性层落地（2026-12-24）

纵向拓展方针 V3 的本轮增量：结构化充分性报告 + 回答内冲突检测（确定性规则层）
+ qa.yaml 冲突并列规则 + final 超集字段 + 前端徽标 + 离线评测。**LLM 语义冲突档、
20 对冲突金标集、30 题充分性人工金标轮未做**（缺口如实登记）。

## 1. 落地内容

| 件 | 内容 | 文件 |
|---|---|---|
| 充分性 | `assess_sufficiency`：复用 planner aspects + 证据覆盖 + verifier 可答性 verdicts（{aspect: [E#]} 真实形状）→ SufficiencyReport（covered/missing/verdict/confidence）；**单跳题恒 sufficient，不造假不充分** | `app/rag/sufficiency.py` |
| 冲突 | `detect_conflicts`：回答自身 claims 两两组合，复用 V2 `rule_relation`（数值剥除相似度+数值集合比对）；带双方论断与证据定位；**LLM 语义档未启用，source=rule 如实标** | 同上 |
| 接线 | responder claims 校验后检测 → final 超集 `conflicts`/`sufficiency` 字段（闭包初始化防 NameError——V1 同款坑）+ guardrail `answer_conflict:n`；runner 透传 | `responder.py` + `runner.py` |
| 提示词 | qa.yaml **2.6.0**：规则 3.5「证据间冲突并列双方与各自 [E#] 出处，不得静默取一边；时间先后导致的新旧差异不是冲突」——静态规则，生成时即生效（证据本身带冲突的场景） | `app/prompts/qa.yaml` |
| 前端 | FinalMeta 新徽标：「文献不一致 ×n（并列呈现，未取一边）」（tooltip 列双方+出处+source）；充分性 partial 徽标（覆盖 x/y 面） | `AnswerParts.tsx`、`types.ts` |
| 评测 | 离线代理口径（真值=管线自身行为存档，非人工金标，证据等级如实登记） | `api/scripts/eval_sufficiency.py` |

## 2. 数字（perf-20261223_full 存档 138 题重放）

> **更正（2026-12-25，修复一轮 S2）**：下面的「acc 0.877 ✓」「假不充分 0.0 ✓」**不成立为
> 验收证据**。`assess_sufficiency` 对这 138 题全部输出 `sufficient`（见本目录
> `eval_sufficiency.json` 的 `verdict_dist`），0.877 就是「恒判 sufficient」的基线
> （121/138），假不充分 0.0 是恒输出的副产品——数字真实，但没有判别力。评测脚本已加
> 判别力护栏（基线准确率、输出退化检测；退化或未超基线时 `acc_pass=false`）。修后归档
> 重放见 `../vfix-round1-20261225/sufficiency/eval_sufficiency.json`（acc 0.884 = 基线
> 0.884，`acc_pass=false`）。充分性的决策层改造（生成前判定并影响作答策略）仍未做。

- verdict 准确率 **0.877**（线 ≥0.80 ✓）；假「不充分」**0.0**（线 ≤0.10 ✓）；
  缺失面召回 None（该存档无 partial_missing 行——全绿轮无部分回答发生，
  口径无法在该存档上测出，如实登记，待含部分回答的真实轮次重算）；
- 规则冲突命中 **62 对**（784 claims 两两组合；无 P/R 真值对照——20 对冲突
  金标轮待做）；改述不误报由单测钉住（`test_conflict_paraphrase_not_flagged`）。
- 单测 8 例（单跳恒充分/部分/不足/verdicts 优先/冲突双方定位/改述不误报/去重）
  全过；agents/responder 回归 47 passed。

## 3. 已知缺口

1. **30 题充分性人工金标、20 对冲突金标未做**——现评测真值为管线行为存档
   （非人工），证据等级降级已登记；
2. **LLM 语义冲突档未启用**（每答 +≤1 次调用的预算线因此天然满足，0 次）；
3. 版本差异/实验条件不同的区分需 claim 级版本元数据（V2 已登记的同款缺口）；
4. qa.yaml conflict_note 槽位式注入未做（方案走的是静态规则 3.5，regen 轮
   动态注入待冲突状态入 checkpoint 后补）；
5. UI 已有徽标（AnswerParts），专门冲突抽屉视图未做；e2e 未跑（阶段 D 统一）。

## 4. 复现

```bash
cd api
python -m pytest tests/test_sufficiency.py tests/test_agents.py -q
python scripts/eval_sufficiency.py --eval ../docs/acceptance/perf-20261223_full/eval_gold.json --out ../docs/acceptance/v3-sufficiency-20261224
```
