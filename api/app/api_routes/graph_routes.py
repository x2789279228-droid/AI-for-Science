"""图谱与洞察端点（4.6）：构图+指标+社区+角色 / 社区综述 SSE / Future Work SSE。"""
from __future__ import annotations

import queue as queue_mod

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import cache
from .. import sse as sse_mod
from ..agents.insights import (
    _idea_sig,
    community_summary,
    future_checks,
    future_works,
    reference_quality,
    survey,
)
from ..agents.insights import citations as _cite_mod
from ..http import etag_json as _etag_json
from ..rag.kg.litgraph import group_references as _group_refs
from ..services import kg as _kg_services
from ..services.graph import build_graph as _build_graph
from ..services.graph import graph_cache as _graph_cache
from ..services.graph import parse_paper_ids as _parse_paper_ids

router = APIRouter(prefix="/api")


@router.get("/papers/{paper_id}/ref-quality")
def get_ref_quality(paper_id: str):
    """单篇参考文献含金量（模块四 P0-2）：References 面板懒加载 + 可逆过滤依据。"""
    from .. import db

    if not db.query("SELECT id FROM papers WHERE id=?", (paper_id,)):
        raise HTTPException(404, "论文不存在")
    row = db.query("SELECT doc_type FROM papers WHERE id=?", (paper_id,))[0]
    if (row["doc_type"] or "paper") == "general":
        raise HTTPException(400, "普通文档不支持引用含金量分析——该能力仅对学术文献开放")
    # 请求路径标记：未判的引用意图交后台线程补判（此前冷数据下同步等 6 批 LLM ≈ 31 秒）
    _token = _cite_mod.REQUEST_PATH.set(True)
    try:
        return reference_quality(paper_id)
    finally:
        _cite_mod.REQUEST_PATH.reset(_token)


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

    分组算法在 rag/kg/litgraph.group_references——与图通道的共引边（graph_adj）共用同一份，
    自此处逐字抽出（test_graph_sky 钉住行为）。"""
    from .. import db

    ph = ",".join("?" * len(ids))
    rows = db.query(
        f'SELECT title_norm, title, year, arxiv_id, doi, paper_id '
        f'FROM "references" WHERE paper_id IN ({ph})',
        tuple(ids),
    )
    groups, total_refs, unresolved = _group_refs(rows)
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


@router.get("/kg")
def get_kg(request: Request, paper_ids: str | None = None, top_n: int = 150, type: str = ""):
    """文献实体图（GraphRAG 层 2 / 层 3）：方法 / 数据集 / 任务 / 指标 / 模型为节点，共现与类型化
    关系为边，附实体社区与构建统计。

    数据来自后台构建（解析完成 / 启动后延迟构建 / scripts/build_kg.py）；这里只读。
    paper_ids 为空 = 全库；type 逗号分隔过滤类型；top_n 按加权度取前 N（孤立实体不进载荷）。
    缓存：300s TTL，键含 paper_ids/top_n/type + data_revision。"""
    ids = [p.strip() for p in (paper_ids or "").split(",") if p.strip()]
    types = _kg_services.parse_types(type)
    top_n = max(1, min(int(top_n), 1000))
    key = cache.rev_key("kg", tuple(sorted(ids)), top_n, type or "")
    payload, age, hit = _kg_services.kg_cache.get_or_build(
        key, lambda: _kg_services.kg_payload(ids or None, top_n, types))
    return _etag_json({**payload, "cached": hit, "cache_age": round(age, 2)}, request)


@router.get("/kg/entity/{entity_id}")
def get_kg_entity(request: Request, entity_id: str):
    """实体详情：别名 / 提及论文 / 相邻实体 / 证据块 / 所属社区。不存在 404。"""
    detail = _kg_services.entity_detail(entity_id)
    if detail is None:
        raise HTTPException(404, "实体不存在（或尚未构建实体图）")
    return _etag_json(detail, request)


class SummaryBody(BaseModel):
    paper_ids: list[str] = Field(max_length=64)   # 与问答同上限：每篇都会触发检索与 LLM 调用
    community_id: int


@router.post("/graph/summary")
def graph_summary(body: SummaryBody):
    """社区综述 SSE：status → delta（流式）→ final（含 claims/anchors，逐论断校验过）。"""
    q: queue_mod.Queue = sse_mod.new_queue()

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

    sse_mod.spawn(worker)
    return sse_mod.sse_response(q, timeout_s=300, on_timeout="error",
                                timeout_message="summary timeout")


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

    q: queue_mod.Queue = sse_mod.new_queue()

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

    sse_mod.spawn(worker)
    return sse_mod.sse_response(q, timeout_s=900, on_timeout="error",
                                timeout_message="survey timeout")


@router.post("/future-checks")
def future_checks_route(body: IdeasBody):
    """外部最新进展核查 SSE（模块五 P0-3）：抽取去重 → S2 外部证据 → 判定落库。
    verdict ∈ solved|partial|open|open_unverified（无外部证据=未验证，不冒充已排除）。"""
    if not body.paper_ids:
        raise HTTPException(400, "paper_ids 为空")
    q: queue_mod.Queue = sse_mod.new_queue()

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

    sse_mod.spawn(worker)
    return sse_mod.sse_response(q, timeout_s=900, on_timeout="error",
                                timeout_message="future-checks timeout")


def _stream_by_sentence(text: str):
    """按句切分模拟流式（综述是整段生成，切句下发保证打字机体验）。"""
    import re
    for piece in re.split(r"(?<=[。！？.!?])\s*", text):
        if piece.strip():
            yield piece.strip()


class IdeasBody(BaseModel):
    paper_ids: list[str] = Field(max_length=64)   # 与问答同上限：每篇都会触发检索与 LLM 调用


@router.post("/ideas")
def ideas(body: IdeasBody):
    """Future Work 去重过滤 SSE：status → final {solved, open, total}。"""
    if not body.paper_ids:
        raise HTTPException(400, "paper_ids 为空")
    q: queue_mod.Queue = sse_mod.new_queue()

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

    sse_mod.spawn(worker)
    return sse_mod.sse_response(q, timeout_s=600, on_timeout="error",
                                timeout_message="ideas timeout")
