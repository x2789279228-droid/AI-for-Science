"""Executor 融合节点（R5 自 nodes.py 逐字迁出）：RRF 融合 + 证据包组装。"""
from __future__ import annotations

import time

from ...config import settings
from ...rag import indexing
from ...rag.answering import (
    hit_summary,
)
from .. import thinking as thinking_mod
from ..events import _emit, _emit_event
from ..state import (
    AgentState,
    trace_card,
)

RERANK_TOP_K = 8   # 重排目标 top_k（auto 档「候选数 ≤ top_k 跳过」的口径）


def _rerank_skip(mode: str, effort: str, n_cands: int, deep_channel: bool) -> str:
    """重排闸门：返回跳过原因（空串 = 重排）。纯函数——档位语义可直接按决策表测。

    - off  = 一律不重排；
    - deep = 默认档（性能收口 2026-12-24）：只在深度思考且配了 rerank_thinking_model
             （Qwen3-8B 通道）时重排；非深度思考不重排，只配了 bge 的部署也不重排；
    - auto = 候选数 ≤ top_k 时跳过，其余照常重排（12-23 的 P8 首版闸门，保留为 opt-in）；
    - on / 其它 = 恒重排（旧行为）。"""
    if mode == "off":
        return "开关关闭"
    if mode == "deep":
        if effort != "deep":
            return f"非深度思考（effort={effort}）"
        return "" if deep_channel else "未配置深度思考重排通道"
    if mode == "auto" and n_cands <= RERANK_TOP_K:
        return f"候选 {n_cands}≤top_k"
    return ""


