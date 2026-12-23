"""Planner 节点（R5 自 nodes.py 逐字迁出）：检索面规划。

规划路径三级（仅模型路径的 plan 带 source="model"，前端据此标注「模型规划」）：
1. Function Calling —— 模型经 OpenAI tools 协议自主选工具、定参数（nodes/react.py）：
   kb_search 调用成为计划步骤，其他工具调用随 plan.extra_calls 交 executor 执行
2. JSON 改写（legacy）—— 端点不支持 tools 时（SCHOLAR_TOOL_CALLING=off，或 auto 判定
   不支持）的原有路径：LLM 只改写每个检索面的查询词，步骤结构由代码决定
3. 规则（rule）—— fast_path / LLM 不可用 / 模型未给出调用 / 改写失败：aspects × paper_ids
"""
from __future__ import annotations

import os
import re

from ... import db
from ...config import settings
from ...llm import client as llm
from ...rag.timewindow import parse_pub_window
from ..events import _emit, _emit_event
from ..state import (
    AgentState,
    Step,
    trace_card,
)
from . import react
from .common import _plan_step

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


def _paper_labels(paper_ids: list[str]) -> list[tuple[str, str]]:
    """paper_id → 标题：让模型知道每个 id 是什么论文（选哪篇、怎么写查询词都靠它）。
    读库失败回退只给 id——规划不应因为取标题失败而中断。"""
    try:
        qm = ",".join("?" * len(paper_ids))
        rows = db.query(f"SELECT id, title FROM papers WHERE id IN ({qm})", tuple(paper_ids))
        titles = {r["id"]: (r["title"] or "") for r in rows}
    except Exception:  # noqa: BLE001 —— 标题是锦上添花，取不到就只给 id
        titles = {}
    return [(pid, titles.get(pid, "")[:60]) for pid in paper_ids]


def _plan_with_tools(state: AgentState, question: str, paper_ids: list[str],
                     aspects: list[str], intent: dict, retries: int, config) -> dict:
    """Function Calling 规划：模型 tool_calls → (计划步骤, 非检索类调用)。

    模型规划得再薄也不能比规则计划差：给定检索面里没有任何模型检索覆盖的，按规则补一步
    （检索面覆盖兜底）。被拒绝的调用（参数非法 / 越权 paper_id / 未开放的工具）不静默
    丢弃——发失败事件进 trace，并把错误作为观察留给复盘轮回喂模型自纠。
    """
    agent = state.get("agent", "reader")
    has_cjk = any(re.search(r"[\u4e00-\u9fff]", a or "") for a in aspects)
    decision = react.plan_round(
        question=question, paper_labels=_paper_labels(paper_ids), aspects=aspects,
        tools=react.offered_tools(agent),
        # v2.3.0 查询语言修正：普通文档/中文面必须用中文关键词查询（见 _legacy_steps 注释）
        zh_mode=state.get("doc_mode") == "general" or has_cjk,
        is_compare=intent.get("type") == "qa_compare", max_calls=MAX_FANOUT,
        temperature=0.3 if retries > 0 else 0.0)
    out: dict = {"steps": [], "extra_calls": [], "thought": decision.thought, "react": None,
                 "guardrails": [], "unsupported": decision.unsupported,
                 "calls": [{"name": c["name"], "arguments": c["arguments"]}
                           for c in decision.tool_calls]}
    if not decision.tool_calls:
        return out
    steps, extras, rejected = react.calls_to_steps(
        decision.tool_calls, agent=agent, paper_ids=paper_ids,
        default_aspect=aspects[0] if aspects else question)
    rejected_obs = react.emit_rejected(config, rejected, agent=agent, round_no=retries + 1)
    if rejected:
        out["guardrails"].append(f"react_rejected:{len(rejected)}")
    covered = {s["aspect"] for s in steps}
    missing = [a for a in aspects if a and a not in covered]
    if missing:
        steps += [{"paper_id": pid, "query": a, "aspect": a,
                   "tool": "kb_search", "decision": "rule"} for a in missing for pid in paper_ids]
        out["guardrails"].append("react_aspect_backfill")
    steps, trunc = _cap_steps(steps)
    if trunc:
        out["guardrails"].append("fanout_truncated")
    # searched：模型自己是否发起了检索。只调了辅助工具（如先 get_meta 再打算检索）的顺序规划
    # 需要一次复盘机会去执行它设想的下一步——executor 据 extra_calls 非空且 searched=False 触发
    out.update(steps=steps, extra_calls=extras, searched=any(s.get("decision") == "model" for s in steps),
               react={"messages": decision.messages, "observations": rejected_obs})
    return out


