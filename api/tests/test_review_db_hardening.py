"""审查批（SQLite 持久层加固）专项回归。

覆盖：嵌套 tx 护栏（#11）、FTS 回补幂等/去重（#4/#5）、负 limit 双向钳制（#8）、
原子轮次分配（#7）、trace 双写者不丢事件（#3）、update_job 列白名单（#10）、
实体/边 check-then-insert 并发安全（#2）、future_checks 去重键（#16）、
list_events with_vec/负 limit（#8/#14）、qa_logs/孤儿反馈清理（#18）、
注释层回显截断与 bbox 校验（#12）。

数据目录由 conftest 会话隔离；本文件自建的行用唯一前缀并在 finally 清理。
"""
from __future__ import annotations

import json
import threading
import time
import uuid

import pytest

from app import db, threads_store, trace_store
from app.db import migrations as db_migrations
from app.db.records import prune_orphan_feedback, prune_qa_logs, update_job
from app.memory import store as mem_store

# 各测试用唯一前缀，多进程并行 pytest 互不干扰
_P = "zzhard" + uuid.uuid4().hex[:8]


# ---------- #11 嵌套 tx 护栏 ----------

def test_nested_tx_raises_instead_of_deadlock():
    with pytest.raises(RuntimeError, match="nested db.tx"):  # noqa: SIM117 —— 嵌套形态即被测行为
        with db.tx():
            with db.tx():
                pass
    # 外层事务正常提交后锁释放，后续写事务照常可用（护栏不改变非嵌套行为）
    with db.tx() as c:
        c.execute("SELECT 1")


# ---------- #10 update_job 列白名单 ----------

def test_update_job_whitelist():
    job_id = db.create_job("hardening_whitelist")
    try:
        update_job(job_id, status="running", progress=0.5, message="ok")
        job = db.get_job(job_id)
        assert job["status"] == "running" and job["progress"] == 0.5
        with pytest.raises(ValueError, match="非法列"):
            update_job(job_id, status="running",
                       created_at=1.0)   # created_at 不允许外部改
        with pytest.raises(ValueError, match="非法列"):
            update_job(job_id, **{"id=1; DROP TABLE jobs": "x"})
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM jobs WHERE id=?", (job_id,))


# ---------- #7 原子轮次分配（两线程同会话不撞号） ----------

