# 四通道检索 / GraphRAG 验收证据（2026-12-22）

对应文档：`docs/四通道检索与GraphRAG-改造清单.md`。全部在隔离副本 / 隔离栈上完成，未写 `data-real`，
未碰开发用的 `:8100` / `:3005`（隔离栈用 13005 / 18100）。

| 文件 | 内容 |
|---|---|
| `run1-channels_kg.{md,json}` | 预注册矩阵第 1 次运行（实体图 405 个，LLM 二档 27 个） |
| `run2-channels_full.{md,json}` | 第 2 次：规则档加作者名 / 领域缩写 / 变体合并过滤后重跑（365 个） |
| `run3-channels_final.{md,json}` | 第 3 次：视觉向量回填后的终跑——清单 §五 的表取自这次 |
| `run4-full-llm-graph-channel.{md,json}` | 第 4 次：LLM 二档补全到 20/20 篇（437 个，LLM 153 个）后只重跑图通道，结论不变 |
| `probes/` | 段 0 探针与第 4 次运行的脚本（`p_*.py` 探针、`setup_snapshot.py` 建隔离快照、`ab_full_llm.py`）。路径写的是当时的临时目录 `D:\传智杯\_kgraph_probe`，复跑需改路径 |
| `engine-ab/` | 文本引擎 A/B（方舟 vs 硅基流动 Pro/BAAI/bge-m3）：`engine-ab-retrieval.json` 检索层配对、`engine-ab-rerank-*.json` 线上口径（top-20 → 重排 → 前 8）逐题名次与汇总、`channels_ark.md` / `channels_bge.md` 两侧矩阵、`reembed-isolated.log` 隔离副本重嵌日志、三个脚本。结论：不过线，未切换 |
| `engine-ab-qwen3/` | 文本引擎 A/B 续篇：硅基流动 Qwen/Qwen3-Embedding-8B（4096 维）对照方舟——检索层 −0.046 / −0.030、重排后 −0.023，全部不过线，不采纳；含两侧逐题记录、重嵌日志与脚本 |
| `rerank-ab-20261223/` | 重排模型 A/B：智谱默认值 vs bge-reranker-v2-m3（免费/Pro）vs Qwen3-Reranker-8B，双嵌入轴 × 池快照同候选配对——智谱比不重排差 −0.174（p<0.001），bge 全检查通过（+0.093/+0.116 recall@8），Qwen3 质量最优但延迟 2.1×；含双轴逐题记录、池快照、开关补扫与脚本 |
| `screens/` | 图谱页截图：默认引用图（亮）、实体图（亮）、类型筛选 + 抽屉（亮 / 暗） |
| `ruff.log` / `pytest.log` | `ruff check app/ tests/ scripts/` 通过；全量 pytest 1271 passed / 4 skipped |
| `tsc.log` / `web-lint.log` / `vitest.log` | 前端三道门禁：tsc 0 错、lint 无警告、vitest 234 passed |
| `contrast.log` | 对比度门禁 FAIL=0 |

e2e 54（图谱页切换）在隔离栈 1/1 passed（19 s）；导入 → 自动重建、删除 → 零残留为隔离栈上的 API 实测，
记录在清单 §十。
