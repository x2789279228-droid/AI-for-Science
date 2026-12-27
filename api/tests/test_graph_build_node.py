"""Graph Agent 节点（agents/specialists/graph.py）：入口卡 + graph_build 的正常 / 失败链路。

call_tool 是工具边界：这里以桩替换，记录调用顺序与入参，覆盖引用图构建成功、
指标失败、动态分析失败 / status=error、以及 citation_graph 本身失败时的状态回落；
事件经 config.configurable.queue 采集，断言 trace 卡片与 citation_graph artifact。
"""
from __future__ import annotations

import queue as queue_mod

import pytest

from app.agents.specialists import graph as graph_mod
from app.agents.state import AgentState

GRAPH = {
    "nodes": [
        {"id": "p1", "title": "Attention Is All You Need", "paper_id": "p1"},
        {"id": "p2", "title": "BERT: Pre-training", "paper_id": "p2"},
    ],
    "edges": [{"source": "p1", "target": "p2"}],
    "external_count": 3,
    "source_papers": ["p1", "p2"],
}
METRICS = {
    "backend": "networkx", "edge_count": 1,
    "nodes": [
        {"paper_id": "p1", "title": "Attention Is All You Need", "pagerank": 0.5,
         "in_degree": 0, "out_degree": 1},
        {"paper_id": "p2", "title": "BERT: Pre-training", "pagerank": 0.5,
         "in_degree": 1, "out_degree": 0},
    ],
}
DYN_RAW = {
    "status": "ok", "caveats": ["样本少"],
    "evolution": {"status": "ok", "years": [2020, 2021], "threads": [], "events": [],
                  "trends": {}},
    "lineage": {"status": "ok", "edge_count": 1, "cycles_removed": 0, "max_generation": 1,
                "paths": [{"id": "L1", "kind": "main", "hops": 2, "weight": 1.0,
                           "weight_norm": 1.0, "years": [2020, 2021],
                           "labels": ["A", "B"], "papers": ["p1", "p2"],
                           "pivot": "p1", "terms": ["attention"]}],
                "front": []},
    "bursts": {"status": "ok", "corpus": {"papers": 2},
               "items": [{"term": "attention", "start": 2020, "end": 2021,
                          "weight": 1.0, "level": 1, "hits": 5, "still_active": True}],
               "timeline": []},
}


class _Tools:
    """call_tool 边界桩：按工具名返回预置结果并记录调用。"""

    def __init__(self, responses: dict[str, dict]):
        self.responses = responses
        self.calls: list[tuple[str, str, str, dict]] = []

    def __call__(self, agent, name, config, *, step_id="", retries=None,
                 emit_events=True, **args):
        self.calls.append((agent, name, step_id, args))
        if name not in self.responses:
            raise AssertionError(f"未预期的工具调用：{name}")
        return self.responses[name]


@pytest.fixture()
def queue_and_config():
    q: queue_mod.Queue = queue_mod.Queue()
    return q, {"configurable": {"queue": q}}


@pytest.fixture()
def install_tools(monkeypatch):
    def _install(responses: dict[str, dict]) -> _Tools:
        tools = _Tools(responses)
        monkeypatch.setattr(graph_mod, "call_tool", tools)
        return tools
    return _install


def _drain(q: queue_mod.Queue) -> list[tuple[str, dict]]:
    events = []
    while True:
        try:
            events.append(q.get_nowait())
        except queue_mod.Empty:
            return events


# 场景：graph_entry_node 带两篇论文与带队列/无队列 config 调用；预期：输出 handoff 与 trace 卡、payload 计论文数并正确入队/不报错。
def test_graph_entry_node_emits_card_and_handoff_for_each_paper(queue_and_config):
    q, config = queue_and_config
    out = graph_mod.graph_entry_node({"paper_ids": ["p1", "p2"]}, config)
    assert len(out["handoffs"]) == 1
    handoff = out["handoffs"][0]
    assert handoff["to"] == "graph" and "2 篇" in handoff["note"]
    card = out["trace"][0]
    assert card["node"] == "graph_entry" and card["title"] == "Graph Agent 接手"
    assert "2 篇在册" in card["summary"]
    assert card["payload"] == {"agent": "graph", "paper_count": 2}
    assert _drain(q) == [("trace", card)]
    # config=None（无队列）同样不报错
    out2 = graph_mod.graph_entry_node({"paper_ids": []})
    assert out2["trace"][0]["payload"] == {"agent": "graph", "paper_count": 0}


