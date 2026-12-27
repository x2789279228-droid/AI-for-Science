"""Agent 编排（Function Calling + ReAct 复盘）单测。

覆盖：注册表 → OpenAI tools 协议、模型参数校验、LLM 客户端 tools 透传、tool_calls 解析、
planner 三级路径（model / 规则兜底 / legacy 回退）、executor 经注册表派发、ReAct 复盘循环
与种子融合、外部工具结果注入回答提示词。
全部打桩 LLM（不联网）；开关经 monkeypatch 设环境变量，能力缓存每个用例前后复位
（能力缓存是进程级的，不复位会让别的用例莫名其妙走 legacy 路径）。
"""
from __future__ import annotations

import json
import queue
import time

import httpx
import pytest

from app.agents import graph as agents_graph
from app.agents.nodes import executor as executor_mod
from app.agents.nodes import planner as planner_mod
from app.agents.nodes import react
from app.agents.tools import TOOLS, openai_tools, set_doc_mode, validate_tool_args
from app.llm import client as llm_client
from app.rag.answering import build_qa_messages

# ---- 夹具与桩 ----

@pytest.fixture(autouse=True)
def _react_env(monkeypatch):
    monkeypatch.setenv("SCHOLAR_TOOL_CALLING", "on")
    monkeypatch.setenv("SCHOLAR_REACT_REFINE", "always")
    monkeypatch.setenv("SCHOLAR_REACT_EXTERNAL", "0")
    react.reset_capability()
    yield
    react.reset_capability()


@pytest.fixture
def llm_on(monkeypatch):
    """LLM 可用 + 论文标题可取（规划路径的前置条件）。"""
    monkeypatch.setattr(llm_client, "available", lambda force=False: True)
    monkeypatch.setattr(planner_mod, "_paper_labels",
                        lambda pids: [(p, f"标题{p}") for p in pids])


def _tc(cid: str, name: str, args) -> dict:
    """Provider 形态的 tool_call（arguments 是 JSON 字符串）。"""
    return {"id": cid, "type": "function",
            "function": {"name": name,
                         "arguments": args if isinstance(args, str)
                         else json.dumps(args, ensure_ascii=False)}}


def _res(tool_calls=(), text: str = "", **extra) -> dict:
    return {"text": text, "model": "stub", "tool_calls": list(tool_calls),
            "finish_reason": "tool_calls" if tool_calls else "stop", **extra}


class _ChatStub:
    """按序返回预置响应，并记录每次调用（messages 与全部关键字参数）。"""

    def __init__(self, *responses: dict) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    def __call__(self, messages, **kw):
        self.calls.append({"messages": messages, **kw})
        return self.responses.pop(0) if self.responses else {"text": "", "error": "stub_exhausted"}


class _Queue(queue.Queue):
    def events(self, kind: str) -> list[dict]:
        return [d for k, d in list(self.queue) if k == kind]


def _cfg() -> tuple[_Queue, dict]:
    q = _Queue()
    return q, {"configurable": {"queue": q}}


def _state(**over) -> dict:
    base = {"question": "注意力机制是怎么算的？", "paper_ids": ["p1", "p2"], "retries": 0,
            "intent": {"type": "qa_single", "aspects": ["面A", "面B"]}, "agent": "reader", "plan": {}}
    return {**base, **over}


def _step(**over) -> dict:
    base = {"paper_id": "p1", "query": "q", "aspect": "面A", "step_id": "s1-1",
            "tool": "kb_search", "call_id": "c1", "decision": "model"}
    return {**base, **over}


def _search(n: int = 3) -> dict:
    return {"hits": [{"chunk_id": f"c{i}", "paper_id": "p1", "text": f"t{i}", "page": i,
                      "section_path": "s", "score": 0.1} for i in range(n)],
            "channels": ["bm25", "dense"], "bm25_count": n, "dense_count": n}


# ---- 注册表：ToolSpec → OpenAI tools 协议 ----

def test_openai_tools_wraps_all_15_in_openai_protocol():
    tools = openai_tools()
    # 14 工具 + 图谱动态化 graph_dynamics
    assert [t["function"]["name"] for t in tools] == list(TOOLS) and len(tools) == 15
    json.dumps(tools)   # 协议载荷必须可序列化
    for t in tools:
        assert t["type"] == "function"
        fn = t["function"]
        assert fn["description"] and fn["parameters"]["type"] == "object"
        assert set(fn["parameters"]["required"]) <= set(fn["parameters"]["properties"])
    assert tools[0]["function"]["parameters"]["required"] == ["paper_id", "query"]


def test_openai_tools_filters_by_agent_whitelist_mode_and_external_switch():
    def names(agent="reader", external=False):
        return [t["function"]["name"] for t in openai_tools(agent, external=external)]

    assert names() == ["kb_search", "get_meta"]
    assert names(external=True) == ["kb_search", "get_meta", "arxiv_search", "github_repro"]
    assert names(agent="graph") == ["kb_search", "get_meta", "citation_graph", "graph_dynamics"]
    assert names(agent="compare") == ["kb_search", "get_meta"]
    assert names(agent="writer") == ["kb_search"]
    assert names(agent="viz") == []                       # viz 专用管线工具不向模型开放
    assert names(agent="explore", external=True) == ["arxiv_search", "github_repro"]
    set_doc_mode("general")
    try:
        # 双模式：普通文档禁学术专属工具——citation_graph 与外部学术工具都不开放
        assert names(external=True) == ["kb_search", "get_meta"]
        assert names(agent="graph") == ["kb_search", "get_meta"]
    finally:
        set_doc_mode("paper")


