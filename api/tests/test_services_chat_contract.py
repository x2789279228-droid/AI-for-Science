"""`prepare_chat` 返回形状契约测试（A4-c 任务2）：所有路径必须返回 8 元组
(q, thread_id, conv, question, paper_ids, turn, cache_key, hit)——
第 7 项 cache_key 恒为 str；第 8 项 hit 缓存未命中为 None、命中为 dict（不是 bool）。

覆盖：新会话 / 已有会话追加轮次 / 缓存未命中 / 缓存命中。LLM、检索、answer_cache
全部打桩；独立 tmp_path SQLite；无网络、无后台线程。"""
from __future__ import annotations

import queue
import threading

import pytest

from app import db, threads_store, trace_store
from app.agents import cancel
from app.config import settings
from app.services import chat as svc


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """密闭：任何真实 socket 连接立即失败。"""
    import socket

    def _blocked(*args, **kwargs):
        raise AssertionError("测试禁止真实出网")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


@pytest.fixture()
def fresh_db(monkeypatch, tmp_path):
    """独立 tmp_path SQLite；重置 threads_store/trace_store 的 _inited 标记并建表。"""
    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "a4c_contract.db"))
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


def _stub_boundaries(monkeypatch, *, hit: dict | None):
    """LLM 端点 / 答案缓存查询打桩；prepare_chat 内其余逻辑走真实实现。"""
    from app import answer_cache
    from app.llm import client as llm_client
    monkeypatch.setattr(llm_client, "_endpoint", lambda: None)
    monkeypatch.setattr(answer_cache, "lookup", lambda key: hit)
    monkeypatch.setattr(settings, "llm_temperature", 0.3)


def _assert_shape(result, *, expect_hit: bool) -> tuple:
    assert isinstance(result, tuple), "prepare_chat 必须返回 tuple"
    assert len(result) == 8, "必须恒为 8 元组 (q, thread_id, conv, question, paper_ids, turn, cache_key, hit)"
    q, thread_id, conv, question, paper_ids, turn, cache_key, hit = result
    assert isinstance(q, queue.Queue)
    assert isinstance(thread_id, str) and isinstance(conv, str)
    assert isinstance(question, str) and isinstance(paper_ids, list)
    assert isinstance(turn, int) and isinstance(cache_key, str), "第 7 项 cache_key 必须是 str"
    if expect_hit:
        assert isinstance(hit, dict), "缓存命中时第 8 项是命中载荷 dict"
    else:
        assert hit is None, "缓存未命中时第 8 项是 None"
    assert not isinstance(hit, bool), "第 8 项不是 bool（命中 dict / 未命中 None）"
    return result


def test_prepare_chat_new_conversation_shape_and_cache_miss(fresh_db, monkeypatch):
    """新会话（自动生成 conversation_id）+ 缓存未命中：8 元组形状与类型契约。"""
    _stub_boundaries(monkeypatch, hit=None)
    body = svc.ChatBody(question="新会话问题", paper_ids=["p1"], use_memory=False,
                        conversation_id="")
    _q, tid, conv, question, paper_ids, turn, cache_key, hit = _assert_shape(
        svc.prepare_chat(body), expect_hit=False)
    try:
        assert conv and tid == f"{conv}:1" and turn == 1
        assert question == "新会话问题" and paper_ids == ["p1"]
        assert cache_key, "真实 make_key 应产出非空 str"
        assert hit is None
        row = threads_store.get_thread(tid)
        assert row is not None and row["conversation_id"] == conv and row["turn"] == 1
    finally:
        cancel.pop(tid)


def test_prepare_chat_existing_conversation_appends_turn_shape(fresh_db, monkeypatch):
    """已有会话第二轮：复用 conversation_id 且 turn=2；返回形状仍为 8 元组且 hit=None。"""
    _stub_boundaries(monkeypatch, hit=None)
    first = svc.prepare_chat(svc.ChatBody(question="第一轮", paper_ids=["p1"],
                                          use_memory=False,
                                          conversation_id="conv_existing"))
    cancel.pop(first[1])
    second = svc.prepare_chat(svc.ChatBody(question="第二轮", paper_ids=["p1"],
                                           use_memory=False,
                                           conversation_id="conv_existing"))
    try:
        _q, tid, conv, question, paper_ids, turn, cache_key, hit = _assert_shape(
            second, expect_hit=False)
        assert conv == "conv_existing" and tid == "conv_existing:2" and turn == 2
        assert question == "第二轮" and paper_ids == ["p1"]
        assert hit is None
        rounds = threads_store.conversation_turns("conv_existing")
        assert [r["turn"] for r in rounds] == [1, 2]
        assert [r["question"] for r in rounds] == ["第一轮", "第二轮"]
        assert cache_key, "第 7 项 cache_key 必须是非空 str"
    finally:
        cancel.pop(second[1])


def test_prepare_chat_cache_hit_shape_and_short_circuit_events(fresh_db, monkeypatch):
    """缓存命中：第 7 项 cache_key str、第 8 项是命中 dict（非 bool）；队列直接回放四事件。"""
    hit = {"answer": "缓存答案", "claims": [], "mode": "none", "guardrails": [],
           "trace": [], "anchors": {}, "cache_age_s": 3.5, "data_revision": 9}
    _stub_boundaries(monkeypatch, hit=hit)
    q, tid, conv, question, paper_ids, turn, cache_key, got = _assert_shape(
        svc.prepare_chat(svc.ChatBody(question="缓存问题", paper_ids=["p1"],
                                      use_memory=False, conversation_id="conv_hit")),
        expect_hit=True)
    assert got is hit and isinstance(cache_key, str) and cache_key
    assert conv == "conv_hit" and question == "缓存问题"
    assert tid == "conv_hit:1" and turn == 1 and paper_ids == ["p1"]
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert [k for k, _ in events] == ["meta", "cache_hit", "final", "done"]
    assert events[2][1]["answer"] == "缓存答案" and events[2][1]["cached"] is True
    row = threads_store.get_thread(tid)
    assert row is not None and row["status"] == "done" and row["answer"] == "缓存答案"
    assert cancel.cancel(tid) is False, "缓存命中短路不注册停止标志"
