# contract/golden — 行为快照基线（R1 固化）

本目录是**重构前**的外部可观察行为基线，由 `api/tests/contract/` 下的契约测试逐项比对。
原则：**金样文件只能随「外部可观察行为确实变更」的提交更新**；重构轮次里任何一条
变红 = 行为改变 = 该轮不通过。

| 文件 | 钉住什么 | 生成方式 |
|---|---|---|
| `routes.json` | 全部 HTTP 端点（method+path+有序） | `test_routes_contract.py` |
| `openapi.json` | OpenAPI 的 paths→methods 与标题、路径数 | `test_routes_contract.py` |
| `ddl.json` | `init_db()` 后 `sqlite_master` 全量 DDL（含迁移结果） | `test_ddl_contract.py` |
| `config.json` | Settings 字段/类型/默认值 | `test_config_contract.py` |
| `paths.json` | config 路径常量结构（各目录名 + 是否挂在 data 目录下） | `test_config_contract.py` |
| `graph.json` | 主图 + Executor 子图节点名与边 | `test_graph_topology_contract.py` |
| `import_surface.json` | scripts/tests/langgraph.json 依赖的全部 `app.*` 符号与 monkeypatch 目标 | `test_import_surface_contract.py` |
| `pipeline.json` | 合成 PDF → DocIR / chunks / 指纹的黄金输出（sha256 或直接值） | `test_pipeline_golden.py` |
| `pure.json` | 纯函数的黄金输出 | `test_pure_golden.py` |

SSE 协议契约（`test_sse_protocol_contract.py`）在源码级直接断言每个端点的超时秒数与
兜底报文，不落金样。

`pipeline.json` 的 DocIR 哈希抹掉了运行环境痕迹（`mineru_output` 的绝对路径与时间戳、
`parse_memory` 的测量值、会话目录 `_ses_<hex>` 及其**之前的绝对前缀**）——金样不得绑定
仓库检出的位置。「图片路径是落在数据目录 figures/ 下的绝对路径」这一形态由
`scanned_figure_paths*` 两个键单列钉住。

更新流程：确认变更是**有意的**（外部可观察行为确实变更，或仅测试自身的环境痕迹归一化
调整）→ `GOLDEN_REGEN=1 pytest tests/contract/<测试文件>` 重新生成 → 人工 diff 审查
（纯环境归一化调整时，diff 应只落在受归一化影响的键上）→ 与变更同一提交入库。