def _legacy_steps(question: str, paper_ids: list[str], aspects: list[str], intent: dict,
                  retries: int, is_general: bool) -> tuple[list[Step], list[str]]:
    """legacy：LLM 把 aspects 细化为更可检索的子查询（重规划时换温度求变体）。

    端点不支持 Function Calling 时的兜底路径——逻辑与 R5 版 planner 的 LLM 分支逐字一致。
    返回 (改写后的 steps, guardrails)；改写失败返回空 steps，调用方保留规则计划。
    """
    guardrails: list[str] = []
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
        return steps, guardrails
    guardrails.append("planner_llm_fallback")
    return [], guardrails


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
    source = "rule"                      # plan.source：model / legacy / rule
    extra_calls: list[dict] = []
    thought = ""
    react_ctx: dict | None = None

    # LLM 可用时：Function Calling 让模型自主选工具（fast_path 跳过——原问题直检省 ~1.1s）；
    # 端点不支持 tools 时退回 JSON 改写。快路径（router 判定，见 router_node）不走任何 LLM。
    if state.get("fast_path"):
        guardrails.append("fast_path_plan")
    elif llm.available() and len(paper_ids) > 0:
        skip_legacy = False
        if react.tool_calling_enabled():
            fc = _plan_with_tools(state, question, paper_ids, aspects, intent, retries, config)
            guardrails += fc["guardrails"]
            if fc["unsupported"]:
                # 端点对带 tools 的请求回了 4xx：本轮已标记不支持，退回 JSON 改写
                guardrails.append("react_tool_calling_unsupported")
            elif fc["steps"]:
                steps, extra_calls, thought = fc["steps"], fc["extra_calls"], fc["thought"]
                react_ctx = fc["react"]
                source = "model"
                skip_legacy = True
            else:
                # 模型没有给出任何工具调用（把规划答成了散文）：规则计划兜底，不再多花一次 LLM
                guardrails.append("react_no_tool_calls")
                skip_legacy = True
        if not skip_legacy:
            llm_steps, llm_guards = _legacy_steps(question, paper_ids, aspects, intent,
                                                  retries, is_general)
            guardrails += llm_guards
            if llm_steps:
                steps = llm_steps
                source = "legacy"

    # step_id 分配（Trace 时间线）：round = retries+1；重检索轮由 recover① 另行分配
    round_no = retries + 1
    for i, s in enumerate(steps, 1):
        s["step_id"] = f"s{round_no}-{i}"
    plan: dict = {"steps": steps, "mode": mode}
    if source == "model":
        plan.update(source=source, round=round_no, extra_calls=extra_calls,
                    searched=fc["searched"])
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
    # P4#2（性能优化方针 12-23）：fan_out 前把全部 step 查询一次批量预热进查询向量
    # 缓存——后续每路 retrieve_task 直接命中，N 路串行 embedding 往返移出关键路径。
    # 嵌入后端 off/失败自动 no-op（各路照旧现场取向量）。
    if settings.query_prefetch_enabled:
        try:
            from ...rag.indexing.dense import prefetch_query_vectors
            prefetch_query_vectors([s.get("query", "") for s in steps])
        except Exception:  # noqa: S110, BLE001 —— 预热是优化不是依赖
            pass
    tw_label = f" · 时间窗 {time_window.label()}" if time_window else ""
    title = "任务规划" + ("（重规划）" if retries > 0 else "")
    truncated = "fanout_truncated" in guardrails
    card = trace_card("planner", title,
                      ("模型规划 · " if source == "model" else "")
                      + f"{len(steps)} 步 · {len(paper_ids)} 篇 × {len(aspects)} 面"
                      + (" · 扇出已截断" if truncated else "") + tw_label,
                      {"steps": steps, "truncated": truncated,
                       **({"time_window": plan["time_window"]} if time_window else {}),
                       # 模型路径：trace 卡带模型的原样 tool_calls 与一句理由（回答区管线卡片可见）
                       **({"source": source, "thought": thought,
                           "tool_calls": fc["calls"]} if source == "model" else {})})
    _emit(config, card)
    _emit_event(config, "plan", {"round": round_no, "mode": mode,
                                 "steps": [_plan_step(s) for s in steps],
                                 **({"time_window": plan["time_window"]} if time_window else {}),
                                 **({"source": "model", "thought": thought}
                                    if source == "model" else {})})
    out = {"plan": plan, "trace": [card], "guardrails": guardrails}
    if react_ctx is not None:
        out["react"] = react_ctx
    return out
