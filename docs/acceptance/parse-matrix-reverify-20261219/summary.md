# P5-7 结果表（p57_driver.py 生成，勿手改）

- 运行时间：2026-12-20T23:24:14 ｜ 模式：端到端，实例 http://127.0.0.1:8103，数据目录全新：True
- 断言：**8/8 PASS**

| 场景 | 路由 / 引擎 | 页数 | blocks / tables / figures | 已索引 chunks | text_coverage | LaTeX 命中 | QA 字数（是否拒答） |
|---|---|---|---|---|---|---|---|
| 数学密集 | native / mineru | 32 | 471 / 0 / 0 | detail 81、summary 5 | 1.0 | 540 | 1398（否） |
| 扫描件 | scanned / mineru | 6 | 43 / 1 / 6 | detail 36、figure 6、summary 7、table 1 | 1.0 | 0 | 767（否） |
| 旋转表格 | scanned / mineru | 1 | 0 / 1 / 0 | table 1 | 1.0 | 0 | 629（否） |
| 竖排印章 | scanned / mineru | 1 | 1 / 0 / 1 | figure 1 | 1.0 | 0 | 315（是） |

## 断言

| 断言 | 结果 |
|---|---|
| `scanned_route` | PASS |
| `scanned_coverage>=0.6` | PASS |
| `math_latex_present` | PASS |
| `rotated_table_extracted` | PASS |
| `vertical_text_and_stamp` | PASS |
| `all_engine_mineru` | PASS |
| `all_qa_answered` | PASS |
| `all_jobs_done` | PASS |

## 非门禁观测（如实记录，不计入判定）

- 旋转表格：27 行 × 12 列已结构化；324 个单元格里纯数值格 14、数字粘连格 135——结构抽取成立，单元格内容保真度差。
- 竖排文本：24/24 字全部识别并按列分组，列序从右到左（古籍竖排惯例，与 fixture 自左向右书写相反）。
- 竖排印章：正文块未进索引（detail chunks = 0，已索引仅 {'figure': 1}）；正文块 24 字符，低于分块阈值 MIN_LEN=40（app/rag/chunking/structural.py），QA 因此拒答。

## QA 证据类型

- 数学密集：{'summary': 3, 'detail': 5}
- 扫描件：{'detail': 6, 'figure': 2}
- 旋转表格：{'table': 1}
- 竖排印章：{'figure': 1}
