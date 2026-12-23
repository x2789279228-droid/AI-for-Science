"""Verifier 节点（R5 自 nodes.py 逐字迁出）：充分性判定 + 逐面可答性 judge。"""
from __future__ import annotations

from ...config import settings
from ...llm import client as llm
from ...log import logger
from ...rag.answering import (
    format_context,
)
from ...rag.answering.compose import CONTEXT_CAP
from ..events import _emit, _emit_event
from ..state import (
    AgentState,
    trace_card,
)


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
                 + f"\n\n证据包：\n{context[:CONTEXT_CAP]}"}],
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
    # V4 轨迹评测：失败分类协议事件（retrieval_miss；恢复策略由 recover 事件给出）
    _emit_event(config, "failure", {"kind": "retrieval_miss", "detail": f"{verdict}:missing",
                                    "missing": missing_sorted})
    out = {"pending_failure": {"kind": "insufficient_evidence", "missing": missing_sorted,
                               "node": "verifier"},
           "failures": [{"node": "verifier", "kind": "insufficient_evidence",
                         "detail": f"{verdict}:missing:{','.join(missing_sorted)}"[:120]}],
           "trace": [card],
           "aspect_verdicts": out_extra.get("aspect_verdicts")}   # 恒写回（含 None）
    if guardrails:
        out["guardrails"] = guardrails
    return out