def test_validate_tool_args_coerces_and_rejects():
    args, err = validate_tool_args("kb_search", {"paper_id": "p1", "query": "  注意力 机制 ",
                                                 "top_k": "15", "junk": 1})
    assert not err and args == {"paper_id": "p1", "query": "注意力 机制", "top_k": 15}
    assert validate_tool_args("kb_search", {"paper_id": "p1"})[1].startswith("缺少必填参数")
    assert validate_tool_args("kb_search", {"paper_id": "p1", "query": ""})[1]       # 空串等同缺失
    assert validate_tool_args("kb_search", {"paper_id": "p1", "query": "q", "top_k": 99})[0]["top_k"] == 30
    assert validate_tool_args("kb_search", {"paper_id": "p1", "query": "q", "top_k": 0})[0]["top_k"] == 1
    assert "不合法" in validate_tool_args("kb_search", {"paper_id": "p1", "query": "q", "top_k": "很多"})[1]
    assert validate_tool_args("citation_graph", {"paper_ids": "a, b、c"})[0] == {"paper_ids": ["a", "b", "c"]}
    assert "取值" in validate_tool_args("chart_spec_builder", {"table": {"h": []}, "chart_type": "radar"})[1]
    assert validate_tool_args("chart_spec_builder", {"table": {"h": []}, "chart_type": "line"})[0] == \
        {"table": {"h": []}, "chart_type": "line"}
    assert validate_tool_args("no_such_tool", {})[1] == "unknown_tool:no_such_tool"


# ---- LLM 客户端：tools 透传 ----

