"""SQLite 数据底座包（R9）：db.py → db/ 包。

门面保留运行时入口（connect/tx/query/init_db/new_id/now + ContextVar）；
SCHEMA 迁 schema.py、迁移迁 migrations.py、记录操作迁 records.py。
`app.db.<name>` 全量 re-export（含 `db.query`/`db.tx`/`DB_PATH` 等可变全局——
tests/scripts 与 `monkeypatch.setattr(db, "DB_PATH", ...)` 打桩面不变）。
"""
from __future__ import annotations

from ..config import DB_PATH
from ._runtime import (
    _local,
    _write_lock,
    connect,
    new_id,
    now,
    query,
    tx,
)
from .migrations import (
    _migrate_chunks_context,
    _migrate_cjk_index,
    _migrate_papers_dedup2,
    _migrate_papers_doc_type,
    _migrate_papers_module1,
    _migrate_qa_doc_mode,
    _migrate_qa_prompt_version,
    _migrate_qa_run_tag,
    _migrate_reference_meta,
    _migrate_references_rich,
    _migrate_tracked_items_meta,
    qa_doc_mode,
    qa_run_tag,
)
from .records import (
    create_dedup_alert,
    create_job,
    delete_pending_alert_pair,
    delete_terminology,
    get_dedup_alert,
    get_job,
    get_version_diff,
    job_cancel_requested,
    list_terminology,
    log_qa,
    pending_alerts_for,
    save_version_diff,
    update_job,
    upsert_terminology,
)
from .schema import SCHEMA


def init_db() -> None:
    with _write_lock:
        conn = connect()
        conn.executescript(SCHEMA)
        _migrate_cjk_index(conn)
        _migrate_qa_prompt_version(conn)
        _migrate_papers_module1(conn)
        _migrate_papers_dedup2(conn)
        _migrate_papers_doc_type(conn)
        _migrate_references_rich(conn)
        _migrate_reference_meta(conn)
        _migrate_tracked_items_meta(conn)
        _migrate_qa_doc_mode(conn)
        _migrate_qa_run_tag(conn)
        _migrate_chunks_context(conn)
        conn.commit()




__all__ = [
    "DB_PATH",
    "SCHEMA",
    "_local",
    "_write_lock",
    "connect",
    "create_dedup_alert",
    "create_job",
    "delete_pending_alert_pair",
    "delete_terminology",
    "get_dedup_alert",
    "get_job",
    "get_version_diff",
    "init_db",
    "job_cancel_requested",
    "list_terminology",
    "log_qa",
    "new_id",
    "now",
    "pending_alerts_for",
    "qa_doc_mode",
    "qa_run_tag",
    "query",
    "save_version_diff",
    "tx",
    "update_job",
    "upsert_terminology",
]
