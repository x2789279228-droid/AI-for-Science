"""作业队列门面（R3 起）：ThreadPoolExecutor 与作业提交/取消；实现已迁 `library/` 包。

分层：本模块只保留「队列管理」（pool/start/submit_*/cancel_job）与 upload 入口的
提交缝合；领域实现在 `app/library/`（upload/pipeline/dedup/families/versions/cleanup）。
**全量 re-export**（`as` 别名形式）：脚本与测试的 `jobs.<name>` 导入面——含私有名
（`_ver_int`/`_score_pair`/`_WEIGHTS`/`_store_paper_signature`…）——逐一不变，
见 tests/contract/golden/import_surface.json。

可 patch 缝合点（tests 在 jobs 名上打桩，facade 名即语义）：
- `jobs.parse_document` —— library.pipeline._run_parse 运行时经 facade 解析
- `jobs.post_parse_dedup` —— 同上（test_p0_regressions）
- `jobs._llm_judge_pair` —— library.dedup._refine_with_judge 运行时经 facade 解析
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from . import cache, db
from .library.cleanup import delete_paper
from .library.dedup import (
    _DECISIONS,
    _WEIGHTS,
    _authors_of,
    _blocking_hit,
    _dedup_lock,
    _llm_judge_pair,
    _norm_doi,
    _refine_with_judge,
    _rerank_pair,
    _score_pair,
    _version_advice,
    _write_alert_pair,
    apply_dedup_decision,
    dedup_scan,
    post_parse_dedup,
)
from .library.families import rebuild_families
from .library.pipeline import (
    _hit_cancel,
    _index_view,
    _run_figure_desc,
    _run_index_tail,
    _run_parse,
    _store_paper_signature,
)
from .library.upload import upload_pdf
from .library.versions import _run_version_diff, _ver_int, _version_from_name
from .parsing.router import parse_document
from .textutil import split_arxiv as _split_arxiv

# 门面导出面（全量，含私有名）——ruff F401 抑制 + 导入面契约的显式清单
__all__ = [
    "_DECISIONS",
    "_WEIGHTS",
    "_authors_of",
    "_blocking_hit",
    "_dedup_lock",
    "_hit_cancel",
    "_index_view",
    "_llm_judge_pair",
    "_norm_doi",
    "_refine_with_judge",
    "_rerank_pair",
    "_run_figure_desc",
    "_run_index_tail",
    "_run_parse",
    "_run_version_diff",
    "_score_pair",
    "_split_arxiv",
    "_store_paper_signature",
    "_ver_int",
    "_version_advice",
    "_version_from_name",
    "_write_alert_pair",
    "apply_dedup_decision",
    "cache",
    "cancel_job",
    "db",
    "dedup_scan",
    "delete_paper",
    "parse_document",
    "post_parse_dedup",
    "rebuild_families",
    "start",
    "stop",
    "submit_figure_desc",
    "submit_index_tail",
    "submit_parse",
    "submit_version_diff",
    "upload_pdf",
]

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")
_pool_stopped = False
_pool_lock = threading.Lock()
_tail_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tail")
_tail_pool_stopped = False
_tail_pool_lock = threading.Lock()


def _live_pool() -> ThreadPoolExecutor:
    """取可用的任务池：已被 stop() 关闭则重建。

    同进程里应用生命周期可能多次结束（测试进出 lifespan、脚本里反复起停），关闭后的池
    再 submit 会抛「cannot schedule new futures after shutdown」——提交方不该为此失败。
    重建持锁：两个线程同时看到 stopped 各建一个池，其中一个池的作业会脱离 stop() 的管理
    （cancel_futures 够不到它）。"""
    global _pool, _pool_stopped
    with _pool_lock:
        if _pool_stopped:
            _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")
            _pool_stopped = False
        return _pool


def _live_tail_pool() -> ThreadPoolExecutor:
    """后段续建专用单工池（S3）：与主池隔离，stop() 时一并关闭。"""
    global _tail_pool, _tail_pool_stopped
    with _tail_pool_lock:
        if _tail_pool_stopped:
            _tail_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tail")
            _tail_pool_stopped = False
        return _tail_pool


def start() -> None:
    """应用启动时调用。"""
    _live_pool()
    # 重启自愈：把上次中断的 running/queued 重置
    with db.tx() as c:
        c.execute("UPDATE jobs SET status='error', message='server restarted' "
                  "WHERE status IN ('queued','running','cancel_requested')")


def stop() -> None:
    """应用关闭时调用：排队中的任务不再开工，运行中的任务由协作式取消在阶段边界收尾。

    ThreadPoolExecutor 注册了 atexit 钩子会等线程结束——不主动 shutdown 时，一次长解析
    （MinerU 超时上限 30 分钟）会让 Ctrl+C / 重启后的旧进程一直挂着。"""
    global _pool_stopped, _tail_pool_stopped
    with _pool_lock:
        _pool.shutdown(wait=False, cancel_futures=True)
        _pool_stopped = True
    with _tail_pool_lock:
        _tail_pool.shutdown(wait=False, cancel_futures=True)
        _tail_pool_stopped = True


def submit_parse(paper_id: str) -> str:
    job_id = db.create_job("parse", paper_id=paper_id)
    _live_pool().submit(_run_parse, job_id, paper_id)
    return job_id


def cancel_job(job_id: str) -> dict | None:
    """请求取消：仅 queued/running 可取消（置 cancel_requested，协作式终止）。"""
    job = db.get_job(job_id)
    if not job:
        return None
    if job["status"] in ("queued", "running"):
        db.update_job(job_id, status="cancel_requested",
                      message="取消请求已受理，等待阶段边界终止…")
        return db.get_job(job_id)
    return job


def submit_version_diff(base_id: str, target_id: str) -> str:
    """DiffLens 版本差异任务（rag/version_diff.compute_diff → version_diffs 缓存）。"""
    job_id = db.create_job("version_diff", paper_id=target_id)
    _live_pool().submit(_run_version_diff, job_id, base_id, target_id)
    return job_id


def submit_figure_desc(paper_id: str) -> str:
    """深挖工程 3.2：图描述 + 公式读法作业（入库完成后异步触发，不阻塞上传）。

    生成 figure_descs / formula_reads（幂等缓存）后定向刷新图块行——描述/读法进
    索引文本，展示文本不变；作业失败不影响论文入库（job message 如实标注）。"""
    job_id = db.create_job("figure_desc", paper_id=paper_id)
    _live_pool().submit(_run_figure_desc, job_id, paper_id)
    return job_id


def submit_index_tail(paper_id: str, page_lo: int, page_hi: int) -> str:
    """分级索引 S3：后段正文后台续建（[page_lo, page_hi) 页窗，hi<=0 = 至末页）。

    幂等：提交前清掉同篇 queued 的旧续建作业（重解析后重新提交时旧窗口作废）；
    running 中的旧作业不强行中断（页窗删旧插新幂等，竞态窗口极小）。
    独立单工池：续建一次可达 ~2h（嵌入限流 6.2 批/min 实测），与上传解析共享
    2-worker 主池会占住一个 worker、演示期间上传被排队。"""
    with db.tx() as c:
        c.execute("UPDATE jobs SET status='cancelled', message='新的续建作业已提交，旧窗口作废' "
                  "WHERE paper_id=? AND kind='index_tail' AND status='queued'", (paper_id,))
    job_id = db.create_job("index_tail", paper_id=paper_id)
    _live_tail_pool().submit(_run_index_tail, job_id, paper_id, page_lo, page_hi)
    return job_id
