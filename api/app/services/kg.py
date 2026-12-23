"""实体图用例层（GET /api/kg 的载荷组装；R4 分层：路由只做参数与缓存）。

载荷面向现有图谱页的画布形状：nodes（实体）/ edges（共现 + 类型化关系）/ communities / stats。
默认取全库按加权度 top_n 的实体；给了 paper_ids 则只看这些论文提及的实体。孤立实体（没有任何
边）不进载荷——d3-force 会把它们甩到几千像素外把图撑爆（图谱页的既有经验）。
"""
from __future__ import annotations

import json

from .. import cache, db
from ..rag.kg import communities as comm_mod
from ..rag.kg import store

kg_cache = cache.TTLCache(maxsize=4, ttl=300.0)   # 建图 + Louvain 的产物，300s TTL，键含 data_revision

TYPES = ("method", "model", "dataset", "task", "metric", "other")


def parse_types(raw: str | None) -> set[str] | None:
    """逗号分隔的类型过滤；非法值忽略；空 / 全非法 → None（不过滤）。"""
    if not raw:
        return None
    got = {t.strip().lower() for t in raw.split(",") if t.strip().lower() in TYPES}
    return got or None


def _community_view() -> list[dict]:
    """社区行：计算事实 + 摘要状态 + 已生成摘要及其溯源锚点（E# → 块级锚点，可点回原文）。"""
    out = []
    for c in comm_mod.list_communities():
        out.append({"id": c["community_id"], "label": c["label"], "member_count": c["member_count"],
                    "papers": len(c.get("paper_ids") or []), "year_span": c.get("year_span") or [],
                    "summary_status": c["summary_status"], "summary": c.get("summary") or "",
                    "anchors": c.get("anchors") or {},
                    "members": c.get("members") or []})
    return out


def kg_payload(paper_ids: list[str] | None = None, top_n: int = 150,
               types: set[str] | None = None) -> dict:
    ents = store.all_entities(types)
    total = len(ents)
    if paper_ids:
        keep = store.entities_in_papers(paper_ids)
        ents = [e for e in ents if e["id"] in keep]
    ents.sort(key=lambda e: (-e["degree"], e["name"]))
    shown = ents[: max(1, top_n)]
    ids = {e["id"] for e in shown}
    edges = [e for e in store.edges_among(ids, limit=4000) if e["src"] in ids and e["dst"] in ids]
    linked = {e["src"] for e in edges} | {e["dst"] for e in edges}
    nodes = [n for n in shown if n["id"] in linked]
    return {"nodes": nodes, "edges": edges, "communities": _community_view(),
            "stats": {**store.stats(), "entities_total": total, "entities_in_scope": len(ents),
                      "isolated_dropped": len(shown) - len(nodes)},
            "types": list(TYPES)}


def entity_detail(entity_id: str) -> dict | None:
    """实体卡：本体 + 出现论文 + 相邻实体 + 证据块 + 所属社区。不存在返回 None（路由 404）。"""
    rows = db.query("SELECT id,name,type,aliases_json,description,source,paper_count,mention_count,"
                    "degree,community FROM kg_entities WHERE id=?", (entity_id,))
    if not rows:
        return None
    e = dict(rows[0])
    e["aliases"] = json.loads(e.pop("aliases_json") or "[]")
    e["papers"] = [dict(r) for r in db.query(
        "SELECT p.id, p.title, p.pub_year, COUNT(m.chunk_id) AS mentions FROM kg_mentions m "
        "JOIN papers p ON p.id=m.paper_id WHERE m.entity_id=? GROUP BY p.id ORDER BY mentions DESC",
        (entity_id,))]
    e["neighbors"] = store.neighbors(entity_id, limit=20)
    chunks = []
    for c in store.mention_chunks([entity_id], limit=6):
        chunks.append({"chunk_id": c["chunk_id"], "paper_id": c["paper_id"],
                       "page": (c["page"] or 0) + 1, "section_path": c["section_path"] or "",
                       "kind": c["kind"], "n": c["n"],
                       "block_ids": json.loads(c["block_ids"] or "[]"),
                       "text": (c["text"] or "")[:240]})
    e["chunks"] = chunks
    comm = None
    if e.get("community", -1) >= 0:
        rows = db.query("SELECT community_id, label, summary, summary_status, member_count "
                        "FROM kg_communities WHERE community_id=? ORDER BY member_count DESC LIMIT 1",
                        (e["community"],))
        comm = dict(rows[0]) if rows else None
    e["community_info"] = comm
    return e
