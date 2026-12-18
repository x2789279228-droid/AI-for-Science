"""Executor 子图节点（R5 自 nodes.py 逐字迁出）：Send 并行扇出检索。"""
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
from ..tools import is_boilerplate_hit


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
