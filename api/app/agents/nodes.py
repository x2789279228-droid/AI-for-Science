"""LangGraph 状态图节点。

主图节点：router / planner / verifier / recover / responder（同步函数，LLM 复用 app/llm/client.py）。
recover 为失败恢复统一调度节点，三种策略：①证据不足重检索（改写查询+放宽 top_k→executor）
②工具失败降级（标记 degraded→responder 抽取式）③格式非法重生成（纠错反馈→responder 定向重写）。
Executor 子图节点：executor_entry(透传) → retrieve_task(Send 并行扇出，含 BM25 单通道降级) → executor_fuse(RRF)。
可视化：所有节点完成时经 config.configurable.queue 推送「节点即卡片」trace 事件；
state.trace 同步累积（最终随 final 事件整体下发，前端以其为准）。
协议 v1.1：另发结构化事件 plan / tool_call / tool_result / evidence / verifier
（右侧 Trace 时间线数据源），既有事件保持不变。
"""
from __future__ import annotations

import json
import os
import queue as queue_mod
import re
import time

from langgraph.types import Send

from .. import db
from ..config import settings
from ..llm import client as llm
from ..llm import prompts
from ..log import logger
from ..rag import indexing
from ..rag.answering import (
    NO_EVIDENCE,
    NO_EVIDENCE_GENERAL,
    REFUSAL_CHITCHAT,
    REFUSAL_CHITCHAT_GENERAL,
    WRITER_MIN_EVIDENCE,
    WRITER_REFUSAL,
    build_anchors,
    build_compare_messages,
    build_graph_messages,
    build_qa_messages,
    build_writer_messages,
    extractive_answer,
    format_context,
    hit_summary,
    llm_claims,
    near_evidence_block,
    refine_support_blocks,
    validate_citations,
    validate_memory_citations,
)
from ..rag.timewindow import PubWindow, freshness_for, library_years, parse_pub_window
from ..rag.verify import verify_claims
from . import cancel as cancel_mod
from .state import (
    AGENT_INTENT,
    AGENT_LABEL,
    GENERAL_INTENTS,
    INTENT_AGENT,
    MAX_RECOVER,
    MAX_REGEN,
    READY_AGENTS,
    AgentState,
    Step,
    trace_card,
)
from .tools import is_boilerplate_hit

_GREETINGS = {"你好", "您好", "hi", "hello", "在吗", "你是谁", "测试", "hello world", "ping"}
_SUMMARY_HINTS = ("总结", "综述", "概括", "summary", "summarize", "主要讲", "讲了什么")


def _queue(config: dict | None) -> queue_mod.Queue | None:
    return ((config or {}).get("configurable") or {}).get("queue")


def _emit_event(config: dict | None, kind: str, data: dict) -> None:
    """向 SSE 队列推送协议事件（kind: trace/plan/tool_call/tool_result/evidence/verifier…）。"""
    q = _queue(config)
    if q is not None:
        q.put((kind, data))


def _emit(config: dict | None, card: dict) -> None:
    _emit_event(config, "trace", card)


def _plan_step(s: dict) -> dict:
    """plan 事件的步骤投影（前端时间线渲染所需最小字段）。"""
    return {"step_id": s.get("step_id", ""), "title": s.get("aspect") or s.get("query", ""),
            "aspect": s.get("aspect", ""), "paper_id": s.get("paper_id", ""),
            "query": s.get("query", "")}


# ---------------- Router ----------------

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


# ---------------- Planner ----------------

MAX_FANOUT = 12   # 演示护栏：计划扇出上限（P1-2：rule/LLM/recover 三路径统一收口）


def _cap_steps(steps: list[Step]) -> tuple[list[Step], bool]:
    """扇出护栏：≤MAX_FANOUT 原样返回；超限按「检索面轮转」截断。

    轮转保证每个检索面至少保留一路（首圈覆盖全部面），避免按面整段截断丢掉用户问题面。
    返回 (截断后 steps, 是否发生截断)。
    """
    if len(steps) <= MAX_FANOUT:
        return steps, False
    queues: dict[str, list[Step]] = {}
    for s in steps:
        queues.setdefault(s.get("aspect", ""), []).append(s)
    order = list(queues.keys())
    kept: list[Step] = []
    i = 0
    while len(kept) < MAX_FANOUT and any(queues[a] for a in order):
        a = order[i % len(order)]
        if queues[a]:
            kept.append(queues[a].pop(0))
        i += 1
    return kept, True


def _rule_steps(question: str, paper_ids: list[str], aspects: list[str]) -> list[Step]:
    eff_aspects = [a.strip() for a in aspects if a and a.strip()] or [question]
    steps: list[Step] = []
    for aspect in eff_aspects:
        for pid in paper_ids:
            steps.append({"paper_id": pid, "query": aspect, "aspect": aspect})
    capped, _trunc = _cap_steps(steps)
    return capped


def planner_node(state: AgentState, config=None) -> dict:
    question = state["question"]
    paper_ids = state["paper_ids"]
    intent = state.get("intent", {})
    aspects = intent.get("aspects") or [question]
    retries = state.get("retries", 0)

    # 对比模式检索面下限（P0 修订）：aspects<2 会让对比表退化成单行——
    # 补一个"两文差异"检索面（不引入固定维度表，仅保证对比检索面数量 ≥2）
    is_general = state.get("doc_mode") == "general"
    if intent.get("type") == "qa_compare":
        aspects = [a for a in aspects if (a or "").strip()]
        if len(aspects) < 2:
            aspects.append("key differences between the two documents"
                           if is_general else
                           "key methodological differences between the two papers")

    # 默认规则计划
    steps = _rule_steps(question, paper_ids, aspects)
    mode = "compare" if intent.get("type") == "qa_compare" else \
           "summary" if intent.get("type") == "summarize" else "single"
    guardrails: list[str] = []

    # LLM 可用时：把 aspects 细化为更可检索的子查询（重规划时换温度求变体）。
    # 快路径（router 判定，见 router_node）跳过本次 LLM 改写——原问题直检
    # （省 ~1.1s；英文短事实题的改写近似原问题，strict R@5 0.80 本就来自直检）。
    if state.get("fast_path"):
        guardrails.append("fast_path_plan")
    elif llm.available() and len(paper_ids) > 0:
        temp = 0.3 if retries > 0 else 0.0
        # 对比题维度拆解（Round6）：泛问题面检索不到「预训练目标」这类专用证据
        # ——要求 planner 逐维度拆面，对齐表才有每格的针对性证据
        compare_hint = ("这是对比题：把问题拆成**逐维度的可比较检索面**"
                        "（如 预训练目标、上下文表示方式、训练数据规模——每个维度一面），"
                        "不要只保留泛泛的整体问题面。"
                        if intent.get("type") == "qa_compare" else "")
        # v2.3.0 查询语言修正：中文文档（茶饮 SOP/教材等 general 模式）被改写成英文
        # 子查询后 BM25 双盲区（正文是中文）；改写必须跟随文档语言并补同义说法
        # （如 冰块 → 冰镇/冷泡/隔冰），中文面只在学术 paper 模式才译英。
        has_cjk = any(re.search(r"[\u4e00-\u9fff]", a or "") for a in aspects)
        zh_mode = is_general or has_cjk
        planner_prompt = \
            ("你是检索规划器。把每个检索面改写为更适合文档全文检索的中文关键词查询："
             "保留原意与中文关键词，并补全 2~3 个文档正文中更可能出现的同义说法或术语"
             "（如 冰块 → 冰镇/冷泡/隔冰），不要译成英文。"
             + compare_hint +
             '输出 JSON：{"queries":["..."]}，数量与输入检索面一一对应。'
             if zh_mode else
             "你是检索规划器。把每个检索面改写为更适合学术 PDF 全文检索的英文子查询"
             "（保留原意、补全术语，如 GPU/训练 → training hardware GPUs）。"
             + compare_hint +
             '输出 JSON：{"queries":["..."]}，数量与输入检索面一一对应。')
        res = llm.chat(
            [{"role": "system", "content": planner_prompt},
             {"role": "user", "content": "检索面：\n" + "\n".join(f"- {a}" for a in aspects)}],
            json_mode=True, temperature=temp, module="planner", audit_prompt=question[:200],
        )
        data = llm.parse_json(res.get("text", ""))
        queries = data.get("queries") if isinstance(data, dict) else None
        if isinstance(queries, list) and len(queries) == len(aspects):
            steps = [{"paper_id": pid, "query": str(q).strip() or aspect, "aspect": aspect}
                     for aspect, q in zip(aspects, queries) for pid in paper_ids]
            steps, trunc = _cap_steps(steps)
            if trunc:
                guardrails.append("fanout_truncated")
        else:
            guardrails.append("planner_llm_fallback")

    # step_id 分配（Trace 时间线）：round = retries+1；重检索轮由 recover① 另行分配
    round_no = retries + 1
    for i, s in enumerate(steps, 1):
        s["step_id"] = f"s{round_no}-{i}"
    plan = {"steps": steps, "mode": mode}
    # 发表时间窗（时序生态第 2 步）：学术模式解析问题 → plan.time_window；
    # general 模式不解析（普通文档年份全是入库年，按未知处理，解析必然误导）。
    # 无窗问题的 plan 键集合不变——下游读不到即零影响（逐字节一致约束）。
    time_window = None
    # SCHOLAR_DISABLE_TIME_WINDOW=1：时序特性 A/B 开关（评测改动前基线用——关掉后
    # 计划不解析时间窗，检索降权/划分/标签/引用后验全部不触发，链路回到 2.3.x）
    if not is_general and os.environ.get("SCHOLAR_DISABLE_TIME_WINDOW") != "1":
        time_window = parse_pub_window(question)
    if time_window is not None:
        plan["time_window"] = time_window.to_dict()
    tw_label = f" · 时间窗 {time_window.label()}" if time_window else ""
    title = "任务规划" + ("（重规划）" if retries > 0 else "")
    card = trace_card("planner", title, f"{len(steps)} 步 · {len(paper_ids)} 篇 × {len(aspects)} 面"
                      + (" · 扇出已截断" if "fanout_truncated" in guardrails else "") + tw_label,
                      {"steps": steps, "truncated": "fanout_truncated" in guardrails,
                       **({"time_window": plan["time_window"]} if time_window else {})})
    _emit(config, card)
    _emit_event(config, "plan", {"round": round_no, "mode": mode,
                                 "steps": [_plan_step(s) for s in steps],
                                 **({"time_window": plan["time_window"]} if time_window else {})})
    return {"plan": plan, "trace": [card], "guardrails": guardrails}


