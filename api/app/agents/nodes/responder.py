"""Responder 节点（R5 自 nodes.py 逐字迁出，函数体保持原样）：五 Agent 应答分支 + memory 注入 + 时效输出。分支内拆留后续轮（内聚闭包结构，逐字迁出保行为）。"""
from __future__ import annotations

import json
import re
import time

from ...config import settings
from ...llm import client as llm
from ...llm import prompts
from ...log import logger
from ...rag.answering import (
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
    near_evidence_block,
    refine_support_blocks,
    validate_citations,
    validate_memory_citations,
)
from ...rag.sufficiency import assess_sufficiency, detect_conflicts
from ...rag.timewindow import PubWindow, freshness_for
from ...rag.verify import figure_readout_guard
from ...verification import bus as verification_bus
from .. import cancel as cancel_mod
from .. import thinking as thinking_mod
from ..events import _emit, _emit_event, _queue, emit_failure
from ..insights import dynamics
from ..state import (
    AGENT_LABEL,
    MAX_RECOVER,
    MAX_REGEN,
    AgentState,
    trace_card,
)
from . import react
from .verifier import _aspect_coverage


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
    # P2（性能优化方针 12-23）：思考四档 auto/off/low/deep，统一经 agents.thinking 解析
    # （auto 按题面分档；旧 bool 迁移 true→deep / false→off；含全局熔断 llm_qa_thinking）。
    effort = thinking_mod.resolve_effort(state)
    thinking_on = effort in ("low", "deep")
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
        from ...memory.retrieve import build_memory_block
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

    artifact_id = ""   # V1：证据清单 id（生成路径 seal 后赋值；闭包读取须先初始化）
    conflicts: list = []        # V3：冲突并列（生成路径 claims 后检测；闭包读取须先初始化）
    sufficiency: dict = {}      # V3：结构化充分性（同上）
    memory_conflicts: list = []  # V8：记忆×论文冲突（同上）

    def finish(answer: str, claims: list[dict], mode: str, summary: str,
               partial_missing: list[str] | None = None) -> dict:
        tw_out, tw_guards = _time_outputs(answer)
        guardrails.extend(tw_guards)
        card = trace_card("responder", "生成回答", summary,
                          {"mode": mode, "claims": len(claims), "agent": agent,
                           "thinking_effort": effort,   # P2：档位入 trace，回放/审计可归因
                           **({"partial_missing": partial_missing} if partial_missing else {})})
        _emit(config, card)
        out: dict = {"answer": answer, "claims": claims, "mode": mode,
                     "guardrails": guardrails, "trace": [card], "retry_prompt": "",
                     "anchors": build_anchors({i: h for i, h in
                                               enumerate(ev_hits, 1)})}
        if artifact_id:
            out["artifact_id"] = artifact_id   # V1：final 超集字段（旧字段全保留）
        if conflicts:
            out["conflicts"] = conflicts       # V3：冲突并列（双方论断+证据定位）
        if memory_conflicts:
            out["memory_conflicts"] = memory_conflicts   # V8：记忆×论文冲突并列
        if sufficiency and not (sufficiency.get("single_hop")
                                and sufficiency.get("verdict") == "sufficient"):
            out["sufficiency"] = sufficiency   # V3：结构化覆盖面（多跳题恒发；单跳题只在自述缺失时发）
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
        from ...memory import store as mem_store
        from ...memory.graph import timeline_conflicts
        from ...memory.memory_qa import answer_from_memory
        # 盘点/历史类问题需要覆盖全部假设：检索 top-k 只带回 recency 优势的近期记忆，
        # 库内其余**本人**假设并入时间线（去重），否则合成必漏报。
        # 并入后按发生时间重排、统一编号——「时间线」要先来后到，而不是「检索命中的
        # 在前、其余按新到旧」。m_anchors 换成合并后的全量：final 下发的就是回答能引用
        # 的全部编号（此前仍下发检索那几条，回答里的 [M7] 点开没有回放）。
        timeline = {a["memory_id"]: a for a in m_anchors.values() if a.get("memory_id")}
        for h in mem_store.list_own_events(kind="hypothesis", limit=500):
            if h["user_id"] != "local" or h["id"] in timeline:
                continue
            timeline[h["id"]] = {
                "memory_id": h["id"], "kind": h["kind"], "status": h["status"],
                "conversation_id": h["conversation_id"], "turn": h["turn"],
                "thread_id": h["thread_id"], "content": h["content"], "ts": h["ts"]}
        m_anchors = {f"M{i}": a for i, a in enumerate(
            sorted(timeline.values(), key=lambda a: a.get("ts") or 0.0), 1)}
        # V8 缺口③小步版：时间线内部矛盾不静默。记忆问答只依据时间线作答（不走论文
        # 证据环，memory×论文冲突检测在这里没有 claims 可比），但时间线自身两条事件
        # 互相反驳/取代时必须显式并列（graph 建边时已落库 refutes/supersedes，只读不判），
        # 不能都按「当前为真」陈述。确定性后缀追加在回答之后（不动 memory_refine 提示词
        # 版本），M# 沿用同一编号空间供前端芯片点击回放。
        t_conflicts = timeline_conflicts([a["memory_id"] for a in m_anchors.values()])
        qa = answer_from_memory(question, m_anchors)
        answer = qa["answer"]
        if t_conflicts:
            guardrails.append(f"memory_timeline_conflict:{len(t_conflicts)}")
            id2m = {a["memory_id"]: m for m, a in m_anchors.items() if a.get("memory_id")}
            rel_label = {"refutes": "反驳", "supersedes": "取代"}
            lines = [f"- [{id2m[p['src']]}] {rel_label.get(p['relation'], p['relation'])} "
                     f"[{id2m[p['dst']]}]（按记录时间 新→旧）" for p in t_conflicts]
            answer += ("\n\n⚠️ 你的记忆时间线里存在相互矛盾的记录，双方并列呈现、不代为裁决"
                       f"（共 {len(t_conflicts)} 对）：\n" + "\n".join(lines))
        guardrails.append("memory_qa_path")
        guardrails += qa.get("invalid", [])
        return finish(answer, [],
                      "generative" if qa["mode"] == "llm" else "extractive",
                      f"记忆问答 · 时间线 {len(m_anchors)} 条（[M#] 引用）"
                      + (f" · 时间线冲突 {len(t_conflicts)} 对" if t_conflicts else ""))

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
        # 图谱动态化：研究谱系 / 社区演化 / 主题爆发同样是计算结果（非生成内容），有则附上
        dyn_lines = dynamics.dynamics_text(gd.get("dynamics"), gd.get("titles") or {})
        if dyn_lines:
            lines += ["", dyn_lines]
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
        gd = state.get("graph_data", {})
        # 图谱动态化数据块（社区演化 / 研究谱系 / 主题爆发）：计算结果而非库内证据，
        # 有则注入 <graph_dynamics>，没有时消息与旧版一致
        messages = build_graph_messages(
            gd.get("metrics", {}), question, hits, language=language,
            dynamics_text=dynamics.dynamics_text(gd.get("dynamics"), gd.get("titles") or {}))
    else:
        # ReAct 外部工具：模型自主调用 arXiv/GitHub 的结果经 <tool_notes> 注入（非库内证据，
        # 不可标 [E#]）；没有外部结果时为空串，消息与旧版一致
        messages = build_qa_messages(question, hits, language=language,
                                     doc_mode=state.get("doc_mode", "paper"),
                                     aspects=plan_aspects or None,
                                     missing=missing_aspects or None,
                                     memory_block=memory_block,
                                     time_note=f"时间窗 {window.label()}" if window else "",
                                     time_window=window.to_dict() if window else None,
                                     tool_block=react.tool_notes_block(
                                         state.get("tool_results") or []))
    if retry_prompt and prev_answer:
        # recover 注入的纠错反馈：上一轮答案 + 具体违规点，定向修复而非盲重试
        messages += [{"role": "assistant", "content": prev_answer},
                     {"role": "user", "content": retry_prompt}]
    # 深度思考（ChatGLM 模式）：仅 responder 流式启用——档位 effort 已在节点顶部按 P2
    # 四态解析（含全局熔断）。思考 token 预算与正文共用 max_tokens（Ark 口径）：实测
    # 4000 会被长推理吃满（2071 字推理 → 正文仅 124 字被 length 掐断 → 残句触发
    # partial_refusal_trimmed 裁成空答案），故启用思考时上调 12000。
    tid = ((config or {}).get("configurable") or {}).get("thread_id") or ""
    on_reason = (lambda t: q.put(("reasoning_delta", {"text": t}))) if q is not None else None
    # 用户停止：下沉到 stream_chat 逐 SSE 行检查——思维链阶段（无正文 piece）也即时生效
    should_stop = (lambda: bool(tid) and cancel_mod.is_cancelled(tid)) if tid else None
    parts: list[str] = []
    streamed = False
    stopped = False
    stream_close: dict = {}   # stream_chat 收尾上报（评审：截断流不再冒充完整回答）
    try:
        for piece in llm.stream_chat(messages, max_tokens=12000 if thinking_on else 1500,
                                     module=pv_module, audit_prompt=question,
                                     prompt_version=prompt_version, thinking=thinking_on,
                                     reasoning_effort="low" if effort == "low" else "",
                                     audit_note=f"effort:{effort}",
                                     on_reasoning=on_reason, should_stop=should_stop,
                                     on_close=stream_close.update):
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
    elif stream_close.get("done") is False:
        # 流被截断（未收到 [DONE] 终止标记且非用户停止）：不自动重答（成本），
        # 但如实打标——前端既有 guardrail 提示条会显示，答案按已显示的部分收尾
        guardrails.append("stream_interrupted")

    if not answer.strip():
        # 策略②：生成工具失败 → 交 recover 降级；恢复预算尽则就地抽取式
        if state.get("recover_count", 0) < MAX_RECOVER:
            card = trace_card("responder", "生成回答", "生成失败（空响应）→ 请求恢复降级",
                              {"mode": "pending_degrade"})
            _emit(config, card)
            emit_failure(config, kind="tool_error", detail="llm_empty_response")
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
    # 模块七：[M#] 独立编号校验（L1 存在性 + 无效剔除；不参与 L2/重生成，清单 §2.9）。
    # 未注入记忆的轮次同样要过：此前只在 m_anchors 非空时校验，模型凭空写出的 [M3]
    # 原样留在正文里，既没有可回放的锚点，也没被记为越界引用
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
        trimmed = "\n".join(lines).rstrip()
        if not trimmed.strip():
            # 修复四轮：整条回答就是一句**带引用**的「未找到依据」（模型把证据里最接近的表述
            # 和 [E#] 写进了拒答句：「【未找到依据】…仅提及 8 块 P100 GPU[E1][E7]，未提及 TPU」）。
            # 旧逻辑把唯一一行剥掉 → 用户拿到空答案、mode 还是 generative。按拒答收尾、原文保留。
            guardrails.append("refusal_with_citations")
            answer += near_evidence_block(hits, missing=missing_aspects or None)
            return finish(answer, [], "refusal", "证据不足拒答 · 模型答复自带引用")
        answer = trimmed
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
    # 用户已手动停止：截下来的半句本来就可能没有引用，不进重生成——重生成等于违背停止
    # 指令，且取消标志还在，新一轮的流刚开头又被打断，白跑到重生成预算耗尽
    if invalid and not stopped:
        # 策略③：格式非法 → 交 recover 定向重生成；预算尽则警告放行
        if (state.get("regen_count", 0) < MAX_REGEN
                and state.get("recover_count", 0) < MAX_RECOVER):
            invalid_eids = [f"E{g.split(':E', 1)[1]}" for g in cited_guards
                            if g.startswith("invalid_citation:E")]
            card = trace_card("responder", "生成回答",
                              f"引用校验未通过（{len(invalid)} 项）→ 请求定向重生成",
                              {"mode": "pending_regen", "invalid": invalid})
            _emit(config, card)
            emit_failure(config, kind="format_invalid", detail=";".join(invalid)[:120],
                         invalid_eids=invalid_eids)
            return {"answer": answer, "mode": "generative",
                    "pending_failure": {"kind": "format_invalid",
                                        "invalid_eids": invalid_eids},
                    "failures": [{"node": "responder", "kind": "format_invalid",
                                  "detail": ";".join(invalid)[:120]}],
                    "guardrails": guardrails, "trace": [card], "retry_prompt": ""}
        guardrails.append("format_accept_with_warning")
        answer += "\n\n> ⚠️ 该回答未通过引用后验校验（无有效证据编号锚点），请人工核对原文。"

    _t_claims = time.monotonic()
    # V1（纵向拓展方针）：产物校验走总线——内部就是同一 llm_claims + verify_claims
    # 组合（不重写、不新增 LLM 调用）；timings["claims"] 由总线填 llm_claims 段耗时，
    # 校验链计时卡口径与直调一致
    _verify_timings: dict = {}
    artifact = verification_bus.verify_artifact(
        "answer", answer, hits,
        paper_ids=[p for p in state.get("paper_ids", []) if p],
        prompt_version=prompt_version, timings=_verify_timings)
    claims, eid_map_claims = artifact.claims, artifact.eid_map
    claims_ms = _verify_timings.get("claims", int((time.monotonic() - _t_claims) * 1000))
    guardrails += artifact.guardrails

    # 细粒度锚点（P0）：support 的 quote 定位回原句 DocIR 块（block_id/block_bbox）；
    # 失败不阻断——support 保持 chunk 级 E# 锚点（诚实回退）
    _t_anchor = time.monotonic()
    try:
        refine_support_blocks(claims, hits)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"support 块级锚点精化失败: {type(e).__name__}: {e}", module="responder")
    _verify_timings["claims"] = claims_ms
    _verify_timings["anchors"] = int((time.monotonic() - _t_anchor) * 1000)
    _vt = _verify_timings
    _emit(config, trace_card(
        "verify", "校验链分阶段计时",
        f"claims {_vt.get('claims', 0)}ms · L2本地 {_vt.get('l2_local', 0)}ms · "
        f"L3 {_vt.get('l3', 0)}ms · L2重抽∥L4 {_vt.get('l2_llm', 0)}ms · "
        f"锚点 {_vt.get('anchors', 0)}ms",
        dict(_vt)))

    # Round6 口径细分（修复「40 条 unsupported 混口径」）：有 E# 引用但块级锚点
    # 缺失的论断标 claim_kind=inference（LLM 归纳性陈述，引用层可信、块级未定位）；
    # 与无任何支撑的 unsupported（fabrication 风险类）区分。不改变 status 判定、
    # 不减分母——只给前端/评测一个诚实的细分维度。
    for c in claims:
        if c.get("status") in ("supported", "needs_check") and c.get("support")                 and not any(s.get("block_id") or s.get("block_ids") for s in c["support"]):
            c["claim_kind"] = "inference"

    # V1（纵向拓展方针）：证据清单落库——块级锚点与 claim_kind 定稿后才 seal，
    # manifest 里的 E# → 稳定块映射才完整。开关关/失败都不阻断回答（guardrail 如实记录）。
    artifact_id = ""
    if settings.verification_manifest:
        try:
            artifact_id = verification_bus.seal_artifact(
                artifact, text=answer, eid_map=eid_map_claims, thread_id=tid,
                paper_ids=[p for p in state.get("paper_ids", []) if p],
                model=(llm._endpoint() or ("", "", ""))[2],
                prompt_version=prompt_version,
                eval_run=bool(state.get("eval_run", False)))
        except Exception as e:  # noqa: BLE001 —— 清单失败不吞回答
            logger.warning(f"证据清单落库失败: {type(e).__name__}: {e}", module="verify")
            guardrails.append("artifact_seal_failed")

    # V3（纵向拓展方针）：冲突检测（确定性规则，复用 V2 rule_relation——同主体同指标
    # 数值不一致；改述数值相同不误报）+ 结构化充分性报告（复用 planner aspects 覆盖面）。
    # LLM 语义冲突档未启用（source 如实标 rule）；final 超集新增 conflicts/sufficiency 字段。
    # V7 读数护栏：VLM 读数未经佐证不得进入答案（纯规则，零 LLM；命中降 needs_check）
    claims, readout_guards = figure_readout_guard(answer, claims, eid_map_claims)
    guardrails += readout_guards
    conflicts = detect_conflicts(claims) if settings.answer_conflict_detect else []
    # V8 记忆冲突治理：时间线记忆 vs 论文论断的确定性冲突——并列 [M#]/[E#] 与
    # 时间戳，裁决权在用户（不静默取一边）。build_memory_block 只注入本人陈述
    # （origin=user），时间戳随锚点携带。F1：开关默认关（关 = 不调检测/无 guardrail/无字段）。
    memory_conflicts: list = []
    if m_anchors and settings.memory_conflict_detect:
        memory_ev = [{"id": a.get("memory_id"), "content": a.get("content"),
                      "origin": "user", "t_valid_from": a.get("ts"), "ts": a.get("ts")}
                     for a in m_anchors.values()]
        from ...memory.conflict import detect_memory_conflicts
        mc_diag: dict = {}
        memory_conflicts = detect_memory_conflicts(memory_ev, claims, diag=mc_diag)
        if memory_conflicts:
            guardrails.append(f"memory_conflict:{len(memory_conflicts)}")
        elif mc_diag.get("status") in ("llm_unavailable", "call_failed", "parse_failed"):
            # 语义档没跑成：这一轮只有规则档的结论（如实记录，不冒充「无冲突」已确认）
            guardrails.append(f"memory_conflict_llm_{mc_diag['status']}")
    if conflicts:
        guardrails.append(f"answer_conflict:{len(conflicts)}")
    # V3 充分性：子问题覆盖面（检索标签 / judge 点名证据 / supported 论断）+ 答案自己单列的
    # 「未能回答的部分」（检索命中 ≠ 可回答的语义补判，零额外调用）
    sufficiency = assess_sufficiency(question, plan_aspects, hits, claims,
                                     aspect_verdicts=state.get("aspect_verdicts"), answer=answer)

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
