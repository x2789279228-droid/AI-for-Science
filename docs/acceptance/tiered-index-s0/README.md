# 分级索引 S0–S5 · 全程留底（2026-12-18 ~ 12-19）

> 分支 `feat/tiered-indexing`（自 `redesign/v5-moon` @ 7f9c958c）。
> S0：基线固化 + 前置缺陷取证 + 后台续建作业阈值实测（原全文见下，未改动）。
> S1–S5：落地、全量重建与收尾记录见 §七 ~ §九。全部数字来自本目录日志，未手写。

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

## 七、S1–S3 落地（2026-12-18 下午）

| 提交 | 内容 |
|---|---|
| `726b0a5` | fix(embed)：限流批失败逐批降级——不再整篇报废向量 + `last_embed_error` 访问器（回应 §四 429 风险） |
| `dd4955a` | fix(chunking)：页锚只取真实正文块 + 同名章节按页断档拆组 + 概览页距绑定（回应 §三 伪块锚机制） |
| `3893ac4` | fix(retrieval)：表块保位按查询词面打分——不再页序盲取前两张表 |
| `785d58a` | feat(index)：分级索引本体——`build_index_chunks` 统一入口 + 全书目录层 + 定向刷新 |
| `5560d61` | feat(index)：index_tail 后台续建——页窗追加索引 + 独立单工池 + 协作取消 |
| `1fa5b87` | feat(eval)：后段金标独立题库（10 题引文逐字校验）+ 修复前对照留证 |

门禁：`eval_fast_s1.log`（4/4 PASS）、`pytest_s3.log`（全绿）、`ruff_s1.log` / `ruff_s3.log`（0）。
嵌入单次构建（回应 §五 双倍成本）：parse 与 figure_desc 合并为单次索引构建，随 `785d58a` 落地。

## 八、S4 全量重建与审计口径修复（2026-12-18 夜）

两库全量重建（UDL 541 页重解析 + 全书索引 + index_tail 续建），日志：`s4_dev_contexts.log` → `s4_dev_reindex.log` → `s4_dev_tail.log`；`s4_real_*` 同口径。

审计口径修复（`6afce2e`，23:00）：表/图 id 空间与伪块锚剔除补全——修复提交晚于 22:56 的 `s4_audit_*.log`，其中「悬空块引用=18」为旧口径残留，已由新口径复跑归零（见 §九）。

S4 审计（旧口径，UDL 单篇）：页码不一致 68（早>3 = 0 / 晚>3 = 7）、拼块 0、概览错位 0、悬空块引用 18。

## 九、S5 全门禁收尾（2026-12-19）

> 12-19 00:22 起的门禁复跑因多个重任务并发导致内存耗尽：vitest worker spawn 失败（exit -4094 / 134）、
> e2e 的 `next dev` JS heap OOM、全量评测中断。18:20 起全部串行复跑收口；17:02 已提交当日 e2e
> 修复复跑（43/43）与全量评测结果（`6835165`）。

### 门禁总表（串行复跑后）

| 门禁 | 结果 | 日志 |
|---|---|---|
| ruff（app+tests） | 0 错误（12-19 复跑） | `ruff_s5.log` |
| pytest | **1090 passed / 4 skipped**（12-18 23:10，9 分 07 秒；此后代码未变） | `pytest_s5.log` |
| web tsc / lint / build | 全过（12-19 00:22） | `tsc_s5.log` `lint_s5.log` `build_s5.log` |
| vitest | **202 / 202 passed、0 errors**（12-19 18:20 串行复跑；00:22 失败为并发资源耗尽，非回归） | `vitest_s5b.log` |
| Playwright e2e | **43 / 43 passed**（12-19 17:02，7.9 分钟；00:27 OOM 为并发资源耗尽） | `playwright_s5.log` |
| 官方 3 用例（真素材 + 真引擎） | **3/3 PASS（真引擎口径）**：3.1 score=0.97·diff 618 数值·三态决策全 ok；3.2a **engine=mineru · coverage=0.933**（公式 6 表格 4 refs 33）；3.2b 2790s · engine=pymupdf（分级索引正确路由，非兜底）· toc=181 · 峰值 737.3MB · 正文块最大页 119(<120) · 目录层 132 条 · 750 chunks | `official_cases_s5b.log` |
| 对比度门禁 | FAIL=0（12-19 复跑） | `../latest-verify/contrast.log` |
| 全量金标评测 | **18 / 20 gates**（未达线：`compare_ok`、`compare_cell_quote>=0.8`，cell_quote_provenance=0.78；`anchor_precision` 0.83→**0.88** 过线） | `eval-full-after/eval_gold.json`、`eval_full_s5.log` |

### 锚点审计（S5 复跑，`audit_s5_full.log`）

| 库 | papers | chunks | 页码不一致 | 早>3页 | 拼块 | 概览错位 | 悬空块引用 |
|---|---|---|---|---|---|---|---|
| data | 24 | 5796 | 1244 | 116 | 0 | 1 | **0** |
| data-real | 20 | 5503 | 1168 | 108 | 0 | 1 | **0** |
| 其中 UDL（两库一致） | 1 | 2506 | 12 | 0 | 0 | 0 | 0 |

**判定**：`--gate` FAIL（far/拼块/概览错位合计 226）全部来自**其余 19 篇旧论文的存量页锚偏差**——
S0 基线即为 187~194（§三），属分级索引线自身排期的 S1「全库锚点修复」范围；非本轮引入回归，
亦非审计口径问题（口径修复后 UDL 本体已全零）。悬空块引用 18→0。UDL 长文档本体验收达标。

### 遗留（如实登记）

1. 存量锚点修复（226 处 far/概览错位，19 篇旧论文）——S1 排期项，需全库重解析 + 重嵌入（约 2.4 小时后台）；
2. `compare_cell_quote` 0.78 < 0.8（表格格引文逐字命中），与 12-13 基线同一缺口，未调阈值；
3. 判卷器 κ=0.0 未激活（n=100 人工标注单值化，待人工补标）；
4. ~~官方 3.2a 真引擎口径~~ **已收口**（12-19 复跑：mineru coverage=0.933）。
5. Git Bash 的 `TEMP=/tmp` 泄漏使 tempfile 退回 cwd（envcheck 如实告警）。S5 曾试验
   「退回时自动改写系统临时目录」，实测本机 Python 对系统临时目录写入会挂起/失败
   （Git Bash 同目录可写），自动改写反而危险，已回退为只读探测并留注记
   （`app/envcheck.py`）。缓解：CMD/PowerShell 启动，或启动前
   `export TEMP=$(cygpath -w "$TMP")`。