# ---------------- Executor 子图 ----------------

def executor_entry_node(state: AgentState) -> dict:
    return {}  # 透传；扇出在出边完成


def fan_out(state: AgentState):
    """显式 Send 并行扇出：每条 step 一路检索。空计划直接进 fuse。

    时序生态：Send 载荷带 plan.time_window（executor_node 传子图的键里 plan
    已整体透传——零 schema 改动；此处显式下发到每路分支）。"""
    steps = state.get("plan", {}).get("steps", [])
    if not steps:
        return "executor_fuse"
    return [Send("retrieve_task", {"step": s, "retries": state.get("retries", 0),
                                   "question": state.get("question", ""),
                                   "time_window": state.get("plan", {}).get("time_window")})
            for s in steps]


_CITE_INTENT = re.compile(r"\[\s*\d{1,3}\s*\]|参考文献|引用信息|引用编号|references", re.IGNORECASE)


def _citation_reference_hits(paper_id: str) -> list[dict]:
    """引用意图伪命中（细粒度 P0）：[n]/参考文献 类问题对正文 chunk 检索是跨语言+
    编号双盲区——references 表结构化数据直接构造证据条目；page 取含 [n] 的块页码。"""
    out: list[dict] = []
    try:
        ref_rows = db.query('SELECT idx, title, raw FROM "references" WHERE paper_id=? '
                            "ORDER BY idx LIMIT 40", (paper_id,))
        for r in ref_rows:
            idx = r["idx"]
            crow = db.query("SELECT page, block_ids FROM chunks WHERE paper_id=? "
                            "AND text LIKE ? ORDER BY seq LIMIT 1",
                            (paper_id, f"%[{idx}]%"))
            # Round6：伪命中回填其锚定 chunk 的 block_ids/bbox——旧空列表使该类
            # cell 的溯源校验无锚（round5 cell_quote 残余主因之一）
            import json as _json
            _bids = _json.loads(crow[0]["block_ids"] or "[]") if crow else []
            out.append({
                "chunk_id": f"{paper_id}_ref{idx}", "paper_id": paper_id,
                "text": f"[{idx}] {(r['title'] or '').strip()}. {(r['raw'] or '')[:200]}",
                "page": (crow[0]["page"] if crow else 0),
                "bbox": [], "section_path": "References",
                "block_ids": _bids,
                "kind": "reference", "score": 0.0,
            })
    except Exception as e:  # noqa: BLE001 —— 伪命中失败不影响主检索
        logger.warning(f"引用伪命中失败 {paper_id[:10]}: {type(e).__name__}: {e}", module="retrieve")
    return out


def retrieve_task_node(payload: dict, config=None) -> dict:
    step: Step = payload["step"]
    retries = payload.get("retries", 0)
    top_k = 10 + retries * 6  # 重检索时放宽召回
    step_id = step.get("step_id", "")
    question = payload.get("question", "")
    t_call = time.time()
    _emit_event(config, "tool_call", {"step_id": step_id, "tool": "kb_search",
                                      "args": {"paper_id": step["paper_id"],
                                               "query": step["query"], "top_k": top_k}})
    guardrails: list[str] = []
    failures: list[dict] = []
    try:
        search = indexing.hybrid_search([step["paper_id"]], step["query"], top_k=top_k)
    except Exception as e:  # noqa: BLE001 —— 策略②：混合检索故障 → BM25 单通道降级
        hits = indexing.fts_search([step["paper_id"]], step["query"], top_k=top_k)
        search = {"hits": hits, "channels": ["bm25"], "bm25_count": len(hits), "dense_count": 0}
        guardrails.append("retrieval_degraded:bm25_only")
        failures.append({"node": "retrieve_task", "kind": "tool_failure",
                         "detail": f"hybrid_search:{type(e).__name__}:{e}"[:120]})
    # 引用意图（细粒度 P0）：[n]/参考文献 类问题 → references 表伪命中补入
    # （中文引用问句对英文参考文献正文是 BM25/dense 双盲区——结构化表是唯一可靠来源）
    if _CITE_INTENT.search(question or "") or _CITE_INTENT.search(step.get("query", "")):
        search["hits"] = list(search["hits"]) + _citation_reference_hits(step["paper_id"])
    # 样板降级（Round6-P1）：版权/许可块移到分支列表尾部（只重排不删除——无更好
    # 候选时仍可入池）；RRF 按位次给分，样板块不再挤进 Evidence Pack 头部
    _boil = [h for h in search["hits"] if is_boilerplate_hit(h.get("text") or "")]
    if _boil and len(_boil) < len(search["hits"]):
        search["hits"] = ([h for h in search["hits"] if not is_boilerplate_hit(h.get("text") or "")]
                          + _boil)
        search["channels"] = sorted(set(search.get("channels", []) + ["references"]))
    # 时间窗打标（时序生态第 2 步，三层防线第①层）：命中打 year/in_window（整支
    # 同篇论文 → 全组同值）。口径澄清（评审 C5）：每路分支只含单篇论文，全部命中
    # 同属窗内或窗外，此处的「移到分支尾部」不改变任何块的实际次序——真正起作用的
    # 窗外后置在 fuse 的重排后稳定划分（第②层）；本层职责是打标，把年份与窗内外
    # 判定递给下游（划分 / format_context 标签 / 锚点字段）。未知年份中性。
    # 无窗时完全跳过——无窗问题检索链路逐字节一致（约束）。
    window = PubWindow.from_dict(payload.get("time_window"))
    tw_demoted = False
    if window is not None:
        py, _ysrc = library_years().get(step["paper_id"], (None, "unknown"))
        in_win = window.contains(py)
        search["hits"] = [{**h, "year": py, "in_window": in_win} for h in search["hits"]]
        if in_win is False:
            in_part = [h for h in search["hits"] if h.get("in_window") is not False]
            out_part = [h for h in search["hits"] if h.get("in_window") is False]
            search["hits"] = in_part + [{**h, "time_demoted": True} for h in out_part]
            guardrails.append("time_window_demoted")
            tw_demoted = True
    tagged = [{**h, "aspect": step["aspect"], "query": step["query"]} for h in search["hits"]]
    stat = {"paper_id": step["paper_id"], "query": step["query"], "aspect": step["aspect"],
            "hits": len(tagged), "channels": search["channels"],
            "bm25": search["bm25_count"], "dense": search["dense_count"]}
    degraded = "（BM25 降级）" if "retrieval_degraded:bm25_only" in guardrails else ""
    if tw_demoted:
        degraded += " · 窗外降权"
    card = trace_card("retrieve_task", "并行检索",
                      f"{step['query'][:26]}… → {len(tagged)} 块{degraded}" if len(step["query"]) > 26
                      else f"{step['query']} → {len(tagged)} 块{degraded}",
                      stat)
    _emit(config, card)
    _emit_event(config, "tool_result", {
        "step_id": step_id, "ok": True,
        **({"degraded": "bm25_only"} if "retrieval_degraded:bm25_only" in guardrails else {}),
        "summary": f"{step['query']} → {len(tagged)} 块{degraded}",
        "refs": [h.get("chunk_id", "") for h in tagged],
        "elapsed_ms": int((time.time() - t_call) * 1000),
        "payload": {"hits": len(tagged), "channels": search["channels"],
                    "bm25": search["bm25_count"], "dense": search["dense_count"]}})
    return {"raw_hits": tagged, "branch_stats": [stat], "trace": [card],
            "guardrails": guardrails, "failures": failures}


