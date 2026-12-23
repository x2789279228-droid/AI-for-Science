"""V4 轨迹评测事件单测：failure / recover 协议事件（超集新增 kind）。

覆盖：
- recover_node 三种 pending_failure 分类 → recover 事件（kind/strategy/route 对账）；
- 失败产生点（verifier/responder 的 helper 路径）→ failure 事件；
- 无 queue（config=None）时静默——事件发射不得阻塞无队列路径。
"""
from __future__ import annotations

import queue
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.events import emit_failure, emit_recover
from app.agents.nodes.recover import recover_node


def _config() -> tuple[dict, queue.Queue]:
    q: queue.Queue = queue.Queue()
    return {"configurable": {"queue": q}}, q


def _drain(q: queue.Queue) -> list[tuple[str, dict]]:
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def test_recover_events_per_strategy():
    """三种失败分类各产生一条 recover 事件，kind/strategy/route 与路由决策一致。"""
    cases = [
        ({"kind": "insufficient_evidence", "missing": ["a"]},
         "insufficient_evidence", "re_retrieve", "executor"),
        ({"kind": "tool_failure", "detail": "x"}, "tool_failure", "degrade", "responder"),
        ({"kind": "format_invalid", "invalid_eids": ["E9"]},
         "format_invalid", "regen", "responder"),
    ]
    for pend, kind, strategy, route in cases:
        cfg, q = _config()
        state = {"pending_failure": pend, "recover_count": 0, "retries": 0,
                 "regen_count": 0, "plan": {"steps": [], "mode": "single"},
                 "paper_ids": ["p1"], "question": "q", "evidence": []}
        recover_node(state, cfg)  # type: ignore[arg-type]
        evts = [(k, d) for k, d in _drain(q) if k == "recover"]
        assert len(evts) == 1, f"{kind} 应恰发 1 条 recover 事件"
        _, d = evts[0]
        assert d["kind"] == kind
        assert d["strategy"] == strategy
        assert d["route"] == route
        assert d["count"] == 1


def test_recover_unknown_kind_is_noop_route():
    cfg, q = _config()
    state = {"pending_failure": {}, "recover_count": 0, "plan": {"steps": []},
             "paper_ids": [], "question": "q"}
    recover_node(state, cfg)  # type: ignore[arg-type]
    evts = [(k, d) for k, d in _drain(q) if k == "recover"]
    assert evts and evts[0][1]["strategy"] == "noop"


def test_emit_failure_and_recover_no_queue():
    """无队列不抛（事件发射是尽力而为，不得阻塞主管线）。"""
    emit_failure(None, kind="retrieval_miss", detail="x", missing=["a"])
    emit_recover(None, count=1, kind="tool_failure", strategy="degrade", route="responder")


def test_emit_failure_shapes():
    cfg, q = _config()
    emit_failure(cfg, kind="format_invalid", detail="bad citations",
                 invalid_eids=["E9"])
    kind, d = _drain(q)[0]
    assert kind == "failure"
    assert d == {"kind": "format_invalid", "detail": "bad citations",
                 "invalid_eids": ["E9"]}
