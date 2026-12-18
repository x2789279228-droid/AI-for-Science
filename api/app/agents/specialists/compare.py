"""Compare Agent（R6 自 specialists.py 逐字迁出）：入口卡 + align 维度对齐。"""
from __future__ import annotations

from ...rag.answering import COMPARE_REFUSAL, COMPARE_REFUSAL_GENERAL
from ..state import AgentState, trace_card
from ..tools import call_tool

FROM_ROUTER = "router"


def _handoff(to: str, note: str) -> dict:
    """交接卡（协作链可视化；与 reader_entry 内原实现逐字一致）。"""
    return {"to": to, "note": note}


def compare_entry_node(state: AgentState, config=None) -> dict:
    """Compare Agent 入口：单篇拒绝 Guardrail——不足 2 篇时不冒充对比，拒绝并转介。"""
    paper_ids = state.get("paper_ids", [])
    refusal = (COMPARE_REFUSAL_GENERAL if state.get("doc_mode") == "general"
               else COMPARE_REFUSAL)
    card: dict
    if len(paper_ids) < 2:
        card = trace_card("compare_entry", "Compare Agent · 拒绝",
                          f"范围校验 · 仅 {len(paper_ids)} 篇 → 拒绝对比并转介 Reader",
                          {"agent": "compare", "refused": True, "paper_count": len(paper_ids)})
        from ..nodes import _emit
        _emit(config, card)
        return {"mode": "refusal", "answer": refusal.format(n=len(paper_ids)),
                "claims": [],
                "handoffs": [_handoff("compare", f"仅 {len(paper_ids)} 篇 → 拒绝并建议转 Reader")],
                "guardrails": ["compare_scope_refusal"],
                "trace": [card]}
    card = trace_card("compare_entry", "Compare Agent 接手",
                      f"跨文对比 · {len(paper_ids)} 篇 × 全部检索面",
                      {"agent": "compare", "paper_count": len(paper_ids)})
    from ..nodes import _emit
    _emit(config, card)
    return {"handoffs": [_handoff("compare", f"跨文对比 · {len(paper_ids)} 篇")],
            "trace": [card]}


def align_node(state: AgentState, config=None) -> dict:
    """Compare 专属：证据池 → 维度对齐对比表（compare_table），并下发 artifact 事件。"""
    from ..nodes import _emit, _emit_event
    evidence = state.get("evidence", [])
    paper_ids = list(dict.fromkeys(
        s.get("paper_id", "") for s in state.get("plan", {}).get("steps", [])))
    guardrails: list[str] = []
    failures: list[dict] = []

    titles: dict[str, str] = {}
    for i, pid in enumerate(paper_ids, 1):
        res = call_tool("compare", "get_meta", config,
                        step_id=f"align-meta-{i}", paper_id=pid)
        if res["ok"]:
            titles[pid] = res["data"].get("title", pid)
        else:
            guardrails.append(f"tool_failure:get_meta:{pid[:8]}")
            failures.append(res["failure"])
        if res.get("trace_card"):
            _emit(config, res["trace_card"])

    table: dict = {"papers": paper_ids, "rows": []}
    if evidence:
        res = call_tool("compare", "align_dimension", config,
                        step_id="align-dim", evidence=evidence, paper_ids=paper_ids)
        if res["ok"]:
            table = res["data"]
        else:
            guardrails.append("tool_failure:align_dimension")
            failures.append(res["failure"])
        if res.get("trace_card"):
            _emit(config, res["trace_card"])
    table["titles"] = titles

    found_cells = sum(1 for r in table["rows"] for c in r["cells"] if c.get("found"))
    total_cells = max(1, len(table["rows"]) * max(1, len(paper_ids)))
    # 覆盖 guardrail（P0 修订）：命中率 <50% 从"只进 trace 卡"升级为显式告警——
    # 缺额过半的对比表继续走合成会放大脑补风险
    if table["rows"] and found_cells / total_cells < 0.5:
        guardrails.append(f"compare_coverage_low:{found_cells}/{total_cells}")
    card = trace_card("align", "维度对齐",
                      f"{len(table['rows'])} 维 × {len(paper_ids)} 篇 · 命中 {found_cells}/{total_cells} 格",
                      {"rows": len(table["rows"]), "found": found_cells, "total": total_cells})
    _emit(config, card)
    _emit_event(config, "artifact", {"kind": "compare_table", "table": table})
    return {"compare_table": table, "trace": [card],
            "guardrails": guardrails, "failures": failures}


# ---------------- Graph Agent ----------------
