# 四通道检索 A/B 报告

- 题库：86 题可评（scripts\goldset_core.json）
- 隔离库：`D:\传智杯\_kgraph_probe\out\channels\_isolated`
- 实体图：{'entities': 405, 'edges': 7054, 'communities': 7, 'by_source': {'llm': 27, 'rule': 231, 'seed': 147}}
- 视觉索引：{'model': 'doubao-embedding-vision', 'available': True, 'scope': ['figure', 'table'], 'rows': [], 'current': 0}

| 配置 | recall@5 | strict@5 | MRR@5 | ΔMRR | 胜/负 | p | p95 ms | 判定 |
|---|---|---|---|---|---|---|---|---|
| base | 0.849 | 0.849 | 0.662 |  | / |  | 51.0 | — |
| kg_only | 0.233 | 0.233 | 0.15 | -0.512 | 5/63 | 0.0 | 6.7 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.3 | 0.814 | 0.814 | 0.598 | -0.064 | 2/15 | 0.0023 | 52.9 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.6 | 0.814 | 0.814 | 0.592 | -0.07 | 2/16 | 0.0013 | 53.0 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@1.0 | 0.814 | 0.814 | 0.578 | -0.084 | 4/21 | 0.0009 | 54.3 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_noexpand@0.6 | 0.826 | 0.826 | 0.597 | -0.065 | 1/15 | 0.0005 | 51.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_nocomm@0.6 | 0.814 | 0.814 | 0.592 | -0.07 | 2/16 | 0.0013 | 50.5 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.3 | 0.849 | 0.849 | 0.662 | 0.0 | 0/0 | 1.0 | 797.5 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05，p95_latency_le_1.5x） |
| both@0.3 | 0.814 | 0.814 | 0.598 | -0.064 | 2/15 | 0.0023 | 47.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.6 | 0.849 | 0.849 | 0.662 | 0.0 | 0/0 | 1.0 | 46.1 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05） |
| both@0.6 | 0.814 | 0.814 | 0.592 | -0.07 | 2/16 | 0.0013 | 47.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@1.0 | 0.849 | 0.849 | 0.662 | 0.0 | 0/0 | 1.0 | 47.1 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05） |
| both@1.0 | 0.814 | 0.814 | 0.578 | -0.084 | 4/21 | 0.0009 | 48.2 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |

## 结论

- 过线（可改默认开）：无
- 未过线：已实现、默认关（开关见 .env.example 的 KG_* / VISUAL_*）。
