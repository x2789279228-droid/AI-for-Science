# 四通道检索 A/B 报告

- 题库：86 题可评（scripts\goldset_core.json）
- 隔离库：`D:\传智杯\_bge_engine\ab_a\_isolated`
- 实体图：{'entities': 355, 'edges': 5528, 'communities': 7, 'by_source': {'rule': 208, 'seed': 147}}
- 视觉索引：{'model': 'doubao-embedding-vision', 'available': True, 'scope': ['figure', 'table'], 'rows': [], 'current': 0}

| 配置 | recall@5 | strict@5 | MRR@5 | ΔMRR | 胜/负 | p | p95 ms | 判定 |
|---|---|---|---|---|---|---|---|---|
| base | 0.849 | 0.849 | 0.66 |  | / |  | 50.8 | — |
| kg_only | 0.209 | 0.209 | 0.141 | -0.519 | 4/63 | 0.0 | 4.5 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.3 | 0.814 | 0.814 | 0.596 | -0.064 | 3/16 | 0.0044 | 46.6 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.6 | 0.814 | 0.814 | 0.59 | -0.07 | 3/17 | 0.0026 | 51.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@1.0 | 0.814 | 0.814 | 0.581 | -0.079 | 5/21 | 0.0025 | 46.9 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_noexpand@0.6 | 0.814 | 0.814 | 0.601 | -0.059 | 2/15 | 0.0023 | 47.7 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_nocomm@0.6 | 0.814 | 0.814 | 0.59 | -0.07 | 3/17 | 0.0026 | 45.2 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.3 | 0.849 | 0.849 | 0.66 | 0.0 | 0/0 | 1.0 | 47.3 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05） |
| both@0.3 | 0.814 | 0.814 | 0.596 | -0.064 | 3/16 | 0.0044 | 50.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.6 | 0.849 | 0.849 | 0.66 | 0.0 | 0/0 | 1.0 | 44.0 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05） |
| both@0.6 | 0.814 | 0.814 | 0.59 | -0.07 | 3/17 | 0.0026 | 49.3 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@1.0 | 0.849 | 0.849 | 0.66 | 0.0 | 0/0 | 1.0 | 46.4 | 不采纳（gain_ge_0.03，sign_test_p_lt_0.05） |
| both@1.0 | 0.814 | 0.814 | 0.581 | -0.079 | 5/21 | 0.0025 | 49.7 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |

## 结论

- 过线（可改默认开）：无
- 未过线：已实现、默认关（开关见 .env.example 的 KG_* / VISUAL_*）。
