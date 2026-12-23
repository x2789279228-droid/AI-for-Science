# 四通道检索 A/B 报告

- 题库：86 题可评（scripts\goldset_core.json）
- 隔离库：`D:\传智杯\_bge_engine\ab_b\_isolated`
- 实体图：{'entities': 355, 'edges': 5528, 'communities': 7, 'by_source': {'rule': 208, 'seed': 147}}
- 视觉索引：{'model': 'doubao-embedding-vision', 'available': True, 'scope': ['figure', 'table'], 'rows': [], 'current': 0}

| 配置 | recall@5 | strict@5 | MRR@5 | ΔMRR | 胜/负 | p | p95 ms | 判定 |
|---|---|---|---|---|---|---|---|---|
| base | 0.791 | 0.791 | 0.647 |  | / |  | 46.4 | — |
| kg_only | 0.209 | 0.209 | 0.141 | -0.506 | 4/58 | 0.0 | 3.1 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.3 | 0.756 | 0.756 | 0.592 | -0.055 | 3/14 | 0.0127 | 41.6 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.6 | 0.756 | 0.756 | 0.586 | -0.061 | 3/15 | 0.0075 | 43.5 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@1.0 | 0.767 | 0.767 | 0.564 | -0.083 | 4/20 | 0.0015 | 42.3 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_noexpand@0.6 | 0.756 | 0.756 | 0.589 | -0.058 | 1/13 | 0.0018 | 41.7 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_nocomm@0.6 | 0.756 | 0.756 | 0.586 | -0.061 | 3/15 | 0.0075 | 41.9 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.3 | 0.791 | 0.791 | 0.647 | 0.0 | 0/0 | 1.0 | 42.1 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05） |
| both@0.3 | 0.756 | 0.756 | 0.592 | -0.055 | 3/14 | 0.0127 | 41.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.6 | 0.791 | 0.791 | 0.647 | 0.0 | 0/0 | 1.0 | 40.9 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05） |
| both@0.6 | 0.756 | 0.756 | 0.586 | -0.061 | 3/15 | 0.0075 | 41.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@1.0 | 0.791 | 0.791 | 0.647 | 0.0 | 0/0 | 1.0 | 41.8 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05） |
| both@1.0 | 0.767 | 0.767 | 0.564 | -0.083 | 4/20 | 0.0015 | 43.5 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |

## 结论

- 过线（可改默认开）：无
- 未过线：已实现、默认关（开关见 .env.example 的 KG_* / VISUAL_*）。
