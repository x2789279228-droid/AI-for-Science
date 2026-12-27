
"""运行时连接与事务原语（R9）：零依赖——仅 sqlite3/config。

门面（__init__）与 records 均从这里导入；`_local`/`_write_lock` 单例在此定义，
`monkeypatch.setattr(db, "DB_PATH", ...)` 经门面 re-export 的 DB_PATH 属性生效。
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from ..log import logger

_local = threading.local()
_write_lock = threading.Lock()


def _write_lock_held() -> bool:
    """当前线程是否已持有写锁（tx 重入探测——锁本身非重入，重入=死锁到超时）。"""
    return getattr(_local, "tx_depth", 0) > 0


def _db_path() -> str:
    """运行时查包属性——tests `monkeypatch.setattr(db, "DB_PATH", ...)` 打桩生效
    （R9 拆包后 connect 移入 _runtime，经 app.db 包属性间接读取保 patch 面）。"""
    from . import DB_PATH as _p
    return _p


def connect() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(_db_path(), check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
        # FTS5 merge 等操作会写磁盘临时文件；bash 启动环境泄漏 TMPDIR=/tmp 时
        # （Windows 无此路径）报 "unable to open database file"——内存临时存储根治
        conn.execute("PRAGMA temp_store=MEMORY")
        _local.conn = conn
    return conn


def _rollback_quietly(conn: sqlite3.Connection,
                      original: BaseException | None = None) -> bool:
    """尽力回滚：连接已坏时 rollback 自己会抛——不盖掉正在传播的原异常，但不再静默。

    返回是否回滚成功；失败时 logger.error（带 rollback 异常与原始异常），给原异常
    挂 ``__notes__`` 供调用方感知，不重抛 rollback 异常（保持原异常优先语义）。"""
    try:
        if conn.in_transaction:
            conn.rollback()
        return True
    except Exception as e:  # noqa: BLE001 —— 回滚失败不覆盖原异常，但必须可见
        detail = f"{type(e).__name__}: {e}"
        orig = (f"；原始异常 {type(original).__name__}: {original}"
                if original is not None else "")
        logger.error(f"数据库 rollback 失败（{detail}{orig}）", module="db")
        if original is not None:
            with suppress(Exception):
                original.add_note(f"rollback failed: {detail}")
        return False


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """写事务（串行化，SQLite 单写者）。同线程重入直接 RuntimeError——
    _write_lock 非重入，嵌套 tx() 会静默死锁到 busy 超时（护栏改为显式报错，
    非嵌套调用方行为不变）。

    回滚覆盖**任何**退出路径（含 BaseException）：此前只接 Exception——生成器被提前
    close（GeneratorExit）、Ctrl+C（KeyboardInterrupt）这类退出不回滚，本线程连接上
    留着一个打开的写事务 = 一直握着 SQLite 写锁；写锁本身非重入，下一个拿到
    _write_lock 的线程要白等满 busy_timeout（30s）才报 database is locked。"""
    if _write_lock_held():
        raise RuntimeError("nested db.tx()（同线程重入写锁会死锁——先退出外层事务再开新事务）")
    with _write_lock:
        _local.tx_depth = 1
        conn = connect()
        try:
            # 自愈：这条线程专用连接若还挂着上一轮遗留的未结事务，先收掉——
            # 否则本轮写入会并进那个旧事务，旧锁也继续挡着别的线程
            _rollback_quietly(conn)
            yield conn
            conn.commit()
        except BaseException as exc:
            _rollback_quietly(conn, original=exc)
            raise
        finally:
            _local.tx_depth = 0


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


def now() -> float:
    return time.time()


def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return connect().execute(sql, params).fetchall()
