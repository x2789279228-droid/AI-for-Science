# 性能优化 · 修复一轮 SUMMARY（由 scripts/render_perf_summary.py 渲染，勿手改）

- 渲染时间：2026-12-23 20:33:56
- 证据齐备度：11/11

## P9 归因（TestClient，LLM-off，改动前）
- p50 1448ms / p95 1623ms / wall 1.6s errors=0
- 归因结论见 性能优化方针.txt「P9 · 归因表」；历史 8.4s（12-13 _bench）不复现

## P9 动作1 后复跑（checkpoint 异步化生效）
- p50 938ms / p95 938ms errors=0
- checkpointer 桶合计 14.0ms/请求（改前 1,566ms；写耗时移入 writer 线程）
- 门禁：PASS

## P9 动作4/6：uvicorn 受控 A/B（2×2 交错轮）
- 形态：uvicorn --workers 1（真 HTTP 回环，LLM-off），并发 ×10，交错 3 轮
- ckpt_on_gate_on: p50 中位 1854ms [1752–2477] 429=True 5xx=False
- ckpt_on_gate_off: p50 中位 2075ms [1967–3970] 429=False 5xx=False
- ckpt_off_gate_on: p50 中位 2244ms [1746–2363] 429=True 5xx=False
- ckpt_off_gate_off: p50 中位 1788ms [1774–1828] 429=False 5xx=False
- 判读（如实）：LLM-off 下 4 格 p50 区间互相重叠——该口径区分不出 checkpoint/闸门对 p50 的增益（与归因表一致：当前 p50 主要是主链业务时间）。动作1 的确定性收益以 TestClient 桶级数据为准（调用方写等待 1,566→≈0ms）；真实 LLM 20–30s 场景下第 9/10 并发的 429 行为需真实端点 A/B（待授权），LLM-off bench 测不出为已知局限。

## P6 真实命中率（LLM-off，同问重复）
- 同问 13 次：cache_hit 12 / miss 1；不同问题假命中 0
- 命中回放中位 23.7ms vs 全链路 1468.2ms
- 表行数 4（修复前『0 行未跑过』的问题闭环）；hit_rate(stats) 0.75
- hits 已改内存计数 + store 事务顺带落库/关停 flush（不再每命中抢写锁）；截断落 guardrails 标记 answer_cache_truncated:*

## P7 后台调用审计（口径修正后）
- briefing：峰值日均 → 近 7 天合计 5 次，降幅 99.9%（≥80% 门禁通过）
- health_ping：qa_logs 2026-12-06 后 0 行 = **审计关闭**，≠ 调用归零（修复一轮#5 口径注记）；调用观测改 /api/health llm.probe 内存计数
- audit=False 使 qa_logs 自 12-06 起不再出现 health_ping 行；该行数归零 ≠ 调用归零，调用观测改走 llm.probe 内存计数

## P4#1 中文快路径离线校验（含多篇对抗样本）
- goldset n=116（112 + 4 对抗）：危险误判 0 （rate 0.0），verdict PASS
- 单篇护栏（len(paper_ids)<=1）与 router 接线同谓词评估；3 条无关键词多篇对抗句全部拦截

## 修复#1：改后质量门禁（默认配置 LLM_THINKING_DISABLED=0，full profile 全类别）
- profile=full git=912884cc 时间=2026-12-23 17:54:53
- gates 19/20 通过；未过项：replay_10_10
- generative：supported 0.9 / hallucination 0.1 / anchor_precision 0.87 / quote_unverified 0.04
- 逐项对照基线 full-20261222（supported 0.84 / hallucination 0.14 / anchor_precision 0.93 / quote_unverified 0.02）：supported↑、hallucination↓（改善）；anchor_precision 0.93→0.87 仍在 ≥0.85 门禁内、quote_unverified 0.02→0.04 远在 ≤0.15 内——**质量门禁通过，未拿质量换速度**。
- replay_10_10 FAIL 归因：本轮评测跑在 P6 缓存已有数据之上，命中轮当时未补 trace 账本→回放接口 404（replay ok=0/10，全 404）。这是修复一轮抓到的**真缺陷**（非质量回归）：已在 prepare_chat 命中分支补 trace_store.append_trace，复验 miss+命中轮 /api/qa 均 200（回归 test_p6_prepare_chat_hit 断言账本序列）。

## bench.py 最新一轮（README 区块同源）
- 时间 2026-12-23 20:06:17；chat_concurrent p50 1280.0ms / p95 1320.0ms / errors 0

## 修复#8：P10 稳定键 541 页副本验证
- 论文：Understanding Deep Learning 541 页 · 2506 chunks；verdict=PASS
- run1 稳定键冷建 2.44s（嵌入 7518 条）；run2 增量 0.3s（嵌入 0 条，id 漂移 0、锚点明细漂移 0、FTS 一致=True）→ 增量比冷建快 8.1×
- run3 旧口径全删全插：2506 个 id 全换（锚点必漂对照），嵌入 7518 条；run4 稳定键重建与 run1 id 集一致=True
- 结论：稳定键+增量在 541 页副本上锚点不漂、零重嵌、重索引 ~8× 提速——原「外部阻断」撤销；是否改默认属产品决策（本轮不动）。

## 修复#1 补充：replay_10_10 门禁复核（评测函数直跑）
- eval_gold.replay_race rounds=10 ok=10 verdict=PASS（命中轮补 trace 账本后，回放接口全 200）

## 修复#6 补充：真实 LLM 下满闸 429 行为
- 并发 ×4、limit=2、unique 问题防缓存：200=2 429=2 5xx=0 p50=19946ms ok=True
- 真实生成 20s 级下，超出 limit 的请求排队超 chat_queue_wait_s 后按设计出 429（LLM-off 场景测不出，本轮补齐）
