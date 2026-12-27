"""对话路由 / 聊天服务 / SSE 闸门补测（A4-b 任务1）：
- `threads_routes`：线程详情 pending、停止、恢复（404/409/占位/满闸回滚/正常 SSE 事件序）、
  删除会话（级联清理 + checkpoint 异常吞掉 + 404）、重命名（落库/截断/空名校验）；
- `services/chat`：prepare_chat 全部校验与隐式全库收窄/截断/缓存命中短路分支、
  probe_doc_scope 命中未命中异常、implicit_active_ids TTL=0 直查；
- `sse` 并发闸：禁用/缓存重建、空闲占槽、满闸立即拒绝、等待超时后释放可再占。
全部离线；每个用例独立 tmp_path SQLite；SSE 闸门测试用 try/finally 释放名额。"""
from __future__ import annotations

import json
import threading
import time
import types

import pytest
from fastapi import HTTPException

from app import db, threads_store, trace_store
from app import sse as sse_mod
from app.agents import cancel, runner
from app.api_routes import threads_routes as tr
from app.config import settings
from app.services import chat as svc


@pytest.fixture(autouse=True)
def _block_outbound_network(monkeypatch):
    """密闭：非本机回环的 socket 连接立即失败（回环仅允许 asyncio 自管道）。"""
    import socket

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_connection = socket.create_connection

    def _host(address):
        return address[0] if isinstance(address, tuple) else ""

    def _connect(sock, address, *a, **kw):
        if _host(address) in ("127.0.0.1", "::1", "localhost"):
            return real_connect(sock, address, *a, **kw)
        raise AssertionError(f"测试禁止真实出网: {address}")

    def _connect_ex(sock, address, *a, **kw):
        if _host(address) in ("127.0.0.1", "::1", "localhost"):
            return real_connect_ex(sock, address, *a, **kw)
        raise AssertionError(f"测试禁止真实出网: {address}")

    def _create_connection(address, *a, **kw):
        if _host(address) in ("127.0.0.1", "::1", "localhost"):
            return real_create_connection(address, *a, **kw)
        raise AssertionError(f"测试禁止真实出网: {address}")

    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _connect_ex)
    monkeypatch.setattr(socket, "create_connection", _create_connection)


@pytest.fixture(autouse=True)
def _clean_chat_caches():
    """清空 services.chat 的进程内短缓存与 SSE 闸门单例，防跨用例残留。"""
    svc._probe_cache.clear()
    svc._ids_cache.clear()
    sse_mod.reset_chat_gate()
    yield
    svc._probe_cache.clear()
    svc._ids_cache.clear()
    sse_mod.reset_chat_gate()


@pytest.fixture()
def fresh_db(monkeypatch, tmp_path):
    """独立 tmp_path SQLite；同时复位 threads_store/trace_store 的 _inited 单例标记。"""
    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "a4b_threads.db"))
    monkeypatch.setattr(rt, "_local", threading.local())
    monkeypatch.setattr(threads_store, "_inited", False)
    monkeypatch.setattr(trace_store, "_inited", False)
    db.init_db()
    threads_store.init()
    trace_store.init()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def _thread(conv: str = "conv_a", turn: int = 1, *, status: str = "failed",
            question: str = "原始问题", answer: str = "", paper_ids: list | None = None,
            doc_mode: str = "") -> str:
    tid = threads_store.make_thread_id(conv, turn)
    threads_store.start_thread(tid, conv, turn, question, paper_ids or [], doc_mode=doc_mode)
    if status != "running":
        threads_store.finish_thread(tid, status, error="injected" if status == "failed" else "",
                                    answer=answer)
    return tid


def _seed_paper(pid: str, *, doc_type: str = "paper", status: str = "active") -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,created_at,"
                  "doc_type,status) VALUES(?,?,?,?,?,?,?)",
                  (pid, f"Title {pid}", "", f"h_{pid}", 0.0, doc_type, status))


def _stub_prepare(monkeypatch, *, hit: dict | None = None, cache_key: str = "ck"):
    from app import answer_cache
    from app.llm import client as llm_client
    monkeypatch.setattr(answer_cache, "lookup", lambda key: hit)
    monkeypatch.setattr(answer_cache, "make_key", lambda *a, **k: cache_key)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: None)


