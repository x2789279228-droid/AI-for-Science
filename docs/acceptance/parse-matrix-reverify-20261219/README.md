# 解析场景矩阵 · 4 小场景复验（P5-7）

> 目的：分级索引改造（feat/tiered-indexing，S0–S5）后，复验 2026-12-17 矩阵实测中的
> 4 个小场景（数学密集 / 扫描件 / 旋转表格 / 竖排印章）——分块逻辑已变，原结论需重新确认。
> 长文档面（UDL 541 页）由官方 3.2b 真引擎双轮覆盖（S0 基线 + S5 收口），不在本轮范围。
> **本目录的结果数字全部由 `p57_driver.py` 写入 `parse_report.json` / `summary.md`，看数请开
> `summary.md`；本文件只做说明，不手抄结果表。**

## 一、目录

| 位置 | 内容 |
|---|---|
| 顶层 | **2026-12-20 23:03–23:24 端到端重跑**（权威结果）：`parse_report.json`、`summary.md`、`qa_stream_<场景>.txt`、`server.log`、`docir/`（4 个场景 + 1 个冒烟上传件的磁盘 DocIR 原文） |
| `p57_driver.py` | 驱动脚本，随证据入库；`parse_report.json` 的 `meta.driver_sha256` 记录当次运行的脚本哈希 |
| `run-20261219/` | 2026-12-19 首轮运行的原始产物（`server.log`、`qa_stream_*.txt`、`docir/`）与 12-20 对它的复算结果（`parse_report.json`、`summary.md`） |

## 二、方法

- **端到端**：上传 → 轮询作业终态 → 读磁盘 DocIR 原文与隔离库 `chunks` 表 → 1 条真 LLM QA
  （SSE 原文落 `qa_stream_<场景>.txt`）→ 8 项断言。
- **复算 `--recompute`**：不起服务，用一次既有运行留下的原始产物重出同一份报告。
- 断言 8 项：`scanned_route`、`scanned_coverage>=0.6`、`math_latex_present`、`rotated_table_extracted`、
  `vertical_text_and_stamp`、`all_engine_mineru`、`all_qa_answered`、`all_jobs_done`。
- 另有「非门禁观测」段，如实记录内容保真度问题，不计入判定。
- 环境：隔离实例 :8103（独立 `SCHOLAR_DATA_DIR`），真 MinerU 2.5.4（`MINERU_ENABLED` 默认 auto）、
  真 VLM / embedding / LLM；fixtures 为 2026-12-16 矩阵实测同一批（`_review_scratch/img_matrix_archive/fixtures/`）。

## 三、证据状态（如实）

| 时间 | 内容 | 产物 |
|---|---|---|
| 2026-12-19 22:39–22:46 | 首轮端到端运行。驱动按**错误的取数形状**读数（API `/docir` 不带 quality、表格在独立 `tables` 数组），脚本输出 4 PASS / 2 FAIL | `run-20261219/`（server.log、qa_stream_*.txt、docir/） |
| 2026-12-19 22:48 | **不合格的证据处理**：当晚入库的 `parse_report.json` 里 8/8 的 `checks` 与 `verified_values` 是人工对照磁盘 DocIR 补写的；驱动没改、也没入库，按当时 README 复现会得到 HAS FAIL（git 历史 `14078396` 可查） | — |
| 2026-12-20 09:45 | 复核发现上述问题后重写驱动（断言与观测值全部机器计算），以 `--recompute` 对 12-19 的原始产物复算：8/8 PASS | `run-20261219/parse_report.json`、`run-20261219/summary.md` |
| 2026-12-20 23:03–23:24 | **端到端重跑**（全新数据目录、真引擎）：8/8 PASS | 顶层全部文件 |

**两次运行的一致性**：解析层事实逐项相同——四场景路由与引擎、页数、块 / 表 / 图数量、已索引 chunks 分布、
旋转表格的行列数与单元格统计、竖排文本的逐字命中与列序，12-19 与 12-20 完全一致（对比两份 `summary.md`）。
QA 回答长度因模型非确定性而不同，四个场景均有响应。

## 四、结论与边界

**解析层结论维持 12-17 判断**：四场景全部 mineru 引擎；扫描件路由 `scanned` 且 text_coverage 达标；
数学文的 LaTeX / 公式块进 DocIR；旋转表格成结构化 table；竖排文字逐字识别、印章成图。
分级索引改造**未引入解析回归**。具体数值见 `summary.md`。

**三条此前未写明的边界**（`summary.md`「非门禁观测」，不计入判定；两次运行均复现）：

1. **旋转表格——结构抽取成立，单元格内容保真度差。** 表格对象、行数、表头都被还原，
   但单元格里数字粘连、字符误识的比例很高（纯数值格占比见 `summary.md`）。
   「旋转表格可抽取」只到结构层面，不能当作内容可用的结论。
2. **竖排文本——字符全中，列序从右到左。** 24 字逐字识别并按列分组，但列序是古籍竖排惯例（自右向左），
   与 fixture 自左向右的书写方向相反；对真实古籍该行为正确，对现代竖排排版则会读反。
3. **DEF-S5-8——短文档正文不进索引。** 竖排印章这篇的正文块没有任何 chunk（只有印章图进了索引），
   所以 QA 拒答。根因是分块阈值 `MIN_LEN = 40`（`api/app/rag/chunking/structural.py`）：
   节内剩余正文不足 40 字符即被丢弃。该阈值自 2026-11-07 首个后端提交就有，`main` 上同样存在，
   **不是分级索引的回归**；后果是短文档 / 中文短句的正文不可检索。已登记，未修——改阈值会影响
   全库索引与锚点，冻结前不动，是否处理由负责人决定。

## 五、与 2026-12-17 矩阵实测的对照

| 场景 | 12-17 结论 | 复验 | 判定 |
|---|---|---|---|
| 数学密集 | LaTeX 全链路 | LaTeX / 公式块保持 | 维持 |
| 扫描件 | mineru，coverage 0.933 | mineru，coverage 达标 | 维持 |
| 旋转表格 | 旋转 90° 表格可抽取 | 结构可抽取；内容保真度差 | 维持，但结论收窄到结构层面 |
| 竖排印章 | 竖排 + 印章识别 | 识别维持；正文不入索引（DEF-S5-8） | 维持，新增边界 |
| 长文档（UDL） | 目录盲区 | 由分级索引修复（3.2b 目录层与正文块页数达标） | 已闭环（S5） |

## 六、复现

```bash
# 端到端（先在 api/ 下起隔离实例：
#   SCHOLAR_DATA_DIR=<空目录> .venv/Scripts/python.exe -m uvicorn app.main:app --port 8103）
api/.venv/Scripts/python.exe docs/acceptance/parse-matrix-reverify-20261219/p57_driver.py \
    --base http://127.0.0.1:8103 --data-dir <SCHOLAR_DATA_DIR> --fixtures <fixtures 目录> --out <输出目录>
# 复算 12-19 首轮（不起服务；原始 DocIR 在 run-20261219/docir/，数据目录须在位）
api/.venv/Scripts/python.exe docs/acceptance/parse-matrix-reverify-20261219/p57_driver.py --recompute \
    --data-dir <12-19 数据目录> --fixtures <fixtures 目录> \
    --out docs/acceptance/parse-matrix-reverify-20261219/run-20261219
```
