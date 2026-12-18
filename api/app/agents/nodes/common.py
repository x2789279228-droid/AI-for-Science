"""节点共享小件（R5）：plan 步骤投影与执行链审计路径。"""
from __future__ import annotations


def _plan_step(s: dict) -> dict:
    """plan 事件的步骤投影（前端时间线渲染所需最小字段）。"""
    return {"step_id": s.get("step_id", ""), "title": s.get("aspect") or s.get("query", ""),
            "aspect": s.get("aspect", ""), "paper_id": s.get("paper_id", ""),
            "query": s.get("query", "")}


def graph_path(trace: list[dict]) -> str:
    return ">".join(dict.fromkeys(c.get("node", "?") for c in trace))
