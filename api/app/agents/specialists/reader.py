"""Reader Agent 入口（R6 自 specialists.py 逐字迁出）：入口卡 + 范围 Guardrail。"""
from __future__ import annotations

from ..state import AgentState, trace_card

FROM_ROUTER = "router"


def _handoff(to: str, note: str) -> dict:
    """交接卡（协作链可视化；与 reader_entry 内原实现逐字一致）。"""
    return {"to": to, "note": note}


def reader_entry_node(state: AgentState, config=None) -> dict:
    """Reader Agent 入口：范围锁定 Guardrail——强制指定时仅保留首篇选中论文。"""
    agent = state.get("agent", "reader")
    paper_ids = state.get("paper_ids", [])
    forced = state.get("forced_agent", "") not in ("", "auto")
    guardrails: list[str] = []
    updates: dict = {"trace": [], "handoffs": []}

    if forced and len(paper_ids) > 1:
        locked = paper_ids[:1]
        updates["paper_ids"] = locked
        guardrails.append("reader_scope_locked")
        card = trace_card("reader_entry", "Reader Agent 接手",
                          f"范围锁定 · {len(paper_ids)} 篇选中 → 仅精读第 1 篇",
                          {"agent": agent, "locked_paper": locked[0], "scope_lock": True})
        updates["handoffs"].append(
            _handoff("reader", f"强制指定 Reader · 范围锁定为 {locked[0]}"))
    else:
        card = trace_card("reader_entry", "Reader Agent 接手",
                          f"单篇精读 · {len(paper_ids)} 篇在册",
                          {"agent": agent, "scope_lock": False})
        note = ("降级执行 · 单篇精读" if forced else "自动路由 → 单篇精读")
        updates["handoffs"].append(_handoff("reader", note))

    from ..nodes import _emit
    _emit(config, card)
    updates["trace"].append(card)
    updates["guardrails"] = guardrails
    return updates
