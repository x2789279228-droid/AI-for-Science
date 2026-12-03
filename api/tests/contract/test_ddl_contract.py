"""DDL 契约：init_db() 后的 sqlite_master 全量快照（含全部迁移的最终形态）。

重构不变量：表/列/索引/FTS5 虚表的 DDL 逐字节不变——`data-real` 演示快照、
用户现有 `data/` 必须零迁移可开。任何 schema 变更都属于行为变更，不在重构工程内。
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from app import db


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """独立临时库上执行与 init_db 完全相同的建库序列（SCHEMA + 全部迁移）。"""
    target = tmp_path / "contract.db"
    monkeypatch.setattr(db, "DB_PATH", target)
    db._local = threading.local()          # 丢弃线程局部缓存连接，让 connect() 读新路径
    db.init_db()
    return target


def _dump(path) -> list[dict]:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
    finally:
        conn.close()
    return [{"type": t, "name": n, "tbl_name": tb, "sql": s} for t, n, tb, s in rows]


def test_ddl_matches_baseline(fresh_db):
    from golden_store import assert_golden
    assert_golden("ddl.json", {"objects": _dump(fresh_db)})


def test_init_db_is_idempotent(fresh_db):
    """幂等：同一库连跑两次 init_db，DDL 不增不改（旧库升级路径的回归护栏）。"""
    before = _dump(fresh_db)
    db._local = threading.local()
    db.init_db()
    assert _dump(fresh_db) == before