def fuse_node(state: AgentState, config=None) -> dict:
    results = state.get("raw_hits", [])
    guardrails: list[str] = []
    # compare 判定用 plan.mode——fuse 在 Executor 子图内，其 state schema（ExecutorState）
    # 不含 intent（父图字段被子图 schema 过滤），读 intent 恒 None → compare 保底永不触发
    is_compare = (state.get("plan", {}) or {}).get("mode") == "compare" \
        or (state.get("intent", {}) or {}).get("type") == "qa_compare"
    if results:
        # 每个 (aspect, paper) 分支是一路检索，跨分支 RRF 融合去重
        groups: dict[tuple[str, str], list[dict]] = {}
        for h in results:
            groups.setdefault((h.get("aspect", ""), h.get("paper_id", "")), []).append(h)

        def _group_best(lst: list[dict]) -> dict:
            return max(lst, key=lambda h: (h.get("rrf") or h.get("score") or 0))

        # compare 保底（P0 修订）：纯 RRF 全局 top-8 会被强势 (aspect,paper) 组挤占，
        # 弱势面整组出局 → 对比表退化为单行。compare 模式下每组最优优先入包（组轮转），
        # 剩余名额再按全局序补齐——保证"每面×每篇"至少 1 条进 Evidence Pack；
        # chunk_id 去重贯穿（Evidence 契约：chunk 不重复）。
        # v2.3.0 泛化到 qa：强势面（如反复命中关键词的表格块）同样会挤掉弱势面
        # → verifier 误判缺失 → 复合问题整题拒答；qa 按「面」（跨文档）保底。
        group_best = [_group_best(lst) for lst in groups.values()]
        rest = [h for h in [x for lst in groups.values() for x in lst]
                if not any(h.get("chunk_id") == g.get("chunk_id") for g in group_best)]
        rest.sort(key=lambda h: h.get("rrf") or h.get("score") or 0, reverse=True)
        fused = indexing.rrf_fuse(*[(f"b{i}", lst) for i, lst in enumerate(groups.values())],
                                  top_k=20)
        fused_by_cid = {h.get("chunk_id"): h for h in fused}
        if is_compare:
            floor = group_best
        else:
            by_aspect: dict[str, list[dict]] = {}
            for h in results:
                by_aspect.setdefault(h.get("aspect", ""), []).append(h)
            _seen_f: set[str] = set()
            floor = []
            for lst in by_aspect.values():
                best = _group_best(lst)
                cid = best.get("chunk_id")
                if cid and cid not in _seen_f:
                    _seen_f.add(cid)
                    # 优先用融合后同块（aspects 已多面归并），不在 top-20 时回退原始块
                    floor.append(fused_by_cid.get(cid) or best)
        if floor:
            seen_cids = {g.get("chunk_id") for g in floor}
            merged = list(floor)
            for h in fused:
                if h.get("chunk_id") not in seen_cids:
                    merged.append(h)
                    seen_cids.add(h.get("chunk_id"))
            fused = merged[:20]
            if is_compare:
                rest = [h for h in rest if h.get("chunk_id") not in seen_cids]
        # 四层防御①最后一环：bge-reranker 全局精排（每问 1 次调用），失败降级回融合排序
        _pool = list(fused)   # 重排池快照（时序「窗内回捞」候选来源）
        fused_final: list[dict] | None = None
        if indexing.rerank_available():
            fused_final = indexing.rerank_hits(state.get("question", ""), fused, top_k=8)
            if fused_final is None:
                guardrails.append("rerank_degraded")
        else:
            fused_final = None
        if fused_final:
            fused = fused_final
            rerank_note = "rerank 已精排"
        else:
            fused = fused[:8]
            rerank_note = "rerank 降级/未配置 → 融合排序截断"
        # 时间窗划分（时序生态第 2 步，三层防线第②层）：cross-encoder 只看文本不知道
        # 年份，会把窗外证据捞回前 8——重排之后做稳定划分：in_window is False 的排到
        # 后面，窗内与未知年份保持重排顺序；窗内候选若只停在重排池（未进前 8）则
        # 回捞补位占掉窗外名额；每面保底补位仍在最后执行（下方 floor）。
        if (state.get("plan", {}) or {}).get("time_window"):
            _in_w = [h for h in fused if h.get("in_window") is not False]
            _out_w = [h for h in fused if h.get("in_window") is False]
            if _out_w:
                _chosen = {h.get("chunk_id") for h in fused}
                _rescue = [h for h in _pool if h.get("in_window") is True
                           and h.get("chunk_id") not in _chosen]
                if _rescue:
                    fused = _in_w + _rescue[:len(_out_w)] + _out_w[len(_rescue):]
                    rerank_note += " · 窗内回捞"
                else:
                    fused = _in_w + _out_w
                    rerank_note += " · 窗外后置"
        if floor:
            # rerank/截断后仍保证每面最优在场（按 chunk_id 去重补位，Evidence 不重复）
            missing = [g for g in floor
                       if not any(h.get("chunk_id") == g.get("chunk_id") for h in fused)]
            if missing:
                fused = (fused[:max(0, 8 - len(missing))] + missing)[:8]
                rerank_note += " · compare 组保底补位" if is_compare else " · 每面保底补位"
    else:
        fused = []
        rerank_note = ""
    channels = sorted({c for b in state.get("branch_stats", []) for c in b.get("channels", [])})
    card = trace_card("executor_fuse", "证据融合",
                      f"RRF · {len(results)} 路原始 → {len(fused)} 块证据 · 通道 {'+'.join(channels) or 'bm25'} · {rerank_note}",
                      {"channels": channels, "branch_count": len(state.get("branch_stats", [])),
                       "reranked": bool(fused and fused[0].get("rerank") is not None)})
    _emit(config, card)
    _emit_event(config, "evidence", {
        "channels": channels,
        "bm25_count": sum(b.get("bm25", 0) for b in state.get("branch_stats", [])),
        "dense_count": sum(b.get("dense", 0) for b in state.get("branch_stats", [])),
        "hits": hit_summary(fused)})
    out: dict = {"evidence": fused, "trace": [card]}
    if guardrails:
        out["guardrails"] = guardrails
    return out


# ---------------- Verifier ----------------

