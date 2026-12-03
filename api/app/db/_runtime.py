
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
from contextlib import contextmanager

from ..config import DB_PATH

_local = threading.local()
_write_lock = threading.Lock()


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


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """写事务（串行化，SQLite 单写者）。"""
    with _write_lock:
        conn = connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


def now() -> float:
    return time.time()


def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return connect().execute(sql, params).fetchall()
