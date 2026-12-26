"""审查回归（第二轮 · 后端与数据库健壮性）：事务任何退出路径都回滚、异常出口带请求编号、
限流键在反代之后的分桶、指标里的存储体积、SSE 心跳、删论文不越出数据目录、
Trace 账本保留开关、上传标题清洗、关停清理逐项执行。

数据目录是 conftest 的会话隔离目录；本文件自建的行与文件用完即清。全程离线。
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from starlette.requests import Request

from app import db, jobs


def _pid() -> str:
    return f"p_s2{uuid.uuid4().hex[:10]}"


def _paper(pid: str, file_path: str = "", docir_path: str = "", title: str = "S2") -> None:
    with db.tx() as c:
        c.execute(
            "INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json,doc_type,"
            "docir_path) VALUES(?,?,?,?,?,?,?,?)",
            (pid, title, file_path, f"h_{pid}", time.time(), "{}", "paper", docir_path))


def _drop_paper(pid: str) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM papers WHERE id=?", (pid,))


# ---------- 事务：任何退出路径都回滚 ----------

def test_tx_rolls_back_when_generator_is_closed_early():
    """生成器在事务块中途被 close（GeneratorExit）——不属于 Exception，此前不回滚：
    本线程连接上留着一个打开的写事务（= 一直握着 SQLite 写锁）。"""
    pid = _pid()

    def body():
        with db.tx() as c:
            c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json) "
                      "VALUES(?,?,?,?,?,?)", (pid, "t", "", "h", 1.0, "{}"))
            yield c

    gen = body()
    next(gen)
    assert db.connect().in_transaction, "前置：此刻写入尚未提交"
    gen.close()                       # GeneratorExit 从 yield 处抛出
    assert not db.connect().in_transaction, "事务块中途退出必须回滚，不得留下打开的写事务"
    assert not db.query("SELECT 1 FROM papers WHERE id=?", (pid,)), "未提交的写入不得落库"


def test_tx_survives_keyboard_interrupt_and_next_write_works():
    pid = _pid()
    with pytest.raises(KeyboardInterrupt), db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json) "
                  "VALUES(?,?,?,?,?,?)", (pid, "t", "", "h", 1.0, "{}"))
        raise KeyboardInterrupt
    assert not db.connect().in_transaction
    assert not db.query("SELECT 1 FROM papers WHERE id=?", (pid,))
    with db.tx() as c:                # 之后同线程仍可正常写
        c.execute("SELECT 1").fetchone()


def test_tx_clears_stale_transaction_left_on_thread_connection():
    """线程专用连接上挂着遗留的未结事务（事务块之外有人直接 execute 过 DML）：
    下一轮 tx 先收掉它，而不是把新写入并进那个旧事务。"""
    pid = _pid()
    conn = db.connect()
    conn.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json) "
                 "VALUES(?,?,?,?,?,?)", (pid, "stale", "", "h", 1.0, "{}"))   # 未提交
    assert conn.in_transaction
    pid2 = _pid()
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json) "
                  "VALUES(?,?,?,?,?,?)", (pid2, "fresh", "", "h", 1.0, "{}"))
    assert not conn.in_transaction
    assert not db.query("SELECT 1 FROM papers WHERE id=?", (pid,)), "遗留事务应被回滚"
    assert db.query("SELECT 1 FROM papers WHERE id=?", (pid2,)), "本轮写入正常提交"


def test_init_db_rolls_back_half_done_migration(monkeypatch):
    jid = f"job_s2{uuid.uuid4().hex[:10]}"

    def half_then_boom(conn):
        conn.execute("INSERT INTO jobs(id,kind,status,created_at,updated_at) VALUES(?,?,?,?,?)",
                     (jid, "parse", "queued", 1.0, 1.0))
        raise RuntimeError("migration exploded")

    monkeypatch.setattr(db, "_migrate_indexes", half_then_boom)
    with pytest.raises(RuntimeError):
        db.init_db()
    assert not db.connect().in_transaction, "迁移失败后不得在启动线程的连接上留半开事务"
    assert not db.query("SELECT 1 FROM jobs WHERE id=?", (jid,)), "失败迁移的未提交写入应回滚"


# ---------- 异常出口：JSON 错误体 + 请求编号 ----------

@pytest.fixture()
def _tmp_route():
    """运行期挂一条会抛错的路由，用完即摘（路由表契约不受影响）。"""
    from app.main import app

    added: list[APIRoute] = []

    def add(path: str, fn):
        r = APIRoute(path, fn, methods=["GET"])
        app.router.routes.append(r)
        added.append(r)
        return r

    yield add
    for r in added:
        app.router.routes.remove(r)


def test_unhandled_exception_is_json_500_with_request_id(_tmp_route):
    from fastapi.testclient import TestClient

    from app.main import app

    def boom():
        raise KeyError("internal-secret-value")

    _tmp_route("/api/_s2_boom", boom)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/api/_s2_boom", headers={"X-Request-Id": "rid-s2-001"})
    assert r.status_code == 500
    assert r.headers.get("x-request-id") == "rid-s2-001", "异常路径同样要回传请求编号"
    body = r.json()
    assert body["request_id"] == "rid-s2-001" and body["detail"]
    assert "internal-secret" not in r.text, "原始异常文本不外泄给客户端"


def test_unhandled_exception_still_propagates_for_test_clients(_tmp_route):
    """Starlette 约定：通用异常转成响应之后照常重抛——TestClient 的服务端异常语义不变。"""
    from fastapi.testclient import TestClient

    from app.main import app

    def boom():
        raise KeyError("k")

    _tmp_route("/api/_s2_boom2", boom)
    with pytest.raises(KeyError):
        TestClient(app).get("/api/_s2_boom2")


def test_generated_request_id_reaches_error_body(_tmp_route):
    """客户端没带编号时服务端生成，错误体与响应头里是同一个。"""
    from fastapi.testclient import TestClient

    from app.main import app

    _tmp_route("/api/_s2_boom3", lambda: 1 / 0)
    r = TestClient(app, raise_server_exceptions=False).get("/api/_s2_boom3")
    assert r.status_code == 500
    assert r.json()["request_id"] == r.headers["x-request-id"]
    assert len(r.json()["request_id"]) == 12


def test_sqlite_busy_is_503_with_retry_after(_tmp_route):
    from fastapi.testclient import TestClient

    from app.main import app

    def busy():
        raise sqlite3.OperationalError("database is locked")

    def full():
        raise sqlite3.OperationalError("database or disk is full")

    def bug():
        raise sqlite3.OperationalError("no such table: oops")

    _tmp_route("/api/_s2_busy", busy)
    _tmp_route("/api/_s2_full", full)
    _tmp_route("/api/_s2_sqlbug", bug)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/api/_s2_busy")
    assert r.status_code == 503 and r.headers["retry-after"] == "2"
    assert "数据库忙" in r.json()["detail"]
    assert "database is locked" not in r.text
    r = client.get("/api/_s2_full")
    assert r.status_code == 507 and "存储空间" in r.json()["detail"]
    r = client.get("/api/_s2_sqlbug")     # 不是繁忙/写满：按普通 500 兜底
    assert r.status_code == 500 and "no such table" not in r.text


def test_metrics_counts_5xx_and_reports_storage(_tmp_route):
    from fastapi.testclient import TestClient

    from app.main import app, storage_stat

    def boom():
        raise RuntimeError("x")

    _tmp_route("/api/_s2_boom4", boom)
    client = TestClient(app, raise_server_exceptions=False)
    before = client.get("/api/metrics").json()
    client.get("/api/_s2_boom4")
    client.get("/api/_s2_busy_not_found")          # 404：不记进 5xx
    after = client.get("/api/metrics").json()

    def n(m, code):
        return m["requests"]["by_status"].get(code, 0)

    assert n(after, "500") == n(before, "500") + 1, "未处理异常要计入状态码统计（此前 500 永远不可见）"
    assert n(after, "500") >= 1
    assert after["requests"]["in_flight"] == before["requests"]["in_flight"]

    st = after["storage"]
    assert set(st) == {"free_gb", "total_gb", "free_pct", "scholar_db_mb", "scholar_wal_mb",
                       "checkpoints_db_mb", "checkpoints_wal_mb"}
    assert st["free_gb"] > 0 and st["total_gb"] >= st["free_gb"]
    assert 0.0 <= st["free_pct"] <= 100.0
    # WAL 模式下新库的页可能还没合并进主文件（主文件可以是 0 字节）——两项分开列、之和才代表体积
    assert st["scholar_db_mb"] + st["scholar_wal_mb"] > 0, "测试库已建表，体积应如实可见"
    assert st == storage_stat()


# ---------- 限流键：反向代理之后仍按真实客户端分桶 ----------

def _req(peer: str, headers: list[tuple[bytes, bytes]] = ()) -> Request:
    return Request({"type": "http", "method": "POST", "path": "/api/chat", "scheme": "http",
                    "query_string": b"", "headers": [(b"host", b"demo:8100"), *headers],
                    "client": (peer, 4444)})


def test_rate_limit_key_honors_proxy_headers_only_when_enabled(monkeypatch):
    from app.config import settings
    from app.main import _rate_limit_key

    monkeypatch.setattr(settings, "trust_proxy", False)
    # 未开启：反代后面的全体用户共用 127.0.0.1 一个桶（旧行为，默认保持）
    assert _rate_limit_key(_req("127.0.0.1", [(b"x-real-ip", b"203.0.113.5")])) == "127.0.0.1"

    monkeypatch.setattr(settings, "trust_proxy", True)
    key = _rate_limit_key
    assert key(_req("127.0.0.1", [(b"x-real-ip", b"203.0.113.5")])) == "203.0.113.5"
    assert key(_req("::1", [(b"x-real-ip", b"2001:db8::1")])) == "2001:db8::1"
    # 没有 X-Real-IP 时取 X-Forwarded-For 的第一跳
    assert key(_req("127.0.0.1", [(b"x-forwarded-for", b"203.0.113.7, 10.0.0.1")])) == "203.0.113.7"
    # 直连对端不是环回（代理不在本机 / 客户端直连）：头不可信，按对端算
    assert key(_req("10.0.0.9", [(b"x-real-ip", b"203.0.113.5")])) == "10.0.0.9"
    assert key(_req("192.168.1.20", [(b"x-forwarded-for", b"203.0.113.5")])) == "192.168.1.20"
    # 畸形头回落对端
    assert key(_req("127.0.0.1", [(b"x-real-ip", b"garbage")])) == "127.0.0.1"
    assert key(_req("127.0.0.1", [(b"x-real-ip", b"203.0.113.5:99")])) == "127.0.0.1"
    # X-User-Id 仍然优先
    assert key(_req("127.0.0.1", [(b"x-real-ip", b"203.0.113.5"),
                                  (b"x-user-id", b"u-abc123")])) == "u-abc123"


# ---------- SSE 心跳 ----------

def _collect(resp) -> list[str]:
    import anyio

    it = resp.body_iterator

    async def _run():
        if hasattr(it, "__anext__"):
            return [chunk async for chunk in it]
        return list(it)

    return anyio.run(_run)


def test_sse_heartbeat_keeps_idle_stream_alive_without_changing_timeout_semantics(monkeypatch):
    from app import sse as sse_mod

    monkeypatch.setattr(sse_mod, "HEARTBEAT_S", 0.05)
    # 空闲上限 0.2s、心跳 0.05s：3 个心跳窗口 + 1 次超时窗口，帧数由窗口数决定（不依赖计时精度）
    q = sse_mod.new_queue()
    frames = _collect(sse_mod.sse_response(q, timeout_s=0.2, on_timeout="error",
                                           timeout_message="discover timeout"))
    assert frames == [": keep-alive\n\n"] * 3 + ['event: error\ndata: {"message":"discover timeout"}\n\n']

    q = sse_mod.new_queue()
    frames = _collect(sse_mod.sse_response(q, timeout_s=0.2, on_timeout="chat"))
    assert frames == [": keep-alive\n\n"] * 3 + [sse_mod.CHAT_TIMEOUT_FINAL, sse_mod.CHAT_TIMEOUT_DONE]

    # 超时短于心跳间隔（契约测试用的 0.05s）：一个心跳窗口都走不完，帧序列与原先逐字节一致
    monkeypatch.setattr(sse_mod, "HEARTBEAT_S", 15.0)
    q = sse_mod.new_queue()
    assert _collect(sse_mod.sse_response(q, timeout_s=0.05, on_timeout="chat")) == [
        sse_mod.CHAT_TIMEOUT_FINAL, sse_mod.CHAT_TIMEOUT_DONE]


def test_sse_event_resets_idle_budget_and_heartbeats_are_comments_only(monkeypatch):
    """事件到达后空闲额度从头计；心跳帧只有注释行——只认 event:/data: 的解析器读不出任何事件。

    事件安排在 0.5s 而不是紧贴首个心跳窗口（原 0.08s）：并行跑全量（make test-fast，6 进程）
    时 50ms 的窗口可能被 CPU 争用整段挤掉，帧序列里就少一个心跳——那是调度抖动，不是回归。"""
    from app import sse as sse_mod

    monkeypatch.setattr(sse_mod, "HEARTBEAT_S", 0.05)
    q = sse_mod.new_queue()
    threading.Timer(0.5, lambda: q.put(("done", {}))).start()
    frames = _collect(sse_mod.sse_response(q, timeout_s=1.5, on_timeout="chat"))
    assert frames[-1] == "event: done\ndata: {}\n\n"
    assert len(frames) > 1 and set(frames[:-1]) == {": keep-alive\n\n"}
    for f in frames:
        for line in f.split("\n"):
            if line:
                assert line.startswith(("event: ", "data: ", ":")), line


def test_sse_long_idle_stream_emits_heartbeats_and_never_times_out_early(monkeypatch):
    """端点空闲上限远大于心跳间隔（对应 1800s 的翻译端点 vs 15s 心跳）：
    流在每个心跳窗口都有字节，代理不会因为静默掐断连接；事件到达后空闲额度从头计。"""
    from app import sse as sse_mod

    monkeypatch.setattr(sse_mod, "HEARTBEAT_S", 0.02)
    q = sse_mod.new_queue()
    t = threading.Timer(0.11, lambda: q.put(("progress", {"n": 1})))
    t.start()
    t0 = time.monotonic()
    try:
        frames = _collect(sse_mod.sse_response(q, timeout_s=0.3, on_timeout="chat"))
    finally:
        t.cancel()
    elapsed = time.monotonic() - t0
    kinds = [f for f in frames if not f.startswith(":")]
    assert kinds == ['event: progress\ndata: {"n": 1}\n\n',
                     sse_mod.CHAT_TIMEOUT_FINAL, sse_mod.CHAT_TIMEOUT_DONE], "事件照常转发，之后才超时"
    # 0.11s + 0.3s ≈ 20 个心跳窗口，扣掉被事件占用的那个
    assert frames.count(": keep-alive\n\n") >= 10, frames
    assert elapsed >= 0.34, f"空闲上限须从最后一个事件起算（实际 {elapsed:.2f}s）"


# ---------- 删论文：文件删除不越出数据目录 ----------

def test_delete_paper_never_unlinks_files_outside_data_dir():
    """库被整份拷到另一个数据目录后，行里的绝对路径仍指回原目录——删论文不得照着删出去。"""
    from app.config import DATA_DIR, UPLOAD_DIR

    tag = uuid.uuid4().hex[:8]
    pid_out, pid_in = _pid(), _pid()
    outside_pdf = Path(__file__).resolve().parent / f"s2-outside-{tag}.pdf"
    outside_docir = Path(__file__).resolve().parent / f"s2-outside-{tag}.json"
    outside_pdf.write_bytes(b"%PDF-1.4 original in another data dir")
    outside_docir.write_text("{}", encoding="utf-8")
    inside_pdf = UPLOAD_DIR / f"{pid_in}.pdf"
    inside_docir = DATA_DIR / "docir" / f"{pid_in}.json"
    inside_pdf.write_bytes(b"%PDF-1.4 inside")
    inside_docir.write_text("{}", encoding="utf-8")
    assert not outside_pdf.resolve().is_relative_to(Path(DATA_DIR).resolve()), "前置：标记文件在数据目录之外"

    _paper(pid_out, file_path=str(outside_pdf), docir_path=str(outside_docir))
    _paper(pid_in, file_path=str(inside_pdf), docir_path=str(inside_docir))
    try:
        jobs.delete_paper(pid_out)
        assert outside_pdf.exists() and outside_docir.exists(), "数据目录之外的文件不得被删"
        jobs.delete_paper(pid_in)
        assert not inside_pdf.exists() and not inside_docir.exists(), "数据目录之内的文件照常清理"
        assert not db.query("SELECT 1 FROM papers WHERE id IN (?,?)", (pid_out, pid_in)), "库记录照常清掉"
    finally:
        _drop_paper(pid_out)
        _drop_paper(pid_in)
        outside_pdf.unlink(missing_ok=True)
        outside_docir.unlink(missing_ok=True)
        inside_pdf.unlink(missing_ok=True)
        inside_docir.unlink(missing_ok=True)


def test_remove_paper_files_keeps_outside_paths_even_without_paper_row():
    from app.library.cleanup import remove_paper_files

    outside = Path(__file__).resolve().parent / f"s2-outside-{uuid.uuid4().hex[:8]}.pdf"
    outside.write_bytes(b"x")
    try:
        remove_paper_files("p_nope", None, str(outside), "")
        assert outside.exists()
    finally:
        outside.unlink(missing_ok=True)


# ---------- 数据保鲜：Trace 账本保留 / 孤儿反馈清理 ----------

def test_prune_traces_removes_only_rows_older_than_window():
    from app import trace_store

    old_tid, new_tid = f"s2old:{uuid.uuid4().hex[:6]}", f"s2new:{uuid.uuid4().hex[:6]}"
    trace_store.init()
    with db.tx() as c:
        c.executemany(
            "INSERT OR REPLACE INTO trace_events(thread_id,conversation_id,turn,question,status,"
            "events_json,updated_at) VALUES(?,?,1,'q','done','[]',?)",
            [(old_tid, "c", time.time() - 40 * 86400), (new_tid, "c", time.time())])
    try:
        assert db.prune_traces(0) == 0 and db.prune_traces(-3) == 0, "0 / 负数 = 永久保留，零写入"
        assert db.query("SELECT COUNT(*) c FROM trace_events WHERE thread_id IN (?,?)",
                        (old_tid, new_tid))[0]["c"] == 2
        assert db.prune_traces(30) >= 1
        rows = {r["thread_id"] for r in db.query(
            "SELECT thread_id FROM trace_events WHERE thread_id IN (?,?)", (old_tid, new_tid))}
        assert rows == {new_tid}, "只删超龄账本，窗口内的保留"
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM trace_events WHERE thread_id IN (?,?)", (old_tid, new_tid))


def test_prune_traces_is_noop_when_table_missing(tmp_path, monkeypatch):
    """trace_events 由 trace_store 首次使用时才建：全新库里还没有这张表，清理不得抛错。"""
    import threading

    import app.db._runtime as _rt

    target = tmp_path / "s2-fresh.db"
    monkeypatch.setattr(db, "DB_PATH", target)
    _rt._local = threading.local()            # 丢弃线程局部缓存连接，让 connect() 读新路径
    try:
        with db.tx() as c:
            c.execute("CREATE TABLE marker(v)")       # 库里只有无关表
        assert db.prune_traces(30) == 0
        assert not db.connect().in_transaction
    finally:
        _rt._local = threading.local()        # 临时库的连接缓存随之丢弃，不漏给后续用例


def test_prune_orphan_feedback_survives_null_primary_key(tmp_path, monkeypatch):
    """SQLite 的 TEXT PRIMARY KEY 不隐含 NOT NULL：列表里混进 NULL 时 NOT IN 整体为假，一行都删不掉。

    在独立临时库上跑：会话库是全文件共享的，一行 id 为 NULL 的推荐会被别的用例读到。"""
    import threading

    import app.db._runtime as _rt

    target = tmp_path / "s2-fb.db"
    monkeypatch.setattr(db, "DB_PATH", target)
    _rt._local = threading.local()
    try:
        db.init_db()
        rec = f"r_s2{uuid.uuid4().hex[:10]}"
        with db.tx() as c:
            c.execute("INSERT INTO recommendations(id,user_id,title,scores,reason,created_at) "
                      "VALUES(?,?,?,?,?,?)", (rec, "u", "t", "{}", "r", time.time()))
            c.execute("INSERT INTO recommendations(id,user_id,title,scores,reason,created_at) "
                      "VALUES(?,?,?,?,?,?)", (None, "u", "null-id", "{}", "r", time.time()))
            c.execute("INSERT INTO recommend_feedback(rec_id,user_id,vote,created_at) VALUES(?,?,?,?)",
                      ("rec-gone", "u", 1, time.time()))
            c.execute("INSERT INTO recommend_feedback(rec_id,user_id,vote,created_at) VALUES(?,?,?,?)",
                      (rec, "u", 1, time.time()))
        assert db.prune_orphan_feedback() == 1
        assert [r["rec_id"] for r in db.query("SELECT rec_id FROM recommend_feedback")] == [rec]
    finally:
        _rt._local = threading.local()        # 临时库的连接缓存随之丢弃，不漏给后续用例


def test_maintenance_prunes_traces_only_when_switched_on(monkeypatch):
    from app.config import settings
    from app.memory import worker

    calls: list[int] = []
    monkeypatch.setattr(db, "prune_traces", lambda days: calls.append(days) or 0)
    monkeypatch.setattr(worker, "_maintenance_hooks", [])
    monkeypatch.setattr(settings, "qa_log_retention_days", 0)
    monkeypatch.setattr(settings, "prune_orphan_feedback", False)
    monkeypatch.setattr(settings, "trace_retention_days", 0)
    assert worker._maintenance() == {}, "默认关闭：零写入"

    monkeypatch.setattr(settings, "trace_retention_days", 45)
    assert worker._maintenance() == {"traces_pruned": 0} and calls == [45]

    def boom(days):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(db, "prune_traces", boom)
    out = worker._maintenance()
    assert "traces_prune_error" in out and "database is locked" in out["traces_prune_error"]


# ---------- 上传：文件名 → 标题 ----------

def test_title_from_filename_strips_control_chars_and_caps():
    from app.library.upload import title_from_filename

    assert title_from_filename("Attention Is All You Need.pdf") == "Attention Is All You Need"
    assert title_from_filename("a\tb\r\nc  \x00d.pdf") == "a b c d", "控制字符与多余空白不得进标题"
    assert title_from_filename("x" * 500 + ".pdf") == "x" * 300
    assert title_from_filename("noext") == "noext"
    assert title_from_filename(".pdf") == "untitled" and title_from_filename("\x01\x02.pdf") == "untitled"


# ---------- checkpoint 库：VACUUM 不依赖系统临时目录 ----------

def test_checkpoint_connection_keeps_temp_storage_in_memory(tmp_path, monkeypatch):
    """prune_checkpoints 收尾的 VACUUM 把整库拷进临时库：临时存储落文件时，环境里的 TMPDIR /
    TEMP 指向不存在的路径就每轮报 unable to open database file——生产日志持续复现，
    checkpoints.db 修剪出的空闲页一直收不回磁盘。与业务库连接同口径走内存。"""
    import sqlite3

    from app.agents import checkpointer

    monkeypatch.setattr(checkpointer, "CHECKPOINT_DB_PATH", tmp_path / "checkpoints.db")
    monkeypatch.setattr(checkpointer, "_saver", None)
    saver = checkpointer.get_saver()
    try:
        assert isinstance(saver.conn, sqlite3.Connection)
        assert saver.conn.execute("PRAGMA temp_store").fetchone()[0] == 2, "temp_store 须为 MEMORY"
        assert saver.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        # 环境临时目录不可用时 VACUUM 仍须成功（此前在真实部署里每轮失败）
    finally:
        saver.conn.close()


def test_checkpoint_vacuum_works_even_when_env_temp_dir_is_broken(tmp_path, monkeypatch):
    """把 TMPDIR / TEMP / TMP 指到不存在的路径再 VACUUM：内存临时存储下照常成功并收回文件；
    同环境下按默认（文件）临时存储的连接必失败——正是生产日志里每轮复现的那条报错。"""
    import sqlite3

    from app.agents import checkpointer

    monkeypatch.setattr(checkpointer, "CHECKPOINT_DB_PATH", tmp_path / "checkpoints.db")
    monkeypatch.setattr(checkpointer, "_saver", None)
    saver = checkpointer.get_saver()
    conn = saver.conn
    conn.execute("CREATE TABLE filler(v BLOB)")
    conn.executemany("INSERT INTO filler VALUES(?)", [(b"x" * 4000,)] * 1500)   # ~6MB，超过页缓存
    conn.commit()
    conn.execute("DELETE FROM filler WHERE rowid % 2 = 0")                      # 留一半空洞
    conn.commit()
    size_before = (tmp_path / "checkpoints.db").stat().st_size
    broken = str(tmp_path / "no" / "such" / "tmp")
    for k in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(k, broken)
    try:
        # 反证：同一环境下，临时存储落文件的连接做不了 VACUUM
        plain = sqlite3.connect(tmp_path / "plain.db")
        plain.execute("CREATE TABLE t(v BLOB)")
        plain.executemany("INSERT INTO t VALUES(?)", [(b"x" * 4000,)] * 1500)
        plain.commit()
        with pytest.raises(sqlite3.OperationalError, match="unable to open database file"):
            plain.execute("VACUUM")
        plain.close()

        conn.execute("VACUUM")                     # saver 连接：temp_store=MEMORY
        assert conn.execute("PRAGMA freelist_count").fetchone()[0] == 0
        assert (tmp_path / "checkpoints.db").stat().st_size < size_before, "空闲页须收回文件"
    finally:
        conn.close()


# ---------- 关停：清理逐项执行 ----------

def test_lifespan_shutdown_runs_every_cleanup_even_if_one_raises(monkeypatch):
    from fastapi.testclient import TestClient

    from app import jobs as jobs_mod
    from app.agents import tracker as tracker_worker
    from app.main import app
    from app.memory import worker as memory_worker

    order: list[str] = []
    orig_tracker = tracker_worker.stop_tracking_worker
    orig_memory = memory_worker.stop_memory_worker
    orig_jobs = jobs_mod.stop

    def tracker():
        orig_tracker()
        order.append("tracker")
        raise RuntimeError("shutdown blew up")

    def memory():
        orig_memory()
        order.append("memory")

    def jobs_stop():
        orig_jobs()
        order.append("jobs")

    monkeypatch.setattr(tracker_worker, "stop_tracking_worker", tracker)
    monkeypatch.setattr(memory_worker, "stop_memory_worker", memory)
    monkeypatch.setattr(jobs_mod, "stop", jobs_stop)
    with pytest.raises(RuntimeError), TestClient(app):
        pass
    assert order == ["tracker", "memory", "jobs"], "前一步抛错不得跳过后面的任务池 / worker 停止"
