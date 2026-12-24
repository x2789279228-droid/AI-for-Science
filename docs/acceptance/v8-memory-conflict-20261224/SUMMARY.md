# V8 · 记忆冲突治理 —— 确定性层落地（2026-12-24）

纵向拓展方针 V8 的本轮增量：memory/conflict.py（记忆×论文确定性冲突检测）+
responder 接线（final 超集 memory_conflicts + guardrail）+ qa.yaml 2.7.0 记忆冲突
并列规则 + 前端徽标。**20 对冲突金标轮、100 条写入精度审计、eval_memory_conflict
.py、冲突抽屉/时间线视图未做**（缺口登记）。

## 1. 落地内容

| 件 | 内容 |
|---|---|
| 检测 | `detect_memory_conflicts(memory_events, paper_claims)`：同主体 4-gram 粗筛 → V2 `rule_relation`（记忆域阈值 0.70——记录性措辞噪声大；**同主体门控与「数值不同」条件不变，改述（数值相同）结构性不误报**）→ contradicts 对带 M#/E# 定位、事件时间戳、origin（user/literature 如实入册） |
| 标签剥离 | `_label_strip`：剥记忆内容开头的短标签段（「我的实验记录：」「假设：」≤12 字）——标签是记录组织方式不是论断本体，参与相似度会稀释阈值（实测掉 0.8 线下） |
| 接线 | responder：m_anchors 重建事件 → 检测 → final 超集 `memory_conflicts` + guardrail `memory_conflict:n`；**裁决权在用户**（不静默取一边；build_memory_block 只注入本人陈述，origin=user 按构造成立） |
| 提示词 | qa.yaml 2.7.0：记忆例外条款追加「记忆与证据不一致时并列 [M#]/[E#] 与时间，不得静默取一边，裁决权在用户」（retrieve.py 块引导语同步） |
| 前端 | FinalMeta「记忆与论文不一致 ×n」徽标（tooltip 列双方+origin+出处） |

## 2. 测试（6 例，0 次 LLM）

冲突检出（origin/claim_index/E# 定位完整）/ 改述同数值不误报 / 无关记忆不误报 /
跨主体（方法 B vs RoBERTa）不误报（V8 注意事项）/ 空路径零开销 /
origin=literature 如实标记。记忆路径回归（memory_responder_path 4 例）+
prompts 钉版（2.7.0）+ tsc/vitest 全绿。

## 3. 已知缺口

1. **20 对冲突金标（P/R ≥0.80/0.75）、10 条无冲突/改述误报对照、20 题回答策略
   准确率、100 条写入精度审计（人工标）未做**——与 V2/V3 金标轮合并做；
2. LLM 语义冲突档未启用（source=rule；零额外 LLM 调用——验收线天然满足）；
3. 记忆路径冲突的「转文献证据或并列展示」策略：并列徽标已做，memory_qa 路径
   的冲突改道未做；
4. eval_memory_conflict.py 未建（同金标轮）；
5. 冲突抽屉/时间线视图未做（徽标 tooltip 已列双方）；
6. p50 +≤10% 验收线：检测为纯规则（无冲突路径零开销），数值待全量轮。

## 4. 复现

```bash
cd api && python -m pytest tests/test_memory_conflict.py tests/test_memory_responder_path.py -q
```