def _drain(q) -> list[tuple[str, dict]]:
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def _parse_events(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.split("\n\n"):
        ev, data = "", ""
        for line in block.splitlines():
            if line.startswith("event: "):
                ev = line[7:].strip()
            elif line.startswith("data: "):
                data = line[6:]
        if ev:
            out.append((ev, json.loads(data) if data else {}))
    return out


# ---------- threads_routes：详情 / 停止 / 恢复 ----------

def test_get_thread_pending_nodes_normalizes_next_and_swallows_graph_error(
        fresh_db, client, monkeypatch):
    """详情 pending：正常读 checkpoint next 转字符串；图状态查询抛错时回落 [] 不阻塞 200。"""
    tid = _thread("conv_pending", 1)
    fake_snap = types.SimpleNamespace(next=("planner", 3))
    monkeypatch.setattr(tr.runner, "get_graph", lambda: types.SimpleNamespace(
        get_state=lambda state: (fake_snap if state == {"configurable": {"thread_id": tid}}
                                 else types.SimpleNamespace(next=()))))
    r = client.get(f"/api/threads/{tid}")
    assert r.status_code == 200 and r.json()["pending"] == ["planner", "3"]
    # 单参签名易变：上面 lambda 通过 state 键校验；再验证状态查询抛异常 → 200 + []
    monkeypatch.setattr(tr.runner, "get_graph",
                        lambda: (_ for _ in ()).throw(RuntimeError("checkpoint down")))
    r2 = client.get(f"/api/threads/{tid}")
    assert r2.status_code == 200 and r2.json()["pending"] == []
    assert client.get("/api/threads/no_such_thread").status_code == 404


def test_stop_chat_sets_flag_and_reports_absent_registration(fresh_db, client):
    """停止生成：已注册线程置位并返回 stopped=True；无注册（已收尾）返回 False；缺失 404。"""
    tid = _thread("conv_stop", 1, status="running")
    flag = cancel.register(tid)
    try:
        r = client.post(f"/api/chat/{tid}/stop")
        assert r.status_code == 200 and r.json() == {"stopped": True}
        assert flag.is_set() is True
        r2 = client.post(f"/api/chat/{tid}/stop")
        assert r2.json() == {"stopped": True}, "已置位仍返回 True（幂等）"
    finally:
        cancel.pop(tid)
    r3 = client.post(f"/api/chat/{tid}/stop")
    assert r3.status_code == 200 and r3.json() == {"stopped": False}
    r4 = client.post("/api/chat/no_such/stop")
    assert r4.status_code == 404 and r4.json()["detail"] == "线程不存在"


def test_resume_chat_guards_missing_done_running_budget_and_claim_conflict(
        fresh_db, client, monkeypatch):
    """恢复前置：不存在 404；done/running/超预算/占位失败均 409 且不派 worker。"""
    spawned = []
    monkeypatch.setattr(tr.sse_mod, "spawn_chat",
                        lambda *a, **k: spawned.append(1) or True)
    r0 = client.post("/api/chat/no_such/resume")
    assert r0.status_code == 404 and r0.json()["detail"] == "not found"

    done_tid = _thread("conv_guard", 1, status="done", answer="ok")
    r1 = client.post(f"/api/chat/{done_tid}/resume")
    assert r1.status_code == 409 and "该轮已完成" in r1.json()["detail"]

    run_tid = _thread("conv_guard", 2, status="running")
    r2 = client.post(f"/api/chat/{run_tid}/resume")
    assert r2.status_code == 409 and "仍在执行中" in r2.json()["detail"]

    budget_tid = _thread("conv_guard", 3, status="failed")
    with db.tx() as c:
        c.execute("UPDATE chat_threads SET resume_attempts=? WHERE thread_id=?",
                  (threads_store.MAX_RESUME_ATTEMPTS, budget_tid))
    r3 = client.post(f"/api/chat/{budget_tid}/resume")
    assert r3.status_code == 409 and "恢复预算" in r3.json()["detail"]

    race_tid = _thread("conv_guard", 4, status="failed")
    monkeypatch.setattr(threads_store, "claim_resume", lambda tid: False)
    r4 = client.post(f"/api/chat/{race_tid}/resume")
    assert r4.status_code == 409 and r4.json()["detail"] == "该轮已在恢复中"
    assert spawned == [], "任何 404/409 路径都不得启动 worker"


def test_resume_chat_success_streams_events_in_order_and_finishes(
        fresh_db, client, monkeypatch):
    """正常恢复：SSE 按 worker 事件顺序转发；线程置 done；停止注册在收尾时清掉。"""
    tid = _thread("conv_resume", 1, status="failed")
    spawned = []

    def fake_resume(thread_id, q):
        assert thread_id == tid
        q.put(("trace", {"node": "planner"}))
        q.put(("delta", {"text": "部分生成"}))
        q.put(("final", {"answer": "恢复完成", "claims": [], "mode": "none",
                         "guardrails": [], "trace": [], "thread_id": thread_id}))
        threads_store.finish_thread(thread_id, "done", answer="恢复完成")
        cancel.pop(thread_id)
        q.put(("done", {}))

    def fake_spawn(target, args=(), kwargs=None):
        spawned.append((target, args, kwargs))
        target(*args, **(kwargs or {}))

    monkeypatch.setattr(runner, "resume_stream", fake_resume)
    monkeypatch.setattr(tr.sse_mod, "spawn", fake_spawn)
    r = client.post(f"/api/chat/{tid}/resume")
    assert r.status_code == 200
    events = _parse_events(r.text)
    assert [k for k, _ in events] == ["trace", "delta", "final", "done"]
    assert events[1][1] == {"text": "部分生成"}
    assert events[2][1]["answer"] == "恢复完成"
    assert len(spawned) == 1 and spawned[0][1][0] == tid
    row = threads_store.get_thread(tid)
    assert row["status"] == "done" and row["answer"] == "恢复完成"
    # 线程 turn 序列：同一会话内部轮次按 turn 升序还原
    _thread("conv_resume", 2, status="done", question="第二问", answer="第二答")
    turns = client.get("/api/conversations/conv_resume/turns").json()["turns"]
    assert [(t["turn"], t["question"], t["answer"]) for t in turns] == [
        (1, "原始问题", "恢复完成"), (2, "第二问", "第二答")]
    assert all({"thread_id", "status"} <= set(t) for t in turns)


def test_resume_chat_saturation_rolls_back_claim_cancel_and_thread(
        fresh_db, client, monkeypatch):
    """满闸 spawn_chat=False：429+Retry-After，线程回滚 failed/chat_saturated，停止注册撤销。"""
    tid = _thread("conv_sat", 1, status="failed")
    monkeypatch.setattr(tr.sse_mod, "spawn_chat", lambda *a, **k: False)
    try:
        r = client.post(f"/api/chat/{tid}/resume")
        assert r.status_code == 429
        assert r.headers.get("Retry-After")
        body = r.json()
        assert body["kind"] == "chat_saturated"
        row = threads_store.get_thread(tid)
        assert row["status"] == "failed" and row["error"] == "chat_saturated"
        assert row["resume_attempts"] == 0, "占位失败不得消耗恢复预算"
        assert cancel.cancel(tid) is False, "满闸回滚必须撤销 cancel 注册"
    finally:
        cancel.pop(tid)


# ---------- threads_routes：会话管理 ----------

def test_rename_conversation_trims_persists_and_rejects_empty(fresh_db, client):
    """重命名：首尾空白裁剪后落库并优先展示；空名 400；超长截到 80/展示 40。"""
    _thread("conv_rename", 1, question="首问")
    r0 = client.patch("/api/conversations/conv_rename", json={"title": "   "})
    assert r0.status_code == 400 and r0.json()["detail"] == "标题不能为空"
    assert client.get("/api/conversations").json()["conversations"][0]["title"] == "首问"

    r = client.patch("/api/conversations/conv_rename", json={"title": " 新标题 "})
    assert r.status_code == 200 and r.json() == {"ok": True, "title": "新标题"}
    row = db.query("SELECT title FROM chat_conversations WHERE conversation_id='conv_rename'")[0]
    assert row["title"] == "新标题"
    convs = client.get("/api/conversations").json()["conversations"]
    assert convs[0]["id"] == "conv_rename" and convs[0]["title"] == "新标题"

    long_title = "长" * 100
    r2 = client.patch("/api/conversations/conv_rename", json={"title": long_title})
    assert r2.status_code == 200 and len(r2.json()["title"]) == 80
    row2 = db.query("SELECT title FROM chat_conversations WHERE conversation_id='conv_rename'")[0]
    assert row2["title"] == "长" * 80
    convs2 = client.get("/api/conversations").json()["conversations"]
    assert len(convs2[0]["title"]) == 40


def test_delete_conversation_missing_404_and_success_cleans_related_rows(
        fresh_db, client, monkeypatch):
    """删除会话：不存在 404；成功级联删线程/标题/trace/checkpoint，并取消在跑轮次。"""
    from app.agents import checkpointer

    r_missing = client.delete("/api/conversations/conv_none")
    assert r_missing.status_code == 404 and r_missing.json()["detail"] == "会话不存在"

    conv = "conv_del"
    tid1 = _thread(conv, 1, status="running", question="q1")
    tid2 = _thread(conv, 2, status="done", question="q2", answer="a2")
    threads_store.set_title(conv, "待删会话")
    trace_store.append_trace(tid1, conv, 1, "q1", "done", [("meta", {})])
    trace_store.append_trace(tid2, conv, 2, "q2", "done", [("meta", {})])
    flag = cancel.register(tid1)
    deleted: list[str] = []

    class _Saver:
        def delete_thread(self, tid):
            deleted.append(tid)

    monkeypatch.setattr(checkpointer, "get_saver", lambda: _Saver())
    try:
        r = client.delete(f"/api/conversations/{conv}")
        assert r.status_code == 200 and r.json() == {"ok": True, "removed": 2}
        assert flag.is_set(), "删除前必须先取消仍在执行的轮次"
        assert db.query("SELECT COUNT(*) c FROM chat_threads WHERE conversation_id=?",
                        (conv,))[0]["c"] == 0
        assert db.query("SELECT COUNT(*) c FROM chat_conversations WHERE conversation_id=?",
                        (conv,))[0]["c"] == 0
        assert db.query("SELECT COUNT(*) c FROM trace_events WHERE conversation_id=?",
                        (conv,))[0]["c"] == 0
        assert sorted(deleted) == sorted([tid1, tid2])
        ids = [c["id"] for c in client.get("/api/conversations").json()["conversations"]]
        assert conv not in ids, "删除后会话列表不再出现"
    finally:
        cancel.pop(tid1)


def test_delete_conversation_swallows_checkpoint_cleanup_failure(
        fresh_db, client, monkeypatch):
    """checkpoint 清理抛异常不得阻塞删除：异常被吞掉，接口仍 200 且业务库行已删。"""
    from app.agents import checkpointer

    conv = "conv_ckpt_fail"
    _thread(conv, 1, status="done")
    monkeypatch.setattr(checkpointer, "get_saver",
                        lambda: (_ for _ in ()).throw(RuntimeError("saver broken")))
    r = client.delete(f"/api/conversations/{conv}")
    assert r.status_code == 200 and r.json() == {"ok": True, "removed": 1}
    assert db.query("SELECT COUNT(*) c FROM chat_threads WHERE conversation_id=?",
                    (conv,))[0]["c"] == 0


# ---------- services.chat：prepare_chat 缺失分支 ----------

def test_prepare_chat_rejects_bad_inputs_empty_question_and_empty_library(fresh_db, monkeypatch):
    """前置校验：doc_mode/agent 非法、空问题、空库、超量 id、混选跨模式均 400。"""
    monkeypatch.setattr(svc.settings, "probe_cache_ttl_s", 0)
    with pytest.raises(HTTPException) as e1:
        svc.prepare_chat(svc.ChatBody(question="hi", paper_ids=[], doc_mode="movie"))
    assert e1.value.status_code == 400 and "doc_mode 仅支持" in e1.value.detail
    with pytest.raises(HTTPException) as e2:
        svc.prepare_chat(svc.ChatBody(question="   ", paper_ids=["p1"]))
    assert e2.value.status_code == 400 and e2.value.detail == "问题不能为空"
    with pytest.raises(HTTPException) as e3:
        svc.prepare_chat(svc.ChatBody(question="hi", paper_ids=["p1"],
                                      doc_mode="general", agent="graph"))
    assert e3.value.status_code == 400 and "agent 取值须为" in e3.value.detail
    with pytest.raises(HTTPException) as e4:
        svc.prepare_chat(svc.ChatBody(question="hi", paper_ids=[],
                                      conversation_id="conv_empty"))
    assert e4.value.status_code == 400 and e4.value.detail == "文献库为空，请先上传 PDF"
    with pytest.raises(HTTPException) as e5:
        svc.prepare_chat(svc.ChatBody(question="hi", paper_ids=[f"p{i}" for i in range(65)]))
    assert e5.value.status_code == 400 and "paper_ids 过多" in e5.value.detail
    _seed_paper("p_paper", doc_type="paper")
    _seed_paper("p_gen", doc_type="general")
    with pytest.raises(HTTPException) as e6:
        svc.prepare_chat(svc.ChatBody(question="hi", paper_ids=["p_paper", "p_gen"]))
    assert e6.value.status_code == 400 and "同时包含学术文献与普通文档" in e6.value.detail
    assert db.query("SELECT COUNT(*) c FROM chat_threads")[0]["c"] == 0


def test_prepare_chat_implicit_single_paper_skips_probe_and_enqueues_meta(
        fresh_db, monkeypatch):
    """隐式全库仅 1 篇：不触发范围探查，返回 meta 事件并登记线程 running。"""
    _seed_paper("p_only")
    monkeypatch.setattr(svc.settings, "probe_cache_ttl_s", 0)
    monkeypatch.setattr(svc.settings, "kg_paper_prior_enabled", False)
    monkeypatch.setattr(svc.settings, "kg_edge_kinds", "")
    monkeypatch.setattr(svc, "probe_doc_scope", lambda *a, **k: pytest.fail("不应探查"))
    _stub_prepare(monkeypatch)
    q, tid, conv, question, paper_ids, turn, cache_key, hit = svc.prepare_chat(
        svc.ChatBody(question=" 请总结 ", paper_ids=[], use_memory=False,
                     conversation_id="conv_one"))
    try:
        assert paper_ids == ["p_only"] and question == "请总结"
        assert tid == "conv_one:1" and conv == "conv_one" and turn == 1
        assert cache_key == "ck" and hit is None
        assert _drain(q) == [("meta", {"thread_id": tid, "conversation_id": conv})]
        row = threads_store.get_thread(tid)
        assert row["status"] == "running" and row["paper_ids"] == ["p_only"]
        assert row["doc_mode"] == "paper"
    finally:
        cancel.pop(tid)


def test_prepare_chat_implicit_multi_paper_prunes_scope_and_emits_guardrail(
        fresh_db, monkeypatch):
    """隐式全库 >3 篇且探查命中 2 篇：paper_ids 收窄为命中集，先发 doc_scope_pruned 再 meta。"""
    from app.rag import indexing
    for pid in ("p1", "p2", "p3", "p4"):
        _seed_paper(pid)
    monkeypatch.setattr(svc.settings, "probe_cache_ttl_s", 0)
    monkeypatch.setattr(svc.settings, "kg_paper_prior_enabled", False)
    monkeypatch.setattr(svc.settings, "kg_edge_kinds", "")
    hits = [{"paper_id": "p2", "chunk_id": "c1"}, {"paper_id": "p2", "chunk_id": "c2"},
            {"paper_id": "p3", "chunk_id": "c3"}, {"paper_id": "p_out", "chunk_id": "cx"}]
    monkeypatch.setattr(indexing, "hybrid_search",
                        lambda ids, question, top_k=24, **k: {"hits": hits})
    _stub_prepare(monkeypatch)
    q, tid, conv, _question, paper_ids, turn, _ck, hit = svc.prepare_chat(
        svc.ChatBody(question="对比 p2 与 p3", paper_ids=[], use_memory=False,
                     conversation_id="conv_prune"))
    try:
        assert paper_ids == ["p2", "p3"] and hit is None and turn == 1
        events = _drain(q)
        assert [k for k, _ in events] == ["guardrail", "meta"]
        assert events[0][1]["kind"] == "doc_scope_pruned"
        assert events[0][1]["message"] == (
            "未指定文档：已按问题相关度自动收窄到 2 篇"
            "（全库 4 篇参与探查，可在文献库勾选指定文档）")
        assert events[1][1] == {"thread_id": tid, "conversation_id": conv}
        row = threads_store.get_thread(tid)
        assert row["paper_ids"] == ["p2", "p3"]
    finally:
        cancel.pop(tid)


def test_prepare_chat_implicit_probe_miss_keeps_full_library_without_guardrail(
        fresh_db, monkeypatch):
    """隐式全库探查未命中（仅 1 篇命中 → 不收窄）：保持全库且无 doc_scope_pruned 事件。"""
    from app.rag import indexing
    for pid in ("p1", "p2", "p3", "p4"):
        _seed_paper(pid)
    monkeypatch.setattr(svc.settings, "probe_cache_ttl_s", 0)
    monkeypatch.setattr(svc.settings, "kg_paper_prior_enabled", False)
    monkeypatch.setattr(svc.settings, "kg_edge_kinds", "")
    monkeypatch.setattr(indexing, "hybrid_search",
                        lambda ids, question, top_k=24, **k: {
                            "hits": [{"paper_id": "p1", "chunk_id": "c1"}]})
    _stub_prepare(monkeypatch)
    q, tid, conv, _qq, paper_ids, _turn, _ck, _hit = svc.prepare_chat(
        svc.ChatBody(question="q", paper_ids=[], use_memory=False,
                     conversation_id="conv_miss"))
    try:
        assert set(paper_ids) == {"p1", "p2", "p3", "p4"}
        assert _drain(q) == [("meta", {"thread_id": tid, "conversation_id": conv})]
    finally:
        cancel.pop(tid)


def test_prepare_chat_explicit_papers_skip_probe_and_cap_at_8(fresh_db, monkeypatch):
    """显式指定多篇不走探查收窄；超过 8 篇截断并先入队 paper_cap guardrail。"""
    monkeypatch.setattr(svc, "probe_doc_scope",
                        lambda *a, **k: pytest.fail("显式选文不得探查"))
    _stub_prepare(monkeypatch)
    explicit = ["p1", "p2", "p3", "p4"]
    q1, tid1, *_ = svc.prepare_chat(svc.ChatBody(
        question="q", paper_ids=explicit, use_memory=False, conversation_id="conv_exp"))
    try:
        assert _drain(q1)[0][1]["thread_id"] == tid1
        assert threads_store.get_thread(tid1)["paper_ids"] == explicit
    finally:
        cancel.pop(tid1)

    nine = [f"p{i}" for i in range(1, 10)]
    q2, tid2, conv2, _qq, paper_ids2, _turn, _ck, _hit = svc.prepare_chat(
        svc.ChatBody(question="q", paper_ids=nine, use_memory=False,
                     conversation_id="conv_cap"))
    try:
        assert paper_ids2 == nine[:8]
        events = _drain(q2)
        assert [k for k, _ in events] == ["guardrail", "meta"]
        assert events[0][1] == {
            "message": "选文超过上限 8 篇，已截断为前 8 篇参与检索（共 9 篇请求）",
            "kind": "paper_cap"}
        assert events[1][1] == {"thread_id": tid2, "conversation_id": conv2}
    finally:
        cancel.pop(tid2)


def test_prepare_chat_memory_brief_success_empty_and_failure_branches(
        fresh_db, monkeypatch):
    """use_memory=True：非空简报入队、空简报如实下发 {empty:true}、构建异常降级仍发 meta。"""
    from app.memory import briefing
    monkeypatch.setattr(settings, "verification_manifest", False)
    _stub_prepare(monkeypatch)
    tids = []
    try:
        non_empty = {"items": [{"text": "记忆条目"}], "generated_at": "2026-12-27"}
        monkeypatch.setattr(briefing, "cached_brief", lambda **k: non_empty)
        q, tid, _conv, _qq, _pids, _turn, _ck, _hit = svc.prepare_chat(svc.ChatBody(
            question="q1", paper_ids=["p1"], use_memory=True, conversation_id="conv_mem1"))
        tids.append(tid)
        events = _drain(q)
        assert [k for k, _ in events] == ["meta", "memory_brief"]
        assert events[1][1] == non_empty

        monkeypatch.setattr(briefing, "cached_brief", lambda **k: {"empty": True})
        q2, tid2, *_ = svc.prepare_chat(svc.ChatBody(
            question="q2", paper_ids=["p1"], use_memory=True,
            conversation_id="conv_mem2"))
        tids.append(tid2)
        events2 = _drain(q2)
        assert [k for k, _ in events2] == ["meta", "memory_brief"]
        assert events2[1][1] == {"empty": True}

        monkeypatch.setattr(briefing, "cached_brief",
                            lambda **k: (_ for _ in ()).throw(RuntimeError("brief down")))
        q3, tid3, conv3, *_ = svc.prepare_chat(svc.ChatBody(
            question="q3", paper_ids=["p1"], use_memory=True,
            conversation_id="conv_mem3"))
        tids.append(tid3)
        events3 = _drain(q3)
        assert events3 == [("meta", {"thread_id": tid3, "conversation_id": conv3})], \
            "简报失败降级为无简报，不阻断 meta"
    finally:
        for tid in tids:
            cancel.pop(tid)


def test_probe_doc_scope_uses_graph_prior_when_enabled(monkeypatch):
    """kg_paper_prior_enabled=True 且 kinds 非空：走 rank_papers_with_prior（entity 过滤掉）。"""
    from app.rag import indexing
    monkeypatch.setattr(settings, "kg_paper_prior_enabled", True)
    monkeypatch.setattr(settings, "kg_edge_kinds", "entity,cites,cocites")
    hits = [{"paper_id": "p1", "chunk_id": "c1"},
            {"paper_id": "p2", "chunk_id": "c2"},
            {"paper_id": "p2", "chunk_id": "c3"}]
    monkeypatch.setattr(indexing, "hybrid_search", lambda ids, q, **k: {"hits": hits})
    seen = {}

    def fake_rank(counts, paper_ids, keep, kinds):
        seen.update(counts=counts, paper_ids=paper_ids, keep=keep, kinds=kinds)
        return ["p2", "p1"]

    monkeypatch.setattr(indexing, "rank_papers_with_prior", fake_rank)
    assert svc.probe_doc_scope(["p1", "p2", "p3"], "q", keep=2) == ["p2", "p1"]
    assert seen == {"counts": {"p1": 1, "p2": 2}, "paper_ids": ["p1", "p2", "p3"],
                    "keep": 2, "kinds": ("cites", "cocites")}


def test_prepare_chat_cache_hit_short_circuits_events_and_tolerates_trace_failure(
        fresh_db, monkeypatch):
    """答案缓存命中：不发 meta 而是 meta→cache_hit→final→done，线程落 done；
    trace 账本写入失败被吞掉（L219），仍返回命中载荷。"""
    _seed_paper("p_hit")
    monkeypatch.setattr(svc.settings, "llm_temperature", 0.25)
    hit = {"answer": "缓存答案", "claims": [], "mode": "none", "guardrails": [],
           "trace": [], "anchors": {}, "cache_age_s": 12.5, "data_revision": 7}
    _stub_prepare(monkeypatch, hit=hit, cache_key="ck_hit")
    monkeypatch.setattr(trace_store, "append_trace",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("trace down")))
    q, tid, conv, _question, paper_ids, turn, cache_key, got = svc.prepare_chat(
        svc.ChatBody(question="已缓存问题", paper_ids=["p_hit"], use_memory=False,
                     conversation_id="conv_hit"))
    assert got is hit and cache_key == "ck_hit"
    assert tid == "conv_hit:1" and turn == 1 and paper_ids == ["p_hit"]
    events = _drain(q)
    assert [k for k, _ in events] == ["meta", "cache_hit", "final", "done"]
    assert events[0][1] == {"thread_id": tid, "conversation_id": conv}
    assert events[1][1] == {"age_s": 12.5, "data_revision": 7}
    final = events[2][1]
    assert final["answer"] == "缓存答案" and final["cached"] is True
    assert final["resumable"] is False and final["elapsed"] == 0
    assert final["thread_id"] == tid and final["conversation_id"] == conv
    assert events[3][1] == {"temperature": 0.25}
    row = threads_store.get_thread(tid)
    assert row["status"] == "done" and row["answer"] == "缓存答案"
    assert cancel.cancel(tid) is False, "缓存命中短路不注册停止标志"


