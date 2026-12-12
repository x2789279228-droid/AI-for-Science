"""旧库兼容探针：`data-real` 演示快照（scholar.db / checkpoints.db）必须零迁移可开。

这是「外部可观察行为」里最硬的一条：比赛演示库是冻结的，重构后的代码必须能
直接打开它——不丢数据、不改行数、迁移幂等。快照缺席（CI/新克隆）时整组 skip。
"""
from __future__ import annotations

import shutil
import sqlite3
import threading
from pathlib import Path

import pytest

from app import db

_FULL = Path(__file__).resolve().parents[3] / "data-real"
# CI/新克隆回退 mini 快照（make_ci_snapshot.py，2 篇论文真实行级子集随仓库分发）：
# 「迁移不改行数、零迁移可开」这条最硬的不变量不再只在开发机上被验证。
_REAL_DIR = _FULL if (_FULL / "scholar.db").exists() else \
    Path(__file__).resolve().parents[1] / "fixtures_ci" / "snapshot"
SCHOLAR = _REAL_DIR / "scholar.db"
CHECKPOINTS = _REAL_DIR / "checkpoints.db"

pytestmark = pytest.mark.skipif(not SCHOLAR.exists(), reason="演示快照缺席（data-real 与 CI mini 快照均不在）")


def _counts(path: Path) -> dict:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "AND name NOT LIKE 'chunks_fts%'")]
        out = {}
        for t in sorted(tables):
            try:
                out[t] = conn.execute(f"SELECT COUNT(*) FROM \"{t}\"").fetchone()[0]
            except sqlite3.Error:
                out[t] = -1
        return out
    finally:
        conn.close()


def test_legacy_scholar_db_opens_and_migrations_preserve_data(tmp_path, monkeypatch):
    """复制 data-real/scholar.db → 跑 init_db 等价序列 → 行数零变化、DDL 幂等。"""
    work = tmp_path / "legacy.db"
    shutil.copy2(SCHOLAR, work)
    before = _counts(work)
    assert before.get("papers", 0) > 0, "演示库异常：papers 为空"

    monkeypatch.setattr(db, "DB_PATH", work)
    import app.db._runtime as _db_rt
    _db_rt._local = threading.local()
    try:
        db.init_db()      # SCHEMA 幂等 + 全部列迁移
        after = _counts(work)
        # 审查批 #12：annotations 表自 annotation_routes 的请求时 DDL 迁入 SCHEMA——
        # init_db 在旧库上会**新建空表**，这不属于「迁移改变行数/丢数据」；
        # 其余表集合与行数仍须逐字一致（本探针的硬不变量）。
        created_empty = {t for t in after.keys() - before.keys() if after[t] == 0}
        assert {k: v for k, v in after.items() if k not in created_empty} == before, \
            f"迁移改变了行数：{set(before) ^ set(after) or {k: (before[k], after[k]) for k in before if before[k] != after.get(k)}}"

        _db_rt._local = threading.local()
        db.init_db()      # 二次执行：迁移必须幂等
        assert _counts(work) == after
    finally:
        # 关键清理：丢弃临时库的连接缓存（同 test_ddl_contract——monkeypatch 不还原
        # thread-local 里已缓存的连接，残留会把后续测试的读写指到临时库上）。
        _db_rt._local = threading.local()


def test_legacy_checkpoints_db_readable(tmp_path):
    """旧 checkpoint 库可打开且含续跑线索（完整续跑行为由 test_checkpoint.py 在新库验证）。"""
    if not CHECKPOINTS.exists():
        pytest.skip("data-real/checkpoints.db 缺席")
    # 副本必须落 tmp_path：旧实现写进 data-real/ 本身（_legacy_probe_copy.db），
    # 用完不删——冻结的演示快照目录被测试产物污染，还会被 make demo 一起拷进 data/。
    work = tmp_path / "checkpoints_copy.db"
    shutil.copy2(CHECKPOINTS, work)
    conn = sqlite3.connect(f"file:{work.as_posix()}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "checkpoints" in tables, f"checkpoint 库表异常：{sorted(tables)}"
        n = conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
        assert n >= 0
    finally:
        conn.close()
