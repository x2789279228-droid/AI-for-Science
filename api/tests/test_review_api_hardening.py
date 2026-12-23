"""健壮性加固回归（API 面）：CORS 同机来源、限流键规整、下载逐跳 SSRF、CSV 上传预检与
线程池、健康探测短超时/单飞/不落审计、接口不出服务器路径、恢复执行原子占位、删除会话
取消在跑轮次、paper_ids 上限、改名原子写、任务池重建持锁、导出损坏 DocIR 404、
init_db 异常复位、worker 准备段故障恒达 done、文本长度上限、热点查询索引。

数据目录是 conftest 的会话隔离目录；本文件自建的行与文件用完即清。全程离线。
"""
from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
import types
import uuid

import pytest
from fastapi import HTTPException

from app import db, jobs


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def _pid() -> str:
    return f"p_hd{uuid.uuid4().hex[:10]}"


def _paper(pid: str, title: str = "Hardening Paper", docir_path: str = "") -> None:
    with db.tx() as c:
        c.execute(
            "INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json,doc_type,"
            "docir_path) VALUES(?,?,?,?,?,?,?,?)",
            (pid, title, "", f"h_{pid}", time.time(), "{}", "paper", docir_path))


def _drop_paper(pid: str) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM papers WHERE id=?", (pid,))


def _drain(q: queue.Queue) -> list[tuple[str, dict]]:
    events = []
    while True:
        kind, data = q.get(timeout=30)
        events.append((kind, data))
        if kind == "done":
            return events


# ---------- CORS：默认只放行同机来源 ----------

def test_cors_policy_same_site_rules():
    from app.main import cors_origin_allowed as ok

    assert ok("http://localhost:3005", "localhost:8100")            # 环回：本机开发
    assert ok("http://kimi.localhost:3000", "127.0.0.1:8100")         # *.localhost
    assert ok("http://127.0.0.1:3000", "192.168.1.10:8100")         # 环回来源调局域网 API
    assert ok("http://192.168.1.20:3000", "192.168.1.10:8100")      # 私网：局域网演示
    assert ok("http://1.2.3.4:3000", "1.2.3.4:8100")                # 公网 IP：与本 API 同机
    assert ok("https://meridian.example.com", "api.example.com",
              ("https://meridian.example.com",))                    # 显式白名单
    assert not ok("http://5.6.7.8:3000", "1.2.3.4:8100")            # 别的公网机器
    assert not ok("http://evil.example:3000", "evil.example:8100")  # 域名同主机也不放（防 rebinding）
    assert not ok("https://meridian.example.com", "api.example.com")  # 未列入白名单的域名
    assert not ok("null", "localhost:8100")
    assert not ok("", "localhost:8100")
    assert not ok("ftp://localhost:3000", "localhost:8100")
    assert not ok("http://localhost:999999", "localhost:8100")      # 畸形端口


