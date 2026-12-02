"""图谱与洞察端点（4.6）：构图+指标+社区+角色 / 社区综述 SSE / Future Work SSE。"""
from __future__ import annotations

import json
import queue as queue_mod
import threading

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .. import cache
from ..agents.insights import (
    _idea_sig,
    classify_citations,
    community_summary,
    enrich,
    future_checks,
    future_works,
    reference_quality,
    survey,
)
from ..agents.tools import _citation_graph
from ..api_routes.routes import _etag_json

router = APIRouter(prefix="/api")

_graph_cache = cache.TTLCache(maxsize=8, ttl=300.0)   # 图谱重计算（建图+Louvain+LLM分类）5min TTL


@router.get("/papers/{paper_id}/ref-quality")
def get_ref_quality(paper_id: str):
    """单篇参考文献含金量（模块四 P0-2）：References 面板懒加载 + 可逆过滤依据。"""
    from .. import db

    if not db.query("SELECT id FROM papers WHERE id=?", (paper_id,)):
        raise HTTPException(404, "论文不存在")
    row = db.query("SELECT doc_type FROM papers WHERE id=?", (paper_id,))[0]
    if (row["doc_type"] or "paper") == "general":
        raise HTTPException(400, "普通文档不支持引用含金量分析——该能力仅对学术文献开放")
    return reference_quality(paper_id)


def _parse_paper_ids(paper_ids: str | None) -> list[str]:
    if paper_ids:
        return [p.strip() for p in paper_ids.split(",") if p.strip()]
    rows = [r["id"] for r in _db_all_papers()]
    return rows


def _db_all_papers():
    from .. import db
    return db.query("SELECT id FROM papers WHERE status='active' ORDER BY created_at")


@router.get("/graph")
def get_graph(request: Request, paper_ids: str | None = None, weighted: bool = True):
    """构图 + 指标 + 社区 + 角色 +（可选）引用含金量加权边。

    缓存：300s TTL，键 = sorted(paper_ids)+weighted+data_revision——
    建图/Louvain/LLM 引用分类都是重计算，二次进入应命中（响应带 cached/cache_age）。
    顺带修双建图：此前 enrich 与 classify_citations 各建一次引用图，现复用同一份。"""
    ids = _parse_paper_ids(paper_ids)
    if not ids:
        raise HTTPException(400, "文献库为空")
    key = cache.rev_key("graph", tuple(sorted(ids)), weighted)
    g, age, hit = _graph_cache.get_or_build(key, lambda: _build_graph(ids, weighted))
    return _etag_json({**g, "cached": hit, "cache_age": round(age, 2)}, request)


def _build_graph(ids: list[str], weighted: bool) -> dict:
    graph = _citation_graph(ids)
    g = enrich(graph)
    if weighted:
        w = classify_citations(ids, graph=graph)   # 复用已建图（此前内部重复建一遍）
        weight_map = {f"{e['source']}|{e['target']}": e for e in w["edges"]}
        g["edges"] = [weight_map.get(f"{e['source']}|{e['target']}",
                                     {"source": e["source"], "target": e["target"],
                                      "weight": 0.0, "examples": []}) for e in g["edges"]]
        g["class_stat"] = w["class_stat"]
        g["mention_count"] = w["mention_count"]
    # insights：基石/边缘角色汇总；含金量统计双写——insights 内给新前端读，
    # 顶层 class_stat/mention_count 保留兼容旧前端与既有缓存载荷。
    g["insights"] = {
        "cornerstone": [n for n in g["nodes"] if n.get("role") == "cornerstone"],
        "peripheral": [n for n in g["nodes"] if n.get("role") == "peripheral"],
    }
    if weighted:
        g["insights"]["class_stat"] = g["class_stat"]
        g["insights"]["mention_count"] = g["mention_count"]
    # 时序生态（第 3 步）：每条边带引用方年份（enrich 后节点已带 year，含金量合并
    # 会重建边对象，故最后统一装饰）——前端星图时间机/谱系由 edge.year 推演，不新增端点。
    _node_year = {(n.get("paper_id") or n.get("id")): n.get("year")
                  for n in g.get("nodes", [])}
    for _e in g.get("edges", []):
        _e["year"] = _node_year.get(_e.get("source"))
    return g


