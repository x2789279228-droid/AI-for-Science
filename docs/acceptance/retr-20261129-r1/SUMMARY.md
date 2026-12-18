# 检索层小改 · 验收纪要（retr-20261129-r1）

> 方案：`docs/检索层小改-方案.md` v1.0（2026-11-29）。实施 + 验收同日完成。
> 运行环境：本机 `.env`（方舟 doubao-embedding-vision / 智谱 rerank / doubao-seed-2.1-lite）。

## 一、改动清单（除第 2/3 步外零行为变化）

| 步骤 | 内容 | 文件 |
|---|---|---|
| 0 | 检索层微基准（新增脚本，不改行为） | `api/scripts/bench_retrieval.py` |
| 1 | `rerank_hits` 加可选 `model`/`documents`（缺省请求体逐字节不变）；重排 A/B 工具 | `api/app/rag/indexing.py`、`api/scripts/eval_rerank_ab.py` |
| 2 | dense 向量矩阵按论文 TTL 缓存（`TTLCache(maxsize=64, ttl=120)`，键含数据版本）；维度不符逐论文跳过+日志（修掉混维度 `np.stack` 隐患）；`index_chunks` 落库即 bump 版本 | `api/app/rag/indexing.py` |
| 3 | 三个默认关闭/恒等开关：`rerank_doc_context`(False) / `rerank_doc_chars`(1200) / `summary_rrf_weight`(1.0)；`rrf_fuse` 加 `channel_weights`、`hybrid_search` 加 `rrf_k`/`dense_weight`/`summary_weight` 仅评测扫描用（缺省=旧版） | `api/app/config.py`、`api/app/rag/indexing.py` |
| — | 测试 | `api/tests/test_retrieval_layer.py`（8 项） |
| — | 文档 | `README.md`、`.env.example` |

## 二、第 0 步基线（改造前实测）

- `bench_before.json`（50 次/相位，Attention 论文，15 内置题循环）：
  query_vec_cold p50 623.9ms / dense_cold p50 632.0ms / dense_warm p50 2.1ms /
  hybrid_warm p50 14.6ms / rerank_20（20 块候选）p50 432.8ms p95 535.4ms，全部零失败。
  库侧：3561 chunks / vec IS NULL 0 / 维度 2048 单一。
- `eval_before/eval_gold.json`（`--skip-llm` 检索指标）：recall@5 **0.9**、strict@5 **0.9**、
  mrr@5 0.9、ndcg@10 0.834、zh_top8 **1.0**、refusal 1.0（门禁线 0.8/0.7/0.8，已达上限区）。

## 三、重排 A/B（`rerank_ab.json`，55 题池 = goldset 45 accepted + 内置 15 − 5 题面重复）

| 配置 | Recall@5 | 严格@5 | MRR@5 | nDCG@10 | p95 | 失败/超时 |
|---|---|---|---|---|---|---|
| 不重排对照（RRF 融合序） | **0.855** | **0.836** | **0.770** | **0.769** | — | — |
| rerank（现模型）·无前缀·1200 = 基线 | 0.836 | 0.782 | 0.735 | 0.761 | 500ms | 0/0 |
| rerank ·无前缀·600 | 0.836 | 0.800 | 0.712 | 0.746 | 503ms | 0/0 |
| rerank ·前缀·600 | 0.836 | 0.782 | 0.723 | 0.748 | 514ms | 0/0 |
| rerank ·前缀·1200 | 0.855 | 0.800 | 0.735 | 0.752 | 535ms | 0/0 |

融合侧扫描（k/dw/sw，无重排）：k∈{20,60,120} 不敏感；**dense 权重 2.0 全面更优**
（r@5 0.818 / mrr 0.739，vs 基线 0.782 / 0.721，只记录不开关）；summary 降权 0.25/0.5 →
mrr 0.733（+0.012），0.0 → 0.524（过冲）。

**决策（按方案 §三.4 预先写死的规则）**：
- **重排型号：保留现模型**（`RERANK_MODEL` 不动）。实际端点为智谱，无 `rerank-pro`
  （探测失败如实入册 `model_probe`）、Qwen3 系列需 SiliconFlow 端点——方案预期兑现。
  无候选满足「MRR@5 绝对提升 ≥0.03」；`DEDUP_RERANK_MODEL` 不需要。
- **三个开关均保持默认关闭/恒等**：`rerank_doc_context`（MRR 持平）、`rerank_doc_chars=600`
  （−0.023）未过线；`summary_rrf_weight=0.25` 触发了 A/B 内置判定规则（+0.012），
  但低于方案 §三.4 自身的 0.03 有效性门槛，属噪声级——本轮不开启，留待更大题池复核。
- **意外发现（如实）**：不重排对照在金标池上全面优于现重排模型（MRR 0.77 vs 0.735）。
  **【⚠️ 勘误 2026-11-30，见 §七.1：配对符号检验 p≈0.3/复跑 p=1.0 不显著——此句降级为「待更大题池复核的信号」，原记录按不改写原则保留】**
  重排在生产中的价值是证据包 top-8 精排与四层防御链路，本指标口径只测金标词排序，
  不足以据此下线重排；作为下轮议题记录。

## 四、矩阵缓存行为不变验证

- `eval_after` vs `eval_before`：recall/strict/mrr/ndcg/zh/refusal **逐项相等**，
  `recall_at5_detail` 逐题相等，门禁 4/4 同过。