# ---------- services.chat：probe / implicit ids 缺失分支 ----------

def test_probe_doc_scope_exception_miss_and_hit(monkeypatch):
    """probe_doc_scope：检索异常 → None；单篇命中/无命中 → None；多篇命中按计数取前 keep。"""
    from app.rag import indexing
    monkeypatch.setattr(svc.settings, "kg_paper_prior_enabled", False)
    monkeypatch.setattr(svc.settings, "kg_edge_kinds", "")
    monkeypatch.setattr(indexing, "hybrid_search",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("search down")))
    assert svc.probe_doc_scope(["p1", "p2", "p3"], "q") is None

    monkeypatch.setattr(indexing, "hybrid_search", lambda ids, q, **k: {"hits": []})
    assert svc.probe_doc_scope(["p1", "p2"], "q") is None

    hits = [{"paper_id": "p1", "chunk_id": "c1"},
            {"paper_id": "p1", "chunk_id": "c2"},
            {"paper_id": "p2", "chunk_id": "c3"},
            {"paper_id": "p3", "chunk_id": "c4"},
            {"paper_id": "p_out", "chunk_id": "cx"}]
    monkeypatch.setattr(indexing, "hybrid_search", lambda ids, q, **k: {"hits": hits})
    assert svc.probe_doc_scope(["p1", "p2", "p3", "p4"], "q", keep=2) == ["p1", "p2"]
    # 只有 1 篇命中（在范围内）→ 不收窄
    monkeypatch.setattr(indexing, "hybrid_search",
                        lambda ids, q, **k: {"hits": [{"paper_id": "p1", "chunk_id": "c1"}]})
    assert svc.probe_doc_scope(["p1", "p2", "p3", "p4"], "q") is None


