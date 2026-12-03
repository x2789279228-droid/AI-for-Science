"""任务路由（R4 自 routes.py 拆分）：作业状态查询与协作式取消。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .. import db, jobs

router = APIRouter()   # 前缀由 routes 门面统一携带（防双 /api）


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "not found")
    return job


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    """取消任务（协作式）：queued/running → cancel_requested → 引擎阶段边界终止。

    MinerU 子进程会被 terminate（parsing/mineru_engine）；终态 cancelled。
    """
    job = jobs.cancel_job(job_id)
    if job is None:
        raise HTTPException(404, "not found")
    return job
