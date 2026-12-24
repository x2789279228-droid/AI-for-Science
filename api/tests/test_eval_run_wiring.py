"""F5 · eval_run 跑批标记的端到端接线（0 次 LLM）：ChatBody 默认 false → 路由透传
runner → graph state → responder → seal_artifact → persist_claims 跳过 claims（artifacts 照写）。"""
from __future__ import annotations

import json
import queue as queue_mod
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.nodes.responder import responder_node
from app.services.chat import ChatBody

HITS = [{"chunk_id": "c1", "paper_id": "p1", "page": 0, "section_path": "Results",
         "text": "BERT base has 110M parameters.", "score": 0.9, "bbox": [],
         "block_ids": []}]


def test_chatbody_eval_run_default_false():
    assert ChatBody(question="q").eval_run is False
    assert ChatBody(question="q", eval_run=True).eval_run is True


def test_chat_route_passes_eval_run_to_runner(monkeypatch):
    from app.api_routes import chat_routes as CR

    captured: dict = {}

    monkeypatch.setattr(CR, "prepare_chat",
                        lambda b: (queue_mod.Queue(), "th1", "conv1", "q", ["p1"], 1,
                                   "ck", None))
    monkeypatch.setattr(CR.sse_mod, "spawn_chat",
                        lambda target, args=(), kwargs=None: captured.update(kwargs or {})
                        or True)
    monkeypatch.setattr(CR.sse_mod, "sse_response", lambda q, **k: "STREAM")
    assert CR.chat(CR.ChatBody(question="q", paper_ids=["p1"], eval_run=True)) == "STREAM"
    assert captured.get("eval_run") is True
    captured.clear()
    CR.chat(CR.ChatBody(question="q", paper_ids=["p1"]))
    assert captured.get("eval_run") is False


def test_runner_invokes_graph_with_eval_run(monkeypatch):
    from app.agents import runner

    seen: dict = {}

    class _FakeGraph:
        def invoke(self, inp, config=None):
            seen.update(inp)
            return {"answer": "a", "claims": [], "mode": "generative",
                    "guardrails": [], "trace": []}

    monkeypatch.setattr(runner, "get_graph", lambda: _FakeGraph())
    monkeypatch.setattr(runner, "_flush_checkpoints", lambda timeout=5.0: None)
    monkeypatch.setattr(runner, "_push_success", lambda *a, **k: None)
    monkeypatch.setattr(runner, "_save_trace", lambda *a, **k: None)
    monkeypatch.setattr(runner, "_spawn_memory_extraction", lambda *a, **k: None)
    from app import threads_store
    monkeypatch.setattr(threads_store, "start_thread", lambda *a, **k: None)
    monkeypatch.setattr(threads_store, "finish_thread", lambda *a, **k: None)
    monkeypatch.setattr(threads_store, "next_turn", lambda *a, **k: 1)
    monkeypatch.setattr(threads_store, "make_thread_id", lambda c, t: f"{c}#{t}")
    monkeypatch.setattr(runner.cancel_mod, "pop", lambda *a, **k: None)
    q: queue_mod.Queue = queue_mod.Queue()
    runner.run_stream("q", ["p1"], q, eval_run=True)
    assert seen.get("eval_run") is True
    seen.clear()
    runner.run_stream("q", ["p1"], q)
    assert seen.get("eval_run") is False


def test_responder_passes_eval_run_to_seal(monkeypatch):
    from app import config as cfg
    from app.agents.nodes import responder as resp_mod
    from app.llm import client as llm_client

    seen: dict = {}

    def fake_chat(messages, **kwargs):
        if kwargs.get("json_mode"):
            return {"text": json.dumps({"claims": [
                {"text": "BERT base has 110M parameters", "evidence_ids": [1],
                 "quote": "110M"}]}), "model": "stub"}
        return {"text": "BERT base has 110M parameters [E1].", "model": "stub"}

    monkeypatch.setattr(llm_client, "available", lambda force=False: True)
    monkeypatch.setattr(llm_client, "stream_chat",
                        lambda msgs, **kw: iter(["BERT base has 110M parameters [E1]."]))
    monkeypatch.setattr(llm_client, "chat", fake_chat)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))

    real_seal = resp_mod.verification_bus.seal_artifact

    def spy_seal(*args, **kwargs):
        seen.update(kwargs)
        return real_seal(*args, **kwargs)

    monkeypatch.setattr(resp_mod.verification_bus, "seal_artifact", spy_seal)
    monkeypatch.setattr(cfg.settings, "verification_manifest", True)

    state = {"question": "BERT base 的参数量？", "intent": {"type": "qa_single",
                                                            "language": "zh"},
             "agent": "reader", "doc_mode": "paper", "paper_ids": ["p1"],
             "plan": {"mode": "single", "steps": []}, "evidence": HITS,
             "retries": 0, "use_memory": False, "eval_run": True}
    responder_node(state)
    assert seen.get("eval_run") is True
    seen.clear()
    state2 = dict(state)
    state2.pop("eval_run")
    responder_node(state2)
    assert seen.get("eval_run") is False