def _aspect_coverage(state: AgentState) -> tuple[list[str], list[str]]:
    """子问题覆盖（v2.3.0 分级作答）：返回 (plan_aspects 有序去重, 缺失面列表)。

    覆盖口径：证据块 aspects|aspect 标签并集（多面归并见 indexing.rrf_fuse）；
    aspect_verdicts（verifier LLM 可答性 judge）存在时以其 answerable 键为准——
    修正「表格命中 ≠ 可回答」「同块只挂一面标签」的机械误判。
    """
    plan_aspects = list(dict.fromkeys(
        s.get("aspect", "") for s in (state.get("plan", {}) or {}).get("steps", [])
        if s.get("aspect")))
    if not plan_aspects:
        return [], []
    verdicts = state.get("aspect_verdicts") or {}
    answerable = verdicts.get("answerable")
    if isinstance(answerable, dict) and answerable:
        covered = {a for a in answerable if a}
    else:
        covered = set()
        for h in state.get("evidence", []):
            for a in (h.get("aspects") or [h.get("aspect")]):
                if a:
                    covered.add(a)
    missing = [a for a in plan_aspects if a not in covered]
    return plan_aspects, missing


def _check_sufficiency(state: AgentState) -> bool:
    """证据充分性：每个检索面至少 1 条有效命中；compare 另要求每篇论文覆盖；graph 走元数据证据。

    v2.3.0：覆盖口径改为 `_aspect_coverage`（aspects 并集 / judge verdicts 优先）——
    同块多面命中不再被「首分支标签独占」误判缺失。
    """
    if state.get("agent") == "graph":
        return True  # Graph Agent 的证据是 references 元数据（graph_build 产出），不以 chunk 覆盖论充分
    plan = state.get("plan", {})
    evidence = state.get("evidence", [])
    if not evidence:
        return False
    plan_aspects, missing = _aspect_coverage(state)
    if plan_aspects and missing:
        return False
    if plan.get("mode") == "compare":
        # Compare Guardrail：防止一篇论文的证据占满上下文、另一篇零命中被"脑补对比"
        planned_papers = {s.get("paper_id", "") for s in plan.get("steps", [])}
        hit_papers = {h.get("paper_id", "") for h in evidence}
        return planned_papers <= hit_papers
    return True


def _aspect_judge(state: AgentState) -> dict | None:
    """检索面可答性 judge（v2.3.0 分级作答）：LLM 逐面判断证据是否**真能回答**该面。

    标签口径的机械误判有二：①「表格命中 ≠ 可回答」——配方表反复出现"冰块/g"能压过
    正确句子进 top-8，但用量表回答不了"冰块的作用/使用场景"；②「标签错挂」——
    同一块证据支撑两面但只挂一面标签。仅在规则判缺时调用（每轮 1 次），
    失败/输出面不一一对应 → 返回 None 回退标签口径（不阻断主流程）。
    """
    evidence = state.get("evidence", [])
    question = state.get("question", "")
    state_no_judge = {k: v for k, v in state.items() if k != "aspect_verdicts"}
    plan_aspects, _tag_missing = _aspect_coverage(state_no_judge)
    if not (plan_aspects and evidence and llm.available()):
        return None
    context, _ = format_context(evidence)
    prompt = (
        "你是检索充分性审核员。问题被拆成若干检索面（子问题），下面给出检索到的证据包。"
        "逐面判断证据是否真的存在能回答该面的内容——注意「提及关键词」不等于「能回答该面」"
        "（如配方表给出冰块用量，并不能回答冰块的作用或使用场景）。"
        '输出 JSON：{"answerable":{"检索面":["E1"],"...":[]},"unanswerable":["检索面"]}。'
        "answerable 的值是该面的支撑证据编号数组（可为空数组）；"
        "两个键的检索面合起来必须与输入一一对应，不得遗漏或新增。"
    )
    try:
        res = llm.chat(
            [{"role": "system", "content": prompt},
             {"role": "user", "content":
                 "原问题：" + question + "\n检索面：\n" + "\n".join(f"- {a}" for a in plan_aspects)
                 + f"\n\n证据包：\n{context[:6000]}"}],
            json_mode=True, temperature=0, module="verifier", audit_prompt=question[:200],
        )
        data = llm.parse_json(res.get("text", ""))
    except Exception as e:  # noqa: BLE001 —— judge 属增强项，失败回退标签口径
        logger.warning(f"aspect judge 失败 → 回退标签口径: {type(e).__name__}: {e}",
                       module="verifier")
        return None
    if not isinstance(data, dict):
        return None
    answerable = data.get("answerable")
    unanswerable = data.get("unanswerable")
    if not isinstance(answerable, dict) or not isinstance(unanswerable, list):
        return None
    a_keys = {str(a).strip() for a in answerable if str(a).strip()}
    u_set = {str(a).strip() for a in unanswerable if str(a).strip()}
    if (a_keys | u_set) != set(plan_aspects) or (a_keys & u_set):
        return None   # 面不一一对应 → 输出不可信，弃用
    return {"answerable": {a: (answerable.get(a) or []) for a in a_keys},
            "unanswerable": sorted(u_set)}


def verifier_node(state: AgentState, config=None) -> dict:
    # 上轮 judge 结果对应旧证据（recover 重检索后已失效）——每轮先失效重算
    state = {**state, "aspect_verdicts": None}
    ok = _check_sufficiency(state)
    evidence_count = len(state.get("evidence", []))
    out_extra: dict = {}
    guardrails: list[str] = []
    if not ok and settings.aspect_judge:
        # v2.3.0 可答性 judge：规则判缺时 LLM 逐面复核（表格命中≠可回答/标签错挂）
        verdicts = _aspect_judge(state)
        if verdicts is not None:
            judged_state = {**state, "aspect_verdicts": verdicts}
            _pa, tag_missing = _aspect_coverage(
                {k: v for k, v in state.items() if k != "aspect_verdicts"})
            _pa2, judged_missing = _aspect_coverage(judged_state)
            out_extra = {"aspect_verdicts": verdicts}
            if sorted(tag_missing) != sorted(judged_missing):
                guardrails.append("aspect_judge_applied")
            ok = _check_sufficiency(judged_state)
    if ok:
        card = trace_card("verifier", "证据校验", f"通过 · {evidence_count} 块覆盖全部检索面",
                          {"sufficient": True})
        _emit(config, card)
        _emit_event(config, "verifier", {"verdict": "pass", "missing": [],
                                         "evidence_count": evidence_count,
                                         "action": "respond"})
        out = {"trace": [card], "aspect_verdicts": out_extra.get("aspect_verdicts")}
        # 恒写回（含 None）：清掉上一轮残留的旧 judge 结果，防 responder 误读旧口径
        if guardrails:
            out["guardrails"] = guardrails
        return out
    plan_aspects, missing = _aspect_coverage(
        {**state, **out_extra} if out_extra else state)
    missing_sorted = sorted(set(missing))
    covered_n = len([a for a in plan_aspects if a not in set(missing)])
    # v2.3.0 partial 判定：部分面已覆盖 → 部分覆盖（仍走 recover 补齐；预算尽时
    # responder 分级作答，不再整题拒答）；零覆盖/compare 篇缺失才是 insufficient
    if missing_sorted and covered_n and evidence_count:
        verdict = "partial"
        label = f"部分覆盖 · {covered_n}/{len(plan_aspects)} 面 · 缺 {len(missing_sorted)} 面 → 补检索"
    else:
        verdict = "insufficient"
        label = f"不足 · 缺少 {len(missing_sorted)} 个检索面 → 交由 recover 恢复"
    card = trace_card("verifier", "证据校验", label,
                      {"sufficient": False, "missing": missing_sorted, "verdict": verdict})
    _emit(config, card)
    _emit_event(config, "verifier", {"verdict": verdict, "missing": missing_sorted,
                                     "evidence_count": evidence_count, "action": "recover"})
    out = {"pending_failure": {"kind": "insufficient_evidence", "missing": missing_sorted,
                               "node": "verifier"},
           "failures": [{"node": "verifier", "kind": "insufficient_evidence",
                         "detail": f"{verdict}:missing:{','.join(missing_sorted)}"[:120]}],
           "trace": [card],
           "aspect_verdicts": out_extra.get("aspect_verdicts")}   # 恒写回（含 None）
    if guardrails:
        out["guardrails"] = guardrails
    return out


# ---------------- Recover（失败恢复统一调度，第 6 节点） ----------------