# 场景：call_tool 依次返回引用图/指标/动态成功结果（含 trace_card）；预期：调用顺序与入参正确、graph_data/titles/dynamics 完整、trace 卡与 citation_graph artifact 事件正确；无队列也不报错。
def test_graph_build_node_success_emits_trace_and_artifact(queue_and_config,
                                                       install_tools):
    q, config = queue_and_config
    tools = install_tools({
        "citation_graph": {"ok": True, "tool": "citation_graph", "data": GRAPH,
                           "elapsed_ms": 3,
                           "trace_card": {"node": "tool", "title": "工具·citation_graph",
                                          "summary": "graph 调用成功", "payload": {}}},
        "graph_metrics": {"ok": True, "tool": "graph_metrics", "data": METRICS,
                          "elapsed_ms": 2,
                          "trace_card": {"node": "tool", "title": "工具·graph_metrics",
                                         "summary": "graph 调用成功", "payload": {}}},
        "graph_dynamics": {"ok": True, "tool": "graph_dynamics", "data": DYN_RAW,
                           "elapsed_ms": 4,
                           "trace_card": {"node": "tool", "title": "工具·graph_dynamics",
                                          "summary": "graph 调用成功", "payload": {}}},
    })
    out = graph_mod.graph_build_node({"paper_ids": ["p1", "p2"]}, config)

    assert [c[1] for c in tools.calls] == ["citation_graph", "graph_metrics",
                                          "graph_dynamics"]
    assert all(c[0] == "graph" for c in tools.calls)
    assert tools.calls[0][2:] == ("graph-build", {"paper_ids": ["p1", "p2"]})
    assert tools.calls[1][2:] == ("graph-metrics", {"graph": GRAPH})
    assert tools.calls[2][2:] == ("graph-dynamics",
                                  {"paper_ids": ["p1", "p2"], "graph": GRAPH})

    assert out["guardrails"] == [] and out["failures"] == []
    assert set(out) <= set(AgentState.__annotations__), "返回键必须是 AgentState 声明过的通道"
    gd = out["graph_data"]
    assert gd["nodes"] == GRAPH["nodes"] and gd["edges"] == GRAPH["edges"]
    assert gd["metrics"] == METRICS
    assert gd["titles"] == {"p1": "Attention Is All You Need", "p2": "BERT: Pre-training"}
    dyn = gd["dynamics"]
    assert dyn is not None and dyn["status"] == "ok"
    assert len(dyn["lineage"]["paths"]) == 1 and len(dyn["bursts"]["items"]) == 1
    assert dyn["caveats"] == ["样本少"]

    card = out["trace"][0]
    assert card["node"] == "graph_build" and card["title"] == "图谱构建"
    assert "节点 2" in card["summary"] and "引用边 1" in card["summary"]
    assert "外部引用 3 条" in card["summary"] and "指标 backend=networkx" in card["summary"]
    assert "Top: Attention Is A…" in card["summary"]
    assert "主线 1 条" in card["summary"] and "爆发主题 1 个" in card["summary"]
    payload = card["payload"]
    assert payload["backend"] == "networkx"
    assert payload["top"] == METRICS["nodes"]
    assert payload["dynamics"]["status"] == "ok"
    assert payload["dynamics"]["sub_status"] == {
        "evolution": "ok", "lineage": "ok", "bursts": "ok"}
    assert payload["dynamics"]["caveats"] == ["样本少"]

    events = _drain(q)
    assert events[-1][0] == "artifact"
    art = events[-1][1]
    assert art["kind"] == "citation_graph"
    assert art["graph"]["nodes"] == GRAPH["nodes"]
    assert art["graph"]["edges"] == GRAPH["edges"]
    assert art["graph"]["metrics"] == METRICS
    assert art["graph"]["dynamics"] == dyn
    trace_cards = [d for k, d in events if k == "trace"]
    assert [c["title"] for c in trace_cards] == [
        "工具·citation_graph", "工具·graph_metrics", "工具·graph_dynamics", "图谱构建"]

    # config=None：不发事件、不报错，返回结构一致
    install_tools({
        "citation_graph": {"ok": True, "data": GRAPH, "trace_card": None},
        "graph_metrics": {"ok": True, "data": METRICS},
        "graph_dynamics": {"ok": True, "data": DYN_RAW},
    })
    out2 = graph_mod.graph_build_node({"paper_ids": ["p1", "p2"]})
    assert out2["graph_data"]["dynamics"] == dyn and out2["guardrails"] == []


