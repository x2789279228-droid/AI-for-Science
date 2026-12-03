# contract/golden — 行为快照基线（R1 固化）

本目录是**重构前**的外部可观察行为基线，由 `api/tests/contract/` 下的契约测试逐项比对。
原则：**金样文件只能随「外部可观察行为确实变更」的提交更新**；重构轮次里任何一条
变红 = 行为改变 = 该轮不通过。

| 文件 | 钉住什么 | 生成方式 |
|---|---|---|
| `routes.json` | 全部 HTTP 端点（method+path+有序）+ OpenAPI paths | `test_routes_contract.py` 首次运行输出 |
| `ddl.json` | `init_db()` 后 `sqlite_master` 全量 DDL（含迁移结果） | `test_ddl_contract.py` |
| `config.json` | Settings 字段/类型/默认值 + config 路径常量结构 | `test_config_contract.py` |
| `graph.json` | 主图 + Executor 子图节点名与边 | `test_graph_topology_contract.py` |
| `sse_literals.json` | 各 SSE 端点的超时秒数与兜底报文字面量 | `test_sse_protocol_contract.py` |
| `import_surface.json` | scripts/tests/langgraph.json 依赖的全部 `app.*` 符号与 monkeypatch 目标 | `test_import_surface_contract.py` |
| `pipeline.json` | 合成 PDF → DocIR / chunks / 指纹 / 纯函数的黄金输出（sha256 或直接值） | `test_pipeline_golden.py` / `test_pure_golden.py` |

更新流程：确认变更是**有意的行为变更** → 删除对应金样 → 运行该测试以重新生成 →
人工 diff 审查 → 与行为变更同一提交入库。