def test_implicit_active_ids_ttl_zero_direct_query_filters_mode_and_status(
        fresh_db, monkeypatch):
    """probe_cache_ttl_s<=0 走直查分支：只返回同 doc_mode 的 active 文档。"""
    _seed_paper("p_paper_active", doc_type="paper", status="active")
    _seed_paper("p_paper_arch", doc_type="paper", status="archived")
    _seed_paper("p_gen_active", doc_type="general", status="active")
    monkeypatch.setattr(svc.settings, "probe_cache_ttl_s", 0)
    assert svc.implicit_active_ids("paper") == ["p_paper_active"]
    assert svc.implicit_active_ids("general") == ["p_gen_active"]


# ---------- sse.py：并发闸门 ----------

def test_sse_current_gate_disabled_passthrough_and_cache_rebuild(monkeypatch):
    """limit<=0 → None 且 spawn_chat 走无界 spawn；limit>0 缓存在 (limit, wait) 键，
    配置变化后重建。"""
    monkeypatch.setattr(settings, "chat_worker_limit", 0)
    sse_mod.reset_chat_gate()
    assert sse_mod._current_gate() is None
    spawned = []
    monkeypatch.setattr(sse_mod, "spawn",
                        lambda target, args=(), kwargs=None: spawned.append(
                            (target, args, kwargs)))
    target = lambda: None
    assert sse_mod.spawn_chat(target, args=(1,), kwargs={"k": 2}) is True
    assert spawned == [(target, (1,), {"k": 2})]
    assert sse_mod.chat_gate_status()["limit"] == 0

    monkeypatch.setattr(settings, "chat_worker_limit", 2)
    monkeypatch.setattr(settings, "chat_queue_wait_s", 0.1)
    g1 = sse_mod._current_gate()
    assert g1 is not None and g1.limit == 2 and g1.wait_s == 0.1
    assert sse_mod._current_gate() is g1, "同配置命中单例缓存"
    monkeypatch.setattr(settings, "chat_queue_wait_s", 0.3)
    g2 = sse_mod._current_gate()
    assert g2 is not None and g2 is not g1 and g2.wait_s == 0.3, "wait 变化重建闸门"
    monkeypatch.setattr(settings, "chat_worker_limit", 3)
    g3 = sse_mod._current_gate()
    assert g3 is not g2 and g3.limit == 3, "limit 变化重建闸门"


