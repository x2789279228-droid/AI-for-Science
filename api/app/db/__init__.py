"""SQLite 数据底座包（R9）：db.py → db/ 包。

门面保留运行时入口（connect/tx/query/init_db/new_id/now + ContextVar）；
SCHEMA 迁 schema.py、迁移迁 migrations.py、记录操作迁 records.py。
`app.db.<name>` 全量 re-export（含 `db.query`/`db.tx`/`DB_PATH` 等可变全局——
tests/scripts 与 `monkeypatch.setattr(db, "DB_PATH", ...)` 打桩面不变）。
"""
from __future__ import annotations

from ..config import DB_PATH
from . import _runtime as _rt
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
    _migrate_indexes,
    _migrate_papers_dedup2,
    _migrate_papers_doc_type,
    _migrate_papers_module1,
    _migrate_qa_doc_mode,
    _migrate_qa_prompt_version,
    _migrate_qa_run_tag,
    _migrate_reference_meta,
    _migrate_references_rich,
    _migrate_tracked_items_meta,
    _migrate_translations_v9,
    _migrate_writing_drafts_v6,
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
    prune_orphan_feedback,
    prune_qa_logs,
    prune_traces,
    save_version_diff,
    update_job,
    upsert_terminology,
)
from .schema import SCHEMA


def init_db() -> None:
    # 经 _rt 属性查读 _local/锁（tests 会整体替换 _runtime._local——必须与
    # connect()/tx() 看到的是同一对象）。重入探测与 tx() 同款：写锁非重入，嵌套即死锁。
    if _rt._write_lock_held():
        raise RuntimeError("nested db.tx()（同线程重入写锁会死锁——先退出外层事务再开新事务）")
    with _rt._write_lock:
        _rt._local.tx_depth = 1
        conn = None
        try:
            conn = connect()
            # 先收掉本线程连接上可能遗留的未结事务，再跑 DDL——executescript 会先 COMMIT
            # 挂起的事务，遗留的半截写入会被顺势提交
            _rt._rollback_quietly(conn)
            conn.executescript(SCHEMA)
            # F1：SCHEMA 建表（幂等 IF NOT EXISTS）之后，所有迁移放进同一个显式写事务；
            # 任一步失败整批回滚（SQLite DDL 参与显式事务），不再有隐式提交残留。
            conn.execute("BEGIN IMMEDIATE")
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
            _migrate_writing_drafts_v6(conn)
            _migrate_translations_v9(conn)
            _migrate_chunks_context(conn)
            _migrate_indexes(conn)
            conn.commit()
        except BaseException as exc:
            # 迁移中途失败：整批回滚（全部迁移幂等，下次启动重做），
            # 不把半开事务留在启动线程（= 事件循环线程）的连接上；
            # rollback 自身失败会记 logger.error 并挂 note，但不掩盖原异常。
            if conn is not None:
                _rt._rollback_quietly(conn, original=exc)
            raise
        finally:
            # 中途任一迁移抛异常也必须复位：tx_depth 卡在 1 会让本线程此后每次 tx() 都误报
            # 「嵌套事务」而彻底不可写（启动线程上尤其隐蔽）。
            _rt._local.tx_depth = 0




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
    "prune_orphan_feedback",
    "prune_qa_logs",
    "prune_traces",
    "qa_doc_mode",
    "qa_run_tag",
    "query",
    "save_version_diff",
    "tx",
    "update_job",
    "upsert_terminology",
]
