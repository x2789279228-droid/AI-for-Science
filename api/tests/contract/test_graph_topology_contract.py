"""LangGraph 拓扑契约：主图 + Executor 子图的节点名与边（含条件边目标）。

节点名是**协议**：写入 checkpoint 的待执行任务与 trace 卡片（SSE `node` 字段、
前端 TracePanel 行渲染、`SCHOLAR_FAIL_AT` 故障注入键）都按名字工作。
改节点名 = 旧会话无法断点续跑 + 前端执行管线卡片失联。
"""
from __future__ import annotations

from app.agents.graph import _executor_app, build_graph


def _snapshot() -> dict:
    main = build_graph().get_graph()
    ex = _executor_app.get_graph()
    return {
        "main_nodes": sorted(n.name for n in main.nodes.values()),
        "main_edges": sorted([e.source, e.target] for e in main.edges),
        "executor_nodes": sorted(n.name for n in ex.nodes.values()),
        "executor_edges": sorted([e.source, e.target] for e in ex.edges),
    }


def test_graph_topology_matches_baseline():
    from golden_store import assert_golden
    assert_golden("graph.json", _snapshot())


def test_graph_entrypoint_symbol_stable():
    """langgraph.json 指向 app.agents.graph:build_graph——签名（可传 checkpointer）不可变。"""
    import inspect
    sig = inspect.signature(build_graph)
    assert list(sig.parameters) == ["checkpointer"]