def test_sse_spawn_chat_idle_gate_acquires_slot_and_completes(monkeypatch):
    """闸门空闲：spawn_chat 成功占槽并在 worker 结束后释放，rejected 保持 0。"""
    monkeypatch.setattr(settings, "chat_worker_limit", 1)
    monkeypatch.setattr(settings, "chat_queue_wait_s", 0.0)
    sse_mod.reset_chat_gate()
    started, done = threading.Event(), threading.Event()

    def work():
        started.set()
        done.wait(2)

    try:
        assert sse_mod.spawn_chat(work) is True
        assert started.wait(2), "worker 应被启动"
        assert sse_mod.chat_gate_status()["inflight"] == 1
        done.set()
        deadline = time.time() + 2
        while sse_mod.chat_gate_status()["inflight"] > 0 and time.time() < deadline:
            time.sleep(0.01)
        st = sse_mod.chat_gate_status()
        assert st["inflight"] == 0 and st["rejected"] == 0
    finally:
        done.set()
        sse_mod.reset_chat_gate()


def test_sse_spawn_chat_full_gate_rejects_immediately(monkeypatch):
    """满闸且 wait_s=0：第二个 spawn_chat 立即返回 False，rejected+1，不占额外名额。"""
    monkeypatch.setattr(settings, "chat_worker_limit", 1)
    monkeypatch.setattr(settings, "chat_queue_wait_s", 0.0)
    sse_mod.reset_chat_gate()
    started, release = threading.Event(), threading.Event()

    def work():
        started.set()
        release.wait(3)

    try:
        assert sse_mod.spawn_chat(work) is True
        assert started.wait(2)
        t0 = time.monotonic()
        assert sse_mod.spawn_chat(lambda: None) is False
        assert time.monotonic() - t0 < 0.5, "wait_s=0 应快速拒绝"
        st = sse_mod.chat_gate_status()
        assert st["inflight"] == 1 and st["rejected"] == 1
    finally:
        release.set()
        deadline = time.time() + 2
        while sse_mod.chat_gate_status()["inflight"] > 0 and time.time() < deadline:
            time.sleep(0.01)
        sse_mod.reset_chat_gate()


