"""REST + SSE 路由门面（R4）：实现拆分为 papers/jobs/chat/audit 四个路由文件。

本模块组合四者的 router（注册顺序与拆分前 routes.py 单文件的端点顺序**逐项一致**，
路由契约快照 tests/contract/test_routes_contract.py 钉住），并 re-export 既有
导入面的符号：
- `routes.ChatBody` / `routes._resolve_paper_data` / `routes._etag_json`：
  scripts 与 tests 的直接导入点（含 monkeypatch 目标——`_resolve_paper_data`
  是 health-report 的依赖注入 patch 点，运行时解析）。
"""
from __future__ import annotations

from fastapi import APIRouter

from .. import db
from ..http import etag_json as _etag_json
from ..services.library import resolve_paper_data as _resolve_paper_data
from . import audit_routes, papers_routes
from .audit_routes import audit_prompts, get_qa_trace, health, health_report, qa_recent
from .audit_routes import router as audit_router
from .chat_routes import ChatBody
from .chat_routes import router as chat_router
from .jobs_routes import cancel_job, get_job
from .jobs_routes import router as jobs_router
from .papers_routes import (
                            dedup_decision,
                            delete_paper,
                            get_docir,
                            get_paper,
                            get_paper_figure,
                            get_paper_pdf,
                            get_version_diff,
                            list_families,
                            list_papers,
                            rename_paper,
                            reparse_paper,
                            restore_paper,
                            search_paper,
                            start_version_diff,
                            upload_paper,
                            upload_papers_batch,
)
from .papers_routes import router as papers_router

router = APIRouter(prefix="/api")
# 顺序保持与拆分前单文件一致（papers → jobs → chat → audit）
router.include_router(papers_router)
router.include_router(jobs_router)
router.include_router(chat_router)
router.include_router(audit_router)

# 旧单文件时代的模块属性消费面（tests 直调端点函数 / 引用子模块），逐一保留
__all__ = [
                            "ChatBody",
                            "_etag_json",
                            "_resolve_paper_data",
                            "audit_prompts",
                            "audit_routes",
                            "cancel_job",
                            "db",
                            "dedup_decision",
                            "delete_paper",
                            "get_docir",
                            "get_job",
                            "get_paper",
                            "get_paper_figure",
                            "get_paper_pdf",
                            "get_qa_trace",
                            "get_version_diff",
                            "health",
                            "health_report",
                            "list_families",
                            "list_papers",
                            "papers_routes",
                            "qa_recent",
                            "rename_paper",
                            "reparse_paper",
                            "restore_paper",
                            "router",
                            "search_paper",
                            "start_version_diff",
                            "upload_paper",
                            "upload_papers_batch",
]
