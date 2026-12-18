"""版本治理（R3 自 jobs.py 逐字迁出）：版本号解析与 DiffLens 作业执行体。"""
from __future__ import annotations

import re

from .. import db
from ..log import logger
from ..textutil import split_arxiv as _split_arxiv


def _hit_cancel(job_id: str, stage: str) -> bool:
    """阶段边界取消探测：命中即落 cancelled 终态并返回 True。（R3 自 jobs.py 迁入）"""
    if db.job_cancel_requested(job_id):
        db.update_job(job_id, status="cancelled", message=f"已在「{stage}」阶段取消")
        logger.info(f"job {job_id} cancelled at stage={stage}", module="job")
        return True
    return False

_DOI_PREFIX = re.compile(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)


def _norm_doi(doi: str | None) -> str:
    """DOI 归一：去 URL 前缀/doi: 头/空白，lower（标识符精确层的键）。"""
    return _DOI_PREFIX.sub("", (doi or "").strip()).lower()


def _version_from_name(name: str) -> str:
    """文件名抽版本：优先 arXiv id 后缀（1706.03762v7.pdf → v7），退化 vN（显式边界）。

    旧正则 `\bv(\\d+)\b` 两处不命中：digit→v 无词边界（…03762v7，官方 3.1 根因之一）、
    `_v1` 下划线后同样无词边界（a_v1.pdf 这类常见命名）→ 换显式前后断言。
    """
    m = re.search(r"(\d{4}\.\d{4,5})v(\d+)", name or "")
    if m:
        return f"v{m.group(2)}"
    m = re.search(r"(?<![0-9a-zA-Z])v(\d+)(?![0-9a-zA-Z])", name or "", re.IGNORECASE)
    return f"v{m.group(1)}" if m else ""


def _ver_int(paper_row) -> int:
    _base, ver = _split_arxiv(paper_row["arxiv_id"] or "")
    if ver:
        return ver
    return int(re.sub(r"\D", "", paper_row["version"] or "") or 0)


def _run_version_diff(job_id: str, base_id: str, target_id: str) -> None:
    # 开工前先看取消：排队期间已请求取消的任务直接落 cancelled（下一行 running 会覆盖 cancel_requested）
    if _hit_cancel(job_id, "排队"):
        return
    db.update_job(job_id, status="running", progress=0.05, message="加载两版 DocIR")
    try:
        from ..parsing._types import ParseCancelled  # noqa: F401 —— 语义对齐（此任务无子进程）
        from ..rag.version_diff import compute_diff, load_docir_for

        base_data = load_docir_for(base_id)
        target_data = load_docir_for(target_id)
        if not base_data or not target_data:
            missing = base_id if not base_data else target_id
            db.update_job(job_id, status="error", message=f"DocIR 不存在：{missing}")
            return
        db.update_job(job_id, progress=0.4, message="章节对齐与段落 diff")
        if _hit_cancel(job_id, "diff 对齐"):
            return
        payload = compute_diff(base_data, target_data)
        if _hit_cancel(job_id, "diff 摘要"):
            return
        db.save_version_diff(base_id, target_id, payload.get("stats", {}), payload)
        db.update_job(job_id, status="done", progress=1.0,
                      message=f"差异：{payload['stats'].get('sections_changed', 0)} 章节 / "
                              f"{payload['stats'].get('paras_changed', 0)} 段落 / "
                              f"{payload['stats'].get('numbers_changed', 0)} 数值 · 摘要 "
                              f"{payload['summary']['engine']}")
    except Exception as e:  # noqa: BLE001
        db.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}")
