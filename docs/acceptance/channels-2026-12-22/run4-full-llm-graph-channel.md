# 四通道检索 A/B 报告（LLM 二档补全后 · 仅图通道）

- 题库：86 题可评（D:\传智杯\scholar-agent\api\scripts\goldset_core.json）
- 隔离库：`D:\传智杯\_kgraph_probe\out\channels_full_llm\_isolated`
- 实体图：{'entities': 437, 'edges': 7748, 'communities': 8, 'by_source': {'llm': 153, 'rule': 137, 'seed': 147}, 'llm_status': {'done': 20}}
- 视觉索引：{}

| 配置 | recall@5 | strict@5 | MRR@5 | ΔMRR | 胜/负 | p | p95 ms | 判定 |
|---|---|---|---|---|---|---|---|---|
| base | 0.849 | 0.849 | 0.66 |  | / |  | 53.0 | — |
| kg_only | 0.244 | 0.244 | 0.162 | -0.498 | 5/61 | 0.0 | 7.0 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.3 | 0.802 | 0.802 | 0.594 | -0.066 | 2/16 | 0.0013 | 50.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.6 | 0.802 | 0.802 | 0.588 | -0.072 | 2/17 | 0.0007 | 49.2 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@1.0 | 0.791 | 0.791 | 0.576 | -0.084 | 4/22 | 0.0005 | 55.1 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_noexpand@0.6 | 0.814 | 0.814 | 0.601 | -0.059 | 1/14 | 0.001 | 54.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_nocomm@0.6 | 0.802 | 0.802 | 0.587 | -0.073 | 2/17 | 0.0007 | 50.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |

## 结论

- 过线（可改默认开）：无
- 未过线：已实现、默认关（开关见 .env.example 的 KG_* / VISUAL_*）。
