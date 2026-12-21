"""节点共享小件（R5）：plan 步骤投影与执行链审计路径。"""
from __future__ import annotations


def _plan_step(s: dict) -> dict:
    """plan 事件的步骤投影（前端时间线渲染所需最小字段）。

    模型规划的步骤（decision=model）标题取它写的查询词：模型常把同一检索面拆成多个
    具体查询，标题若仍取检索面会全部同名，面板上看不出模型到底选了什么。aspect 原样
    保留——它还是下游分组 / 覆盖校验 / 回答组织的检索面标签。规则步骤的投影不变。"""
    aspect, query = s.get("aspect", ""), s.get("query", "")
    by_model = s.get("decision") == "model" and query and query != aspect
    return {"step_id": s.get("step_id", ""), "title": query if by_model else (aspect or query),
            "aspect": aspect, "paper_id": s.get("paper_id", ""),
            "query": query}


def graph_path(trace: list[dict]) -> str:
    return ">".join(dict.fromkeys(c.get("node", "?") for c in trace))
