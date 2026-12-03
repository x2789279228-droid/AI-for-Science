"""服务层（R4）：用例编排。路由文件只做 HTTP 适配（参数解析 + 状态码映射 +
ETag/SSE 响应出口），跨模型编排与聚合在此。依赖方向：api_routes → services →
领域包 → llm/基础设施（由 tests/test_architecture_layers.py 守卫）。"""