def test_start_thread_next_atomic_turn_allocation():
    conv = f"{_P}_atomic"
    threads_store.init()
    try:
        results: list[tuple[str, int]] = []
        errors: list[Exception] = []
        barrier = threading.Barrier(8)

        def worker() -> None:
            try:
                barrier.wait()
                results.append(threads_store.start_thread_next(conv, "q", []))
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        ts = [threading.Thread(target=worker) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert not errors, errors
        turns = sorted(turn for _, turn in results)
        assert turns == list(range(1, 9)), f"8 个并发发送必须拿到 8 个不同 turn：{turns}"
        assert len({tid for tid, _ in results}) == 8
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM chat_threads WHERE conversation_id=?", (conv,))


# ---------- #8 负 limit 不再全表导出（store 层） ----------

def test_negative_limit_clamped_in_threads_store_and_memory_store():
    conv = f"{_P}_neglim"
    threads_store.init()
    try:
        for turn in range(1, 4):
            threads_store.start_thread(f"{conv}:{turn}", conv, turn, "q", [])
        # 负 LIMIT 在 SQLite 语义 = 不设限 → 必须被钳成 1，不得返回全部 3 行
        assert len(threads_store.list_threads(conv, "", -1)) == 1
        assert len(threads_store.conversation_turns(conv, -1)) == 1
        assert len(threads_store.list_conversations(-1)) == 1
        # 记忆事件同理
        for i in range(3):
            mem_store.add_event("finding", f"{_P} ev{i}", conversation_id=conv)
        got = mem_store.list_events(conversation_id=conv, limit=-1)
        assert len(got) == 1, "list_events 负 limit 必须钳为 1"
        # list_edges（新加 limit 参数）：造 2 条边，负 limit 只回 1 条
        mem_store.upsert_edge(f"{_P}_es", f"{_P}_ed1", "supports")
        mem_store.upsert_edge(f"{_P}_es", f"{_P}_ed2", "supports")
        assert len(mem_store.list_edges(status="active", limit=-1)) == 1
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM chat_threads WHERE conversation_id=?", (conv,))
            c.execute("DELETE FROM memory_events WHERE conversation_id=?", (conv,))
            c.execute("DELETE FROM memory_edges WHERE src LIKE ?", (f"{_P}_%",))


# ---------- #3 trace 双写者不丢事件 + 截断标记 ----------

def test_append_trace_two_writers_no_lost_events(monkeypatch):
    tid = f"{_P}_trace"
    trace_store.init()
    n_per_writer = 40
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def writer(tag: str) -> None:
        try:
            for batch in range(n_per_writer // 10):
                if batch == 0:
                    barrier.wait()   # 两个写者同起点，最大化重叠窗口
                trace_store.append_trace(
                    tid, f"{_P}_conv", 1, "q", "running",
                    [(f"{tag}_{batch}_{i}", {"i": i}) for i in range(10)])
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=writer, args=("a",)),
          threading.Thread(target=writer, args=("b",))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors, errors
    tr = trace_store.get_trace(tid)
    assert tr is not None
    assert len(tr["events"]) == 2 * n_per_writer, "两个写者的事件必须全部在账本里（无丢失）"
    kinds = [e["kind"] for e in tr["events"]]
    assert sum(k.startswith("a_") for k in kinds) == n_per_writer
    assert sum(k.startswith("b_") for k in kinds) == n_per_writer
    assert not tr.get("truncated")


def test_append_trace_truncation_marker(monkeypatch):
    tid = f"{_P}_trunc"
    trace_store.init()
    monkeypatch.setattr(trace_store, "_MAX_EVENTS", 10)
    trace_store.append_trace(tid, f"{_P}_conv2", 1, "q", "running",
                             [(f"e{i}", {"i": i}) for i in range(15)])
    stored = json.loads(db.query(
        "SELECT events_json FROM trace_events WHERE thread_id=?", (tid,))[0]["events_json"])
    assert len(stored) == 11   # 标记 + 最后 10 条
    assert stored[0]["kind"] == "trace_truncated"
    assert stored[0]["data"]["dropped"] == 5
    tr = trace_store.get_trace(tid)
    assert tr["truncated"] is True and tr["truncated_dropped"] == 5
    assert len(tr["events"]) == 10
    assert tr["events"][0]["kind"] == "e5", "必须保留最后 N 条"
    # 未知 kind 对直读 events_json 的既有读者（health/audit）无害：均为 dict
    assert all(isinstance(e, dict) and "kind" in e for e in stored)
    with db.tx() as c:
        c.execute("DELETE FROM trace_events WHERE thread_id=?", (tid,))


# ---------- #4/#5 FTS 回补：只补缺失 + 去重 + text_cjk 幂等回填 ----------

def _mk_chunk(c, cid: str, seq: int, text: str) -> None:
    c.execute("INSERT INTO chunks(id,paper_id,seq,text) VALUES(?,?,?,?)",
              (cid, f"{_P}_paper", seq, text))


def test_cjk_migration_backfills_missing_only_and_dedupes():
    ids = [f"{_P}_c{i}" for i in range(4)]
    try:
        with db.tx() as c:
            for i, cid in enumerate(ids):
                _mk_chunk(c, cid, i, f"加固测试文本 {i} attention")
            # 0 号：FTS 缺失；1 号：正常；2 号：FTS 缺失；3 号：FTS 正常但重复插一行
            c.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (ids[1], f"{_P}_paper", "x"))
            c.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (ids[3], f"{_P}_paper", "x"))
            c.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (ids[3], f"{_P}_paper", "dup"))
            # 5 号 chunk 留空 text_cjk（模拟 #5：ALTER 提交后回填被中断）
            c.execute("INSERT INTO chunks(id,paper_id,seq,text,text_cjk) VALUES(?,?,?,?, '')",
                      (f"{_P}_c5", f"{_P}_paper", 5, "回填中断的行"))

            db_migrations._migrate_cjk_index(c)

            n_chunks = c.execute(
                "SELECT COUNT(*) FROM chunks WHERE paper_id=?", (f"{_P}_paper",)).fetchone()[0]
            n_fts = c.execute(
                "SELECT COUNT(*) FROM chunks_fts WHERE paper_id=?", (f"{_P}_paper",)).fetchone()[0]
            assert n_chunks == 5 and n_fts == 5, (n_chunks, n_fts)
            dup = c.execute(
                "SELECT COUNT(*) FROM (SELECT chunk_id FROM chunks_fts "
                "GROUP BY chunk_id HAVING COUNT(*)>1)").fetchone()[0]
            assert dup == 0, "重复 FTS 行必须被清掉"
            # 3 号保留的是最小 rowid 的原行（非 dup 行）
            kept = c.execute("SELECT text_cjk FROM chunks_fts WHERE chunk_id=?",
                             (ids[3],)).fetchall()
            assert len(kept) == 1 and kept[0][0] == "x"
            # 缺失的两行已回补（text_cjk = bigram(text)）
            for cid in (ids[0], ids[2]):
                row = c.execute("SELECT text_cjk FROM chunks_fts WHERE chunk_id=?",
                                (cid,)).fetchone()
                assert row and "attention" in row[0]
            # #5：text_cjk 空行被幂等回填（不依赖「列刚加上」标记）
            fixed = c.execute("SELECT text_cjk FROM chunks WHERE id=?", (f"{_P}_c5",)).fetchone()[0]
            assert fixed != ""

            # 幂等：再跑一遍零变化
            before = c.execute("SELECT COUNT(*) FROM chunks_fts WHERE paper_id=?",
                               (f"{_P}_paper",)).fetchone()[0]
            db_migrations._migrate_cjk_index(c)
            after = c.execute("SELECT COUNT(*) FROM chunks_fts WHERE paper_id=?",
                              (f"{_P}_paper",)).fetchone()[0]
            assert before == after == 5
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM chunks_fts WHERE paper_id=?", (f"{_P}_paper",))
            c.execute("DELETE FROM chunks WHERE paper_id=?", (f"{_P}_paper",))