# 场景：graph_metrics 失败且 graph_dynamics 返回 status=error；预期：指标回落 none、记录 tool_failure guardrail/failures、dynamics 置 None、卡与 artifact 无动态字段。
def test_graph_build_node_metrics_failure_falls_back_and_dynamics_error_dropped(
        queue_and_config, install_tools):
    q, config = queue_and_config
    metrics_failure = {"node": "tool", "kind": "tool_failure",
                       "detail": "RuntimeError: metrics boom"}
    install_tools({
        "citation_graph": {"ok": True, "data": GRAPH,
                           "trace_card": {"node": "tool", "title": "工具·citation_graph",
                                          "summary": "ok", "payload": {}}},
        "graph_metrics": {"ok": False, "tool": "graph_metrics", "error":
                          "RuntimeError: metrics boom", "failure": metrics_failure},
        "graph_dynamics": {"ok": True, "data": {**DYN_RAW, "status": "error"}},
    })
    out = graph_mod.graph_build_node({"paper_ids": ["p1", "p2"]}, config)

    assert out["guardrails"] == ["tool_failure:graph_metrics"]
    assert out["failures"] == [metrics_failure]
    gd = out["graph_data"]
    assert gd["metrics"] == {"backend": "none", "nodes": []}
    assert gd["dynamics"] is None, "dynamics status=error 必须归为 None（不进提示词/最终态）"
    card = out["trace"][0]
    assert "指标 backend=none" in card["summary"]
    assert "外部引用 3 条" in card["summary"]
    assert "Top:" not in card["summary"], "指标失败无 Top 列表"
    assert "主线" not in card["summary"] and "爆发主题" not in card["summary"]
    assert card["payload"] == {"backend": "none", "top": []}
    events = _drain(q)
    art = next(d for k, d in events if k == "artifact")
    assert "dynamics" not in art["graph"]


# 场景：citation_graph/graph_metrics 成功而 graph_dynamics 失败；预期：记录 tool_failure:graph_dynamics 与 failures、静态指标照常交付、dynamics 为 None。
def test_graph_build_node_dynamics_failure_records_guardrail(queue_and_config,
                                                          install_tools):
    q, config = queue_and_config
    dyn_failure = {"node": "tool", "kind": "tool_failure",
                   "detail": "RuntimeError: dyn boom"}
    install_tools({
        "citation_graph": {"ok": True, "data": GRAPH},
        "graph_metrics": {"ok": True, "data": METRICS,
                          "trace_card": {"node": "tool", "title": "工具·graph_metrics",
                                         "summary": "ok", "payload": {}}},
        "graph_dynamics": {"ok": False, "tool": "graph_dynamics", "error":
                           "RuntimeError: dyn boom", "failure": dyn_failure},
    })
    out = graph_mod.graph_build_node({"paper_ids": ["p1"]}, config)
    assert out["guardrails"] == ["tool_failure:graph_dynamics"]
    assert out["failures"] == [dyn_failure]
    assert out["graph_data"]["dynamics"] is None
    assert out["graph_data"]["metrics"] == METRICS, "动态分析失败不影响静态指标交付"
    card = out["trace"][0]
    assert "主线" not in card["summary"] and "爆发主题" not in card["summary"]
    assert "dynamics" not in card["payload"]
    art = next(d for k, d in _drain(q) if k == "artifact")
    assert art["graph"]["metrics"] == METRICS and "dynamics" not in art["graph"]


# 场景：citation_graph 工具失败；预期：不再调指标/动态分析、返回空图壳、guardrail/failures 正确、仅输出工具卡与失败 trace 卡无 artifact。
def test_graph_build_node_citation_graph_failure_returns_empty_shell(queue_and_config,
                                                                  install_tools):
    q, config = queue_and_config
    failure = {"node": "tool", "kind": "tool_failure",
               "detail": "RuntimeError: graph backend down"}
    tools = install_tools({
        "citation_graph": {
            "ok": False, "tool": "citation_graph", "error":
                "RuntimeError: graph backend down — extra long detail " * 3,
            "failure": failure,
            "trace_card": {"node": "tool", "title": "工具·citation_graph",
                           "summary": "失败", "payload": {}}},
    })
    out = graph_mod.graph_build_node({"paper_ids": ["p1"]}, config)

    assert [c[1] for c in tools.calls] == ["citation_graph"], "建图失败后不得再调指标/动态分析"
    assert out["graph_data"] == {"nodes": [], "edges": [],
                                 "metrics": {"backend": "none", "nodes": []},
                                 "titles": {}}
    assert out["guardrails"] == ["tool_failure:citation_graph"]
    assert out["failures"] == [failure]
    card = out["trace"][0]
    assert card["node"] == "graph_build" and card["payload"] == {}
    assert card["summary"].startswith("失败 · RuntimeError: graph backend down")
    assert len(card["summary"]) < 80, "错误摘要按 60 字符截断"
    events = _drain(q)
    assert [k for k, _ in events] == ["trace", "trace"], "只有工具卡 + 失败卡，无 artifact"
    assert events[0][1]["title"] == "工具·citation_graph"
    assert events[1][1] == card
    assert all(k != "artifact" for k, _ in events)