def test_cors_headers_on_app(client):
    """同机来源回显 Allow-Origin；陌生来源不带 CORS 头、预检 400（浏览器据此拦截读取）。"""
    r = client.get("/api/health", headers={"Origin": "http://localhost:3005"})
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3005"

    r = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers

    pre = client.options("/api/chat", headers={
        "Origin": "http://localhost:3005", "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == "http://localhost:3005"

    pre = client.options("/api/chat", headers={
        "Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 400
    assert "access-control-allow-origin" not in pre.headers


def test_rate_limit_key_is_normalized():
    from starlette.requests import Request

    from app.main import _rate_limit_key

    def req(uid: bytes | None) -> Request:
        headers = [(b"host", b"localhost:8100")]
        if uid is not None:
            headers.append((b"x-user-id", uid))
        return Request({"type": "http", "method": "POST", "path": "/", "scheme": "http",
                        "query_string": b"", "headers": headers, "client": ("10.0.0.9", 4444)})

    assert _rate_limit_key(req(b"u-abc123_xyz")) == "u-abc123_xyz"
    assert _rate_limit_key(req(b"x" * 5000)) == "10.0.0.9"     # 超长头不再驻留为键
    assert _rate_limit_key(req(b"a;b=1")) == "10.0.0.9"        # 非法字符回落对端地址
    assert _rate_limit_key(req(None)) == "10.0.0.9"


# ---------- 下载：重定向逐跳过 SSRF 护栏 ----------

class _Resp:
    def __init__(self, status: int, headers: dict | None = None, body: bytes = b"") -> None:
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        self.is_redirect = status in (301, 302, 303, 307, 308) and "location" in self.headers
        self.next_request = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self) -> None:
        return None

    def iter_bytes(self):
        yield self._body


def _guard_literal_ips(url: str, **_kw) -> None:
    """测试替身：字面量私网 / 环回 / 链路本地地址一律拒绝，其余放行（不触发 DNS）。"""
    import ipaddress

    host = url.split("//", 1)[1].split("/", 1)[0].split(":", 1)[0]
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if not ip.is_global:
        raise ValueError("不允许访问内网 / 本机 / 链路本地地址")


def test_download_rejects_redirect_to_private(monkeypatch):
    """公网地址 302 → 云元数据地址：第二跳不得发出任何请求。"""
    import app.netguard as ng
    from app.agents.tools import impls

    monkeypatch.setattr(ng, "ensure_public_http_url", _guard_literal_ips)
    hops: list[str] = []

    def fake_stream(method, url, **kw):
        hops.append(url)
        assert kw.get("follow_redirects") is False, "用户链接不得自动跟随重定向"
        return _Resp(302, {"location": "http://169.254.169.254/latest/meta-data/"})

    monkeypatch.setattr(impls.httpx, "stream", fake_stream)
    out = impls._paper_download("", "https://8.8.8.8/x.pdf")
    assert out["ok"] is False and out["error"].startswith("pdf_url_rejected")
    assert hops == ["https://8.8.8.8/x.pdf"], "内网跳转目标一个请求都不能发"


def test_download_follows_public_redirects_and_too_many_hops(monkeypatch):
    import app.netguard as ng
    from app.agents.tools import impls

    monkeypatch.setattr(ng, "ensure_public_http_url", _guard_literal_ips)
    uploaded: dict = {}
    monkeypatch.setattr(impls.jobs, "upload_pdf",
                        lambda name, data: uploaded.update(name=name, n=len(data))
                        or {"paper_id": "p_dl"})
    pdf = b"%PDF-1.4 " + b"0" * 2048

    # ① 公网 → 公网：逐跳校验后照常跟随
    hops: list[str] = []

    def stream_public(method, url, **kw):
        hops.append(url)
        if len(hops) == 1:
            return _Resp(302, {"location": "https://8.8.4.4/real.pdf"})
        return _Resp(200, body=pdf)

    monkeypatch.setattr(impls.httpx, "stream", stream_public)
    out = impls._paper_download("", "https://8.8.8.8/x.pdf")
    assert out["ok"] is True and out["bytes"] == len(pdf) and out["source"] == "https://8.8.8.8/x.pdf"
    assert hops == ["https://8.8.8.8/x.pdf", "https://8.8.4.4/real.pdf"]
    assert uploaded["n"] == len(pdf)

    # ② 重定向环：有上限，不会无限跟随
    n = {"hops": 0}

    def stream_loop(method, url, **kw):
        n["hops"] += 1
        return _Resp(302, {"location": "https://8.8.8.8/next"})

    monkeypatch.setattr(impls.httpx, "stream", stream_loop)
    out = impls._paper_download("", "https://8.8.8.8/x.pdf")
    assert out["ok"] is False and out["error"].startswith("pdf_url_rejected")
    assert n["hops"] <= 6


# ---------- CSV 上传：先判大小、重活进线程池 ----------

def _store_stub(calls: list):
    def store(raw: bytes, name: str) -> dict:
        calls.append((threading.current_thread() is threading.main_thread(), name))
        return {"id": "ds_x", "name": name, "columns": ["a"], "row_count": 1, "truncated": False,
                "stored_rows": 1, "storage_truncated": False}
    return store


def test_dataset_upload_rejects_oversize_before_reading(client, monkeypatch):
    from app.api_routes import copilot_routes as cr

    calls: list = []
    monkeypatch.setattr(cr.csv_viz, "store_dataset", _store_stub(calls))
    r = client.post("/api/copilot/datasets",
                    files={"file": ("big.csv", b"x" * (5 * 1024 * 1024 + 1), "text/csv")})
    assert r.status_code == 413
    assert calls == [], "超过 5MB 的请求不得进入解析"


def test_dataset_upload_bounds_read_when_size_unknown(monkeypatch):
    """分块编码（size 未知）：最多读到上限 +1 字节即判超限，不把整个请求体读进内存。"""
    from app.api_routes import copilot_routes as cr

    class _Chunked:
        size = None            # Starlette 对分块编码的 multipart 不预知大小
        filename = "a.csv"

        def __init__(self):
            self.asked: list[int] = []

        async def read(self, size: int = -1):
            self.asked.append(size)
            return b"x" * size

    monkeypatch.setattr(cr.csv_viz, "store_dataset", _store_stub([]))
    up = _Chunked()
    with pytest.raises(HTTPException) as e:
        asyncio.run(cr.upload_dataset(up))
    assert e.value.status_code == 413
    assert up.asked == [cr._MAX_DATASET + 1], "读取必须带上限"


def test_dataset_parse_runs_off_event_loop(client, monkeypatch):
    from app.api_routes import copilot_routes as cr

    calls: list = []
    monkeypatch.setattr(cr.csv_viz, "store_dataset", _store_stub(calls))
    r = client.post("/api/copilot/datasets", files={"file": ("t.csv", b"a,b\n1,2", "text/csv")})
    assert r.status_code == 200 and r.json()["row_count"] == 1
    assert calls and calls[0][0] is False, "解析与写库不得跑在主线程（事件循环）上"


# ---------- 健康探测：短超时 / 单飞 / 不落审计 ----------

def test_health_ping_single_flight_short_timeout_no_audit(monkeypatch):
    from app.llm import client as llm

    calls: list[dict] = []
    gate = threading.Event()
    probing = threading.Event()

    def slow_chat(msgs, **kw):
        # 只拦/计健康探测：前序用例可能泄漏后台元数据抽取线程（module=meta_extract 等）
        # 在本用例窗口内经全局 llm.chat stub 落进来。非探测调用直接放行（不 gate、不计数），
        # 隔离无关旁路调用对「并发只打一次 ping」断言的污染。
        if kw.get("module") != "health_ping":
            return {"text": "pong"}
        calls.append(kw)
        probing.set()
        gate.wait(5)
        return {"text": "pong"}

    monkeypatch.setattr(llm, "chat", slow_chat)
    monkeypatch.setattr(llm, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm, "_ping_cache", {"ts": 0.0, "ok": False})

    results: list[bool] = []
    leader = threading.Thread(target=lambda: results.append(llm.available(force=True)))
    leader.start()
    assert probing.wait(5), "探测应已发出"
    followers = [threading.Thread(target=lambda: results.append(llm.available())) for _ in range(3)]
    for t in followers:    # 探测还在路上：这 3 个请求只能排队等结果
        t.start()
    time.sleep(0.2)
    gate.set()
    leader.join(5)
    for t in followers:
        t.join(5)
    assert results == [True, True, True, True]
    assert len(calls) == 1, "并发探测只打一次真实 ping，排队的请求复用结果"
    assert calls[0]["timeout"] == llm._PING_TIMEOUT, "探测必须用短超时（而非 chat 的 120s）"
    assert calls[0]["audit"] is False, "探测不落 qa_logs"


def test_chat_audit_flag_controls_qa_log(monkeypatch):
    from app.llm import client as llm

    logged: list[dict] = []
    monkeypatch.setattr(llm, "db", types.SimpleNamespace(log_qa=lambda **kw: logged.append(kw)))
    monkeypatch.setattr(llm, "_endpoint", lambda: ("http://stub", "k", "m"))

    seen: list[dict] = []

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "pong"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.append({"timeout": timeout})
        return _Resp()

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    llm.chat([{"role": "user", "content": "x"}], audit=False)
    assert logged == [], "audit=False 不落审计"
    llm.chat([{"role": "user", "content": "x"}])
    llm.chat([{"role": "user", "content": "x"}], timeout=8.0)
    # 读超时跟随调用方（探测 8s）；连接 / 取池恒为短超时（端点黑洞时不在 connect 上干等两分钟）
    assert len(logged) == 2 and [s["timeout"].read for s in seen] == [120.0, 120.0, 8.0]
    assert all(s["timeout"].connect == 10.0 for s in seen)


# ---------- 接口不出服务器路径 ----------

def test_papers_api_hides_server_paths(client):
    pid = _pid()
    _paper(pid, docir_path=r"D:\secret\data\docir\x.json")
    try:
        listing = client.get("/api/papers", params={"doc_type": "paper"}).json()["papers"]
        row = next(p for p in listing if p["id"] == pid)
        assert row["parsed"] is True, "已解析与否仍由 parsed 表达"
        assert "docir_path" not in row
        detail = client.get(f"/api/papers/{pid}").json()
        assert "docir_path" not in detail and "file_path" not in detail
        assert "secret" not in json.dumps(listing) + json.dumps(detail)
    finally:
        _drop_paper(pid)


# ---------- 恢复执行：路由层原子占位 ----------

def _failed_thread(conv_suffix: str):
    from app import threads_store

    conv = f"conv_hd_{conv_suffix}_{uuid.uuid4().hex[:8]}"
    tid = threads_store.make_thread_id(conv, 1)
    threads_store.start_thread(tid, conv, 1, "q", [])
    threads_store.finish_thread(tid, "failed", error="RuntimeError: injected")
    return conv, tid


def test_resume_route_claims_before_worker_starts(client, monkeypatch):
    """状态检查与 worker 开跑之间的窗口：占位在路由里同步完成，第二个请求 409。"""
    from app import sse as sse_mod
    from app import threads_store

    spawned: list = []

    def fake_spawn(target, args=(), kwargs=None):
        spawned.append(args[0])
        args[1].put(("done", {}))   # 不跑真 worker：模拟「已占位、worker 尚未 mark」的窗口

    monkeypatch.setattr(sse_mod, "spawn", fake_spawn)
    _conv, tid = _failed_thread("claim")
    try:
        assert client.post(f"/api/chat/{tid}/resume").status_code == 200
        row = threads_store.get_thread(tid)
        assert row["status"] == "running", "占位即置 running"
        assert row["resume_attempts"] == 0, "占位不计恢复次数（计数仍归 worker 的 mark_resume）"
        assert spawned, "占位成功后才派发 worker"
        r = client.post(f"/api/chat/{tid}/resume")
        assert r.status_code == 409, "并发第二个恢复请求不得再派第二个 worker"
        assert len(spawned) == 1
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM chat_threads WHERE thread_id=?", (tid,))


def test_resume_route_rejects_exhausted_budget(client):
    from app import threads_store

    _conv, tid = _failed_thread("budget")
    try:
        with db.tx() as c:
            c.execute("UPDATE chat_threads SET resume_attempts=? WHERE thread_id=?",
                      (threads_store.MAX_RESUME_ATTEMPTS, tid))
        assert client.post(f"/api/chat/{tid}/resume").status_code == 409
        assert threads_store.get_thread(tid)["status"] == "failed", "预算耗尽不得把线程留成 running"
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM chat_threads WHERE thread_id=?", (tid,))


def test_delete_conversation_cancels_running_turn(client):
    from app import threads_store
    from app.agents import cancel

    conv = f"conv_hd_del_{uuid.uuid4().hex[:8]}"
    tid = threads_store.make_thread_id(conv, 1)
    threads_store.start_thread(tid, conv, 1, "q", [])          # running
    flag = cancel.register(tid)
    r = client.delete(f"/api/conversations/{conv}")
    assert r.status_code == 200 and r.json()["removed"] == 1
    assert flag.is_set(), "删除仍在执行的会话：在跑的轮次先取消，收尾不得写回孤儿 trace"


# ---------- 入参上限 ----------

def test_chat_paper_ids_capped(client):
    ids = [f"p_x{i}" for i in range(65)]
    r = client.post("/api/chat", json={"question": "q", "paper_ids": ids})
    assert r.status_code == 400 and "paper_ids" in r.json()["detail"]
    assert "event:" not in r.text, "超限在开流之前拒绝"


def test_oversize_texts_rejected_before_llm(client, monkeypatch):
    from app import translate
    from app.rag import discovery

    def must_not_run(*a, **k):
        raise AssertionError("超长文本不得进入翻译 / 解析")

    monkeypatch.setattr(translate, "translate_selection", must_not_run)
    monkeypatch.setattr(discovery, "parse_reference_list", must_not_run)
    assert client.post("/api/translate/selection",
                       json={"text": "x" * 8001}).status_code == 413
    assert client.post("/api/translate/selection",
                       json={"text": "ok", "context": "c" * 8001}).status_code == 413
    assert client.post("/api/copilot/translate",
                       json={"text": "中" * 20001}).status_code == 413
    assert client.post("/api/discover/search",
                       json={"references_text": "x" * (256 * 1024 + 1)}).status_code == 413


# ---------- 改名：原子写 + 不动缓存对象 ----------

def test_rename_writes_docir_atomically_without_mutating_cache(client):
    from app.config import DOCIR_DIR
    from app.services import library as svc

    pid = _pid()
    path = DOCIR_DIR / f"{pid}.json"
    path.write_text(json.dumps({"meta": {"title": "Old Title"},
                                "blocks": [{"id": "b1", "type": "para", "text": "x", "page": 0}]}),
                    encoding="utf-8")
    _paper(pid, "Old Title", docir_path=str(path))
    try:
        cached = svc.resolve_paper_data(pid)      # 先进文件缓存
        assert cached["meta"]["title"] == "Old Title"
        assert client.patch(f"/api/papers/{pid}", json={"title": "New Title"}).status_code == 200

        assert cached["meta"]["title"] == "Old Title", "不得原地改写缓存里的共享对象"
        assert svc.resolve_paper_data(pid)["meta"]["title"] == "New Title", "后续读取即新标题"
        assert json.loads(path.read_text(encoding="utf-8"))["meta"]["title"] == "New Title"
        assert not list(DOCIR_DIR.glob(f".{pid}.json.tmp")), "临时文件不得残留"
    finally:
        _drop_paper(pid)
        path.unlink(missing_ok=True)


# ---------- 任务池重建持锁 ----------

def test_jobs_pool_rebuild_has_single_winner():
    jobs.stop()
    try:
        pools: list = []
        barrier = threading.Barrier(6)

        def worker():
            barrier.wait()
            pools.append(jobs._live_pool())

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        assert len(pools) == 6 and len({id(p) for p in pools}) == 1, \
            "并发重建只能产生一个池——另一个池的作业会脱离 stop() 管理"
    finally:
        jobs._live_pool()   # 留给后续用例一个可用池


# ---------- 导出：损坏 DocIR 不再裸 500 ----------

def test_export_corrupt_docir_is_404(client):
    from app.config import DOCIR_DIR

    pid = _pid()
    path = DOCIR_DIR / f"{pid}.json"
    path.write_text('{"meta": {"title": "truncated"', encoding="utf-8")   # 半截 JSON
    _paper(pid, docir_path=str(path))
    try:
        r = client.get(f"/api/papers/{pid}/export", params={"fmt": "md"})
        assert r.status_code == 404
    finally:
        _drop_paper(pid)
        path.unlink(missing_ok=True)


# ---------- init_db / worker：异常后不留半开状态 ----------

def test_init_db_resets_tx_depth_when_migration_fails(monkeypatch):
    def boom(_conn):
        raise RuntimeError("migration exploded")

    monkeypatch.setattr(db, "_migrate_indexes", boom)
    with pytest.raises(RuntimeError):
        db.init_db()
    assert getattr(db._local, "tx_depth", 0) == 0, "迁移中途失败不得把本线程卡成「嵌套事务」"
    with db.tx() as c:                      # 此后同线程仍可正常开写事务
        c.execute("SELECT 1").fetchone()


def test_runner_setup_failure_still_emits_final_and_done(monkeypatch):
    from app import threads_store
    from app.agents import cancel, runner

    def boom():
        raise RuntimeError("checkpoint db locked")

    monkeypatch.setattr(runner, "get_graph", boom)
    conv = f"conv_hd_run_{uuid.uuid4().hex[:8]}"
    tid = threads_store.make_thread_id(conv, 1)
    cancel.register(tid)
    try:
        q: queue.Queue = queue.Queue()
        runner.run_stream("How many GPUs?", ["p_none"], q, thread_id=tid, conversation_id=conv, turn=1)
        events = _drain(q)
        final = next(d for k, d in events if k == "final")
        assert [k for k, _ in events][-1] == "done", "准备段故障也必须以 done 收尾"
        assert final["guardrails"] == ["graph_error:RuntimeError"] and final["resumable"] is True
        assert final["thread_id"] == tid
        assert threads_store.get_thread(tid)["status"] == "failed"
        assert tid not in cancel._flags, "取消注册表不得泄漏"

        # resume 的准备段（get_graph）同口径
        threads_store.finish_thread(tid, "failed", error="RuntimeError: injected")
        q2: queue.Queue = queue.Queue()
        runner.resume_stream(tid, q2)
        events2 = _drain(q2)
        final2 = next(d for k, d in events2 if k == "final")
        assert [k for k, _ in events2][-1] == "done"
        assert final2["guardrails"] == ["graph_error:RuntimeError"]
        assert threads_store.get_thread(tid)["status"] == "failed"
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM chat_threads WHERE thread_id=?", (tid,))


# ---------- 热点查询索引 ----------

def test_hot_queries_hit_indexes():
    plan = " | ".join(r["detail"] for r in db.query(
        'EXPLAIN QUERY PLAN SELECT idx,title FROM "references" WHERE paper_id=? ORDER BY idx', ("p",)))
    assert "idx_refs_paper" in plan, plan

    plan = " | ".join(r["detail"] for r in db.query(
        "EXPLAIN QUERY PLAN SELECT id FROM memory_events WHERE user_id=? ORDER BY ts DESC LIMIT 200",
        ("local",)))
    assert "idx_mem_ev_user_ts" in plan and "TEMP B-TREE" not in plan, plan