# ---------- #16 future_checks 去重 + 唯一键 ----------

def test_future_checks_dedupe_and_unique_index(tmp_path, monkeypatch):
    """独立临时库上验证 _migrate_indexes：先去重（每组保留最新）再加唯一索引，
    此后 INSERT OR REPLACE 成为真正的按 idea_sig upsert。"""
    import sqlite3

    from app.db.schema import SCHEMA

    target = tmp_path / "fc.db"
    conn = sqlite3.connect(str(target))
    conn.executescript(SCHEMA)
    now = time.time()
    rows = [
        ("fc_old1", "sig_a", "旧实现", "open", 100.0, 10),
        ("fc_new1", "sig_a", "新实现", "partial", now, 20),
        ("fc_old2", "sig_b", "旧 b", "open_unverified", 200.0, 30),
        ("fc_tie1", "sig_c", "平局先", "open", now, 40),
        ("fc_tie2", "sig_c", "平局后（更大 rowid 保留）", "solved", now, 50),
    ]
    conn.executemany(
        "INSERT INTO future_checks(id,idea_sig,idea_text,verdict,checked_at,external_count) "
        "VALUES(?,?,?,?,?,?)", rows)
    db_migrations._migrate_indexes(conn)
    conn.commit()
    left = conn.execute(
        "SELECT id FROM future_checks ORDER BY idea_sig").fetchall()
    assert [r[0] for r in left] == ["fc_new1", "fc_old2", "fc_tie2"], left
    # 唯一索引在位：INSERT OR REPLACE 同 sig → 替换旧行（真正的 upsert）
    conn.execute(
        "INSERT OR REPLACE INTO future_checks(id,idea_sig,idea_text,verdict,checked_at,external_count) "
        "VALUES(?,?,?,?,?,?)", ("fc_new2", "sig_a", "再次核查", "open", now + 1, 60))
    conn.commit()
    assert conn.execute(
        "SELECT COUNT(*) FROM future_checks WHERE idea_sig='sig_a'").fetchone()[0] == 1
    assert conn.execute(
        "SELECT id FROM future_checks WHERE idea_sig='sig_a'").fetchone()[0] == "fc_new2"
    # 幂等：再跑一遍无副作用
    db_migrate = db_migrations._migrate_indexes
    db_migrate(conn)
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM future_checks").fetchone()[0] == 3
    conn.close()


# ---------- #2 实体/边并发 check-then-insert ----------

def test_resolve_entity_concurrent_same_name_single_row():
    user = f"{_P}_u"
    errors: list[Exception] = []
    barrier = threading.Barrier(6)

    def worker() -> None:
        try:
            barrier.wait()
            mem_store.resolve_entity("  Transformer   X ", user_id=user)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=worker) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors, errors
    rows = db.query("SELECT * FROM entities WHERE user_id=?", (user,))
    assert len(rows) == 1, f"并发解析同名必须只建一个实体：{len(rows)}"


def test_upsert_edge_concurrent_confirm_count():
    src, dst = f"{_P}_s", f"{_P}_d"
    errors: list[Exception] = []
    barrier = threading.Barrier(6)

    def worker(i: int) -> None:
        try:
            barrier.wait()
            mem_store.upsert_edge(src, dst, "supports",
                                  evidence={"sim": i / 10}, verdict_source=f"v{i}")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors, errors
    rows = db.query("SELECT * FROM memory_edges WHERE src=? AND dst=?", (src, dst))
    assert len(rows) == 1, f"并发确认同三元组必须只有一行：{len(rows)}"
    assert rows[0]["confirm_count"] == 6
    assert len(json.loads(rows[0]["evidence_json"])["evidence"]) == 6
    # supports↔refutes 翻转语义保留：翻转后旧边 superseded、新边 active
    mem_store.upsert_edge(src, dst, "refutes")
    rows = db.query("SELECT relation, status FROM memory_edges WHERE src=? AND dst=? "
                    "ORDER BY relation", (src, dst))
    assert [(r["relation"], r["status"]) for r in rows] == [
        ("refutes", "active"), ("supports", "superseded")]
    with db.tx() as c:
        c.execute("DELETE FROM memory_edges WHERE src=?", (src,))
        c.execute("DELETE FROM entities WHERE user_id LIKE ?", (f"{_P}_%",))


