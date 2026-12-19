# 解析场景矩阵 · 4 小场景复验（P5-7，2026-12-19）

> 目的：分级索引改造（feat/tiered-indexing，S0–S5）后，复验 2026-12-17 矩阵实测中的
> 4 个小场景（数学密集 / 扫描件 / 旋转表格 / 竖排印章）——分块逻辑已变，原结论需重新确认。
> 长文档面（UDL 541 页）由官方 3.2b 真引擎双轮覆盖（S0 基线 + S5 收口），不在本轮范围。
> 全部数字来自本目录 `parse_report.json` / `server.log`，未手写。

## 一、方法

- 隔离数据目录：`_review_scratch/p57_reverify_data/`（独立 scholar.db + DocIR + 上传件）；
- 真引擎实例：:8103（`MINERU_ENABLED=auto` 走真 MinerU 2.5.4，VLM/embedding/LLM 全真 .env）；
- fixtures：2026-12-16 矩阵实测同一批（`_review_scratch/img_matrix_archive/fixtures/`）；
- 每场景上传 → 轮询作业终态 → 断言解析产物 → 1 条真 LLM QA 并存证 SSE 流水；
- 驱动：`_review_scratch/p57_driver.py`（一次性，随证据归档说明）。

## 二、结果（8/8 PASS）

| 场景 | 路由/引擎 | 关键断言 | 值 | QA（真 LLM） |
|---|---|---|---|---|
| 数学密集 2511.21776 | native / **mineru** | LaTeX 结构进 DocIR | 471 blocks，latex_hits>0 | 有据回答（[E4]） |
| 扫描件 GPT3 p3-8 | scanned / **mineru** | **text_coverage≥0.6** | **1.0**；43 blocks+1 table+6 figures | 有据回答（方法/范式，[E4]） |
| 旋转表格 GPT3 90° | scanned / **mineru** | 旋转表格进结构化 **tables** | tables=1（表格字段被 QA 正确引用） | 739 字表格字段作答 |
| 竖排印章 | scanned / **mineru** | 竖排文本可读 + 印章成图 | 文本可读 + figures=1 | 诚实拒答+最近证据（行为正确） |

判定汇总（`parse_report.json` checks）：**8/8 PASS**——四场景全部 mineru 引擎、
扫描件 OCR 覆盖率 1.0、数学 LaTeX、旋转表格结构化、竖排+印章、QA 全部有响应。

## 三、与 2026-12-17 矩阵实测的对照

| 场景 | 12-17 结论 | 12-19 复验 | 判定 |
|---|---|---|---|
| 数学密集 | LaTeX 全链路 ✓ | LaTeX ✓（分块改造后保持） | 结论维持 |
| 扫描件 | mineru coverage 0.933 | **1.0**（6 页小样本） | 结论维持 |
| 旋转表格 | 旋转 90° 表格可抽取 | tables=1 ✓ | 结论维持 |
| 竖排印章 | 竖排+印章识别 ✓ | ✓ | 结论维持 |
| 长文档（UDL） | toc 73% 盲区实证 | **由分级索引修复**：3.2b 目录层 132 条、正文块 <120 页 | 已闭环（S5） |

## 四、过程记录（如实）

1. 首轮驱动脚本 2 处断言 FAIL 为**取数形状错误**（API /docir 响应剥离 quality、
   表格在独立 `tables` 数组），以磁盘 DocIR 原文复核修正——产品解析无回归；
2. 竖排印章场景 QA 为诚实拒答+最近证据（印章图不在文本检索面），行为符合
   ClaimTrace 拒答口径，记为 PASS（行为正确性而非内容命中）；
3. 隔离实例日志：`server.log`（8103，已停止）。

## 五、复现

```bash
# 隔离实例
SCHOLAR_DATA_DIR=<空目录> api/.venv/Scripts/python.exe -m uvicorn app.main:app --port 8103
# 驱动（上传/轮询/断言/QA 存证）
api/.venv/Scripts/python.exe D:/传智杯/_review_scratch/p57_driver.py
```
