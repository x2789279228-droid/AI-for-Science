"""Recover 节点（R5 自 nodes.py 逐字迁出）：三策略失败恢复统一调度。"""
from __future__ import annotations

from ...llm import client as llm
from ..events import _emit, _emit_event
from ..state import (
    MAX_REGEN,
    AgentState,
    trace_card,
)
from .common import _plan_step
from .planner import _cap_steps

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
        old_steps = state.get("plan", {}).get("steps", [])
        # 各检索面在原计划里的查询（规划器改写过的措辞）：没缺失的面重建时沿用。
        # 此前所有面都用「改写表里有就用、没有就用检索面原文」——不在缺失名单里的面
        # 被打回原文，规划器的改写在重检索这一轮全部丢失
        prior_query: dict[str, str] = {}
        for s in old_steps:
            prior_query.setdefault(s.get("aspect", ""), s.get("query", ""))
        old_aspects = list(prior_query) or missing
        steps = [{"paper_id": pid, "query": rewrites.get(a) or prior_query.get(a) or a,
                  "aspect": a}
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
    # V4 轨迹评测：恢复决策协议事件（失败分类 → 策略 → 路由，eval_trace 算 recovery rate）
    _emit_event(config, "recover", {"count": recover_count, "kind": kind or "unknown",
                                    "strategy": (card.get("payload") or {}).get("strategy",
                                                                                "noop"),
                                    "route": upd["recover_route"]})
    if plan_evt is not None:
        _emit_event(config, "plan", plan_evt)
    return upd