# ---------- #14 list_events with_vec ----------

def test_list_events_with_vec_filter():
    conv = f"{_P}_vec"
    ev = mem_store.add_event("finding", f"{_P} vec测试", conversation_id=conv,
                             vec=b"\x00\x00\x80?")
    try:
        default = mem_store.list_events(conversation_id=conv)
        assert "vec" in default[0], "默认必须保持旧行为（含 vec）"
        slim = mem_store.list_events(conversation_id=conv, with_vec=False)
        assert "vec" not in slim[0]
        assert slim[0]["id"] == ev["id"] and slim[0]["content"] == ev["content"]
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM memory_events WHERE conversation_id=?", (conv,))


# ---------- #18 保留清理 ----------

def test_prune_qa_logs_and_orphan_feedback():
    tag = f"{_P}_prune"
    old_ts = time.time() - 200 * 86400.0
    try:
        with db.tx() as c:
            c.execute("INSERT INTO qa_logs(ts,module) VALUES(?,?)", (old_ts, tag))
            c.execute("INSERT INTO qa_logs(ts,module) VALUES(?,?)", (time.time(), tag))
            rec_id = f"{_P}_rec"
            c.execute("INSERT INTO recommendations(id,user_id,title,scores,reason,created_at) "
                      "VALUES(?,?,?,?,?,?)", (rec_id, tag, "t", "{}", "r", time.time()))
            c.execute("INSERT INTO recommend_feedback(rec_id,user_id,vote,created_at) "
                      "VALUES(?,?,?,?)", (rec_id, tag, 1, time.time()))
            c.execute("INSERT INTO recommend_feedback(rec_id,user_id,vote,created_at) "
                      "VALUES(?,?,?,?)", (f"{_P}_ghost", tag, -1, time.time()))
        assert prune_qa_logs(0) == 0, "days<=0 = 永久保留，零写入"
        assert db.query("SELECT COUNT(*) c FROM qa_logs WHERE module=?", (tag,))[0]["c"] == 2
        deleted = prune_qa_logs(90)
        assert deleted >= 1
        rows = db.query("SELECT ts FROM qa_logs WHERE module=?", (tag,))
        assert len(rows) == 1 and rows[0]["ts"] > time.time() - 100 * 86400.0
        # 孤儿反馈：ghost 行的 rec 不存在 → 删；有效 rec 的反馈保留
        assert prune_orphan_feedback() >= 1
        left = db.query("SELECT rec_id FROM recommend_feedback WHERE user_id=?", (tag,))
        assert [r["rec_id"] for r in left] == [f"{_P}_rec"]
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM qa_logs WHERE module=?", (tag,))
            c.execute("DELETE FROM recommend_feedback WHERE user_id=?", (tag,))
            c.execute("DELETE FROM recommendations WHERE id=?", (f"{_P}_rec",))


# ---------- #12 注释层：回显截断 + bbox 校验 ----------

def test_annotation_echo_truncated_and_bbox_validation():
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    headers = {"X-User-Id": _P}
    paper_id = f"{_P}_anp"
    try:
        long_quote = "Q" * 1000
        r = client.post("/api/annotations", headers=headers, json={
            "paper_id": paper_id, "quote": long_quote, "note": "N" * 1000,
            "bbox": [0.1, 0.2, 0.8, 0.3]})
        assert r.status_code == 200
        body = r.json()
        assert len(body["quote"]) == 400, "回显必须是截断后的存储值"
        assert len(body["note"]) == 400
        stored = db.query("SELECT quote, note FROM annotations WHERE id=?", (body["id"],))
        assert stored[0]["quote"] == body["quote"] and stored[0]["note"] == body["note"]

        r = client.post("/api/annotations", headers=headers, json={
            "paper_id": paper_id, "bbox": [0.1, 0.2, 0.3, 0.4, 0.5]})
        assert r.status_code == 400, "bbox 超过 4 个值必须 400"
        # NaN/Inf 字面量：TestClient 的 json= 会先在客户端被 json.dumps 拒绝，故发原始 body
        r = client.post("/api/annotations", headers={**headers, "Content-Type": "application/json"},
                        content='{"paper_id": "%s", "bbox": [0.1, NaN]}' % paper_id)  # noqa: UP031
        assert r.status_code == 400, "bbox 含 NaN/Inf 必须 400"
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM annotations WHERE paper_id=?", (paper_id,))
