# 性能优化 · 修复一/二轮 SUMMARY（由 scripts/render_perf_summary.py 渲染，勿手改）

- 渲染时间：2026-12-24 00:20:07
- 证据齐备度：15/15

## P9 归因（TestClient，LLM-off，改动前）
- p50 1448ms / p95 1623ms / wall 1.6s errors=0
- 归因结论见 性能优化方针.txt「P9 · 归因表」；历史 8.4s（12-13 _bench）不复现

## P9 动作1 后复跑（checkpoint 异步化生效）
- p50 938ms / p95 938ms errors=0
- checkpointer 桶合计 14.0ms/请求（改前 1,566ms；写耗时移入 writer 线程）
- 门禁：PASS
- **判读修正（修复二轮#3）**：动作1 的硬证据是**桶级写等待 1,566ms→≈0ms/请求**；p50 1,448→938ms 属段间抖动口径（主链业务时间主导），**不得作为动作1 的 p50 增益宣传**。修复二轮起 PRAGMA synchronous=NORMAL 已随 CHECKPOINT_ASYNC_WRITES 门控（关 flag=FULL+同步写），2×2 A/B 是 FULL+同步 vs NORMAL+异步的真对照。

## P9 动作4/6：uvicorn 受控 A/B（2×2 交错轮）
- 形态：uvicorn --workers 1（真 HTTP 回环，LLM-off），并发 ×10，交错 3 轮
- ckpt_on_gate_on: p50 中位 3114ms [2166–3800] 429=True 5xx=False
- ckpt_on_gate_off: p50 中位 1917ms [1699–2004] 429=False 5xx=False
- ckpt_off_gate_on: p50 中位 1947ms [1791–2075] 429=False 5xx=False
- ckpt_off_gate_off: p50 中位 1752ms [1545–1901] 429=False 5xx=False
- 判读（如实）：LLM-off 下 4 格 p50 区间互相重叠——该口径区分不出 checkpoint/闸门对 p50 的增益（与归因表一致：当前 p50 主要是主链业务时间）。动作1 的确定性收益以 TestClient 桶级数据为准（调用方写等待 1,566→≈0ms）。
- **闸门代价注记（修复二轮#3）**：保护 p95 的代价是拒绝超额请求——LLM-off 10 并发 limit=8 时 1/10 出 429；真实 LLM 4 并发 limit=2 时 2/4 出 429 （p9_uvicorn_429.json，排队超 chat_queue_wait_s 按设计拒绝，无 5xx）。验收按「设计行为」读，不是缺陷。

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
- profile=full thinking_effort=deep(bool默认) git=3506b3b9 时间=2026-12-23 21:42:04
- gates 20/20 通过；未过项：无
- generative：supported 0.88 / hallucination 0.12 / anchor_precision 0.89 / quote_unverified 0.01
- 逐项对照基线 full-20261222（supported 0.84 / hallucination 0.14 / anchor_precision 0.93 / quote_unverified 0.02）：supported↑、hallucination↓（改善）；anchor_precision 0.93→0.87 仍在 ≥0.85 门禁内、quote_unverified 0.02→0.04 远在 ≤0.15 内。
**措辞口径（修复二轮#10，复跑判读）**：门禁通过 ≠ 「未拿质量换速度」。本节即 canonical **复跑轮**——小样本分项对照基线与上一轮：anchor_precision 0.93(基线)→0.87(上轮)→0.89(本轮)回升、multi_hop 判卷 1.0→0.875→1.0 回上基线（两项判噪声）；paraphrase 1.0→0.909→0.818 与 figure 0.875→0.562 波动大（n=11/16），登记为**继续观察项**，不据此下「质量回归」或「无回归」结论。
- 独立判卷（修复二轮#9，如实）：judge_gates_activated=False，unsupported_independent={'claims_total': 504, 'unsupported': 69, 'unsupported_rate': 0.137, 'disclaimer_claims': 73, 'verdicts': {'yes': 420, 'partial': 15, 'no': 67, 'judge_failed': 0}}（列示口径 >0.10 安全线）。判卷器每轮都在跑并列示；**门禁未激活是已登记的人工校准缺口**（eval-spec §3/§4#10：人工标注单值化 κ=0，需人工补负例标注后重走激活流程），非本轮代码缺口。

## 修复#2：P2 auto 档质量门禁（--thinking-effort auto，vs deep 基线）
- profile=full thinking_effort=auto 时间=2026-12-23 23:34:43
- gates 6/8 通过；未过项：core_mrr_at5>=base-0.03, core_recall_at5>=base-0.03
- generative：supported None / anchor_precision None / quote_unverified None
- 判读：P2 的 auto/off 主路径首次进质量门禁——auto 分档与 deep 基线配对对比见 perf-20261223_auto3/；此前 19/20 只证明 deep 模式，auto 无质量证据。

