"""Executor 子图节点（R5 自 nodes.py 逐字迁出）：Send 并行扇出检索 + ReAct 复盘循环。

检索步骤经注册表 call_tool 派发（白名单/计时/重试与其它工具统一）；tool_call/tool_result
协议事件由 retrieve_task 自发——它带命中数/refs/通道的富事件，故 call_tool 关闭内置事件。
ReAct 循环（react_refine_loop）由 graph.executor_node 包装节点调用：图拓扑是 golden 契约，
循环是节点内的 Python 循环。
"""
from __future__ import annotations

import re
import time

from langgraph.types import Send

from ... import db
from ...log import logger
from ...rag import indexing
from ...rag.timewindow import PubWindow, library_years
from ..events import _emit, _emit_event
from ..state import (
    AgentState,
    Step,
    trace_card,
)
from ..tools import EXTERNAL_TOOLS, call_tool, is_boilerplate_hit
from . import react
from .common import _plan_step
from .planner import MAX_FANOUT, _cap_steps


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
                                   "agent": state.get("agent", "reader"),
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
    # top_k：模型指定了用模型的（钳制 1–30），否则按重检索轮次推导
    step_id = step.get("step_id", "")
    question = payload.get("question", "")
    agent = payload.get("agent", "reader")
    tool = step.get("tool", "kb_search")
    try:
        top_k = int(step.get("top_k") or 0)
    except (TypeError, ValueError):
        top_k = 0
    top_k = min(30, top_k) if top_k >= 1 else 10 + retries * 6   # 重检索时放宽召回
    t_call = time.time()
    args = {"paper_id": step["paper_id"], "query": step["query"], "top_k": top_k}
    call_evt: dict = {"step_id": step_id, "tool": tool, "agent": agent, "args": dict(args),
                      "decision": step.get("decision", "rule")}
    if step.get("decision") == "model":
        # 模型亲选的调用：trace 带它给的原始参数（含 aspect 元数据）与 tool_call id
        call_evt["args"]["aspect"] = step.get("aspect", "")
        call_evt["call_id"] = step.get("call_id", "")
    _emit_event(config, "tool_call", call_evt)
    guardrails: list[str] = []
    failures: list[dict] = []
    # 经注册表派发（白名单/计时/重试与其它工具统一）；协议事件由此处自发
    res = call_tool(agent, tool, config, step_id=step_id, emit_events=False, **args)
    if res.get("ok"):
        search = res["data"]
    else:  # 策略②：混合检索故障 → BM25 单通道降级
        hits = indexing.fts_search([step["paper_id"]], step["query"], top_k=top_k)
        search = {"hits": hits, "channels": ["bm25"], "bm25_count": len(hits), "dense_count": 0}
        guardrails.append("retrieval_degraded:bm25_only")
        failures.append({"node": "retrieve_task", "kind": "tool_failure",
                         "detail": f"hybrid_search:{res.get('error', '')}"[:120]})
    # 引用意图（细粒度 P0）：[n]/参考文献 类问题 → references 表伪命中补入
    # （中文引用问句对英文参考文献正文是 BM25/dense 双盲区——结构化表是唯一可靠来源）
    if _CITE_INTENT.search(question or "") or _CITE_INTENT.search(step.get("query", "")):
        ref_hits = _citation_reference_hits(step["paper_id"])
        if ref_hits:
            search["hits"] = list(search["hits"]) + ref_hits
            # 通道标记跟着真正的参考文献伪命中走（此前写在下面的样板重排分支里：
            # 有伪命中不标、只有样板重排却标成走了参考文献通道）
            search["channels"] = sorted(set(search.get("channels", []) + ["references"]))
    # 样板降级（Round6-P1）：版权/许可块移到分支列表尾部（只重排不删除——无更好
    # 候选时仍可入池）；RRF 按位次给分，样板块不再挤进 Evidence Pack 头部
    _boil = [h for h in search["hits"] if is_boilerplate_hit(h.get("text") or "")]
    if _boil and len(_boil) < len(search["hits"]):
        search["hits"] = ([h for h in search["hits"] if not is_boilerplate_hit(h.get("text") or "")]
                          + _boil)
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
    # step_id 随命中走：fuse 的「每步保底」要知道一块是哪个规划步检索到的
    tagged = [{**h, "aspect": step["aspect"], "query": step["query"],
               "step_id": step.get("step_id", "")} for h in search["hits"]]
    stat = {"paper_id": step["paper_id"], "query": step["query"], "aspect": step["aspect"],
            "hits": len(tagged), "channels": search["channels"],
            "bm25": search["bm25_count"], "dense": search["dense_count"],
            "step_id": step_id}   # ReAct 复盘按 step_id 对回模型的 tool_call id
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