def _build_sky(ids: list[str], min_cited: int, limit: int) -> dict:
    """参考文献星野（星图背景层，子午星图 P1）：把所选论文的 references 聚合成
    「被库内文献共同引用的外部条目」。

    只读聚合，不写库、不改既有端点：
    - 聚合键（深挖工程 1a.3 升级）：有 arXiv 基 id 的先按基 id 合并，否则按
      title_norm **去空格** 键合并（旧口径为 title_norm 精确相等）；
    - k         报文键仍是 title_norm（旧结构超集，前端/用例不改）；
    - n         被多少篇所选论文引用（≥min_cited 才成星）；
    - cited_by  引用它的所选论文 id 列表；
    - 无 title_norm 且无 arXiv id 的条目计入 stats.unresolved，如实返回、不编造节点。
    """
    import re as _re

    from .. import db
    from ..rag.citation_match import arxiv_base

    ph = ",".join("?" * len(ids))
    rows = db.query(
        f'SELECT title_norm AS k, title, year, arxiv_id, doi, paper_id '
        f'FROM "references" WHERE paper_id IN ({ph})',
        tuple(ids),
    )
    total_refs = 0
    unresolved = 0
    groups: dict[str, dict] = {}
    for r in rows:
        total_refs += 1
        base = arxiv_base(r["arxiv_id"] or "")
        tn = (r["k"] or "").strip()
        key = ("b:" + base) if base else ("t:" + _re.sub(r"\s+", "", tn))
        if key in ("b:", "t:"):
            unresolved += 1
            continue
        g = groups.setdefault(key, {"norms": [], "titles": [], "years": [],
                                    "arxiv": "", "doi": "", "cited_by": set(), "n": 0})
        g["n"] += 1
        g["cited_by"].add(r["paper_id"] or "")
        g["norms"].append(tn)
        g["titles"].append(r["title"] or "")
        y = int(r["year"] or 0)
        if y:
            g["years"].append(y)
        g["arxiv"] = max(g["arxiv"], r["arxiv_id"] or "")
        g["doi"] = max(g["doi"], r["doi"] or "")
    stars: list[dict] = []
    for g in groups.values():
        if g["n"] < min_cited:
            continue
        k = max(g["norms"]) if g["norms"] else ""
        stars.append({
            "k": k,
            "title": max(g["titles"]) or k,
            "year": max(g["years"]) if g["years"] else None,
            "arxiv_id": g["arxiv"],
            "doi": g["doi"],
            "n": g["n"],
            "cited_by": sorted(p for p in g["cited_by"] if p),
        })
    stars.sort(key=lambda s: (-s["n"], s["k"]))
    stars = stars[: max(0, limit)]
    return {
        "refs": stars,
        "stats": {
            "papers": len(ids),
            "total_refs": total_refs,
            "multi_cited": len(stars),
            "unresolved": unresolved,
            "min_cited": min_cited,
        },
    }


@router.get("/graph/sky")
def get_graph_sky(request: Request, paper_ids: str | None = None,
                  min_cited: int = 2, limit: int = 800):
    """参考文献星野（只读聚合）：给前端星图提供背景星层。

    缓存：与 /api/graph 同一份 TTL 缓存（键含 min_cited/limit + data_revision）。"""
    ids = _parse_paper_ids(paper_ids)
    if not ids:
        raise HTTPException(400, "文献库为空")
    key = cache.rev_key("graph_sky", tuple(sorted(ids)), min_cited, limit)
    g, age, hit = _graph_cache.get_or_build(key, lambda: _build_sky(ids, min_cited, limit))
    return _etag_json({**g, "cached": hit, "cache_age": round(age, 2)}, request)