- top-10 切片有 2 对近平分块换位（RRF 差 ≤2e-4，均在 rank 3–8，与命中无关）。归因实证：
  同代码再跑一轮（`eval_repeat`）同样出现 4 处条目漂移（改造前后差 5 处），
  且旧全量算法与新缓存算法对同输入逐位一致（`test_dense_result_matches_legacy_impl`
  + 实测 dense(old)==dense(new)）——漂移源是嵌入 API 跨次微漂（相邻调用 bit 稳定），
  与矩阵缓存无关。指标层不受影响。
- 微基准前后（`bench_after.json`）：**dense_warm p50 2.1ms → 0.3ms**（读库+两次拷贝+
  重新归一化被缓存消除），dense_cold 不变（由查询向量往返主导 ~630ms），
  rerank_20 441ms（不变）。与方案 §五 预期量级一致——零风险清理，非延迟主力。

## 五、验收清单（方案 §三.5）

| 项 | 结果 | 证据 |
|---|---|---|
| `pytest -q` 全绿 | ✅ 580 passed / 1 skipped（含新增 8 项） | 本机 `api/` 运行记录 |
| `ruff` | ✅ 全绿（app/ tests/ + 两个新脚本） | `ruff check` 输出 |
| `eval_gold --skip-llm` 与第 0 步基线逐项相等 | ✅ 指标逐项相等（细节漂移已归因，见 §四） | eval_before/after/repeat 三份 JSON |
| 全量 `eval_gold.py` 门禁不劣于基线 | ✅ 与 time-final 基线同口径（`--goldset` 20 门禁）：**17/20 → 17/20，逐门禁一致，零恶化**（3 个失败项同为基线已知 LLM 波动项：hallucination≤0.1 / rubric8≥0.75 / compare_cell_quote≥0.8）；时序 3 门禁全过（窗内占比 0.88→0.89）。另跑 17 门禁口径（`eval_full/`）同样零恶化 | eval_full_goldset/eval_gold.json、eval_full/eval_gold.json |
| A/B 报告与微基准前后对比归档 | ✅ `rerank_ab.json`、`bench_before/after.json` | 本目录 |
| 被采纳的开关写进 README 与 `.env.example` | ✅（无采纳项；三开关以注释+判定结论入册，行为不变） | README.md、.env.example |

全量跑生成侧指标与 time-final 基线对照（同为 LLM 采样，天然有波动；两次全量跑
`eval_full`/`eval_full_goldset` 自身的离散度即噪声量级）：supported 0.88→0.86~0.90、
hallucination 0.12→0.07~0.11（两次均更优）、rubric 0.50→**0.62**、compare 三项持平
（unsupported 0→0.04 仍远低于 0.15）、temporal 窗内占比 0.88→0.89；回落项
anchor_precision 0.94→0.87~0.93、quote_unverified 0.0→0.01~0.02 均在门禁内——
波动方向不一且检索指标已证明零影响（§四），非系统性退化。

## 六、遗留 / 下轮议题

1. `SUMMARY_RRF_WEIGHT=0.25` 与 dense 通道权重 2.0 有正向信号但未过 0.03 采纳线——
   需要更大题池（如把时序金标并入）复测再定。
2. 不重排对照 > 现重排模型的发现：值得做「重排只对 top-20→top-8 截断的影响」专项
   （生成侧证据质量口径），再决定是否给重排加兜底开关。
3. 方案 §六 顺带发现未改：`.env.example` 示例端点（方舟/智谱）与代码默认值（硅基流动）
   不一致，实际生效取决于本机 `.env`——建议后续统一注释口径。

---

## 七、勘误（评审整改 F3 追记，2026-11-29；原记录保持原样不改写）

本轮评审（`docs/评审整改方案-时序生态与检索层.md` F2）对本纪要三处口径的修正：

1. **「不重排对照全面优于现重排模型」措辞降级为信号**（§三原句按「不改写原记录」原则
   保留原文并就地加勘误指针；`grep "全面优于"` 在 README 与时序生态-改造清单中无结果，
   本文件的命中均为原文保留与勘误引用，方案文档命中的是其在 F2/F3 节对自身的引用）。
   原表 55 题中两排序有差异的
   只有 15 题（10 比 5），配对符号检验 p≈0.3——不显著。r1 的工具无配对统计、候选
   取 top-20 而对照取 top-10（深度不一致），该结论当时不成立为「全面」。整改复跑
   （`../retr-20261129-r2/rerank_ab.json`，`--depth 10` 同深度同候选 + 配对统计）：
   现模型 vs 对照 胜/负/平 5/6/44、p=1.0、RR 差均值 −0.002（95% CI [−0.071, 0.066]），
   「差异不显著」如实入册；README 已同步改为「待更大题池复核的信号」。
2. **A/B 工具整改后复跑**（r2 目录）：候选深度统一 `--depth`（默认 10，对齐生产每步
   深度）；429/5xx 退避重试（该轮失败 0）；失败条目从指标分母剔除（如实报告 n）；
   `_RERANK_LAST_ERROR` 成功复位；开关判定前缀与截断分开比较、取最优 MRR、并新增
   **配对显著性门控**（p ≥ 0.05 的提升属噪声，保持默认——r2 三开关全部 enable=false，
   每项附最优候选的配对证据）。库内数据此后因评审 E 包回填有变化（references 有年份
   1267 → 1986、库内边 50 → 53），r1/r2 指标不宜跨轮直接对比。
3. **已知限制（登记）**：向量矩阵缓存（TTL 120s）与查询向量 LRU 都在 API 进程内——
   进程外回填 references 或重建向量后，运行中的 API 最多 120 秒后才反映新数据；
   `bench_retrieval.py` / `eval_rerank_ab.py` 结束时已加重启提示。
