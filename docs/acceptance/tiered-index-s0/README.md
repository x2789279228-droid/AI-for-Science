# 分级索引 S0 · 基线固化（2026-12-18）

> 分支 `feat/tiered-indexing`（自 `redesign/v5-moon` @ 7f9c958c）。
> 目的：分级索引改造前的基线留底 + 前置缺陷取证 + 后台续建作业阈值实测。
> 全部数字来自本目录日志，未手写。

## 一、备份

| 库 | 快照 | 完整性 |
|---|---|---|
| data | `data/backups/scholar.db.bak-tiered-s0-20261218`（208.1MB） | quick_check=ok |
| data-real | `data-real/backups/scholar.db.bak-tiered-s0-20261218`（143.8MB） | quick_check=ok |

## 二、基线门禁（全绿）

| 门禁 | 结果 | 日志 |
|---|---|---|
| ruff（app+tests） | 通过 | `ruff.log` |
| eval-fast 检索档金标 | 4/4 PASS（recall_at5 / strict / core_recall / judge_failed） | `eval_fast.log`、`eval-fast/eval_gold.json` |
| 官方 3 用例（真素材） | **3/3 PASS**：3.1 score=0.97·diff 618 数值；3.2a mineru·coverage=0.933；3.2b **2508s**·pymupdf·toc 181·峰值 **761.8MB**·618 chunks·最大页 116(<120) | `official_cases.log` |
| pytest | **1074 passed / 4 skipped**（7:05） | `pytest.log` |
| web tsc / lint / vitest / build | 0 错误 / 0 警告 / **202 passed** / 路由表正常 | `tsc.log` `lint.log` `vitest.log` `build.log` |

## 三、块锚点审计基线（audit_chunk_anchors.py）

| 库 | 带锚块 | 页码不一致 | 标注早>3页 | 标注晚>3页 | 拼块 | 概览错位 | 悬空块引用 |
|---|---|---|---|---|---|---|---|
| data | 3332 | 1325 | **194** | 0 | 0 | 1 | 326 |
| data-real | 3166 | 1266 | **187** | 0 | 0 | 1 | 275 |

- 机制取证（UDL 样本）：重叠尾巴把上一块的页码/bbox 继承给下一块（`chunk_docir` flush
  前的伪块入 buf），UDL 88 处、全书视图下 Summary 一节曾出现 143 块标 p50 正文 p125+；
- 拼块=0 确认同名章节跨页拼接只在**全书索引后**出现（8 处 + 2 处错位概览，见总方案）；
- 悬空块引用（326/275）为重解析后旧索引未重建的存量，S4 全量重建后自然归零，一并纳入验收。

## 四、嵌入限流实测（S0-4 结论：后台续建必做）

来源：官方用例 3.2b 基线真实跑（`official_cases.log`），非合成压测。

| 指标 | 值 |
|---|---|
| 方舟嵌入端点 429 退避事件 | **1158 次 / 85 分钟**（≈13.6 次/分钟，全程平稳无恶化） |
| 有效吞吐 | **≈6.2 批/分钟（批 8）≈9.6 秒/批**（含退避与 0.3s 批间隔） |
| 3.2b 索引总耗时 | 75 分钟（618 块） |
| 单趟 pass（78 批）耗时 | ≈12.5 分钟 |

推算：后段（≥p120）≈1800 块 × 3 趟 ≈ 675 批 ≈ **109 分钟 ≫ 3 分钟阈值** → 后台续建作业
（index_tail）定为必做；S4 全量重建（2412 块 ×3 ≈ 905 批）≈ **2.4 小时**（一次性后台跑）。
独立测速脚本 `measure_embed_throughput.py` 已固化留档不另跑（决策已被真实基线覆盖，
节省配额与 15+ 分钟墙钟时间）；如需复测：`uv run python scripts/measure_embed_throughput.py --max-batches 60`。

## 五、新发现：上传路径嵌入双倍成本（S2/S3 必修）

`embed 启动` 日志显示每篇 6 趟 pass（n=70/68/86/618 各 6 次）：
**parse 作业 3 趟（`_run_parse` → index_chunks）+ figure_desc 作业又全量重建 3 趟**
（`pipeline.py:116` `_run_figure_desc` 重跑 chunk_docir + index_chunks）。
分级索引落地时必须合并为单次构建，否则后段索引成本直接翻倍。

## 六、对后续阶段的输入

- S1：锚点修复以第三节为验收尺（audit --gate 归零）；嵌入批失败改为逐批降级
  （现「任一批重试仍败 → 整篇无向量」，本基线 1158 次 429 下未触发但风险随规模放大）；
- S3：进度 ETA 公式 = 剩余批数 ÷ 6.2 批/分钟；作业心跳按批粒度上报；
- S4：全量重建预估 2.4 小时，安排为后台任务并留进度日志。