class SummaryBody(BaseModel):
    paper_ids: list[str]
    community_id: int


@router.post("/graph/summary")
def graph_summary(body: SummaryBody):
    """社区综述 SSE：status → delta（流式）→ final（含 claims/anchors，逐论断校验过）。"""
    q: queue_mod.Queue = queue_mod.Queue()

    def worker() -> None:
        try:
            q.put(("status", {"stage": "evidence", "note": "收集社区代表论文证据…"}))
            out = community_summary(body.paper_ids, body.community_id)
            if out.get("error"):
                q.put(("error", {"message": out["error"]}))
                return
            for piece in _stream_by_sentence(out["summary"]):
                q.put(("delta", {"text": piece}))
            q.put(("final", {"summary": out["summary"], "claims": out["claims"],
                             "anchors": out["anchors"], "guardrails": out["guardrails"]}))
        except Exception as e:  # noqa: BLE001
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        finally:
            q.put(("done", {}))

    threading.Thread(target=worker, daemon=True).start()

    def sse():
        while True:
            try:
                kind, data = q.get(timeout=300)
            except queue_mod.Empty:
                yield 'event: error\ndata: {"message":"summary timeout"}\n\n'
                return
            yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            if kind == "done":
                return

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


class SurveyBody(BaseModel):
    paper_ids: list[str]
    refresh: bool = False     # 命中缓存时是否强制重新生成