_REGEN_FEEDBACK = (
    "你上一轮的回答未通过引用格式校验（即将进行第 {n} 次生成）。问题：{problems}。\n"
    "请重新生成完整回答：内容与结论保持不变，为每个事实句补上引用标记，"
    "格式严格为 [E编号]，编号只能取自本次证据包：{valid_ids}。"
)


def _rewrite_aspects(missing: list[str], question: str, doc_mode: str = "paper") -> dict[str, str]:
    """策略①：为零命中检索面生成替换查询（LLM 换措辞补术语；失败回退原检索面文本）。

    v2.3.0：改写跟随文档语言——中文文档用中文同义术语（冰块→冰镇/冷泡/隔冰），
    不再默认「中文面给英文术语面」（中文正文对英文查询是 BM25/dense 双盲区）。
    """
    if llm.available() and missing:
        rewrite_prompt = \
            ("你是检索恢复器。以下检索面在全文检索中零命中，请为每个生成一个替换查询："
             "换一种措辞、使用文档正文中更可能出现的同义术语（跟随文档语言——中文文档给中文"
             "同义词，如 冰块→冰镇/冷泡/隔冰），不要复述原句，不要译成英文。"
             '输出 JSON：{"rewrites":{"原检索面":"新查询",...}}，键必须与输入检索面一一对应。'
             if doc_mode == "general" else
             "你是检索恢复器。以下检索面在全文检索中零命中，请为每个生成一个替换查询："
             "换一种措辞、使用正文中更可能出现的术语（中文文献给中文同义词，英文文献给英文），"
             "不要复述原句。"
             '输出 JSON：{"rewrites":{"原检索面":"新查询",...}}，键必须与输入检索面一一对应。')
        res = llm.chat(
            [{"role": "system", "content": rewrite_prompt},
             {"role": "user", "content": "检索面：\n" + "\n".join(f"- {m}" for m in missing) +
              f"\n原问题：{question}"}],
            json_mode=True, temperature=0.5, module="recover", audit_prompt=question[:200],
        )
        data = llm.parse_json(res.get("text", ""))
        rewrites = data.get("rewrites") if isinstance(data, dict) else None
        if isinstance(rewrites, dict) and any(str(rewrites.get(m, "")).strip() for m in missing):
            return {m: str(rewrites.get(m, m)).strip() or m for m in missing}
    return {m: m for m in missing}  # 规则回退：用回原始措辞（规划器改写可能偏了）


def recover_node(state: AgentState, config=None) -> dict:
    """按 pending_failure 分发三种恢复策略，路由决策写入 recover_route（条件边读取）：
    ① insufficient_evidence → 改写缺失检索面 + 放宽 top_k → executor 重检索
    ② tool_failure          → 标记 degraded → responder 抽取式降级
    ③ format_invalid        → 组装纠错反馈 retry_prompt → responder 定向重生成
    """
    pend = state.get("pending_failure") or {}
    kind = pend.get("kind", "")
    recover_count = state.get("recover_count", 0) + 1
    plan_evt: dict | None = None   # 策略① 产生新计划时，在恢复卡片后补发 plan 事件
    upd: dict = {"pending_failure": None, "recover_count": recover_count,
                 "recover_route": "responder"}

    if kind == "insufficient_evidence":
        # ---- 策略①：证据不足重检索 ----
        missing = [m for m in pend.get("missing", []) if m]
        re_retrieve = state.get("re_retrieve_count", 0) + 1
        rewrites = _rewrite_aspects(missing, state.get("question", ""),
                                    doc_mode=state.get("doc_mode", "paper"))
        old_aspects = list(dict.fromkeys(
            s.get("aspect", "") for s in state.get("plan", {}).get("steps", []))) or missing
        steps = [{"paper_id": pid, "query": rewrites.get(a, a), "aspect": a}
                 for a in old_aspects for pid in state.get("paper_ids", [])]
        steps, trunc = _cap_steps(steps)
        if trunc:
            guardrails_r1 = ["fanout_truncated"]
        else:
            guardrails_r1 = []
        retries = state.get("retries", 0) + 1
        round_no = retries + 1  # 新一轮步骤 id：s{round}-*
        for i, s in enumerate(steps, 1):
            s["step_id"] = f"s{round_no}-{i}"
        upd.update({"plan": {"steps": steps,
                             "mode": state.get("plan", {}).get("mode", "single"),
                             # 时间窗随重检索计划保留（时序生态：重规划不丢窗）
                             **({"time_window": state["plan"]["time_window"]}
                                if state.get("plan", {}).get("time_window") else {})},
                    "retries": retries, "re_retrieve_count": re_retrieve,
                    "recover_route": "executor",
                    "guardrails": [f"insufficient_evidence:{re_retrieve}"] + guardrails_r1})
        card = trace_card("recover", "恢复·重检索",
                          f"#{recover_count} · 改写 {len(missing)} 个检索面 · top_k → {10 + retries * 6}"
                          + (" · 扇出已截断" if guardrails_r1 else ""),
                          {"strategy": "re_retrieve", "missing": missing, "rewrites": rewrites,
                           "truncated": bool(guardrails_r1)})
        plan_evt = {"round": round_no, "mode": state.get("plan", {}).get("mode", "single"),
                    "steps": [_plan_step(s) for s in steps],
                    **({"time_window": state["plan"]["time_window"]}
                       if state.get("plan", {}).get("time_window") else {})}

    elif kind == "tool_failure":
        # ---- 策略②：工具失败降级 ----
        detail = pend.get("detail", "工具调用失败")
        upd.update({"degraded": True, "guardrails": ["tool_failure_degraded"]})
        card = trace_card("recover", "恢复·降级",
                          f"#{recover_count} · {detail} → 抽取式证据模式",
                          {"strategy": "degrade", "detail": detail})

    elif kind == "format_invalid":
        # ---- 策略③：格式非法重生成（带错误反馈；预算尽则警告放行收尾） ----
        regen = state.get("regen_count", 0)
        invalid_eids = pend.get("invalid_eids", [])
        eid_map = {i: h for i, h in enumerate(state.get("evidence", []), 1)}
        if regen >= MAX_REGEN:
            answer = state.get("answer", "") + \
                "\n\n> ⚠️ 该回答未通过引用后验校验（多次重生成仍失败），请人工核对原文。"
            upd.update({"answer": answer, "recover_route": "end",
                        "guardrails": ["format_accept_with_warning"]})
            card = trace_card("recover", "恢复·重生成",
                              f"#{recover_count} · 重生成预算用尽 → 警告放行",
                              {"strategy": "regen_exhausted"})
        else:
            valid_ids = ", ".join(f"E{eid}(p{h['page'] + 1})"
                                  for eid, h in sorted(eid_map.items())) or "无"
            problems = [f"引用了证据中不存在的编号 {'、'.join(invalid_eids)}"
                        if invalid_eids else "完全缺少 [E编号] 引用标记"]
            prompt = _REGEN_FEEDBACK.format(n=regen + 1, problems="；".join(problems),
                                            valid_ids=valid_ids)
            upd.update({"retry_prompt": prompt, "regen_count": regen + 1,
                        "guardrails": [f"format_regen:{regen + 1}"]})
            card = trace_card("recover", "恢复·重生成",
                              f"#{recover_count} · 注入纠错反馈 · 第 {regen + 1}/{MAX_REGEN} 次"
                              + (f" · 非法编号 {invalid_eids}" if invalid_eids else " · 缺引用"),
                              {"strategy": "regen", "invalid_eids": invalid_eids,
                               "valid_ids": sorted(eid_map)})
    else:
        card = trace_card("recover", "恢复", f"#{recover_count} · 未知失败类型 → 继续",
                          {"strategy": "noop"})

    upd["failures"] = [{"node": "recover", "kind": kind or "unknown",
                        "detail": card["summary"][:120]}]
    upd["trace"] = [card]
    _emit(config, card)
    if plan_evt is not None:
        _emit_event(config, "plan", plan_evt)
    return upd


# ---------------- Responder ----------------

