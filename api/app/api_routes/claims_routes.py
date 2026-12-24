"""V2 论断图谱路由：节点详情 / 清单 / 冲突面（只读；图谱不进检索通道）。

注意：静态路径 /conflicts 必须注册在参数路径 /{claim_id} **之前**——FastAPI 按
注册序匹配，参数路径在前会把 /conflicts 当成 claim_id 吃掉（实测踩过）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..rag.claims import claim_detail, list_claims, list_conflicts

router = APIRouter(prefix="/api/claims")


@router.get("/conflicts")
def conflicts(limit: int = Query(50, ge=1, le=200)):
    """冲突面：contradicts 边 + 双方论断（规则口径 relation_source=rule 如实标）。"""
    return {"conflicts": list_conflicts(limit=limit)}


@router.get("")
def list_all(paper_id: str = "", q: str = "", limit: int = Query(50, ge=1, le=200)):
    """论断清单（按论文/关键词过滤，last_seen 倒序）。"""
    return {"claims": list_claims(paper_id=paper_id, q=q, limit=limit)}


@router.get("/{claim_id}")
def get_claim(claim_id: str):
    """论断节点详情：论断 + 证据链（稳定 chunk_id）+ 关系边 + 近似合并账本。"""
    detail = claim_detail(claim_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"claim 不存在：{claim_id}")
    return detail