@router.post("/graph/survey")
def graph_survey(body: SurveyBody):
    """整批领域综述 SSE（模块五 P0-2）：五节结构，每节 status → delta → final。
    结果落 survey_reports（paper_ids_sig 缓存键），二次请求秒回缓存。"""
    if len(body.paper_ids) < 2:
        raise HTTPException(400, "综述至少选择 2 篇论文")
    if len(body.paper_ids) > 50:
        raise HTTPException(400, "单批上限 50 篇")
    sig = ",".join(sorted(body.paper_ids))
    from .. import db as _db
    if not body.refresh:
        hit = _db.query("SELECT * FROM survey_reports WHERE paper_ids_sig=? "
                        "ORDER BY created_at DESC LIMIT 1", (sig,))
        if hit and hit[0]["sections"]:
            import json as _json
            row = hit[0]
            sections = _json.loads(row["sections"])
            stats = _json.loads(row["stats"] or "{}")

            def cached():
                yield ('event: status\ndata: {"stage":"cache","note":"命中缓存"}\n\n')
                for s in sections:
                    for piece in _stream_by_sentence(s["content"]):
                        yield f'event: delta\ndata: {_json.dumps({"section": s["title"], "text": piece}, ensure_ascii=False)}\n\n'
                yield (f'event: final\ndata: {_json.dumps({"sections": sections, "stats": stats, "cached": True}, ensure_ascii=False)}\n\n')
                yield 'event: done\ndata: {}\n\n'
            from fastapi.responses import StreamingResponse as _SR
            return _SR(cached(), media_type="text/event-stream",
                       headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    q: queue_mod.Queue = queue_mod.Queue()

    def worker() -> None:
        import json as _json
        import time as _time
        try:
            def prog(name: str) -> None:
                q.put(("status", {"stage": "section", "note": f"生成小节：{name}"}))

            out = survey(body.paper_ids, progress=prog)
            if out.get("error"):
                q.put(("error", {"message": out["error"]}))
                return
            for s in out["sections"]:
                for piece in _stream_by_sentence(s["content"]):
                    q.put(("delta", {"section": s["title"], "text": piece}))
            q.put(("final", {"sections": out["sections"], "stats": out["stats"],
                             "guardrails": out.get("guardrails", [])}))
            with _db.tx() as c:
                c.execute("INSERT INTO survey_reports(id,paper_ids_sig,stats,content_md,"
                          "sections,created_at) VALUES(?,?,?,?,?,?)",
                          (_db.new_id("sr_"), sig, _json.dumps(out["stats"], ensure_ascii=False),
                           out.get("content_md", ""), _json.dumps(out["sections"], ensure_ascii=False),
                           _time.time()))
        except Exception as e:  # noqa: BLE001
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        finally:
            q.put(("done", {}))

    threading.Thread(target=worker, daemon=True).start()

    def sse():
        while True:
            try:
                kind, data = q.get(timeout=900)
            except queue_mod.Empty:
                yield 'event: error\ndata: {"message":"survey timeout"}\n\n'
                return
            yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            if kind == "done":
                return

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@router.post("/future-checks")
def future_checks_route(body: IdeasBody):
    """外部最新进展核查 SSE（模块五 P0-3）：抽取去重 → S2 外部证据 → 判定落库。
    verdict ∈ solved|partial|open|open_unverified（无外部证据=未验证，不冒充已排除）。"""
    if not body.paper_ids:
        raise HTTPException(400, "paper_ids 为空")
    q: queue_mod.Queue = queue_mod.Queue()

    def worker() -> None:
        import json as _json
        import time as _time
        try:
            def prog(note: str) -> None:
                q.put(("status", {"stage": "check", "note": note}))

            items = future_checks(body.paper_ids, progress=prog)
            now = _time.time()
            from .. import db as _db
            with _db.tx() as c:
                for it in items:
                    c.execute("INSERT OR REPLACE INTO future_checks(id,idea_sig,idea_text,"
                              "source_paper,verdict,confidence,evidence,external_count,checked_at)"
                              " VALUES(?,?,?,?,?,?,?,?,?)",
                              (_db.new_id("fc_"), _idea_sig(it["idea_text"]),
                               it["idea_text"][:400], it.get("source_paper", ""),
                               it["verdict"], it.get("confidence", 0.0),
                               _json.dumps(it.get("external", []), ensure_ascii=False),
                               len(it.get("external", [])), now))
            q.put(("final", {"items": items, "total": len(items)}))
        except Exception as e:  # noqa: BLE001
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        finally:
            q.put(("done", {}))

    threading.Thread(target=worker, daemon=True).start()

    def sse():
        while True:
            try:
                kind, data = q.get(timeout=900)
            except queue_mod.Empty:
                yield 'event: error\ndata: {"message":"future-checks timeout"}\n\n'
                return
            yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            if kind == "done":
                return

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


def _stream_by_sentence(text: str):
    """按句切分模拟流式（综述是整段生成，切句下发保证打字机体验）。"""
    import re
    for piece in re.split(r"(?<=[。！？.!?])\s*", text):
        if piece.strip():
            yield piece.strip()


class IdeasBody(BaseModel):
    paper_ids: list[str]


@router.post("/ideas")
def ideas(body: IdeasBody):
    """Future Work 去重过滤 SSE：status → final {solved, open, total}。"""
    if not body.paper_ids:
        raise HTTPException(400, "paper_ids 为空")
    q: queue_mod.Queue = queue_mod.Queue()

    def worker() -> None:
        try:
            q.put(("status", {"stage": "extract", "note": "扫描 Conclusion/Limitation 抽取想法…"}))
            out = future_works(body.paper_ids)
            q.put(("status", {"stage": "judge",
                              "note": f"共 {out['total']} 条想法，判定完成"}))
            q.put(("final", {"solved": out["solved"], "open": out["open"],
                             "total": out["total"]}))
        except Exception as e:  # noqa: BLE001
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        finally:
            q.put(("done", {}))

    threading.Thread(target=worker, daemon=True).start()

    def sse():
        while True:
            try:
                kind, data = q.get(timeout=600)
            except queue_mod.Empty:
                yield 'event: error\ndata: {"message":"ideas timeout"}\n\n'
                return
            yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            if kind == "done":
                return

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