def _extra_summary(name: str, data: dict) -> str:
    """非检索类工具的 trace 摘要（tool_result.summary，时间线行直接可见）。"""
    if name == "get_meta":
        return (f"《{(data.get('title') or '')[:30]}》 · {data.get('arxiv_id') or '非 arXiv'}"
                f" · {data.get('page_count') or '?'} 页")
    if name == "citation_graph":
        return f"{len(data.get('nodes') or [])} 个节点 · {len(data.get('edges') or [])} 条引用边"
    if name == "arxiv_search":
        return f"{len(data.get('entries') or [])} 篇 · 来源 {data.get('source', '')}"
    if name == "github_repro":
        return f"{len(data.get('repos') or [])} 个仓库 · 来源 {data.get('source', '')}"
    return "调用成功"


def run_extra_calls(agent: str, calls: list[dict], config, *, round_no: int) -> dict:
    """模型选的非检索类工具（get_meta / citation_graph / 外部 API）：注册表直调。

    step_id 不在计划里 → TracePanel 以独立工具行渲染。结果写入 tool_results（外部工具
    结果供 responder 以 <tool_notes> 引用），并生成观察供 ReAct 复盘轮回喂模型。失败只记
    trace 与失败观察——它们是补充信息，不走 recover 降级（证据链只认 kb_search）。
    外部 API 在问答路径里用短超时且不自动重试（工具默认 30s + 重试一次是离线任务口径）：
    要不要重来由模型在复盘轮看到失败观察后自己决定。"""
    out: dict = {"tool_results": [], "trace": [], "failures": [], "observations": [], "failed": False}
    for i, c in enumerate(calls, 1):
        name = c.get("name", "")
        call_id = c.get("call_id", "")
        args = c.get("args") or {}
        step_id = f"r{round_no}-{name}-{i}"
        react.emit_tool_call(config, step_id=step_id, tool=name, agent=agent, args=args,
                             call_id=call_id)
        external = name in EXTERNAL_TOOLS
        res = call_tool(agent, name, config, step_id=step_id, emit_events=False,
                        retries=0 if external else None, **args,
                        **({"timeout": react.EXTERNAL_TIMEOUT_S[name]} if external else {}))
        data = res.get("data")
        # 外部工具自带内层 ok（断网且无缓存时 ok=False）——外层成功不等于拿到结果
        ok = bool(res.get("ok")) and not (isinstance(data, dict) and data.get("ok") is False)
        out["failed"] = out["failed"] or not ok
        error = "" if ok else str(res.get("error") or (data or {}).get("error") or "tool_failed")
        compact = react.compact_result(name, data) if isinstance(data, dict) else None
        out["tool_results"].append({"call_id": call_id, "tool": name, "args": args, "ok": ok,
                                    "external": external, "data": compact,
                                    "error": error[:160]})
        summary = _extra_summary(name, data) if ok else f"{agent} 调用失败 · {error}"
        react.emit_tool_result(config, step_id=step_id, tool=name, agent=agent, ok=ok,
                               summary=summary, elapsed_ms=int(res.get("elapsed_ms", 0)),
                               error=error, payload={"result": compact} if compact is not None else None)
        out["trace"].append(res.get("trace_card") or
                            trace_card("tool", f"工具·{name}", summary, {"tool": name, "agent": agent}))
        if not ok:
            out["failures"].append({"node": "tool", "kind": "tool_failure",
                                    "detail": f"{name}:{error}"[:120]})
        out["observations"].append(react.observation(
            call_id, {"tool": name, "ok": ok,
                      "result": compact if ok else error}))
    return out


def _merge(acc: dict, out: dict) -> None:
    """子图/工具调用结果并入累积器：列表键累加，evidence 取最新一次融合结果。"""
    for key in ("trace", "guardrails", "failures", "branch_stats"):
        acc[key] = list(acc.get(key) or []) + list(out.get(key) or [])
    if out.get("evidence"):
        acc["evidence"] = out["evidence"]


