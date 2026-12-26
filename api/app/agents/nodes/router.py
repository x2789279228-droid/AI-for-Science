"""Router 节点（R5 自 nodes.py 逐字迁出）：意图识别 + TTFT 快路径判定。"""
from __future__ import annotations

import re

from ...config import settings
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

# P4#3（性能优化方针 12-23）：范围外确定性短路的保守模式——只认**明确无关**库内问答的
# 输入（算术、写诗/讲笑话/天气等生成或世界知识请求），命中即判 chitchat 直返、不检索、
# 不思考。默认关（oos_shortcircuit_enabled=False）：方针要求金标抽检误判率过线才改默认，
# 误杀短问题比省几秒贵得多。保留 LLM 兜底——flag 关时本函数不参与，链路逐字节如旧。
_ARITH_RE = re.compile(r"^[\d\s+\-*/^%().=？?]+$")
_OUT_OF_SCOPE_RE = re.compile(
    r"^(写(一?首|个)?(诗|歌|故事)|讲(一?个)?笑话|来(一|an?)?(段|个)?(诗|笑话|段子)|"
    r"天气(怎么样|如何)?|现在(几[点时]|星期几)|今天(星期几|几号)|你(是谁|叫什么|多大)|"
    r"who are you|what time is it|how are you|write a (poem|story|song)|tell a joke|"
    r"翻译(一下)?|你好呀|早上好|晚安)[啊呀吧呢。！!？?\s]*$",
    re.IGNORECASE)


def _is_out_of_scope(question: str) -> bool:
    """范围外短路判定（宁松勿紧：只返回明确命中，其余交 LLM/规则兜底）。"""
    q = question.strip()
    if not q or len(q) > 20:          # 只处理极短输入，长句可能夹带真问题
        return False
    low = q.lower()
    if low in _GREETINGS or len(low) < 3:
        return True
    if _ARITH_RE.fullmatch(q) and any(c.isdigit() for c in q):
        return True                    # 「1+1」「3*8=?」这类纯算术
    return bool(_OUT_OF_SCOPE_RE.fullmatch(q))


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


# P4#1（性能优化方针 12-23）：中文快路径的**候选规则**——默认关（ZH_FASTPATH_ENABLED=False），
# 先用 api/scripts/eval_zh_fastpath.py 在库内金标 goldset 上离线跑误判率，误判率 0（方针验收
# 口径）才允许改默认。规则三重收紧：非 ASCII 为主（是中文题）+ 无对比/综述/关系/写作/画图
# 等复杂词 + 短问句——把「复杂题当单跳」的误判风险压到最低。
_ZH_COMPLEX_WORDS = (
    "对比", "差异", "异同", "比较", "综述", "总结", "概括", "关系", "脉络", "趋势",
    "引用", "参考文献", "写作", "论文框架", "大纲", "画", "图表", "可视化", "绘图",
    "多跳", "哪些方法", "分别", "各自", "之间",
)
# 疑问信号：中文单跳细节题的最低特征。没有问句信号的短语（「写首诗」「讲个笑话」）
# 不是问答意图，必须留给 OOS 短路/Router LLM 处理——否则快路径会把生成/寒暄抢判 qa_single。
_ZH_Q_SIGNALS = ("？", "?", "吗", "什么", "多少", "哪", "如何", "怎么", "为什么",
                 "几", "谁", "是否", "有没有", "能不能", "是不是", "怎样")


def _is_fast_question_zh(question: str) -> bool:
    """中文单跳细节题判定（快路径候选）；仅非 ASCII 主导的短问句、无复杂词才判 True。"""
    q = question.strip()
    if len(q) < 3 or len(q) >= 30:          # 更短上限：中文信息密度高，长句易多面
        return False
    ascii_ratio = sum(1 for c in q if ord(c) < 128) / len(q)
    if ascii_ratio > 0.6:                    # 英文/混合交 _is_fast_question（既有口径）
        return False
    if q.lower() in _GREETINGS:
        return False
    if not any(w in q for w in _ZH_Q_SIGNALS):   # 无疑问信号 → 不是问答，交 OOS/LLM
        return False
    # 多子句问句（≥2 个问号）几乎必然是多跳/需拆解——金标校验命中「A？B？」类
    # multi_hop，故排除。
    if q.count("？") + q.count("?") >= 2:
        return False
    return not any(w in question for w in _ZH_COMPLEX_WORDS)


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
    # P4#3：范围外短路——算术/寒暄/写诗这类明确无关输入直接 chitchat，不检索、不思考、不进
    # Router LLM。排在**所有确定性分支之前**：中文快路径靠「有疑问信号」判单跳，「今天星期几」
    # 这类带疑问信号的范围外输入会被它抢判 qa_single（修复四轮真跑实测：仍走 4 次 LLM、6s）；
    # reader 是默认阅读代理，手动选了 reader 再输入「写一首诗」同样该直返（原先排在 forced
    # 分支之后，agent=reader 时永远轮不到）。开默认前的金标误判检查见
    # scripts/check_oos_shortcircuit.py（194 道库内金标题误判 0）。
    if (settings.oos_shortcircuit_enabled and (not forced_agent or forced_agent == "reader")
            and _is_out_of_scope(question)):
        intent = {"type": "chitchat", "aspects": [], "language": "zh", "source": "rule-oos"}
    # TTFT 快路径：英文短事实题 + auto/reader → 规则意图直判 qa_single，
    # 跳过 Router LLM（实测省 ~3.0s）；Planner 侧同步跳过改写（见 planner_node）。
    # 复用 _rule_intent 全部规则语义（寒暄/综述词不进快路径），检索/Verifier/
    # 引用校验/拒答链路全部保留——只裁前置 LLM，不裁质量防线。
    if intent is None and (not forced_agent or forced_agent == "reader") and (
            _is_fast_question(question)
            # 修复一轮#4：中文快路径必须**单篇**——用户选多篇问「这两篇的方法是什么」
            # 这类无对比字样的句子，金标 compare/multi_hop 类别覆盖不到（对抗性说法），
            # 判单跳会跳过 planner 多面拆解。len(paper_ids)<=1 护栏把风险面收敛到
            # 明确单文档；多篇一律交 Router LLM。
            or (settings.zh_fastpath_enabled and len(paper_ids or []) <= 1
                and _is_fast_question_zh(question))):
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
                 "rule-oos": "范围外短路（不检索不思考）",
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
