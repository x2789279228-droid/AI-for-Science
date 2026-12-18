"""Router 节点（R5 自 nodes.py 逐字迁出）：意图识别 + TTFT 快路径判定。"""
from __future__ import annotations

from ...llm import client as llm
from ..events import _emit
from ..state import (
    AGENT_INTENT,
    AGENT_LABEL,
    GENERAL_INTENTS,
    INTENT_AGENT,
    READY_AGENTS,
    AgentState,
    trace_card,
)

# 意图识别常量（原 nodes.py 66-67 行）
_GREETINGS = {"你好", "您好", "hi", "hello", "在吗", "你是谁", "测试", "hello world", "ping"}
_SUMMARY_HINTS = ("总结", "综述", "概括", "summary", "summarize", "主要讲", "讲了什么")


def _rule_intent(question: str, paper_ids: list[str]) -> dict:
    q = question.strip().lower()
    if q in _GREETINGS or len(q) < 3:
        return {"type": "chitchat", "aspects": [], "language": "zh"}
    if any(h in question for h in _SUMMARY_HINTS):
        return {"type": "summarize", "aspects": [question], "language": "zh"}
    if len(paper_ids) > 1:
        return {"type": "qa_compare", "aspects": [question], "language": "zh"}
    return {"type": "qa_single", "aspects": [question], "language": "zh"}


def _is_fast_question(question: str) -> bool:
    """TTFT 快路径条件（router+planner 两次串行 LLM 实测占首 token 前 4.1s/6.1s）：
    - 短问题（6~100 字符），排除寒暄（短问候语走既有 chitchat 拒答语义）；
    - ASCII 为主（英文）——中文问题保留 Planner 的跨语言改写（zh_top8 1.0 不冒进）；
    - 无对比/综述触发词（qa_compare/summarize 需要 Planner 多面拆解）。
    命中即判 qa_single：短英文事实题=单文档细节问答，与库内文档数无关
    （隐式全库时 _rule_intent 的「多篇→qa_compare」启发式不适用）。"""
    q = question.strip()
    if not q or len(q) < 6 or len(q) >= 100:
        return False
    if q.lower() in _GREETINGS:
        return False
    if any(h in question for h in _SUMMARY_HINTS):
        return False
    low = q.lower()
    if any(w in low for w in ("compare", "difference", "versus", " vs ", "contrast",
                              "citation", "references", "引用")):
        return False
    if any(w in question for w in ("对比", "差异", "异同", "比较", "综述")):
        return False
    ascii_ratio = sum(1 for c in q if ord(c) < 128) / len(q)
    return ascii_ratio > 0.8