def react_refine_loop(*, base: dict, cfg: dict, config, acc: dict, messages: list[dict],
                      observations: list[dict], note: str, paper_ids: list[str],
                      invoke, tool_failed: bool = False, t0: float | None = None) -> None:
    """ReAct 复盘：工具观察回喂模型 → 追加调用 → 再执行（就地累加 acc）。

    复盘轮的新步骤进同一子图再跑一遍：把此前的 raw_hits / branch_stats 作为子图输入种子，
    fuse_node 即对全部轮次的结果融合；子图返回的是「种子 + 新增」，按长度切片只取新增。
    第 2 轮受 should_refine 门控（证据充足不复盘），之后模型要继续就继续，预算
    MAX_REACT_ROUNDS 封顶；另有时间预算（t0 起算，react.time_budget_s）——外部工具慢时
    不能让复盘把首 token 拖垮。"""
    agent = base["agent"]
    plan = base["plan"]
    retries = base["retries"]
    tools = react.offered_tools(agent)
    started = time.monotonic() if t0 is None else t0
    # shown：本轮给模型看的观察。decision.messages 已含「观察 + 复盘指令」，下一轮只能接
    # **本轮新调用**的观察——把旧观察再拼一遍会产生与最新 assistant.tool_calls 对不上的
    # tool 消息，严格端点直接 400
    shown = list(observations)
    for n in range(2, react.MAX_REACT_ROUNDS + 1):
        if n == 2 and not react.should_refine(acc["branch_stats"], len(acc["evidence"]),
                                              tool_failed=tool_failed):
            return
        if time.monotonic() - started > react.time_budget_s():
            acc["guardrails"].append("react_budget_exhausted")
            return
        shown = react.ensure_tool_replies(messages, shown)
        decision = react.reflect_round(
            messages, shown, tools=tools, max_calls=MAX_FANOUT,
            audit_prompt=base.get("question", "")[:200], note=note)
        messages = decision.messages
        if not decision.tool_calls:
            # 模型判定证据已足：发一张复盘卡如实记录，然后收手
            card = trace_card("planner", "任务规划（ReAct 复盘）",
                              f"模型查看 {len(shown)} 条工具结果 · 判定证据充分，不再追加调用",
                              {"source": "react", "thought": decision.thought, "round": n})
            _emit(config, card)
            acc["trace"].append(card)
            acc["guardrails"].append(f"react_refine_stop:{n}")
            return
        steps, extras, rejected = react.calls_to_steps(
            decision.tool_calls, agent=agent, paper_ids=paper_ids,
            default_aspect=base.get("question", ""))
        pending = react.emit_rejected(config, rejected, agent=agent, round_no=n)
        for i, s in enumerate(steps, 1):
            s["step_id"] = f"s{retries + 1}r{n}-{i}"   # 与 recover 重检索的 s{round}-* 不冲突
        steps, trunc = _cap_steps(steps)
        if steps:
            # 只有追加了检索步骤才发 plan 事件——否则面板会多出一张「0 步」的空计划；
            # 仅调用其他工具的复盘轮由 trace 卡与独立工具行呈现
            tw = {"time_window": plan["time_window"]} if plan.get("time_window") else {}
            _emit_event(config, "plan", {"round": n, "mode": plan.get("mode", "single"),
                                         "steps": [_plan_step(s) for s in steps],
                                         "source": "react", "thought": decision.thought, **tw})
        what = (f"追加 {len(steps)} 次检索" + (f" · {len(extras)} 次工具调用" if extras else "")
                if steps else (f"追加 {len(extras)} 次工具调用" if extras else "没有可执行的调用"))
        card = trace_card("planner", "任务规划（ReAct 复盘）",
                          f"模型查看 {len(shown)} 条工具结果后{what}"
                          + (" · 扇出已截断" if trunc else ""),
                          {"source": "react", "thought": decision.thought,
                           "tool_calls": [{"name": c["name"], "arguments": c["arguments"]}
                                          for c in decision.tool_calls],
                           "steps": steps})
        _emit(config, card)
        acc["trace"].append(card)
        acc["guardrails"].append(f"react_refine:{n}")
        if trunc:
            acc["guardrails"].append("fanout_truncated")
        if extras:
            ex = run_extra_calls(agent, extras, config, round_no=n)
            acc["tool_results"] = acc.get("tool_results", []) + ex["tool_results"]
            _merge(acc, ex)
            pending += ex["observations"]
        if not steps:
            shown = pending
            continue
        n_hits, n_stats = len(acc["raw_hits"]), len(acc["branch_stats"])
        out = invoke({**base,
                      "plan": {**plan, "steps": steps, "round": n, "extra_calls": extras},
                      "raw_hits": acc["raw_hits"], "branch_stats": acc["branch_stats"]}, cfg)
        new_hits = (out.get("raw_hits") or [])[n_hits:]
        new_stats = (out.get("branch_stats") or [])[n_stats:]
        acc["raw_hits"] = out.get("raw_hits") or []
        _merge(acc, {"evidence": out.get("evidence"), "trace": out.get("trace"),
                     "guardrails": out.get("guardrails"), "failures": out.get("failures"),
                     "branch_stats": new_stats})
        obs_new, note_new = react.kb_observations(steps, new_stats, new_hits)
        shown = pending + obs_new
        note = note_new
