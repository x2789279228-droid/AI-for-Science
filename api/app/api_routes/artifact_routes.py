"""V1 证据清单路由：产物校验凭证的只读导出（纵向拓展方针 V1 步骤 6）。

GET /api/artifacts/{id}/manifest —— 返回 manifest + 指纹；前端「导出证据清单」
按钮据此下载 .evidence.json。导出可能含论文原文的 hash/定位（不含全文）：
只允许本机用户查询，无鉴权旁路、无外发。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..verification import artifact_manifest

router = APIRouter(prefix="/api/artifacts")   # 与 memory/copilot 同款：自携前缀


@router.get("/{artifact_id}/manifest")
def get_artifact_manifest(artifact_id: str):
    manifest = artifact_manifest(artifact_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail=f"artifact 不存在：{artifact_id}")
    return manifest