def test_sse_spawn_chat_wait_timeout_then_release_allows_next(monkeypatch):
    """满闸且 wait_s>0：等待超时返回 False；释放名额后下一次 spawn_chat 成功。"""
    monkeypatch.setattr(settings, "chat_worker_limit", 1)
    monkeypatch.setattr(settings, "chat_queue_wait_s", 0.15)
    sse_mod.reset_chat_gate()
    started, release = threading.Event(), threading.Event()

    def work():
        started.set()
        release.wait(3)

    try:
        assert sse_mod.spawn_chat(work) is True
        assert started.wait(2)
        t0 = time.monotonic()
        assert sse_mod.spawn_chat(lambda: None) is False
        elapsed = time.monotonic() - t0
        assert elapsed >= 0.1, f"应等待约 wait_s 再拒绝，实际 {elapsed:.3f}s"
        assert sse_mod.chat_gate_status()["rejected"] == 1
        release.set()
        deadline = time.time() + 2
        while sse_mod.chat_gate_status()["inflight"] > 0 and time.time() < deadline:
            time.sleep(0.01)
        finished = threading.Event()
        assert sse_mod.spawn_chat(finished.set) is True
        assert finished.wait(2)
        deadline = time.time() + 2
        while sse_mod.chat_gate_status()["inflight"] > 0 and time.time() < deadline:
            time.sleep(0.01)
        assert sse_mod.chat_gate_status()["inflight"] == 0
    finally:
        release.set()
        sse_mod.reset_chat_gate()
