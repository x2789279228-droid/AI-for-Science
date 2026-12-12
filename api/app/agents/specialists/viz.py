"""Viz Agent（R6 自 specialists.py 逐字迁出）：入口 Guardrail + viz_extract 表格清单。"""
from __future__ import annotations

from ..state import AgentState, trace_card
from ..tools import call_tool

FROM_ROUTER = "router"


def _handoff(to: str, note: str) -> dict:
    """交接卡（协作链可视化；与 reader_entry 内原实现逐字一致）。"""
    return {"to": to, "note": note}



VIZ_NO_TABLE = (
    "【Viz Agent · 数据校验】所选论文的解析结果中**没有可图表化的表格数据**，我拒绝凭空出图。\n\n"
    "建议：\n"
    "- 上传/选择含实验结果表的论文（解析后表格会出现在 Document IR 的 tables 中）；\n"
    "- 或改用 **Reader Agent** 就论文文字内容提问。\n"
    "> 我只把真实表格变成图表，不做数据脑补。"
)

VIZ_NO_TABLE_GENERAL = (
    "【Viz Agent · 数据校验】所选文档的解析结果中**没有可图表化的表格数据**，我拒绝凭空出图。\n\n"
    "建议：\n"
    "- 上传/选择含数据表格的文档（解析后表格会出现在 Document IR 的 tables 中）；\n"
    "- 或改用 **Reader Agent** 就文档文字内容提问。\n"
    "> 我只把真实表格变成图表，不做数据脑补。"
)

def viz_entry_node(state: AgentState, config=None) -> dict:
    """Viz Agent 入口：校验有已解析论文可选，否则拒绝（不冒充出图）。"""
    paper_ids = state.get("paper_ids", [])
    no_table = (VIZ_NO_TABLE_GENERAL if state.get("doc_mode") == "general"
                else VIZ_NO_TABLE)
    if not paper_ids:
        card = trace_card("viz_entry", "Viz Agent · 拒绝",
                          "未选择论文 → 拒绝出图", {"agent": "viz", "refused": True})
        from ..nodes import _emit
        _emit(config, card)
        return {"mode": "refusal",
                "answer": no_table,
                "handoffs": [_handoff("viz", "无选中论文 → 拒绝")],
                "guardrails": ["viz_scope_refusal"], "trace": [card]}
    card = trace_card("viz_entry", "Viz Agent 接手",
                      f"数据出图 · {len(paper_ids)} 篇 · 只走真实表格（声明式 spec，无代码执行）",
                      {"agent": "viz", "paper_count": len(paper_ids)})
    from ..nodes import _emit
    _emit(config, card)
    return {"handoffs": [_handoff("viz", f"出图请求 · {len(paper_ids)} 篇")],
            "trace": [card]}


def viz_extract_node(state: AgentState, config=None) -> dict:
    """Viz 专属（不走全文检索管线）：抽表 → chart_spec（白名单变换）→ artifact。

    无表/表不可图表化 → refusal（responder 透传）；默认取第一张可出图表格，
    数值列自动探测（从第 2 列起找首个全数值列）。
    """
    from ..nodes import _emit, _emit_event
    paper_ids = state.get("paper_ids", [])
    all_tables: list[dict] = []
    failures: list[dict] = []
    for i, pid in enumerate(paper_ids, 1):
        res = call_tool("viz", "extract_table", config, step_id=f"viz-table-{i}", paper_id=pid)
        if res.get("trace_card"):
            _emit(config, res["trace_card"])
        if res["ok"]:
            for t in res["data"].get("tables", []):
                # 溯源跟抽取它的那篇论文走（工具只把 paper_id 放在返回值顶层，表本身不带）
                t.setdefault("paper_id", pid)
                all_tables.append(t)
        else:
            failures.append(res["failure"])
        if res["ok"] and not res["data"].get("parsed", True):
            failures.append({"node": "viz_extract", "kind": "tool_failure",
                             "detail": f"paper {pid} 未解析"})

    if not all_tables:
        card = trace_card("viz_extract", "表格抽取", "0 张表 → 拒绝出图", {"tables": 0})
        _emit(config, card)
        return {"mode": "refusal",
                "answer": VIZ_NO_TABLE_GENERAL if state.get("doc_mode") == "general"
                else VIZ_NO_TABLE,
                "guardrails": ["viz_no_tables"],
                "failures": failures, "trace": [card]}

    spec_res: dict | None = None
    reasons: list[str] = []
    for t in all_tables:
        # 数值列探测：默认 y=1；若该列非数值，逐列尝试（上限 4 列）
        for y in range(1, min(4, max(2, len(t.get("headers") or [])))):
            r = call_tool("viz", "chart_spec_builder", config, step_id="viz-spec",
                          table=t, x_col=0, y_col=y, chart_type="bar")
            if r.get("trace_card"):
                _emit(config, r["trace_card"])
            if r["ok"] and isinstance(r["data"], dict) and r["data"].get("valid"):
                spec_res = r["data"]
                break
            reasons.append(str((r.get("data") or {}).get("reason") or r.get("error", ""))[:60])
        if spec_res:
            break

    if not spec_res:
        card = trace_card("viz_extract", "表格变换",
                          f"{len(all_tables)} 张表均无可解析数值列 → 拒绝出图",
                          {"tables": len(all_tables), "reasons": reasons[:3]})
        _emit(config, card)
        return {"mode": "refusal",
                "answer": VIZ_NO_TABLE_GENERAL if state.get("doc_mode") == "general"
                else VIZ_NO_TABLE,
                "guardrails": ["viz_no_numeric_columns"],
                "failures": failures, "trace": [card]}

    spec = spec_res["spec"]
    prov = spec_res.get("provenance") or {}
    card = trace_card("viz_extract", "图表生成",
                      f"{spec['type']} 图 · {len(spec['data'])} 个数据点 · 来源 p{prov.get('page', '?')} 表{prov.get('table_id', '')}",
                      {"chart_type": spec["type"], "points": len(spec["data"]),
                       "provenance": prov})
    _emit(config, card)
    _emit_event(config, "artifact", {"kind": "chart_spec", "spec": spec,
                                     "provenance": prov})
    return {"chart_spec": {**spec, "provenance": prov},
            "guardrails": (["viz_used_fallback_column"] if len(reasons) else []),
            "failures": failures, "trace": [card]}