def fuse_node(state: AgentState, config=None) -> dict:
    results = state.get("raw_hits", [])
    guardrails: list[str] = []
    _mode = (settings.rerank_mode or "deep").strip().lower()
    _skip = ""
    _rerank_ms = 0
    _rerank_model = ""
    _rerank_candidates = 0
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
            # 修复四轮：同一面下规划出多步子查询时（强制 reader / 单面复合题——两步的
            # aspect 都是原问题），按面保底只剩一组；第二步子查询（top_k 常只有 1~2）的
            # 命中被第一步整组挤出证据包，模型只能如实答「证据未提及」（真跑：BERT 的
            # SST-2 + 参数量两问，参数量一步的命中没进包 → 判 partial）。每个规划步的
            # 最优命中同样先进包，chunk 去重。
            by_step: dict[str, list[dict]] = {}
            for h in results:
                sid = h.get("step_id") or ""
                if sid:
                    by_step.setdefault(sid, []).append(h)
            for step_hits in by_step.values():
                # 修复五轮：同一面下多步子查询若最优块撞块（如层数/参数量两步都被
                # Table 6 表块占最优），旧逻辑整步跳过 → 参数量步的 110M/340M 正文块
                # 进不了包（真跑：BERT 参数格答「证据未提及」）。撞块时退取该步
                # 排名最高的未入选块（按 chunk_id 去重），保证每步都有独立证据。
                ranked = sorted(step_hits, key=lambda h: (h.get("rrf") or h.get("score") or 0),
                                reverse=True)
                for best in ranked:
                    cid = best.get("chunk_id")
                    if cid and cid not in _seen_f:
                        _seen_f.add(cid)
                        floor.append(fused_by_cid.get(cid) or best)
                        break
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
        # 四层防御①最后一环：重排精排（每问 1 次调用），失败降级回融合排序。
        # P8（性能优化方针 12-23）rerank_mode 条件化，闸门语义见 _rerank_skip。
        # 默认档改 deep（性能收口 2026-12-24）：auto 档在 12-24 同池配对 A/B 里从未跳过
        # （候选 p50 16 > 8），等于「非深度思考也走 bge」——而 bge 对不重排两次独立测量
        # 同向为负（recall@5 0.802 vs 0.849、MRR 0.671 vs 0.689，p50 437ms；12-23 矩阵
        # recall@8 0.8023 vs 0.8837）。Qwen3-8B 深度通道是 2026-12-23 重排 A/B 后的用户
        # 决定（MRR 优先：recall@5 −0.012、recall@1 +0.047、MRR@8 +0.018），deep 档下
        # 行为不变。
        # 通道随思考档路由（2026-12-23 重排 A/B）：deep = Qwen3-Reranker-8B（MRR 优先），
        # auto/low/off = bge 快通道（失败兜底 Pro 档，路由在 rerank_hits 内部）。
        # 修复：thinking 此前不在 ExecutorState schema，fuse 恒读到默认 True → 永远走
        # 思考档模型；现由父图透传、resolve_effort 统一解析（P2 同一决策源）。
        _effort = thinking_mod.resolve_effort(state)
        _skip = _rerank_skip(_mode, _effort, len(fused),
                             deep_channel=bool(settings.rerank_thinking_model))
        _pool = list(fused)   # 重排池快照（时序「窗内回捞」候选来源）
        fused_final: list[dict] | None = None
        if not _skip and indexing.rerank_available():
            _rerank_candidates = len(fused)
            _rerank_model = (settings.rerank_thinking_model
                             if _effort == "deep" and settings.rerank_thinking_model
                             else settings.rerank_model)
            _t_rr = time.monotonic()
            fused_final = indexing.rerank_hits(
                state.get("question", ""), fused, top_k=8,
                thinking=_effort == "deep")
            _rerank_ms = int((time.monotonic() - _t_rr) * 1000)
            if fused_final is None:
                guardrails.append("rerank_degraded")
        if fused_final:
            fused = fused_final
            rerank_note = (f"rerank 已精排（{_rerank_model} · 候选 {_rerank_candidates}"
                           f" · {_rerank_ms}ms）")
        elif _skip:
            fused = fused[:8]
            rerank_note = f"rerank 跳过（mode={_mode}）· {_skip}"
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
        # 时间窗最终归一（修复五轮）：每面/每步保底可能把窗外 paper 的最优块重新塞回前 8，
        # 把上一步的窗内划分抵消（真跑 temporal 证据窗内占比 0.50）。floor 之后再次稳定
        # 划分：窗内在前；不足 8 条时从 raw results 的窗内命中年按检索分补足——窗内候选
        # 足够时不再给窗外名额（时间窗问题的答案只用窗内证据更有据）。
        if (state.get("plan", {}) or {}).get("time_window"):
            _in_f = [h for h in fused if h.get("in_window") is not False]
            _out_f = [h for h in fused if h.get("in_window") is False]
            if _out_f:
                _seen_tw = {h.get("chunk_id") for h in fused}
                _extra_in = sorted(
                    [h for h in results if h.get("in_window") is True
                     and h.get("chunk_id") not in _seen_tw],
                    key=lambda h: (h.get("score") or 0), reverse=True)
                if len(_in_f) < 8 and _extra_in:
                    _in_f = (_in_f + _extra_in)[:8]
                fused = (_in_f + _out_f[:max(0, 8 - len(_in_f))])[:8]
                rerank_note += " · 窗内优先归一"
    else:
        fused = []
        rerank_note = ""
    channels = sorted({c for b in state.get("branch_stats", []) for c in b.get("channels", [])})
    card = trace_card("executor_fuse", "证据融合",
                      f"RRF · {len(results)} 路原始 → {len(fused)} 块证据 · 通道 {'+'.join(channels) or 'bm25'} · {rerank_note}",
                      {"channels": channels, "branch_count": len(state.get("branch_stats", [])),
                       "reranked": bool(fused and fused[0].get("rerank") is not None),
                       # P8 观测面：跳过原因/开关/实耗进 trace（健康页聚合作为后续验收项）
                       "rerank_mode": _mode, "rerank_skipped": _skip,
                       **({"rerank_model": _rerank_model,
                           "rerank_candidates": _rerank_candidates}
                          if _rerank_model else {}),
                       **({"rerank_ms": _rerank_ms} if _rerank_ms else {})})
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