def router_node(state: AgentState, config=None) -> dict:
    question = state["question"]
    paper_ids = state["paper_ids"]
    forced = (state.get("forced_agent") or "").strip().lower()
    forced_agent = forced if forced in AGENT_INTENT else ""
    # 双模式：普通文档收窄意图枚举（无 graph_query 引用图谱 / writing 学术写作）
    is_general = state.get("doc_mode") == "general"
    allowed_intents = GENERAL_INTENTS if is_general else \
        {"qa_single", "qa_compare", "summarize", "graph_query", "writing", "viz", "chitchat"}

    intent: dict | None = None
    fast_path = False
    # TTFT 快路径：英文短事实题 + auto/reader → 规则意图直判 qa_single，
    # 跳过 Router LLM（实测省 ~3.0s）；Planner 侧同步跳过改写（见 planner_node）。
    # 复用 _rule_intent 全部规则语义（寒暄/综述词不进快路径），检索/Verifier/
    # 引用校验/拒答链路全部保留——只裁前置 LLM，不裁质量防线。
    if (not forced_agent or forced_agent == "reader") and _is_fast_question(question):
        intent = {"type": "qa_single", "aspects": [question], "language": "zh",
                  "source": "rule-fast"}
        fast_path = True
    if intent is None and forced_agent:
        # UI 强制指定：确定性路由，免 LLM 分类（现场演示有手动兜底）
        itype = AGENT_INTENT[forced_agent]
        if is_general and itype not in GENERAL_INTENTS:
            itype = "qa_single"   # 纵深防御：白名单已拦，此处兜 checkpoint 异常路径
        intent = {"type": itype, "aspects": [question], "language": "zh", "source": "forced"}
    if intent is None and llm.available():
        router_prompt = \
            ("你是意图路由器。把用户问题分类为以下之一：qa_single(单文档细节问答)、"
             "qa_compare(多文档对比)、summarize(总结/概括)、"
             "viz(把文档中的数据表格画成图表)、chitchat(寒暄/无关)。"
             '输出 JSON：{"type":"...","aspects":["面向检索的子问题1","子问题2"]}。'
             "aspects 为 2~4 个可独立检索的子问题（chitchat 时为空数组），使用与问题相同的语言。"
             "库内是教材/报告等普通文档，不存在引用关系与学术写作场景。"
             if is_general else
             "你是意图路由器。把用户问题分类为以下之一：qa_single(单篇细节问答)、qa_compare(多论文对比)、"
             "summarize(总结/综述)、graph_query(引用关系/研究脉络)、writing(写作请求)、"
             "viz(把论文中的数据画成图表)、chitchat(寒暄/无关)。"
             '输出 JSON：{"type":"...","aspects":["面向检索的子问题1","子问题2"]}。'
             "aspects 为 2~4 个可独立检索的子问题（chitchat 时为空数组），使用与问题相同的语言。")
        res = llm.chat(
            [{"role": "system", "content": router_prompt},
             {"role": "user", "content": f"库内论文数：{len(paper_ids)}\n问题：{question}"}],
            json_mode=True, temperature=0.0, module="router", audit_prompt=question[:200],
        )
        data = llm.parse_json(res.get("text", ""))
        if data and data.get("type") in allowed_intents:
            aspects = [a for a in (data.get("aspects") or []) if isinstance(a, str) and a.strip()]
            if data["type"] != "chitchat" and not aspects:
                aspects = [question]
            intent = {"type": data["type"], "aspects": aspects, "language": "zh",
                      "source": "llm"}
        else:
            intent = None  # 解析失败/越界意图 → 规则兜底
    if intent is None:
        intent = _rule_intent(question, paper_ids)

    # Agent 分发（INTENT_AGENT 路由表为单一事实源）；未实装 Agent 降级到 Reader 并如实标注
    agent: str = "none" if intent["type"] == "chitchat" else INTENT_AGENT.get(intent["type"], "reader")
    guardrails: list[str] = []
    handoffs: list[dict] = []
    if agent != "none" and agent not in READY_AGENTS:
        guardrails.append(f"agent_unready:{agent}")
        handoffs.append({"from": "router", "to": "reader",
                         "note": f"{AGENT_LABEL[agent]} 未实装 → 降级 Reader 执行"})
        agent = "reader"
    if agent != "none":
        note = ("UI 强制指定" if forced_agent else
                {"llm": "LLM 意图分类", "rule-fast": "快路径规则分类",
                 "": "规则兜底分类"}.get(intent.get("source", ""), "规则分类"))
        if fast_path:
            note += " · TTFT 快路径（跳过前置 LLM）"
        handoffs.append({"from": "router", "to": agent,
                         "note": f"{intent['type']} → {AGENT_LABEL[agent]}（{note}）"})

    card = trace_card("router", "意图识别 + Agent 分发",
                      f"{intent['type']} → {AGENT_LABEL[agent]} · {len(intent['aspects'])} 个检索面"
                      + (" · 快路径" if fast_path else ""),
                      {"intent": intent, "agent": agent, "fast_path": fast_path})
    _emit(config, card)
    return {"intent": intent, "agent": agent, "language": intent.get("language", "zh"),
            "fast_path": fast_path,
            "trace": [card], "handoffs": handoffs, "guardrails": guardrails}
