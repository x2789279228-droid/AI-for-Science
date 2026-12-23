# 四通道检索 A/B 报告

- 题库：86 题可评（scripts\goldset_core.json）
- 隔离库：`D:\传智杯\_kgraph_probe\out\channels\_isolated`
- 实体图：{'entities': 405, 'edges': 7054, 'communities': 7, 'by_source': {'llm': 27, 'rule': 231, 'seed': 147}}
- 视觉索引：{'model': 'doubao-embedding-vision', 'available': True, 'scope': ['figure', 'table'], 'rows': [{'modality': 'figure', 'model': 'doubao-embedding-vision', 'n': 444, 'p': 19}, {'modality': 'table', 'model': 'doubao-embedding-vision', 'n': 247, 'p': 20}], 'current': 691}

| 配置 | recall@5 | strict@5 | MRR@5 | ΔMRR | 胜/负 | p | p95 ms | 判定 |
|---|---|---|---|---|---|---|---|---|
| base | 0.86 | 0.86 | 0.662 |  | / |  | 44.2 | — |
| kg_only | 0.233 | 0.233 | 0.15 | -0.512 | 5/64 | 0.0 | 4.3 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.3 | 0.814 | 0.814 | 0.598 | -0.064 | 2/16 | 0.0013 | 47.9 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@0.6 | 0.814 | 0.814 | 0.592 | -0.07 | 2/17 | 0.0007 | 45.3 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg@1.0 | 0.802 | 0.802 | 0.575 | -0.087 | 4/23 | 0.0003 | 49.7 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_noexpand@0.6 | 0.826 | 0.826 | 0.597 | -0.065 | 1/16 | 0.0003 | 44.5 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| kg_nocomm@0.6 | 0.814 | 0.814 | 0.592 | -0.07 | 2/17 | 0.0007 | 49.0 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.3 | 0.837 | 0.837 | 0.595 | -0.067 | 1/15 | 0.0005 | 767.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower，p95_latency_le_1.5x） |
| both@0.3 | 0.814 | 0.814 | 0.547 | -0.115 | 2/25 | 0.0 | 46.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@0.6 | 0.837 | 0.837 | 0.595 | -0.067 | 1/15 | 0.0005 | 46.6 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| both@0.6 | 0.791 | 0.791 | 0.512 | -0.15 | 3/32 | 0.0 | 53.2 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| visual@1.0 | 0.837 | 0.837 | 0.595 | -0.067 | 6/23 | 0.0023 | 46.8 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |
| both@1.0 | 0.802 | 0.802 | 0.514 | -0.148 | 6/36 | 0.0 | 52.4 | 不采纳（gain_ge_0.03，recall_not_lower，strict_not_lower） |

## 结论

- 过线（可改默认开）：无
- 未过线：已实现、默认关（开关见 .env.example 的 KG_* / VISUAL_*）。
