"""Graph Agent（R6 自 specialists.py 逐字迁出）：入口卡 + graph_build 引用图指标与动态分析。"""
from __future__ import annotations

from ..insights import dynamics
from ..state import AgentState, trace_card
from ..tools import call_tool

FROM_ROUTER = "router"


def _handoff(to: str, note: str) -> dict:
    """交接卡（协作链可视化；与 reader_entry 内原实现逐字一致）。"""
    return {"to": to, "note": note}


def graph_entry_node(state: AgentState, config=None) -> dict:
    """Graph Agent 入口：引用关系问题走元数据证据（references 表），不走 chunk 检索环路。"""
    paper_ids = state.get("paper_ids", [])
    card = trace_card("graph_entry", "Graph Agent 接手",
                      f"引用图谱 · {len(paper_ids)} 篇在册 · 证据=references 元数据",
                      {"agent": "graph", "paper_count": len(paper_ids)})
    from ..nodes import _emit
    _emit(config, card)
    return {"handoffs": [_handoff("graph", f"引用图谱分析 · {len(paper_ids)} 篇")],
            "trace": [card]}


def graph_build_node(state: AgentState, config=None) -> dict:
    """Graph 专属：建引用图（真实元数据）→ 计算指标 → 下发 citation_graph artifact。"""
    from ..nodes import _emit, _emit_event
    paper_ids = state.get("paper_ids", [])
    guardrails: list[str] = []
    failures: list[dict] = []

    res = call_tool("graph", "citation_graph", config, step_id="graph-build",
                    paper_ids=paper_ids)
    if res.get("trace_card"):
        _emit(config, res["trace_card"])
    if not res["ok"]:
        guardrails.append("tool_failure:citation_graph")
        failures.append(res["failure"])
        graph_data = {"nodes": [], "edges": [], "metrics": {"backend": "none", "nodes": []},
                      "titles": {}}
        card = trace_card("graph_build", "图谱构建", f"失败 · {res['error'][:60]}", {})
        _emit(config, card)
        return {"graph_data": graph_data, "trace": [card],
                "guardrails": guardrails, "failures": failures}
    graph = res["data"]

    metrics_res = call_tool("graph", "graph_metrics", config, step_id="graph-metrics",
                            graph=graph)
    if metrics_res.get("trace_card"):
        _emit(config, metrics_res["trace_card"])
    metrics = metrics_res["data"] if metrics_res["ok"] else {"backend": "none", "nodes": []}
    if not metrics_res["ok"]:
        guardrails.append("tool_failure:graph_metrics")
        failures.append(metrics_res["failure"])

    # 图谱动态化：社区演化 / 研究谱系 / 主题爆发（只读工具；复用上面建好的图）。
    # 失败只记 trace 与 guardrail——静态指标照常交付；成功时进 graph_data 与 artifact（精简投影）。
    dyn_res = call_tool("graph", "graph_dynamics", config, step_id="graph-dynamics",
                        paper_ids=paper_ids, graph=graph)
    if dyn_res.get("trace_card"):
        _emit(config, dyn_res["trace_card"])
    dyn: dict | None = None
    if dyn_res["ok"]:
        dyn = dynamics.lite(dyn_res["data"])
    else:
        guardrails.append("tool_failure:graph_dynamics")
        failures.append(dyn_res["failure"])
    dyn = dyn if dyn and dyn.get("status") != "error" else None

    titles = {n["id"]: n["title"] for n in graph.get("nodes", [])}
    graph_data = {**graph, "metrics": metrics, "titles": titles, "dynamics": dyn}
    top = metrics.get("nodes", [])[:3]
    card = trace_card("graph_build", "图谱构建",
                      f"节点 {len(graph['nodes'])} · 引用边 {metrics.get('edge_count', 0)}"
                      f" · 外部引用 {graph.get('external_count', 0)} 条 · 指标 backend={metrics.get('backend')}"
                      + (f" · Top: {top[0]['title'][:14]}…" if top else "")
                      + (f" · 主线 {len(dyn['lineage'].get('paths') or [])} 条"
                         f" · 爆发主题 {len(dyn['bursts'].get('items') or [])} 个" if dyn else ""),
                      {"backend": metrics.get("backend"), "top": top,
                       **({"dynamics": {"status": dyn.get("status"),
                                        "sub_status": {k: dyn[k].get("status")
                                                       for k in ("evolution", "lineage", "bursts")},
                                        "caveats": dyn.get("caveats")}} if dyn else {})})
    _emit(config, card)
    _emit_event(config, "artifact", {"kind": "citation_graph",
                                     "graph": {"nodes": graph.get("nodes", []),
                                               "edges": graph.get("edges", []),
                                               "metrics": metrics,
                                               **({"dynamics": dyn} if dyn else {})}})
    return {"graph_data": graph_data, "trace": [card],
            "guardrails": guardrails, "failures": failures}


# ---------------- Writer Agent ----------------