def _inject_compare_eids(state: AgentState, hits: list[dict]) -> tuple[dict, int]:
    """compare_table 格级 E# 注入（P0 修订）：align 与 responder 共享同一
    evidence 列表，chunk_id → E# 直接映射。返回 (注入后的表, 冲突行数)。"""
    table = state.get("compare_table") or {}
    chunk2eid = {h.get("chunk_id"): f"E{i}" for i, h in enumerate(hits, 1)}
    for row in table.get("rows", []):
        for cell in row.get("cells", []):
            cid = cell.get("chunk_id")
            if cid and cid in chunk2eid:
                cell["eid"] = chunk2eid[cid]
    n_conf = sum(1 for row in table.get("rows", []) if row.get("conflict"))
    return table, n_conf


def _compare_covered_papers(claims: list[dict], eid_map: dict[int, dict]) -> set[str]:
    """叙述 claims 的 supports 覆盖到的 paper_id 集合（单侧对称 guardrail 用）。"""
    covered: set[str] = set()
    for c in claims:
        for s in c.get("support", []):
            e = str(s.get("eid", ""))
            if e[1:].isdigit() and int(e[1:]) in eid_map:
                covered.add(eid_map[int(e[1:])].get("paper_id"))
    return covered


def responder_node(state: AgentState, config=None) -> dict:
    q = _queue(config)
    question = state["question"]
    intent_type = state.get("intent", {}).get("type", "qa_single")
    agent = state.get("agent", "reader")
    retry_prompt = state.get("retry_prompt", "")
    prev_answer = state.get("answer", "")
    guardrails: list[str] = []
    is_compare = agent == "compare"
    is_general = state.get("doc_mode") == "general"
    refusal_chitchat = REFUSAL_CHITCHAT_GENERAL if is_general else REFUSAL_CHITCHAT
    no_evidence = NO_EVIDENCE_GENERAL if is_general else NO_EVIDENCE
    # 分级作答（v2.3.0）：子问题清单 + 证据缺失面（qa 路径消费；compare/writer/graph 自有覆盖机制）
    plan_aspects, missing_aspects = _aspect_coverage(state)
    # 时序生态（第 2 步）：时间窗与时效画像提前就绪（finish 闭包在任何早退路径可用）。
    # 有窗才计算——无窗问题链路逐字节一致；freshness 只在有窗时注入锚点。
    window = PubWindow.from_dict((state.get("plan", {}) or {}).get("time_window"))
    ev_hits = state.get("evidence", [])
    if window is not None and ev_hits:
        # 复检中6：freshness_for 的读库失败**不得炸回答节点**——「不阻断问答」的
        # 承诺此前只覆盖 library_years 层；这里失败时降级为无时效画像（锚点
        # freshness=None = 未知口径，前端自动隐藏时效行）。
        try:
            _fresh = freshness_for([h.get("paper_id", "") for h in ev_hits])
        except Exception as e:  # noqa: BLE001 —— 画像失败不影响作答主链路
            logger.warning(f"responder freshness_for 失败 → 无时效画像: "
                           f"{type(e).__name__}: {e}", module="respond")
            _fresh = {}
        ev_hits = [{**h, "freshness": _fresh.get(h.get("paper_id", ""))} for h in ev_hits]
    # 模块七：记忆时间线注入（qa 路径消费；提前占位保证 finish 闭包在任何早退路径可用）
    memory_block, m_anchors = "", {}
    if state.get("use_memory", True):
        from ..memory.retrieve import build_memory_block
        memory_block, m_anchors, m_gate = build_memory_block(
            question, doc_mode=state.get("doc_mode", "paper"))
    else:
        m_gate = {"trigger": False}

    def _time_outputs(answer: str) -> tuple[dict, list[str]]:
        """有窗时的 final 附件：(time_window/time_check 载荷, 追加 guardrails)。

        time_check 按回答实际引用的 E# 判（claims 之前的引用后验已完成——剔除非法
        编号后仍可能引用窗外证据）；papers 按 Evidence Pack 去重后的论文清单分组。"""
        if window is None:
            return {}, []
        cited = sorted({int(n) for n in re.findall(r"\[E(\d+)\]", answer or "")})
        ev = {i: h for i, h in enumerate(ev_hits, 1)}
        outside = [f"E{n}" for n in cited if ev.get(n, {}).get("in_window") is False]
        undated = [f"E{n}" for n in cited if not ev.get(n, {}).get("year")]
        papers: dict[str, list[str]] = {"in": [], "outside": [], "undated": []}
        seen_pids: set[str] = set()
        for h in ev_hits:
            pid = h.get("paper_id", "")
            if not pid or pid in seen_pids:
                continue
            seen_pids.add(pid)
            iw = h.get("in_window")
            key = "outside" if iw is False else ("undated" if iw is None else "in")
            papers[key].append(pid)
        payload = {**window.to_dict(), "papers": papers}
        guards = [f"time_window_mismatch:{','.join(outside)}"] if outside else []
        return {"time_window": payload,
                "time_check": {"outside": outside, "undated": undated}}, guards

    def finish(answer: str, claims: list[dict], mode: str, summary: str,
               partial_missing: list[str] | None = None) -> dict:
        tw_out, tw_guards = _time_outputs(answer)
        guardrails.extend(tw_guards)
        card = trace_card("responder", "生成回答", summary,
                          {"mode": mode, "claims": len(claims), "agent": agent,
                           **({"partial_missing": partial_missing} if partial_missing else {})})
        _emit(config, card)
        out: dict = {"answer": answer, "claims": claims, "mode": mode,
                     "guardrails": guardrails, "trace": [card], "retry_prompt": "",
                     "anchors": build_anchors({i: h for i, h in
                                               enumerate(ev_hits, 1)})}
        if m_anchors:
            out["memory_anchors"] = m_anchors   # M# → 会话轮次回放锚点（final 下发前端）
        if partial_missing:
            out["partial_missing"] = partial_missing
        if tw_out:
            out.update(tw_out)
        if is_compare:
            out["compare_table"] = state.get("compare_table") or {}
        return out

    if intent_type == "chitchat":
        return finish(refusal_chitchat, [], "refusal", "寒暄拒答（范围外）")

    # Agent 范围 Guardrail 拒绝（compare_entry 单篇转介 / viz 无表拒绝等）：透传收尾
    if state.get("mode") == "refusal" and prev_answer and not retry_prompt:
        return finish(prev_answer, [], "refusal", f"{AGENT_LABEL.get(agent, agent)} · 范围校验拒绝")

    # Viz：不走 chunk 证据管线，chart_spec 即产物（viz_extract 已保证其存在或已拒绝）
    if agent == "viz":
        spec = state.get("chart_spec") or {}
        if not spec:
            return finish(no_evidence, [], "none", "无图表数据")
        prov = spec.get("provenance") or {}
        n_points = len(spec.get("data") or [])
        answer = (f"已生成 **{spec.get('type', 'bar')} 图**（{n_points} 个数据点）："
                  f"数据来源 {prov.get('paper_id', '')} 第 {prov.get('page', 1)} 页"
                  f" 表格 {prov.get('table_id', '')}。"
                  f"横轴「{spec.get('x_label', '')}」，纵轴「{spec.get('y_label', '')}」。"
                  "图表已随本回答下发，可在下方查看。")
        if llm.available() and not retry_prompt:
            try:
                res = llm.chat(
                    [{"role": "system", "content":
                        "你是图表解读助手。只依据给出的 chart spec 数据写 ≤80 字的客观解读，"
                        "禁止引入 spec 之外的信息。"},
                     {"role": "user", "content": json.dumps(spec, ensure_ascii=False)}],
                    max_tokens=200, module="viz", audit_prompt=question[:100])
                insight = (res.get("text") or "").strip()
                if insight:
                    answer += "\n\n简要解读：" + insight
            except Exception:  # noqa: BLE001, S110 —— 解读失败不影响图表交付
                pass
        return finish(answer, [], "generative" if llm.available() else "extractive",
                      f"出图 · {spec.get('type')} · {n_points} 点 · 来源已标注")

    # 模块七 r9：记忆问答分流——用户历史研究问题由记忆时间线直接作答（[M#] 引用），
    # 不走论文证据环（文献问答角色框会把记忆问题错答成「论文未提及」，A/B 三轮实测）
    if m_gate.get("trigger") and m_anchors and agent == "reader":
        from ..memory import store as mem_store
        from ..memory.memory_qa import answer_from_memory
        # 盘点/历史类问题需要覆盖全部假设：检索 top-k 只带回 recency 优势的近期记忆，
        # 库内其余 hypothesis 事件并入时间线锚点（去重、统一编号），否则合成必漏报
        merged = dict(m_anchors)
        seen = {a["memory_id"] for a in merged.values()}
        nxt = len(merged) + 1
        for h in mem_store.list_events(kind="hypothesis", limit=50):
            if h["user_id"] != "local" or h["id"] in seen:
                continue
            seen.add(h["id"])
            merged[f"M{nxt}"] = {
                "memory_id": h["id"], "kind": h["kind"], "status": h["status"],
                "conversation_id": h["conversation_id"], "turn": h["turn"],
                "thread_id": h["thread_id"], "content": h["content"], "ts": h["ts"]}
            nxt += 1
        qa = answer_from_memory(question, merged)
        guardrails.append("memory_qa_path")
        return finish(qa["answer"], [],
                      "generative" if qa["mode"] == "llm" else "extractive",
                      f"记忆问答 · 时间线 {len(m_anchors)} 条（[M#] 引用）")

    hits = state.get("evidence", [])
    if not hits and agent != "graph":
        return finish(no_evidence, [], "none", "无证据 → 明确拒答")

    # Writer Guardrail：证据池不足不开写（Evidence-First）
    if agent == "writer" and len(hits) < WRITER_MIN_EVIDENCE:
        guardrails.append("writer_insufficient_evidence")
        return finish(WRITER_REFUSAL.format(n=len(hits), m=WRITER_MIN_EVIDENCE),
                      [], "refusal", f"Writer · 证据池 {len(hits)}/{WRITER_MIN_EVIDENCE} → 拒写")

    eid_map = format_context(ev_hits, time_window=window.to_dict() if window else None)[1]

    # Graph：图谱证据在元数据层，无 LLM/降级时输出确定性指标摘要（不冒充生成）
    if agent == "graph" and (state.get("degraded") or not llm.available()):
        gd = state.get("graph_data") or {}
        metrics = gd.get("metrics") or {}
        lines = [(f"引用图谱摘要（指标 backend：{metrics.get('backend', 'none')}）："
                  f"库内节点 {len(gd.get('nodes', []))} 篇 · 引用边 {metrics.get('edge_count', 0)} 条 · "
                  f"外部引用 {gd.get('external_count', 0)} 条（未匹配库内论文）。")]
        for i, t in enumerate(metrics.get("nodes", [])[:3], 1):
            lines.append(f"{i}. {t.get('title', t.get('paper_id', ''))} — "
                         f"PageRank {t.get('pagerank', 0)} · 被引 {t.get('in_degree', 0)} · "
                         f"引出 {t.get('out_degree', 0)}")
        return finish("\n".join(lines), [], "extractive",
                      f"图谱指标摘要 · backend {metrics.get('backend', 'none')}")

    # 降级路径（策略②）：recover 标记 degraded → 抽取式证据模式
    if state.get("degraded"):
        answer, claims = extractive_answer(question, hits)
        try:
            refine_support_blocks(claims, hits)
        except Exception:  # noqa: BLE001, S110 —— 锚点精化失败不阻断
            pass
        return finish(answer, claims, "extractive",
                      f"工具失败降级 → 抽取式 · {len(claims)} 条论断")

    if not llm.available():
        answer, claims = extractive_answer(question, hits)
        guardrails.append("llm_unavailable_fallback")
        try:
            refine_support_blocks(claims, hits)
        except Exception:  # noqa: BLE001, S110 —— 锚点精化失败不阻断
            pass
        return finish(answer, claims, "extractive",
                      f"抽取式降级 · {len(claims)} 条论断")

    # 生成式（含策略③重生成）：按 Agent 选合成通道 → 流式输出 → 引用后验 → ClaimTrace
    # 双模式：普通文档走 *_general 提示词槽位（与学术槽位并存、互不覆盖）
    language = state.get("language") or "zh"   # 语言边界 guardrail（4.5）
    _slot_by_module = {"compare": ("compare", "system_compare_general" if is_general
                                   else "system_compare"),
                       "writer": ("writer", "system_writer"),
                       "graph": ("graph", "system_graph")}
    pv_module, pv_slot = _slot_by_module.get(agent if not is_compare else "compare",
                                             ("qa", "system_qa_general" if is_general
                                              else "system_qa"))
    prompt_version = prompts.prompt_version(pv_module, pv_slot)
    if is_compare:
        messages = build_compare_messages(question, state.get("compare_table"), hits,
                                          language=language,
                                          doc_mode=state.get("doc_mode", "paper"),
                                          time_window=window.to_dict() if window else None)
    elif agent == "writer":
        # Writer：大纲先行（artifact 下发），正文随后按同一大纲流式生成
        aspects = list(dict.fromkeys(
            s.get("aspect") or s.get("query", "") for s in state.get("plan", {}).get("steps", [])))
        outline = {"title": question[:40],
                   "sections": [a for a in aspects if a][:5] or ["背景", "要点", "结论"]}
        _emit_event(config, "artifact", {"kind": "outline", "outline": outline})
        messages = build_writer_messages(question, outline, hits, language=language)
    elif agent == "graph":
        messages = build_graph_messages(state.get("graph_data", {}).get("metrics", {}),
                                        question, hits, language=language)
    else:
        messages = build_qa_messages(question, hits, language=language,
                                     doc_mode=state.get("doc_mode", "paper"),
                                     aspects=plan_aspects or None,
                                     missing=missing_aspects or None,
                                     memory_block=memory_block,
                                     time_note=f"时间窗 {window.label()}" if window else "",
                                     time_window=window.to_dict() if window else None)
    if retry_prompt and prev_answer:
        # recover 注入的纠错反馈：上一轮答案 + 具体违规点，定向修复而非盲重试
        messages += [{"role": "assistant", "content": prev_answer},
                     {"role": "user", "content": retry_prompt}]
    # 深度思考（ChatGLM 模式）：仅 responder 流式启用——UI per-request 开关（state.thinking，
    # 进 checkpoint 续跑保留）+ 全局熔断（settings.llm_qa_thinking）。思考 token 预算与正文
    # 共用 max_tokens（Ark 口径）：实测 4000 会被长推理吃满（2071 字推理 → 正文仅 124 字被
    # length 掐断 → 残句触发 partial_refusal_trimmed 裁成空答案），故上调 12000。
    thinking_on = bool(state.get("thinking", True)) and settings.llm_qa_thinking
    tid = ((config or {}).get("configurable") or {}).get("thread_id") or ""
    on_reason = (lambda t: q.put(("reasoning_delta", {"text": t}))) if q is not None else None
    # 用户停止：下沉到 stream_chat 逐 SSE 行检查——思维链阶段（无正文 piece）也即时生效
    should_stop = (lambda: bool(tid) and cancel_mod.is_cancelled(tid)) if tid else None
    parts: list[str] = []
    streamed = False
    stopped = False
    try:
        for piece in llm.stream_chat(messages, max_tokens=12000 if thinking_on else 1500,
                                     module=pv_module, audit_prompt=question,
                                     prompt_version=prompt_version, thinking=thinking_on,
                                     on_reasoning=on_reason, should_stop=should_stop):
            streamed = True
            parts.append(piece)
            if q is not None:
                q.put(("delta", {"text": piece}))
    except Exception:  # noqa: BLE001 —— 流中断走同步兜底
        streamed = False
    answer = "".join(parts)
    if should_stop is not None and should_stop():
        stopped = True
    if stopped:
        # 已停止：以已生成部分收尾（不回退非流式补全——那等于违背用户的停止指令）；
        # verifier/claims 照常校验已显示部分，与前端所见一致
        guardrails.append("user_stopped")
        if not answer.strip():
            answer = "（已手动停止生成，本次未产出内容。）"
            if q is not None:
                q.put(("delta", {"text": answer}))
    elif not streamed or not answer.strip():
        res = llm.chat(messages, max_tokens=1500, module=pv_module, audit_prompt=question,
                       prompt_version=prompt_version)
        answer = res.get("text", "")
        if answer and q is not None:
            q.put(("delta", {"text": answer}))

    if not answer.strip():
        # 策略②：生成工具失败 → 交 recover 降级；恢复预算尽则就地抽取式
        if state.get("recover_count", 0) < MAX_RECOVER:
            card = trace_card("responder", "生成回答", "生成失败（空响应）→ 请求恢复降级",
                              {"mode": "pending_degrade"})
            _emit(config, card)
            return {"pending_failure": {"kind": "tool_failure", "detail": "LLM 空响应/调用失败"},
                    "failures": [{"node": "responder", "kind": "tool_failure",
                                  "detail": "llm_empty_response"}],
                    "guardrails": ["llm_call_failed"], "trace": [card],
                    "retry_prompt": ""}
        answer, claims = extractive_answer(question, hits)
        guardrails.append("tool_failure_degraded")
        return finish(answer, claims, "extractive", "生成失败且恢复预算用尽 → 就地抽取式")

    answer, cited_guards = validate_citations(answer, eid_map)
    guardrails += cited_guards
    # 模块七：[M#] 独立编号校验（L1 存在性 + 无效剔除；不参与 L2/重生成，清单 §2.9）
    if m_anchors:
        answer, m_guards = validate_memory_citations(answer, len(m_anchors))
        guardrails += m_guards

    # 拒答语义（Round6 修复「自相矛盾输出」）：LLM 偶发在**已带 [E#] 引用的主体**
    # 末尾追加「未找到依据」模板句（对未覆盖子问题的诚实说明被误拼接）。旧逻辑
    # 字符串匹配整条判 refusal + claims=[] → 用户看到「有引用的回答」+「没找到」
    # 的矛盾、回答覆盖被拉低。现分级：
    #   a) 主体有 [E#] 引用 → 剥离尾部矛盾句，正常走 claims 校验（guardrail 如实记录）；
    #   b) 全文无引用且含拒答模板 → 才是真正的「证据不足拒答」。
    _REFUSAL_MARK = "未找到依据"
    has_citations = bool(re.search(r"\[E\d+\]", answer))
    if _REFUSAL_MARK in answer and has_citations:
        lines = [ln for ln in answer.splitlines() if _REFUSAL_MARK not in ln]
        answer = "\n".join(lines).rstrip()
        if _REFUSAL_MARK in answer:   # 模板句嵌在行中间（罕见）→ 整段截断到首次出现
            answer = answer.split(_REFUSAL_MARK, 1)[0].rstrip()
        guardrails.append("partial_refusal_trimmed")
    elif _REFUSAL_MARK in answer and not has_citations:
        # 全文无引用的真拒答：不进重写环（合法无引用），附「最接近的 3 条证据」；
        # v2.3.0：缺失面如实点名（「X 未在文档中找到明确表述」）——用户不再看到
        # 「明明有相关内容却说没有」的笼统拒答
        answer += near_evidence_block(hits, missing=missing_aspects or None)
        return finish(answer, [], "refusal", "证据不足拒答 · 已附最近证据供人工判断")

    invalid = [g for g in cited_guards
               if g == "no_citation_found" or g.startswith("invalid_citation:E")]
    if invalid:
        # 策略③：格式非法 → 交 recover 定向重生成；预算尽则警告放行
        if (state.get("regen_count", 0) < MAX_REGEN
                and state.get("recover_count", 0) < MAX_RECOVER):
            invalid_eids = [f"E{g.split(':E', 1)[1]}" for g in cited_guards
                            if g.startswith("invalid_citation:E")]
            card = trace_card("responder", "生成回答",
                              f"引用校验未通过（{len(invalid)} 项）→ 请求定向重生成",
                              {"mode": "pending_regen", "invalid": invalid})
            _emit(config, card)
            return {"answer": answer, "mode": "generative",
                    "pending_failure": {"kind": "format_invalid",
                                        "invalid_eids": invalid_eids},
                    "failures": [{"node": "responder", "kind": "format_invalid",
                                  "detail": ";".join(invalid)[:120]}],
                    "guardrails": guardrails, "trace": [card], "retry_prompt": ""}
        guardrails.append("format_accept_with_warning")
        answer += "\n\n> ⚠️ 该回答未通过引用后验校验（无有效证据编号锚点），请人工核对原文。"

    claims, eid_map_claims = llm_claims(answer, hits)
    # 四层防御④：L2 引文子串 / L3 数值实体 / L4 语义 judge（L1 已在 validate_citations 完成）
    claims, verify_guards = verify_claims(claims, eid_map_claims)
    guardrails += verify_guards

    # 细粒度锚点（P0）：support 的 quote 定位回原句 DocIR 块（block_id/block_bbox）；
    # 失败不阻断——support 保持 chunk 级 E# 锚点（诚实回退）
    try:
        refine_support_blocks(claims, hits)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"support 块级锚点精化失败: {type(e).__name__}: {e}", module="responder")

    # Round6 口径细分（修复「40 条 unsupported 混口径」）：有 E# 引用但块级锚点
    # 缺失的论断标 claim_kind=inference（LLM 归纳性陈述，引用层可信、块级未定位）；
    # 与无任何支撑的 unsupported（fabrication 风险类）区分。不改变 status 判定、
    # 不减分母——只给前端/评测一个诚实的细分维度。
    for c in claims:
        if c.get("status") in ("supported", "needs_check") and c.get("support")                 and not any(s.get("block_id") or s.get("block_ids") for s in c["support"]):
            c["claim_kind"] = "inference"

    def verify_note() -> str:
        n_check = sum(1 for c in claims if c.get("status") == "needs_check")
        n_unsup = sum(1 for c in claims if c.get("status") == "unsupported")
        note = " · L1-L4 校验完成"
        if n_check:
            note += f" · {n_check} 条需核对"
        if n_unsup:
            note += f" · {n_unsup} 条无支撑"
        return note

    if is_compare:
        # 格级 E#（P0 修订）：单元格落到 Evidence Pack 后即可点击直通原文
        table, n_conf = _inject_compare_eids(state, hits)
        if n_conf:
            guardrails.append(f"compare_conflict:{n_conf}")
        # 单侧对称 guardrail：叙述 supports 必须覆盖全部选文（防一篇占满另一篇被脑补）
        planned = [p for p in state.get("paper_ids", []) if p]
        covered = _compare_covered_papers(claims, eid_map) & set(planned)
        if planned and len(covered) < len(planned):
            guardrails.append(f"compare_one_sided:{len(covered)}/{len(planned)}")
        state["compare_table"] = table   # 带 eid/conflict 的表随 finish 透传
        return finish(answer, claims, "generative",
                      f"对比合成 · {len(claims)} 条论断{verify_note()} · 维度表已下发")
    if agent == "writer":
        # P0-6：final 必须携带 outline（runner._push_success 有透传、前端 OutlineView 就绪，
        # 旧代码只发 artifact 事件——刷新后前端拿不到大纲 = 断链）
        return {**finish(answer, claims, "generative",
                         f"写作完成 · {len(claims)} 条论断{verify_note()} · 大纲已下发"),
                "outline": outline}
    if agent == "graph":
        return finish(answer, [], "generative",
                      "图谱综述 · 指标来自 references 元数据真实计算")
    # v2.3.0 部分回答：有据可答面已正常作答、缺失面由 responder 按 <coverage_note>
    # 单列「未能回答的部分」——guardrail 如实记录覆盖比，final 携带缺失面清单（前端徽标）
    if missing_aspects and re.search(r"\[E\d+\]", answer):
        covered_n = len(plan_aspects) - len(missing_aspects)
        guardrails.append(f"partial_answer:{covered_n}/{len(plan_aspects)}")
        return finish(answer, claims, "generative",
                      f"生成式 · {len(claims)} 条论断{verify_note()}"
                      f" · 部分回答 {covered_n}/{len(plan_aspects)} 面",
                      partial_missing=missing_aspects)
    return finish(answer, claims, "generative",
                  f"生成式 · {len(claims)} 条论断{verify_note()}")


# ---------------- 工具：审计路径 ----------------

def graph_path(trace: list[dict]) -> str:
    return ">".join(dict.fromkeys(c.get("node", "?") for c in trace))
