"""Planner 节点（R5 自 nodes.py 逐字迁出）：检索面规划（LLM+规则回退）。"""
from __future__ import annotations

import os
import re

from ...llm import client as llm
from ...rag.timewindow import parse_pub_window
from ..events import _emit, _emit_event
from ..state import (
    AgentState,
    Step,
    trace_card,
)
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
