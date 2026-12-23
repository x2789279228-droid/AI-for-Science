# 四通道检索 A/B 报告

- 题库：86 题可评（scripts\goldset_core.json）
- 隔离库：`D:\传智杯\_kgraph_probe\out\channels\_isolated`
- 实体图：{'entities': 365, 'edges': 5845, 'communities': 8, 'by_source': {'llm': 27, 'rule': 191, 'seed': 147}}
- 视觉索引：{'model': 'doubao-embedding-vision', 'available': True, 'scope': ['figure', 'table'], 'rows': [{'modality': 'figure', 'model': 'doubao-embedding-vision', 'n': 444, 'p': 19}, {'modality': 'table', 'model': 'doubao-embedding-vision', 'n': 247, 'p': 20}], 'current': 691}

| 配置 | recall@5 | strict@5 | MRR@5 | ΔMRR | 胜/负 | p | p95 ms | 判定 |
|---|---|---|---|---|---|---|---|---|
| base | 0.849 | 0.849 | 0.66 |  | / |  | 52.3 | — |
| kg_only | 0.209 | 0.209 | 0.141 | -0.519 | 4/63 | 0.0 | 5.3 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.3 | 0.814 | 0.814 | 0.596 | -0.064 | 3/16 | 0.0044 | 51.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.6 | 0.814 | 0.814 | 0.59 | -0.07 | 3/17 | 0.0026 | 51.5 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@1.0 | 0.814 | 0.814 | 0.581 | -0.079 | 5/21 | 0.0025 | 55.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_noexpand@0.6 | 0.814 | 0.814 | 0.601 | -0.059 | 2/15 | 0.0023 | 51.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_nocomm@0.6 | 0.814 | 0.814 | 0.59 | -0.07 | 3/17 | 0.0026 | 50.9 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.3 | 0.826 | 0.826 | 0.594 | -0.066 | 1/14 | 0.001 | 835.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower，p95_latency_le_1.5x） |
| both@0.3 | 0.814 | 0.814 | 0.548 | -0.112 | 3/24 | 0.0 | 56.2 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.6 | 0.826 | 0.826 | 0.594 | -0.066 | 1/14 | 0.001 | 52.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| both@0.6 | 0.791 | 0.791 | 0.518 | -0.142 | 4/30 | 0.0 | 55.5 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@1.0 | 0.826 | 0.826 | 0.594 | -0.066 | 6/22 | 0.0037 | 50.9 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| both@1.0 | 0.791 | 0.791 | 0.518 | -0.142 | 7/34 | 0.0 | 53.2 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |

## 结论

- 过线（可改默认开）：无
- 未过线：已实现、默认关（开关见 .env.example 的 KG_* / VISUAL_*）。
