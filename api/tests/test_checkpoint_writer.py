"""P9 归因第一动作回归：AsyncCheckpointSaver（writer 线程 + 批量落库 + flush 语义）。

覆盖：put 返回体与父类同构、读前隐式 flush（read-your-writes）、put/put_writes 顺序、
并发多 writer 不丢、close 排空哨兵后队列、开关回退同步实现、PRAGMA synchronous=NORMAL。
"""
from __future__ import annotations

import sqlite3
import threading

from app.agents import checkpointer as ck
from app.config import settings


def _mk_saver(tmp_path, monkeypatch, *, async_writes=True):
    """隔离 checkpoints.db 建一个 saver（测试结束关线程 + 还原模块单例）。"""
    db_file = str(tmp_path / "ckpt_test.db")
    monkeypatch.setattr(ck, "CHECKPOINT_DB_PATH", db_file)
    monkeypatch.setattr(ck, "_saver", None)
    monkeypatch.setattr(settings, "checkpoint_async_writes", async_writes, raising=False)
    saver = ck.get_saver()
    return saver, db_file


def _cfg(tid, ns="", cid=None):
    conf = {"configurable": {"thread_id": tid, "checkpoint_ns": ns}}
    if cid:
        conf["configurable"]["checkpoint_id"] = cid
    return conf


def _cp(i):
    return {"id": f"cp-{i:04d}", "ts": "2026-12-23T00:00:00+00:00",
            "channel_values": {"x": i}, "versions_read": {}, "parent_config": None,
            "channel_scores": None, "metadata": None}


def test_async_put_return_shape_and_read_your_writes(tmp_path, monkeypatch):
    saver, _ = _mk_saver(tmp_path, monkeypatch)
    try:
        cfg = _cfg("t_shape")
        out = saver.put(cfg, _cp(1), {"step": 1, "source": "input"}, {})
        # 返回体同步构造且与父类逐键同构（LangGraph 依赖它推进 config）
        assert out["configurable"]["checkpoint_id"] == "cp-0001"
        assert out["configurable"]["thread_id"] == "t_shape"
        tup = saver.get_tuple(cfg)          # 读路径自带 flush
        assert tup is not None and tup.checkpoint["id"] == "cp-0001"
        assert saver.flush(timeout=2.0) is True
        assert saver.stats()["pending"] == 0
        # 修复二轮#3：async 档连接必须带 NORMAL（PRAGMA 随 flag 门控的另一半）
        assert int(saver.conn.execute("PRAGMA synchronous").fetchone()[0]) == 1
    finally:
        saver.close()


def test_async_ordering_and_latest_wins(tmp_path, monkeypatch):
    saver, _ = _mk_saver(tmp_path, monkeypatch)
    try:
        cfg = _cfg("t_order")
        for i in (1, 2, 3):
            saver.put(cfg, _cp(i), {"step": i, "source": "loop"}, {})
        tup = saver.get_tuple(cfg)
        assert tup.checkpoint["id"] == "cp-0003", "同线程入队顺序=FIFO，最新 checkpoint 可读"
    finally:
        saver.close()


def test_async_put_writes_persisted(tmp_path, monkeypatch):
    saver, _ = _mk_saver(tmp_path, monkeypatch)
    try:
        cfg = _cfg("t_writes")
        cp = _cp(1)
        after = saver.put(cfg, cp, {"step": 1, "source": "input"}, {})
        wc = _cfg("t_writes", cid="cp-0001")
        saver.put_writes(wc, [("$", {"x": 1})], task_id="task1")
        assert saver.flush(timeout=2.0)
        rows = saver.get_tuple(wc)
        assert rows is not None
        con = sqlite3.connect(str(tmp_path / "ckpt_test.db"))
        n = con.execute("SELECT COUNT(*) FROM writes WHERE thread_id='t_writes'").fetchone()[0]
        con.close()
        assert n >= 1, "put_writes 已随 flush 落库"
        assert after["configurable"]["checkpoint_ns"] == ""
    finally:
        saver.close()


def test_async_concurrent_writers_no_loss(tmp_path, monkeypatch):
    """8 线程 × 10 put：单 writer 线程串行吸收，flush 后一行不丢、无异常逃逸。"""
    saver, _ = _mk_saver(tmp_path, monkeypatch)
    errs: list = []

    def _w(tid: int) -> None:
        try:
            for i in range(10):
                saver.put(_cfg(f"mt{tid}"), _cp(i), {"step": i, "source": "loop"}, {})
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    try:
        ts = [threading.Thread(target=_w, args=(k,)) for k in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert errs == []
        assert saver.flush(timeout=5.0)
        con = sqlite3.connect(str(tmp_path / "ckpt_test.db"))
        n = con.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
        con.close()
        assert n == 80
    finally:
        saver.close()


def test_close_drains_pending_then_stops(tmp_path, monkeypatch):
    """close() 前入队的写必须全部落库（哨兵后不得吞写），线程随之前退出。"""
    saver, _ = _mk_saver(tmp_path, monkeypatch)
    for i in range(5):
        saver.put(_cfg("t_close"), _cp(i), {"step": i, "source": "loop"}, {})
    saver.close()
    con = sqlite3.connect(str(tmp_path / "ckpt_test.db"))
    n = con.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id='t_close'").fetchone()[0]
    con.close()
    assert n == 5, "close 必须排空 pending"
    assert saver.stats()["alive"] is False
    # close 后再写：回退同步路径（不炸、能读到）
    saver.put(_cfg("t_after_close"), _cp(9), {"step": 1, "source": "loop"}, {})
    assert saver.get_tuple(_cfg("t_after_close")) is not None


def test_sync_fallback_and_pragma(tmp_path, monkeypatch):
    """checkpoint_async_writes=0 回退父类同步实现；连接为 WAL，sync 档不执行 NORMAL——
    保持 sqlite 默认 FULL（修复二轮#3：A/B 两格不再共享 NORMAL 收益，FULL→NORMAL
    的差异才是 async 档对照的一部分）。"""
    saver, db_file = _mk_saver(tmp_path, monkeypatch, async_writes=False)
    assert not isinstance(saver, ck.AsyncCheckpointSaver)
    cfg = _cfg("t_sync")
    saver.put(cfg, _cp(1), {"step": 1, "source": "input"}, {})
    assert saver.get_tuple(cfg).checkpoint["id"] == "cp-0001"
    con = sqlite3.connect(db_file)
    assert con.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    con.close()
    # synchronous 是连接级 PRAGMA：断言 saver 实际使用的连接，而非新开观察者连接
    assert int(saver.conn.execute("PRAGMA synchronous").fetchone()[0]) == 2   # FULL（默认）


def test_delete_thread_flushes_first(tmp_path, monkeypatch):
    saver, _ = _mk_saver(tmp_path, monkeypatch)
    try:
        cfg = _cfg("t_del")
        saver.put(cfg, _cp(1), {"step": 1, "source": "input"}, {})
        saver.delete_thread("t_del")          # 内部 flush → 删除可见终态
        assert saver.get_tuple(cfg) is None
    finally:
        saver.close()