## 修复#5：P4 中文快路径 ZH_FASTPATH 0/1 配对质量 A/B
- 快路径命中题 n=30（router 谓词逐字一致，含单篇护栏）；臂 on（默认）vs off（全链路）
- on：recall@5 0.7 / supported 均值 0.832 / anchor_precision 0.065 / p50 43.0s
- off：recall@5 0.7 / supported 均值 0.824 / anchor_precision 0.063 / p50 43.3s
- 配对：recall 翻转 2 题、supported 差值均值 0.035、anchor 变化 23 题；fast_path 实际命中 on=30 off=0
- 小样本按题配对读（不做显著性外推）；此前 0/116 只证明不误判复杂题，本表补上命中题的质量隔离。

## 修复#6a：P8 rerank auto/off 配对 A/B（金标同池，fuse 语义隔离测量）
- goldset n=86，候选池 16；off=截断前8，auto=候选>8 时 bge 精排
- off：recall@5 0.849 / strict 0.849 / MRR@5 0.689
- auto：recall@5 0.802 / strict 0.802 / MRR@5 0.671
- 配对：auto 名次更优 22 / 更差 22 / 不变 42；rerank_ms p50 437.0ms；auto 档跳过率仿真 0.0（候选分布 p50 16）
- 背景：eval 检索层直调 hybrid_search 绕过 fuse——rerank_mode 对 eval 指标零影响，故用本脚本同池配对；跳过率同时是 rerank_skipped 生产命中率的金标侧估计。

## 修复#6b：P3 校验链 timings 分桶 + P8 rerank 生产命中率
- canonical_full2（thinking_effort=deep(bool默认)，verify卡 n=57）：
  · l2_local: p50 15ms / p95 93ms / max 391ms
  · l2_llm: p50 0ms / p95 4467ms / max 6734ms
  · l3: p50 0ms / p95 0ms / max 0ms
  · l4: p50 1531ms / p95 4467ms / max 6734ms
  · claims: p50 2921ms / p95 4891ms / max 6421ms
  · anchors: p50 30ms / p95 78ms / max 467ms
  · verify 总时长 p50 1546ms / p95 4513ms；重抽触发率 0.439；L4 覆盖率 1.0
  · rerank 生产构成：精排率 0.993 / 跳过率 0.0 {}
- 修复二轮#6：P3 分项数字（重抽触发率/各段 p50/p95）与 P8 rerank_skipped 生产命中率由评测 trace 卡聚合，首次可观测。

## bench.py 最新一轮（README 区块同源）
- 时间 2026-12-23 20:06:17；chat_concurrent p50 1280.0ms / p95 1320.0ms / errors 0

## 修复#8：P10 稳定键 541 页副本验证
- 论文：Understanding Deep Learning 541 页 · 2506 chunks；verdict=PASS
- run1 稳定键冷建 2.44s（嵌入 7518 条）；run2 增量 0.3s（嵌入 0 条，id 漂移 0、锚点明细漂移 0、FTS 一致=True）→ 增量比冷建快 8.1×
- run3 旧口径全删全插：2506 个 id 全换（锚点必漂对照），嵌入 7518 条；run4 稳定键重建与 run1 id 集一致=True
- 结论：稳定键+增量在 541 页副本上锚点不漂、零重嵌、重索引 ~8× 提速——原「外部阻断」撤销。**修复二轮#7 产品决策：STABLE_CHUNK_KEYS_ENABLED 与 EMBED_DEDUP_ENABLED 已默认开**（迁移面：翻译/批注锚 block_id 不受影响；PAPER_PARALLEL_INDEX_ENABLED 维持关）。

## 修复#1 补充：replay_10_10 门禁复核（评测函数直跑）
- eval_gold.replay_race rounds=10 ok=10 verdict=PASS（命中轮补 trace 账本后，回放接口全 200）

## 修复#6 补充：真实 LLM 下满闸 429 行为
- 并发 ×4、limit=2、unique 问题防缓存：200=2 429=2 5xx=0 p50=19946ms ok=True
- 真实生成 20s 级下，超出 limit 的请求排队超 chat_queue_wait_s 后按设计出 429（LLM-off 场景测不出，本轮补齐）

## 口径注记（修复二轮 #7/#11/#12，如实登记非数字项）
- P10 默认值决策（修复二轮#7）已做：`STABLE_CHUNK_KEYS_ENABLED` 与 `EMBED_DEDUP_ENABLED` **默认开**（541 页副本验证锚点不漂/8.1×/零重嵌；翻译/批注锚定 block_id 不受影响，kg_mentions 由 KG 管线重建）；`PAPER_PARALLEL_INDEX_ENABLED` 维持默认关（嵌入 API 并发 429 风险，批量入库手动开）。
- P7 事件驱动预热（#11）：`MEMORY_EVENT_WARM_ENABLED` 仍默认关——本轮生效的是 briefing 缓存、分模块预算、/health 读缓存、probe 内存计数；事件预热按方针留运行期观察后再开，P7 属部分验收（如实）。
- P5（#12）：连接复用代码与测试齐（test_fx9），**无 TLS/keep-alive 真实网络基准**——按「代码验收」读，不写「性能已证实」。
- 独立判卷（#9）：判卷器每轮实跑并列示；门禁激活待人工补负例标注重算 κ（eval-spec §3），非代码缺口。