class _FakeResp:
    status_code = 200

    def __init__(self, payload: dict):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_chat_passes_tools_and_returns_tool_calls(monkeypatch):
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(url=url, payload=json)
        return _FakeResp({"choices": [{"message": {"content": None, "tool_calls": [
            _tc("call_1", "kb_search", {"paper_id": "p1", "query": "q"})]},
            "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 7}})

    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("http://stub", "k", "stub-model"))
    monkeypatch.setattr(llm_client.httpx, "post", fake_post)
    res = llm_client.chat([{"role": "user", "content": "hi"}], audit=False,
                          tools=[{"type": "function", "function": {"name": "x"}}], tool_choice="auto")
    assert captured["url"].endswith("/chat/completions")
    assert captured["payload"]["tools"][0]["function"]["name"] == "x"
    assert captured["payload"]["tool_choice"] == "auto"
    assert res.has_tool_calls and res["finish_reason"] == "tool_calls"
    assert res["tool_calls"][0]["id"] == "call_1"
    assert res["text"] == "" and not res.ok      # ok 仍按 text 判定：其他调用方语义不变


def test_chat_reports_status_code_on_http_error(monkeypatch):
    req = httpx.Request("POST", "http://stub/chat/completions")
    resp = httpx.Response(400, request=req)

    def fake_post(*a, **kw):
        raise httpx.HTTPStatusError("Bad Request", request=req, response=resp)

    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("http://stub", "k", "m"))
    monkeypatch.setattr(llm_client.httpx, "post", fake_post)
    res = llm_client.chat([{"role": "user", "content": "x"}], audit=False)
    assert res["status_code"] == 400 and res["error"] and not res.has_tool_calls


# ---- ReAct 核心 ----

def test_parse_tool_calls_is_robust():
    raw = [_tc("c1", "kb_search", {"paper_id": "p", "query": "q"}),           # JSON 字符串
           {"id": "c2", "function": {"name": "get_meta", "arguments": {"paper_id": "p"}}},  # 已是 dict
           {"function": {"name": "kb_search", "arguments": "{bad json"}},     # 无 id + 畸形参数
           {"id": "c4", "function": {"arguments": "{}"}},                    # 无名字 → 丢弃
           "junk"]
    calls = react.parse_tool_calls(raw)
    assert [c["name"] for c in calls] == ["kb_search", "get_meta", "kb_search"]
    assert calls[0]["arguments"] == {"paper_id": "p", "query": "q"} and calls[0]["id"] == "c1"
    assert calls[1]["arguments"] == {"paper_id": "p"}
    assert calls[2]["id"] == "call_3" and calls[2]["parse_error"] and calls[2]["arguments"] == {}


def test_calls_to_steps_rejects_invalid_and_unoffered():
    calls = react.parse_tool_calls([
        _tc("c1", "kb_search", {"paper_id": "p1", "query": "q1", "aspect": "面A", "top_k": 20}),
        _tc("c2", "kb_search", {"paper_id": "nope", "query": "q2"}),     # 越权 paper_id
        _tc("c3", "kb_search", {"paper_id": "p1"}),                       # 缺 query
        _tc("c4", "memory_save", {"content": "x"}),                       # 白名单内但未开放
        _tc("c5", "get_meta", {"paper_id": "p1"}),
    ])
    steps, extras, rejected = react.calls_to_steps(calls, agent="reader", paper_ids=["p1"],
                                                   default_aspect="默认面")
    assert [(s["paper_id"], s["query"], s["aspect"], s["top_k"], s["decision"], s["call_id"])
            for s in steps] == [("p1", "q1", "面A", 20, "model", "c1")]
    assert extras == [{"call_id": "c5", "name": "get_meta", "args": {"paper_id": "p1"}}]
    assert [r["id"] for r in rejected] == ["c2", "c3", "c4"]
    assert "paper_id" in rejected[0]["error"] and "query" in rejected[1]["error"]
    assert "未向当前 Agent 开放" in rejected[2]["error"]
    bare = react.calls_to_steps(react.parse_tool_calls([_tc("c9", "kb_search", {"paper_id": "p1", "query": "q"})]),
                                agent="reader", paper_ids=["p1"], default_aspect="默认面")[0]
    assert bare[0]["top_k"] is None and bare[0]["aspect"] == "默认面"   # top_k 留给 executor 推导


def test_tool_calling_modes_and_capability_cache(monkeypatch):
    monkeypatch.setenv("SCHOLAR_TOOL_CALLING", "on")
    react.mark_unsupported()
    assert react.tool_calling_enabled() is True       # on：无视缓存
    monkeypatch.setenv("SCHOLAR_TOOL_CALLING", "off")
    assert react.tool_calling_enabled() is False
    monkeypatch.setenv("SCHOLAR_TOOL_CALLING", "auto")
    assert react.tool_calling_enabled() is False and react.unsupported_cached() is True
    react.reset_capability()
    assert react.tool_calling_enabled() is True
    monkeypatch.setenv("SCHOLAR_TOOL_CALLING", "garbage")
    assert react.tool_calling_mode() == "auto"        # 非法取值回落 auto


def test_external_tools_default_on(monkeypatch):
    """外部工具默认开：未设 SCHOLAR_REACT_EXTERNAL 时对模型开放（置 0 关闭）；
    SCHOLAR_TOOL_CALLING 仍默认 auto（未判不支持即走 Function Calling）。"""
    monkeypatch.delenv("SCHOLAR_REACT_EXTERNAL", raising=False)
    monkeypatch.delenv("SCHOLAR_TOOL_CALLING", raising=False)
    react.reset_capability()
    assert react.external_enabled() is True
    assert react.tool_calling_mode() == "auto"
    assert react.tool_calling_enabled() is True
    names = [t["function"]["name"] for t in react.offered_tools("reader")]
    assert "kb_search" in names and "arxiv_search" in names and "github_repro" in names
    monkeypatch.setenv("SCHOLAR_REACT_EXTERNAL", "0")
    assert react.external_enabled() is False
    assert "arxiv_search" not in [t["function"]["name"] for t in react.offered_tools("reader")]


def test_should_refine_modes(monkeypatch):
    strong, weak = [{"hits": 4}, {"hits": 6}], [{"hits": 0}, {"hits": 5}]
    for mode, weak_ok, strong_ok in (("auto", True, False), ("always", True, True), ("off", False, False)):
        monkeypatch.setenv("SCHOLAR_REACT_REFINE", mode)
        assert react.should_refine(weak, 5) is weak_ok
        assert react.should_refine(strong, 8) is strong_ok
    monkeypatch.setenv("SCHOLAR_REACT_REFINE", "auto")
    assert react.should_refine(strong, 2) is True     # 融合证据不足 3 块
    assert react.should_refine([], 0) is True         # 没有任何检索分支
    # 有模型选的工具调用失败：最有价值的复盘时机（模型可换参数重试或改用别的工具）
    assert react.should_refine(strong, 8, tool_failed=True) is True
    monkeypatch.setenv("SCHOLAR_REACT_REFINE", "off")
    assert react.should_refine([], 0, tool_failed=True) is False
    assert react.time_budget_s() > 0
    monkeypatch.setenv("SCHOLAR_REACT_BUDGET_S", "not-a-number")
    assert react.time_budget_s() == 20.0              # 非法取值回落默认预算


def test_tool_notes_block_only_external_success():
    results = [
        {"tool": "get_meta", "ok": True, "args": {}, "data": {"title": "本地元数据"}},   # 本地工具不进回答
        {"tool": "arxiv_search", "ok": True, "args": {"query": "attention"},
         "data": {"entries": [{"title": "A New Paper", "published": "2026-01-02",
                               "arxiv_id": "2601.00001", "abstract": "abs"}]}},
        {"tool": "github_repro", "ok": True, "args": {"title": "x"},
         "data": {"repos": [{"repo": "o/r", "stars": 12, "license": "MIT",
                             "repro_score": 0.6, "url": "u"}]}},
        {"tool": "arxiv_search", "ok": False, "args": {}, "data": None, "error": "network"},
    ]
    block = react.tool_notes_block(results)
    lines = block.splitlines()
    assert len(lines) == 2 and "本地元数据" not in block
    assert lines[0] == "- [arXiv 检索「attention」] A New Paper（2026-01-02）arXiv:2601.00001 — abs"
    assert lines[1] == "- [GitHub 仓库检索] o/r · ★12 · MIT · 复现性 0.6 · u"
    assert react.tool_notes_block([]) == "" and react.tool_notes_block(results[:1]) == ""


def test_ensure_tool_replies_and_kb_observations():
    msgs = [{"role": "user", "content": "q"},
            {"role": "assistant", "content": "",
             "tool_calls": [_tc("c1", "kb_search", {}), _tc("c2", "kb_search", {}),
                            _tc("c3", "get_meta", {})]}]
    obs = [{"role": "tool", "tool_call_id": "c3", "content": "{}"}]
    out = react.ensure_tool_replies(msgs, obs)
    assert [o["tool_call_id"] for o in out] == ["c3", "c1", "c2"]
    assert "未执行" in out[1]["content"]
    assert react.ensure_tool_replies([{"role": "user", "content": "q"}], obs) == obs

    steps = [{"step_id": "s1-1", "call_id": "c1"}, {"step_id": "s1-2"}]
    stats = [{"step_id": "s1-1", "paper_id": "p", "query": "q1", "aspect": "A", "hits": 2},
             {"step_id": "s1-2", "paper_id": "p", "query": "q2", "aspect": "B", "hits": 3}]
    hits = [{"paper_id": "p", "query": "q1", "aspect": "A", "text": "t", "page": 1, "section_path": "s"}]
    obs2, note = react.kb_observations(steps, stats, hits)
    assert len(obs2) == 1 and obs2[0]["tool_call_id"] == "c1"
    body = json.loads(obs2[0]["content"])
    assert body["hits"] == 2 and body["top"][0]["text"] == "t"
    assert "1 路" in note and "3 块" in note
    assert react.kb_observations(steps, stats[:1], hits)[1] == ""


# ---- Planner：三级路径 ----

def test_planner_model_path_emits_model_plan(monkeypatch, llm_on):
    stub = _ChatStub(_res(
        [_tc("c1", "kb_search", {"paper_id": "p1", "query": "注意力 权重", "aspect": "面A"}),
         _tc("c2", "kb_search", {"paper_id": "p2", "query": "attention weights", "aspect": "面B"})],
        text="按两个检索面各查一篇"))
    monkeypatch.setattr(llm_client, "chat", stub)
    q, config = _cfg()
    out = planner_mod.planner_node(_state(), config)
    plan = out["plan"]
    assert plan["source"] == "model" and plan["round"] == 1 and plan["extra_calls"] == []
    assert set(plan) == {"steps", "mode", "source", "round", "extra_calls", "searched"}
    assert plan["searched"] is True                       # 模型自己发起了检索
    assert [(s["step_id"], s["paper_id"], s["query"], s["decision"], s["call_id"]) for s in plan["steps"]] == [
        ("s1-1", "p1", "注意力 权重", "model", "c1"),
        ("s1-2", "p2", "attention weights", "model", "c2")]
    # 请求侧：带 tools 协议（模型只看得到自己有权调的工具）+ 论文标题 + 中文面语言规则
    req = stub.calls[0]
    assert [t["function"]["name"] for t in req["tools"]] == ["kb_search", "get_meta"]
    user_msg = req["messages"][1]["content"]
    assert "面A" in user_msg and "标题p1" in user_msg
    assert "不要译成英文" in req["messages"][0]["content"]
    # 事件侧：plan 事件带 source/thought；trace 卡带模型原样 tool_calls
    evt = q.events("plan")[0]
    assert evt["source"] == "model" and evt["thought"] == "按两个检索面各查一篇" and evt["round"] == 1
    card = q.events("trace")[0]
    assert card["node"] == "planner" and card["summary"].startswith("模型规划")
    assert [c["name"] for c in card["payload"]["tool_calls"]] == ["kb_search", "kb_search"]
    # ReAct 对话留给 executor
    msgs = out["react"]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]
    assert len(msgs[-1]["tool_calls"]) == 2


def test_planner_backfills_uncovered_aspects_and_reports_rejected(monkeypatch, llm_on):
    stub = _ChatStub(_res(
        [_tc("c1", "kb_search", {"paper_id": "p1", "query": "qA", "aspect": "面A"}),
         _tc("c2", "kb_search", {"paper_id": "ghost", "query": "q", "aspect": "面B"})]))
    monkeypatch.setattr(llm_client, "chat", stub)
    q, config = _cfg()
    out = planner_mod.planner_node(_state(), config)
    steps = out["plan"]["steps"]
    assert [(s["paper_id"], s["query"], s["aspect"], s["decision"]) for s in steps] == [
        ("p1", "qA", "面A", "model"),
        ("p1", "面B", "面B", "rule"), ("p2", "面B", "面B", "rule")]   # 面B 无合法模型检索 → 规则补底
    assert "react_aspect_backfill" in out["guardrails"] and "react_rejected:1" in out["guardrails"]
    assert out["plan"]["source"] == "model"
    rej = [c for c in q.events("tool_call") if c.get("call_id") == "c2"]
    assert rej and rej[0]["step_id"] == "r1-rej-1"
    res = [r for r in q.events("tool_result") if r["step_id"] == "r1-rej-1"]
    assert res and res[0]["ok"] is False and "paper_id" in res[0]["error"]
    assert json.loads(out["react"]["observations"][0]["content"])["ok"] is False


def test_planner_no_tool_calls_falls_back_to_rule_without_second_call(monkeypatch, llm_on):
    stub = _ChatStub(_res(text="我直接回答：……"))
    monkeypatch.setattr(llm_client, "chat", stub)
    q, config = _cfg()
    out = planner_mod.planner_node(_state(), config)
    assert "source" not in out["plan"] and "react" not in out
    assert [s["query"] for s in out["plan"]["steps"]] == ["面A", "面A", "面B", "面B"]
    assert "react_no_tool_calls" in out["guardrails"] and len(stub.calls) == 1
    assert "source" not in q.events("plan")[0]       # 事件形状与规则路径一致


def test_planner_unsupported_tools_falls_back_to_legacy_json(monkeypatch, llm_on):
    stub = _ChatStub(_res(status_code=400, error="HTTPStatusError: Bad Request"),
                     {"text": json.dumps({"queries": ["改写面A", "改写面B"]})})
    monkeypatch.setattr(llm_client, "chat", stub)
    _q, config = _cfg()
    out = planner_mod.planner_node(_state(), config)
    assert "react_tool_calling_unsupported" in out["guardrails"]
    assert {s["query"] for s in out["plan"]["steps"]} == {"改写面A", "改写面B"}
    assert "source" not in out["plan"]               # legacy：plan 键集合不变
    assert len(stub.calls) == 2 and "tools" in stub.calls[0] and "tools" not in stub.calls[1]
    assert stub.calls[1]["json_mode"] is True
    assert react.unsupported_cached() is True


def test_planner_off_uses_legacy_with_unchanged_plan_shape(monkeypatch, llm_on):
    monkeypatch.setenv("SCHOLAR_TOOL_CALLING", "off")
    stub = _ChatStub({"text": json.dumps({"queries": ["改写面A", "改写面B"]})})
    monkeypatch.setattr(llm_client, "chat", stub)
    q, config = _cfg()
    out = planner_mod.planner_node(_state(), config)
    assert set(out["plan"]) == {"steps", "mode"}
    assert set(q.events("plan")[0]) == {"round", "mode", "steps"}
    assert len(stub.calls) == 1 and "tools" not in stub.calls[0]


def test_planner_fast_path_never_calls_llm(monkeypatch, llm_on):
    stub = _ChatStub()
    monkeypatch.setattr(llm_client, "chat", stub)
    out = planner_mod.planner_node(_state(fast_path=True), None)
    assert "fast_path_plan" in out["guardrails"] and stub.calls == []
    assert "source" not in out["plan"]


# ---- Executor：经注册表派发 + ReAct 复盘循环 ----

def test_retrieve_task_dispatches_through_registry(monkeypatch):
    seen = {}

    def fake_call_tool(agent, name, config, **kw):
        seen.update(agent=agent, name=name, **kw)
        return {"ok": True, "data": _search(), "elapsed_ms": 7}

    monkeypatch.setattr(executor_mod, "call_tool", fake_call_tool)
    q, config = _cfg()
    out = executor_mod.retrieve_task_node({"step": _step(), "retries": 0, "agent": "reader"}, config)
    assert seen["agent"] == "reader" and seen["name"] == "kb_search"
    assert seen["emit_events"] is False and seen["step_id"] == "s1-1"
    assert seen["paper_id"] == "p1" and seen["query"] == "q" and seen["top_k"] == 10
    call = q.events("tool_call")[0]
    assert call["decision"] == "model" and call["call_id"] == "c1"
    assert call["args"]["aspect"] == "面A" and call["agent"] == "reader"
    res = q.events("tool_result")[0]
    assert res["ok"] is True and res["refs"] == ["c0", "c1", "c2"]
    assert out["branch_stats"][0]["step_id"] == "s1-1" and len(out["raw_hits"]) == 3


def test_retrieve_task_top_k_clamp_default_and_bm25_fallback(monkeypatch):
    tops = []

    def fake_call_tool(agent, name, config, **kw):
        tops.append(kw["top_k"])
        return {"ok": False, "error": "RuntimeError: boom"}

    monkeypatch.setattr(executor_mod, "call_tool", fake_call_tool)
    monkeypatch.setattr(executor_mod.indexing, "fts_search",
                        lambda pids, q, top_k=5: _search(top_k)["hits"])
    q, config = _cfg()
    out = executor_mod.retrieve_task_node({"step": _step(top_k=50), "retries": 2, "agent": "reader"},
                                          config)
    assert tops == [30]                                  # 模型给 50 → 钳到 30
    assert "retrieval_degraded:bm25_only" in out["guardrails"]
    assert out["failures"][0]["kind"] == "tool_failure" and "hybrid_search:" in out["failures"][0]["detail"]
    assert q.events("tool_result")[0]["degraded"] == "bm25_only" and q.events("tool_result")[0]["ok"] is True
    out2 = executor_mod.retrieve_task_node({"step": _step(decision="rule"), "retries": 2,
                                            "agent": "reader"}, config)
    assert tops[-1] == 22 and out2["raw_hits"][0]["query"] == "q"     # 规则步骤：10 + retries*6
    plain = q.events("tool_call")[-1]
    assert plain["decision"] == "rule" and "call_id" not in plain and "aspect" not in plain["args"]


def test_react_refine_loop_appends_calls_with_seeded_fusion(monkeypatch):
    q, config = _cfg()
    stub = _ChatStub(
        _res([_tc("c9", "kb_search", {"paper_id": "p1", "query": "换词", "aspect": "面A"})],
             text="面A 零命中，换查询词"),
        _res(text="证据充分"))
    monkeypatch.setattr(llm_client, "chat", stub)
    invokes = []

    def fake_invoke(sub_input, cfg):
        invokes.append(sub_input)
        new_hits = [{"paper_id": "p1", "query": "换词", "aspect": "面A", "text": "x", "chunk_id": "n1"}]
        new_stat = [{"paper_id": "p1", "query": "换词", "aspect": "面A", "hits": 1, "channels": ["bm25"],
                     "bm25": 1, "dense": 0, "step_id": "s1r2-1"}]
        return {"raw_hits": list(sub_input["raw_hits"]) + new_hits,
                "branch_stats": list(sub_input["branch_stats"]) + new_stat,
                "evidence": [{"chunk_id": "e1"}, {"chunk_id": "n1"}],
                "trace": [], "guardrails": [], "failures": []}

    acc = {"evidence": [{"chunk_id": "e1"}],
           "branch_stats": [{"paper_id": "p1", "query": "q", "aspect": "面A", "hits": 0,
                             "step_id": "s1-1"}],
           "trace": [], "guardrails": [], "failures": [],
           "raw_hits": [{"paper_id": "p1", "query": "q", "aspect": "面A", "text": "y"}]}
    base = {"question": "问题？", "retries": 0, "agent": "reader",
            "plan": {"steps": [], "mode": "single", "source": "model", "round": 1, "extra_calls": []}}
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
                {"role": "assistant", "content": "",
                 "tool_calls": [_tc("c1", "kb_search", {"paper_id": "p1", "query": "q", "aspect": "面A"})]}]
    obs, note = react.kb_observations([{"step_id": "s1-1", "call_id": "c1"}],
                                      acc["branch_stats"], acc["raw_hits"])
    executor_mod.react_refine_loop(base=base, cfg={}, config=config, acc=acc, messages=messages,
                                    observations=obs, note=note, paper_ids=["p1"],
                                    invoke=fake_invoke)
    # 复盘请求：观察接在 assistant(tool_calls) 之后，再接复盘指令
    req = stub.calls[0]["messages"]
    assert [m["role"] for m in req] == ["system", "user", "assistant", "tool", "user"]
    assert req[3]["tool_call_id"] == "c1" and json.loads(req[3]["content"])["hits"] == 0
    # 复盘指令：默认收手，判断依据是片段而非命中数，不重复调用已失败的工具
    refine = req[4]["content"]
    assert "默认证据已经够用" in refine and "不代表相关" in refine and "被限流的工具" in refine
    # 追加轮：plan 事件 source=react；子图带着前一轮命中作种子再跑，只累加新增
    evt = q.events("plan")[-1]
    assert evt["source"] == "react" and evt["round"] == 2
    assert evt["thought"].startswith("面A 零命中") and evt["steps"][0]["step_id"] == "s1r2-1"
    assert len(invokes) == 1 and invokes[0]["raw_hits"] == acc["raw_hits"][:1]
    assert invokes[0]["plan"]["steps"][0]["query"] == "换词" and invokes[0]["agent"] == "reader"
    assert len(acc["branch_stats"]) == 2 and len(acc["raw_hits"]) == 2
    assert [e["chunk_id"] for e in acc["evidence"]] == ["e1", "n1"]
    # 第二次复盘：模型判定证据充分 → 收手
    assert "react_refine:2" in acc["guardrails"] and "react_refine_stop:3" in acc["guardrails"]
    assert len(stub.calls) == 2 and len(invokes) == 1
    assert [m["role"] for m in stub.calls[1]["messages"]][-3:] == ["assistant", "tool", "user"]
    assert stub.calls[1]["messages"][-2]["tool_call_id"] == "c9"
    # 旧观察不得重复拼接：c1 的 tool 消息在整个对话里只出现一次（重复出现 = 与最新
    # assistant.tool_calls 对不上，严格端点会 400）
    tool_msgs = [m for m in stub.calls[1]["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["c1", "c9"]


def test_react_refine_auto_skips_when_evidence_is_strong(monkeypatch):
    monkeypatch.setenv("SCHOLAR_REACT_REFINE", "auto")
    stub = _ChatStub()
    monkeypatch.setattr(llm_client, "chat", stub)
    acc = {"evidence": [{"chunk_id": f"e{i}"} for i in range(8)],
           "branch_stats": [{"hits": 3}, {"hits": 5}], "trace": [], "guardrails": [],
           "failures": [], "raw_hits": []}
    q, config = _cfg()
    executor_mod.react_refine_loop(
        base={"question": "q", "plan": {"mode": "single"}, "retries": 0, "agent": "reader"},
        cfg={}, config=config, acc=acc, messages=[], observations=[], note="", paper_ids=["p1"],
        invoke=lambda *a: pytest.fail("证据充足时不应再执行子图"))
    assert stub.calls == [] and q.events("plan") == [] and acc["guardrails"] == []


def test_run_extra_calls_external_uses_short_timeout_without_retry(monkeypatch):
    seen = []

    def fake_call_tool(agent, name, config, **kw):
        seen.append((name, kw))
        if name == "arxiv_search":
            # 外层 ok=True 但内层 ok=False（断网且无缓存）：必须按失败处理
            return {"ok": True, "elapsed_ms": 12, "data": {
                "ok": False, "entries": [], "source": "none", "error": "ReadTimeout"},
                "trace_card": {"node": "tool", "title": "t", "summary": "s", "payload": {}}}
        return {"ok": True, "elapsed_ms": 3, "data": {"id": kw["paper_id"], "title": "T"},
                "trace_card": {"node": "tool", "title": "t", "summary": "s", "payload": {}}}

    monkeypatch.setattr(executor_mod, "call_tool", fake_call_tool)
    q, config = _cfg()
    calls = [{"call_id": "c1", "name": "arxiv_search", "args": {"query": "attention"}},
             {"call_id": "c2", "name": "get_meta", "args": {"paper_id": "p1"}}]
    out = executor_mod.run_extra_calls("reader", calls, config, round_no=1)
    (arxiv_name, arxiv_kw), (meta_name, meta_kw) = seen
    # 外部 API：问答路径里短超时、不自动重试（重试与否交给模型在复盘轮判断）
    assert arxiv_name == "arxiv_search" and arxiv_kw["timeout"] == react.EXTERNAL_TIMEOUT_S["arxiv_search"]
    assert arxiv_kw["retries"] == 0
    assert meta_name == "get_meta" and "timeout" not in meta_kw and meta_kw["retries"] is None
    assert out["failed"] is True
    assert [(r["tool"], r["external"], r["ok"]) for r in out["tool_results"]] == [
        ("arxiv_search", True, False), ("get_meta", False, True)]
    res = q.events("tool_result")
    assert res[0]["ok"] is False and "ReadTimeout" in res[0]["error"] and res[1]["ok"] is True
    assert json.loads(out["observations"][0]["content"])["ok"] is False


def test_react_refine_tool_only_round_and_time_budget(monkeypatch):
    monkeypatch.setenv("SCHOLAR_REACT_REFINE", "auto")
    stub = _ChatStub(_res([_tc("c5", "get_meta", {"paper_id": "p1"})], text="再取一次元数据"),
                     _res(text="证据充分"))
    monkeypatch.setattr(llm_client, "chat", stub)
    monkeypatch.setattr(executor_mod, "call_tool", lambda *a, **k: {
        "ok": True, "elapsed_ms": 1, "data": {"id": "p1", "title": "T"},
        "trace_card": {"node": "tool", "title": "t", "summary": "s", "payload": {}}})
    acc = {"evidence": [{"chunk_id": "e1"}], "branch_stats": [{"hits": 5}], "trace": [],
           "guardrails": [], "failures": [], "raw_hits": []}
    base = {"question": "q", "plan": {"mode": "single"}, "retries": 0, "agent": "reader"}
    q, config = _cfg()
    executor_mod.react_refine_loop(
        base=base, cfg={}, config=config, acc=acc, messages=[], observations=[], note="",
        paper_ids=["p1"], invoke=lambda *a: pytest.fail("只调用工具的复盘轮不应执行子图"),
        tool_failed=True)
    # auto：有工具调用失败 → 复盘；模型只追加了工具调用（无检索步骤）→ 不发空 plan 事件
    assert len(stub.calls) == 2 and q.events("plan") == []
    assert [t["tool"] for t in acc["tool_results"]] == ["get_meta"]
    assert "react_refine:2" in acc["guardrails"] and "react_refine_stop:3" in acc["guardrails"]
    # 时间预算用尽：不再复盘
    stub2 = _ChatStub()
    monkeypatch.setattr(llm_client, "chat", stub2)
    acc2 = {"evidence": [], "branch_stats": [], "trace": [], "guardrails": [], "failures": [],
            "raw_hits": []}
    executor_mod.react_refine_loop(
        base=base, cfg={}, config=config, acc=acc2, messages=[], observations=[], note="",
        paper_ids=["p1"], invoke=lambda *a: pytest.fail("预算用尽后不应执行子图"),
        tool_failed=True, t0=time.monotonic() - react.time_budget_s() - 1)
    assert stub2.calls == [] and "react_budget_exhausted" in acc2["guardrails"]


def test_plan_step_title_shows_model_query():
    from app.agents.nodes import _plan_step

    model = _plan_step({"step_id": "s1-1", "aspect": "面A", "query": "模型写的查询", "decision": "model"})
    assert model["title"] == "模型写的查询" and model["aspect"] == "面A"   # 标题露出模型选的查询词
    same = _plan_step({"step_id": "s1-2", "aspect": "面A", "query": "面A", "decision": "model"})
    assert same["title"] == "面A"
    rule = _plan_step({"step_id": "s1-3", "aspect": "面B", "query": "面B"})
    assert rule["title"] == "面B" and set(rule) == {"step_id", "title", "aspect", "paper_id", "query"}


def test_executor_wrapper_runs_extra_tools_and_react(monkeypatch):
    q, config = _cfg()
    stub = _ChatStub(_res(text="证据充分"))
    monkeypatch.setattr(llm_client, "chat", stub)

    def fake_call_tool(agent, name, config, **kw):
        assert agent == "reader" and name == "get_meta" and kw["emit_events"] is False
        return {"ok": True, "elapsed_ms": 3,
                "data": {"id": kw["paper_id"], "title": "Attention", "arxiv_id": "1706.03762",
                         "page_count": 15},
                "trace_card": {"node": "tool", "title": "工具·get_meta", "summary": "ok",
                               "payload": {}}}

    monkeypatch.setattr(executor_mod, "call_tool", fake_call_tool)
    seen = []

    class _App:
        def invoke(self, sub_input, cfg):
            seen.append(sub_input)
            hits = [{"paper_id": "p1", "query": "q", "aspect": "面A", "text": "t", "chunk_id": "c1"}]
            stat = [{"paper_id": "p1", "query": "q", "aspect": "面A", "hits": 1, "channels": ["bm25"],
                     "bm25": 1, "dense": 0, "step_id": "s1-1"}]
            return {"raw_hits": hits, "branch_stats": stat, "evidence": [{"chunk_id": "c1"}],
                    "trace": [], "guardrails": [], "failures": []}

    monkeypatch.setattr(agents_graph, "_executor_app", _App())
    plan = {"steps": [_step()], "mode": "single", "source": "model", "round": 1, "searched": True,
            "extra_calls": [{"call_id": "c8", "name": "get_meta", "args": {"paper_id": "p1"}}]}
    state = {"question": "q？", "paper_ids": ["p1"], "retries": 0, "agent": "reader", "plan": plan,
             "react": {"messages": [
                 {"role": "user", "content": "u"},
                 {"role": "assistant", "content": "",
                  "tool_calls": [_tc("c8", "get_meta", {"paper_id": "p1"}),
                                 _tc("c1", "kb_search", {"paper_id": "p1", "query": "q", "aspect": "面A"})]}],
                 "observations": []}}
    out = agents_graph.executor_node(state, config)
    # 计划外工具：独立工具行 + 结果入 tool_results
    tc = next(c for c in q.events("tool_call") if c["tool"] == "get_meta")
    assert tc["step_id"] == "r1-get_meta-1" and tc["decision"] == "model" and tc["call_id"] == "c8"
    assert q.events("tool_result")[0]["ok"] is True
    assert out["tool_results"][0]["ok"] is True and out["tool_results"][0]["external"] is False
    assert out["react"] is None
    assert set(out) == {"evidence", "branch_stats", "trace", "guardrails", "failures",
                        "tool_results", "react"}
    assert len(seen) == 1 and seen[0]["agent"] == "reader" and seen[0]["plan"] is plan
    # 复盘：get_meta 与 kb_search 两个调用都有 tool 回复；模型判定充分 → 收手
    req = stub.calls[0]["messages"]
    assert [m["role"] for m in req] == ["user", "assistant", "tool", "tool", "user"]
    assert {m["tool_call_id"] for m in req[2:4]} == {"c8", "c1"}
    assert "react_refine_stop:2" in out["guardrails"]
    assert q.events("tool_call") and len(seen) == 1


def test_executor_wrapper_aux_only_plan_gets_a_reflect_in_auto(monkeypatch):
    """顺序规划（第一轮只调了辅助工具、没发起检索）：auto 模式也给一次复盘机会。"""
    monkeypatch.setenv("SCHOLAR_REACT_REFINE", "auto")
    stub = _ChatStub(_res([_tc("c2", "arxiv_search", {"query": "flash attention"})], text="拿到标题了，现在检索 arXiv"),
                     _res(text="证据充分"))
    monkeypatch.setattr(llm_client, "chat", stub)
    monkeypatch.setattr(react, "external_enabled", lambda: True)
    seen = []

    def fake_call_tool(agent, name, config, **kw):
        seen.append((name, kw.get("timeout"), kw.get("retries")))
        data = ({"id": "p1", "title": "T"} if name == "get_meta"
                else {"ok": True, "source": "live",
                      "entries": [{"title": "N", "published": "2026-01-01", "arxiv_id": "x"}]})
        return {"ok": True, "elapsed_ms": 2, "data": data,
                "trace_card": {"node": "tool", "title": "t", "summary": "s", "payload": {}}}

    monkeypatch.setattr(executor_mod, "call_tool", fake_call_tool)

    class _App:
        def invoke(self, sub_input, cfg):
            seen.append(("invoke", len(sub_input["plan"]["steps"])))
            return {"raw_hits": [], "branch_stats": [], "evidence": [], "trace": [],
                    "guardrails": [], "failures": []}

    monkeypatch.setattr(agents_graph, "_executor_app", _App())
    plan = {"steps": [_step(decision="rule")], "mode": "single", "source": "model", "round": 1,
            "searched": False,
            "extra_calls": [{"call_id": "c1", "name": "get_meta", "args": {"paper_id": "p1"}}]}
    state = {"question": "q", "paper_ids": ["p1"], "retries": 0, "agent": "reader", "plan": plan,
             "react": {"messages": [
                 {"role": "user", "content": "u"},
                 {"role": "assistant", "content": "",
                  "tool_calls": [_tc("c1", "get_meta", {"paper_id": "p1"})]}],
                 "observations": []}}
    q, config = _cfg()
    out = agents_graph.executor_node(state, config)
    # 证据充足但模型没发起检索 → 仍复盘；模型接着调了 arXiv（短超时、不自动重试）
    assert [s[0] for s in seen] == ["get_meta", "invoke", "arxiv_search"]
    assert seen[2] == ("arxiv_search", react.EXTERNAL_TIMEOUT_S["arxiv_search"], 0)
    assert "react_refine:2" in out["guardrails"] and "react_refine_stop:3" in out["guardrails"]
    assert [t["tool"] for t in out["tool_results"]] == ["get_meta", "arxiv_search"]
    assert q.events("plan") == []            # 复盘轮只有工具调用，没有检索步骤


def test_executor_wrapper_rule_plan_keeps_original_shape(monkeypatch):
    """规则/legacy 计划走原路径：返回键集合不变，不调 LLM、不执行任何模型工具。"""
    stub = _ChatStub()
    monkeypatch.setattr(llm_client, "chat", stub)
    seen = []

    class _App:
        def invoke(self, sub_input, cfg):
            seen.append(sub_input)
            return {"raw_hits": [{"paper_id": "p1"}], "branch_stats": [{"hits": 1}],
                    "evidence": [{"chunk_id": "e1"}], "trace": [{"node": "executor_fuse"}],
                    "guardrails": [], "failures": []}

    monkeypatch.setattr(agents_graph, "_executor_app", _App())
    plan = {"steps": [_step(decision="rule")], "mode": "single"}
    q, config = _cfg()
    out = agents_graph.executor_node({"question": "q", "paper_ids": ["p1"], "retries": 0,
                                      "agent": "reader", "plan": plan}, config)
    assert set(out) == {"evidence", "branch_stats", "trace", "guardrails", "failures"}
    assert stub.calls == [] and q.events("tool_call") == [] and q.events("plan") == []
    # P2/P8：思考档位 + paper_ids 现随 base 透传进子图（fuse 重排路由/跳过分档需要），
    # 返回键集合仍原样（不回传这些）——子图输入多出的是「只读上下文」而非新的累积键。
    assert set(seen[0]) == {"question", "plan", "retries", "agent",
                            "thinking", "thinking_effort", "paper_ids"}


# ---- 外部工具结果 → 回答提示词 ----

def test_build_qa_messages_tool_block_is_opt_in():
    hits = [{"text": "证据", "page": 0, "section_path": "", "chunk_id": "c1", "paper_id": "p1"}]
    plain = build_qa_messages("q", hits)
    assert build_qa_messages("q", hits, tool_block="") == plain       # 缺省：消息与旧版一致
    with_block = build_qa_messages("q", hits, tool_block="- [arXiv 检索「x」] Some Paper")
    assert with_block[0]["content"].startswith(plain[0]["content"])   # 只在原 system 之后追加例外
    assert "外部工具补充资料" in with_block[0]["content"] and "不能为其标注 [E编号]" in with_block[0]["content"]
    assert "<tool_notes>\n- [arXiv 检索「x」] Some Paper\n</tool_notes>" in with_block[1]["content"]
