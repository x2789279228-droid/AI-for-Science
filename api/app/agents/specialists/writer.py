"""Writer Agent 入口（R6 自 specialists.py 逐字迁出）。"""
from __future__ import annotations

from ..state import AgentState, trace_card

FROM_ROUTER = "router"


def _handoff(to: str, note: str) -> dict:
    """交接卡（协作链可视化；与 reader_entry 内原实现逐字一致）。"""
    return {"to": to, "note": note}


def writer_entry_node(state: AgentState, config=None) -> dict:
    """Writer Agent 入口：声明 Evidence-First 原则（无证据不开写，校验在 responder）。"""
    card = trace_card("writer_entry", "Writer Agent 接手",
                      "写作模式 · 先检索建证据池，大纲先行、逐节带引用",
                      {"agent": "writer"})
    from ..nodes import _emit
    _emit(config, card)
    return {"handoffs": [_handoff("writer", "写作请求 · 先检索后写作")],
            "trace": [card]}


# ---------------- Viz Agent ----------------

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
