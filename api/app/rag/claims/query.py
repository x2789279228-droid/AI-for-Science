"""V2 · claim 图查询：单节点（证据+关系）、清单、冲突面（claims_routes 的数据源）。"""
from __future__ import annotations

from ...db import query
from .extract import normalize_claim_text


def claim_detail(claim_id: str) -> dict | None:
    """节点详情：论断 + 全部证据 + 出边/入边（前端论断图抽屉的数据源）。"""
    rows = query("SELECT * FROM claims WHERE id = ?", (claim_id,))
    if not rows:
        return None
    claim = dict(rows[0])
    claim["evidence"] = [dict(r) for r in query(
        "SELECT chunk_id, paper_id, page, quote, status, artifact_id, seen_at"
        " FROM claim_evidence WHERE claim_id = ? ORDER BY seen_at", (claim_id,))]
    claim["edges_out"] = [dict(r) for r in query(
        "SELECT dst_claim_id, relation, confidence, relation_source FROM claim_edges"
        " WHERE src_claim_id = ?", (claim_id,))]
    claim["edges_in"] = [dict(r) for r in query(
        "SELECT src_claim_id, relation, confidence, relation_source FROM claim_edges"
        " WHERE dst_claim_id = ?", (claim_id,))]
    claim["aliases"] = [dict(r)["alias_hash"] for r in query(
        "SELECT alias_hash FROM claim_aliases WHERE claim_id = ?", (claim_id,))]
    return claim


def list_claims(paper_id: str = "", q: str = "", limit: int = 50) -> list[dict]:
    """清单（按论文/关键词过滤；q 走 LIKE 归一文本——图谱页列表口径）。"""
    limit = max(1, min(limit, 200))
    q = normalize_claim_text(q)
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" if q else ""
    if paper_id and q:
        rows = query("SELECT id, text_norm, polarity, paper_id, support_count,"
                     " conflict_count, last_seen FROM claims WHERE paper_id = ?"
                     " AND text_norm LIKE ? ESCAPE '\\' ORDER BY last_seen DESC LIMIT ?",
                     (paper_id, like, limit))
    elif paper_id:
        rows = query("SELECT id, text_norm, polarity, paper_id, support_count,"
                     " conflict_count, last_seen FROM claims WHERE paper_id = ?"
                     " ORDER BY last_seen DESC LIMIT ?", (paper_id, limit))
    elif q:
        rows = query("SELECT id, text_norm, polarity, paper_id, support_count,"
                     " conflict_count, last_seen FROM claims WHERE text_norm LIKE ?"
                     " ESCAPE '\\' ORDER BY last_seen DESC LIMIT ?", (like, limit))
    else:
        rows = query("SELECT id, text_norm, polarity, paper_id, support_count,"
                     " conflict_count, last_seen FROM claims"
                     " ORDER BY last_seen DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


def list_conflicts(limit: int = 50) -> list[dict]:
    """冲突面：contradicts 边 + 双方论断文本（图谱页冲突视图）。"""
    limit = max(1, min(limit, 200))
    rows = query(
        "SELECT e.src_claim_id, e.dst_claim_id, e.confidence, e.relation_source,"
        " a.text_norm AS src_text, b.text_norm AS dst_text,"
        " a.paper_id AS src_paper, b.paper_id AS dst_paper"
        " FROM claim_edges e JOIN claims a ON a.id = e.src_claim_id"
        " JOIN claims b ON b.id = e.dst_claim_id"
        " WHERE e.relation = 'contradicts' ORDER BY e.created_at DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]
