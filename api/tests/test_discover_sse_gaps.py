"""Discover 路由补测（A4）：/discover 与 /discover/search 两个 SSE worker 的成功/部分源
失败/全部失败/异常/取消（队列已关）、下载入口与解析分支、产物图白名单与复现查分。
全程离线：call_tool / discovery 打桩，socket 拦截。"""
from __future__ import annotations

import json
import threading

import pytest

from app.api_routes import discover_routes as dr
from app.rag import discovery as dv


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
def _sync_sse_spawn_no_live_threads(monkeypatch):
    """SSE worker 走同步执行，不在测试里起真实 daemon 线程；teardown 断言无新增存活线程。

    排除 AnyIO 线程池 worker（Starlette 用 iterate_in_threadpool 迭代同步生成器响应，
    AnyIO worker 的空闲/退出生命周期由库管理，不是 SSE worker 泄漏）。"""

    before = set(threading.enumerate())

    def _run_sync(target, args=(), kwargs=None):
        target(*args, **(kwargs or {}))

    def _is_anyio_worker(t):
        return t.name == "AnyIO worker thread" or type(t).__module__.startswith("anyio")

    monkeypatch.setattr(dr.sse_mod, "spawn", _run_sync)
    yield
    leaked = [t for t in set(threading.enumerate()) - before
              if t.is_alive() and not _is_anyio_worker(t)]
    assert not leaked, f"测试结束后仍有新增存活线程: {[(t.name, t.ident) for t in leaked]}"


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def _collect(lines) -> list[tuple[str, dict]]:
    """SSE 行迭代 → [(event, data)]（TestClient 流式响应须在 with 块内 iter_lines）。"""
    out: list[tuple[str, dict]] = []
    ev = ""
    for line in lines:
        if line.startswith("event: "):
            ev = line[7:].strip()
        elif line.startswith("data: ") and ev:
            out.append((ev, json.loads(line[6:])))
            ev = ""
    return out


def _stream_post(client, path: str, body: dict):
    with client.stream("POST", path, json=body) as r:
        assert r.status_code == 200
        return _collect(r.iter_lines())


def _entry(arxiv_id="2401.00001", title="Top Paper"):
    return {"title": title, "authors": ["A"], "year": 2024, "venue": "",
            "doi": "", "arxiv_id": arxiv_id, "citation_count": 1,
            "abstract": "", "sources": ["arxiv(live)"], "pdf_url": ""}


# ---------- /api/discover SSE ----------

def test_discover_stream_non_auto_success_event_sequence(client, monkeypatch):
    """非 auto：status(search) → discover_results → final → done，事件载荷完整。"""
    calls = []
    entry = _entry()

    def fake_tool(agent, tool, ctx, **kw):
        calls.append((agent, tool, ctx, kw))
        return {"ok": True, "data": {"entries": [entry], "source": "live"}}

    monkeypatch.setattr(dr.llm, "available", lambda: False)
    monkeypatch.setattr(dr, "call_tool", fake_tool)
    with client.stream("POST", "/api/discover",
                       json={"query": "  transformers ", "max_results": 3}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-cache"
        assert r.headers["x-accel-buffering"] == "no"
        events = _collect(r.iter_lines())
    assert [k for k, _ in events] == ["status", "discover_results", "final", "done"]
    assert events[0][1] == {"stage": "search", "query": "transformers",
                            "note": "arXiv 检索（按提交时间倒序）"}
    assert events[1][1] == {"query": "transformers", "entries": [entry],
                            "source": "live"}
    assert events[2][1] == {"entries": 1, "note": "勾选论文后点「下载并解析」完成闭环"}
    assert events[3][1] == {}
    assert calls == [("explore", "arxiv_search", None,
                      {"step_id": "discover-search", "query": "transformers",
                       "max_results": 3})]


def test_discover_stream_llm_rewrites_query_and_audit_fields(client, monkeypatch):
    """LLM 可用时把查询改写为英文检索词，并带 json_mode/module/audit/prompt_version。"""
    seen = {}

    def fake_chat(messages, **kw):
        seen["messages"] = messages
        seen["kw"] = kw
        return {"text": '{"query": "retrieval augmented generation"}'}

    tool_calls = []
    monkeypatch.setattr(dr.llm, "available", lambda: True)
    monkeypatch.setattr(dr.llm, "chat", fake_chat)
    monkeypatch.setattr(dr, "prompt_version", lambda domain, key: "pv-discover")
    monkeypatch.setattr(dr, "call_tool", lambda *a, **k: (
        tool_calls.append((a, k)) or {"ok": True, "data": {
            "entries": [], "source": "live"}}))
    events = _stream_post(client, "/api/discover", {"query": " 检索增强生成 "})
    assert [k for k, _ in events] == ["status", "discover_results", "final", "done"]
    assert events[0][1]["query"] == "retrieval augmented generation"
    assert events[1][1]["query"] == "retrieval augmented generation"
    assert tool_calls[0][1]["query"] == "retrieval augmented generation"
    assert "检索词改写器" in seen["messages"][0]["content"]
    assert seen["messages"][1]["content"] == " 检索增强生成 "
    assert seen["kw"]["json_mode"] is True
    assert seen["kw"]["temperature"] == 0.0
    assert seen["kw"]["module"] == "discover"
    assert seen["kw"]["audit_prompt"] == " 检索增强生成 "[:200]
    assert seen["kw"]["prompt_version"] == "pv-discover"


def test_discover_stream_llm_bad_output_falls_back_to_original_query(client, monkeypatch):
    """LLM 返回非 JSON / 无 query 字段 → 回退用户原文（去空白）检索。"""
    monkeypatch.setattr(dr.llm, "available", lambda: True)
    monkeypatch.setattr(dr.llm, "chat", lambda m, **kw: {"text": "not json at all"})
    seen_queries = []
    monkeypatch.setattr(dr, "call_tool", lambda *a, **k: (
        seen_queries.append(k.get("query")) or {"ok": True, "data": {
            "entries": [], "source": "live"}}))
    events = _stream_post(client, "/api/discover", {"query": " 原始方向 "})
    assert events[0][1]["query"] == "原始方向"
    assert seen_queries == ["原始方向"]


def test_discover_stream_auto_chain_success_maps_hit_fields(client, monkeypatch):
    """auto 闭环：搜索→下载 top1→解析→检索证据，hits 页码 +1、文本截 300 字。"""
    calls = []
    long_title = "A Very Long Title " * 5

    def fake_tool(agent, tool, ctx, **kw):
        calls.append((tool, kw))
        if tool == "arxiv_search":
            return {"ok": True, "data": {"source": "live", "entries": [
                {"arxiv_id": "2401.00001", "title": long_title}]}}
        if tool == "paper_download":
            return {"ok": True, "data": {"paper_id": "p_auto", "job_id": "j1"}}
        return {"ok": True, "data": {"status": "done", "message": ""}}

    hits_seen = []

    def fake_search(pids, query, top_k=5):
        hits_seen.append((pids, query, top_k))
        return {"hits": [
            {"chunk_id": "c1", "page": 0, "text": "x" * 400},
            {"chunk_id": "c2", "page": None, "text": "short"},
            {"chunk_id": "c3", "page": 2, "text": None},
        ]}

    monkeypatch.setattr(dr.llm, "available", lambda: False)
    monkeypatch.setattr(dr, "call_tool", fake_tool)
    monkeypatch.setattr(dr.indexing, "hybrid_search", fake_search)
    events = _stream_post(client, "/api/discover", {"query": "transformers", "auto": True})
    assert [k for k, _ in events] == [
        "status", "discover_results", "status", "status", "final", "done"]
    statuses = [d for k, d in events if k == "status"]
    assert statuses[0]["stage"] == "search"
    assert statuses[1]["stage"] == "download"
    assert statuses[1]["arxiv_id"] == "2401.00001"
    assert statuses[1]["note"] == f"自动下载 top1：{long_title[:60]}"
    assert statuses[2] == {"stage": "parse", "paper_id": "p_auto",
                           "note": "解析中（MinerU/PyMuPDF 路由）"}
    final = next(d for k, d in events if k == "final")
    assert final["paper_id"] == "p_auto" and final["job_id"] == "j1"
    assert final["hits"] == [
        {"chunk_id": "c1", "page": 1, "text": "x" * 300},
        {"chunk_id": "c2", "page": 1, "text": "short"},
        {"chunk_id": "c3", "page": 3, "text": ""},
    ]
    assert final["note"] == "闭环完成：搜索→下载→解析→检索"
    assert hits_seen == [(["p_auto"], "transformers", 5)]
    assert calls[1] == ("paper_download", {"step_id": "discover-download",
                                          "arxiv_id": "2401.00001"})
    assert calls[2] == ("pdf_parse", {"step_id": "discover-parse",
                                     "paper_id": "p_auto", "wait_s": 180})


def test_discover_stream_auto_download_failure_emits_error_without_parse(client, monkeypatch):
    """auto 下载失败：error 事件（下载失败）+ done，不再调用解析/检索。"""
    calls = []

    def fake_tool(agent, tool, ctx, **kw):
        calls.append(tool)
        if tool == "arxiv_search":
            return {"ok": True, "data": {"source": "live", "entries": [
                {"arxiv_id": "2401.00001", "title": "T"}]}}
        return {"ok": False, "error": "remote 404"}

    monkeypatch.setattr(dr.llm, "available", lambda: False)
    monkeypatch.setattr(dr, "call_tool", fake_tool)
    events = _stream_post(client, "/api/discover", {"query": "q", "auto": True})
    assert [k for k, _ in events] == [
        "status", "discover_results", "status", "error", "done"]
    assert next(d for k, d in events if k == "error") == {
        "message": "下载失败：remote 404"}
    assert calls == ["arxiv_search", "paper_download"]


def test_discover_stream_auto_parse_failure_emits_error(client, monkeypatch):
    """auto 解析失败（ok=False 或 data.status=error）→ error 事件，不进入混合检索。"""
    searches = []
    state = {"parse": {"ok": False, "error": "parse backend down"}}

    def fake_tool(agent, tool, ctx, **kw):
        if tool == "arxiv_search":
            return {"ok": True, "data": {"source": "live", "entries": [
                {"arxiv_id": "2401.00001", "title": "T"}]}}
        if tool == "paper_download":
            return {"ok": True, "data": {"paper_id": "p1", "job_id": "j1"}}
        return state["parse"]

    monkeypatch.setattr(dr.llm, "available", lambda: False)
    monkeypatch.setattr(dr, "call_tool", fake_tool)
    monkeypatch.setattr(dr.indexing, "hybrid_search",
                        lambda *a, **k: searches.append(a) or {"hits": []})
    events = _stream_post(client, "/api/discover", {"query": "q", "auto": True})
    assert events[-2] == ("error", {"message": "解析失败：parse backend down"})
    assert events[-1][0] == "done" and not searches

    state["parse"] = {"ok": True, "data": {"status": "error", "message": "encrypted pdf"}}
    events2 = _stream_post(client, "/api/discover", {"query": "q", "auto": True})
    assert events2[-2] == ("error", {"message": "解析失败：encrypted pdf"})
    assert not searches


def test_discover_stream_tool_failure_yields_empty_results_and_final(client, monkeypatch):
    """搜索工具 ok=False：entries=[]、source=none，仍正常发 discover_results/final。"""
    monkeypatch.setattr(dr.llm, "available", lambda: False)
    monkeypatch.setattr(dr, "call_tool",
                        lambda *a, **k: {"ok": False, "error": "arxiv down"})
    events = _stream_post(client, "/api/discover", {"query": "q"})
    assert [k for k, _ in events] == ["status", "discover_results", "final", "done"]
    assert events[1][1] == {"query": "q", "entries": [], "source": "none"}
    assert events[2][1]["entries"] == 0


def test_discover_stream_worker_exception_emits_error_then_done(client, monkeypatch):
    """worker 编排异常（如 call_tool 抛错）→ error 事件带异常类型，finally 仍发 done。"""
    monkeypatch.setattr(dr.llm, "available", lambda: False)
    monkeypatch.setattr(dr, "call_tool",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    events = _stream_post(client, "/api/discover", {"query": "q"})
    assert [k for k, _ in events] == ["status", "error", "done"]
    assert events[1][1] == {"message": "RuntimeError: boom"}


def test_discover_stream_worker_cancelled_queue_closed_drops_events(client, monkeypatch):
    """客户端断开后队列已关闭：worker 继续跑完但事件被静默丢弃，不抛错。"""
    monkeypatch.setattr(dr.llm, "available", lambda: False)
    seen = []
    monkeypatch.setattr(dr, "call_tool", lambda *a, **k: (
        seen.append(a) or {"ok": True, "data": {"entries": [], "source": "live"}}))
    captured = {}
    real_new_queue = dr.sse_mod.new_queue

    def fake_new_queue():
        q = real_new_queue()
        captured["q"] = q
        return q

    monkeypatch.setattr(dr.sse_mod, "new_queue", fake_new_queue)
    monkeypatch.setattr(dr.sse_mod, "spawn",
                        lambda target, args=(), kwargs=None: captured.update(worker=target))
    resp = dr.discover(dr.DiscoverBody(query="q"))
    assert resp.media_type == "text/event-stream"
    q = captured["q"]
    q.close()
    captured["worker"]()          # 客户端已断开场景下运行 worker
    assert q.closed is True and q.empty()
    assert len(seen) == 1, "worker 仍跑完编排（搜索被调用一次）"


# ---------- /api/discover/search SSE ----------

def test_discover_search_stream_multi_partial_source_failure(client, monkeypatch):
    """多源查询：部分源失败仍返回在线源条目，逐源 status 带错误原因，final 统计在线数。"""
    entries = [_entry("2401.00001", "GNN Paper")]
    seen = []

    def fake_multi(query, sources, limit):
        seen.append((query, sources, limit))
        return {"entries": entries, "per_source": {
            "arxiv": {"ok": True, "source": "live", "error": ""},
            "s2": {"ok": False, "source": "none", "error": "ConnectionError: x"},
            "openalex": {"ok": True, "source": "cache_offline", "error": ""},
        }}

    monkeypatch.setattr(dv, "search_multi", fake_multi)
    events = _stream_post(client, "/api/discover/search", {
        "query": " graph neural ", "sources": ["arxiv", "s2", "openalex"],
        "max_results": 5})
    assert seen == [("graph neural", ["arxiv", "s2", "openalex"], 5)]
    assert [k for k, _ in events] == [
        "status", "status", "status", "discover_results", "final", "done"]
    statuses = [d for k, d in events if k == "status"]
    assert statuses == [
        {"stage": "search", "source": "arxiv", "note": "arxiv: live"},
        {"stage": "search", "source": "s2",
         "note": "s2: none（ConnectionError: x）"},
        {"stage": "search", "source": "openalex",
         "note": "openalex: cache_offline"},
    ]
    assert events[3][1] == {"query": "graph neural", "entries": entries,
                            "source": "multi"}
    assert events[4][1] == {"entries": 1, "note": "多源检索完成（2/3 源在线）"}


def test_discover_search_stream_all_sources_failed_reports_zero_online(client, monkeypatch):
    """全部源失败：如实返回空候选与 0/N 在线，不伪装成 error 也不丢 final。"""
    monkeypatch.setattr(dv, "search_multi", lambda q, s, l: {
        "entries": [], "per_source": {
            "arxiv": {"ok": False, "source": "none", "error": "OSError: down"},
            "s2": {"ok": False, "source": "none", "error": "OSError: down"},
        }})
    events = _stream_post(client, "/api/discover/search", {"query": "q"})
    assert [k for k, _ in events] == [
        "status", "status", "discover_results", "final", "done"]
    assert events[2][1] == {"query": "q", "entries": [], "source": "multi"}
    assert events[3][1] == {"entries": 0, "note": "多源检索完成（0/2 源在线）"}


def test_discover_search_stream_multi_exception_emits_error(client, monkeypatch):
    """search_multi 抛异常 → error 事件（类型:消息）+ done。"""
    monkeypatch.setattr(dv, "search_multi",
                        lambda q, s, l: (_ for _ in ()).throw(RuntimeError("crash")))
    events = _stream_post(client, "/api/discover/search", {"query": "q"})
    assert events == [("error", {"message": "RuntimeError: crash"}), ("done", {})]


def test_discover_search_stream_references_path_parses_and_resolves(client, monkeypatch):
    """参考文献入口：解析列表 → S2 batch 补全 → 统计 resolved 数并标明来源 s2-batch。"""
    bib = "@article{x, title={A Paper Title}, year={2020}, doi={10.1/a}}"
    resolved = [
        {**_entry("", "A Paper Title"), "resolved": True},
        {"title": "Unresolved One", "authors": [], "year": 0, "venue": "",
         "doi": "", "arxiv_id": "", "citation_count": None, "abstract": "",
         "sources": ["unresolved"], "pdf_url": "", "raw": "u", "resolved": False},
    ]
    seen_items = []
    monkeypatch.setattr(dv, "resolve_reference_items",
                        lambda items: seen_items.extend(items) or resolved)
    events = _stream_post(client, "/api/discover/search", {"references_text": bib})
    assert [k for k, _ in events] == [
        "status", "status", "discover_results", "final", "done"]
    assert events[0][1] == {"stage": "parse_refs", "note": "解析参考文献列表"}
    assert events[1][1] == {"stage": "resolve",
                            "note": "bibtex 格式 1 条，S2 batch 补全中"}
    assert len(seen_items) == 1 and seen_items[0]["doi"] == "10.1/a"
    assert events[2][1] == {"query": "references(bibtex)", "entries": resolved,
                            "source": "s2-batch"}
    assert events[3][1] == {"entries": 2, "resolved": 1,
                            "note": "参考文献下钻：1/2 条解析成功"}


def test_discover_search_stream_exact_identifier_success(client, monkeypatch):
    """标题/DOI/arXiv 精确解析命中：status(resolve, label 截 60) → results → final。"""
    seen = []
    cand = _entry("", "Attention Is All You Need")

    def fake_resolve(*, title="", doi="", arxiv_id=""):
        seen.append((title, doi, arxiv_id))
        return {"ok": True, "entries": [cand], "source": "s2"}

    monkeypatch.setattr(dv, "resolve_identifier", fake_resolve)
    long_title = "Attention " + "x" * 80
    events = _stream_post(client, "/api/discover/search",
                          {"title": long_title, "doi": "10.1/ignored"})
    assert seen == [(long_title, "10.1/ignored", "")]
    assert events[0][1] == {"stage": "resolve",
                            "note": f"精确解析：{long_title[:60]}"}
    assert events[1][1] == {"query": long_title, "entries": [cand], "source": "s2"}
    assert events[2][1] == {"entries": 1, "note": "精确解析完成"}
    assert [k for k, _ in events] == ["status", "discover_results", "final", "done"]


def test_discover_search_stream_exact_identifier_not_found_emits_error(client, monkeypatch):
    """精确解析未命中：error 事件带 not_found，不发 discover_results/final，仍发 done。"""
    monkeypatch.setattr(dv, "resolve_identifier",
                        lambda **kw: {"ok": False, "error": "not_found"})
    events = _stream_post(client, "/api/discover/search", {"doi": "10.1/missing"})
    assert [k for k, _ in events] == ["status", "error", "done"]
    assert events[1][1] == {"message": "未命中：not_found"}


def test_discover_search_stream_worker_cancelled_queue_closed_drops_events(client, monkeypatch):
    """search worker 在队列已关闭（客户端断开）后跑完不抛错、事件不积压。"""
    calls = []
    monkeypatch.setattr(dv, "search_multi", lambda q, s, l: (
        calls.append(q) or {"entries": [], "per_source": {}}))
    captured = {}
    real_new_queue = dr.sse_mod.new_queue

    def fake_new_queue():
        q = real_new_queue()
        captured["q"] = q
        return q

    monkeypatch.setattr(dr.sse_mod, "new_queue", fake_new_queue)
    monkeypatch.setattr(dr.sse_mod, "spawn",
                        lambda target, args=(), kwargs=None: captured.update(worker=target))
    resp = dr.discover_search(dr.MultiSearchBody(query="q"))
    assert resp.media_type == "text/event-stream"
    q = captured["q"]
    q.close()
    captured["worker"]()
    assert q.closed is True and q.empty()
    assert calls == ["q"]


# ---------- /api/discover/download ----------

def test_discover_download_arxiv_success_then_parse(client, monkeypatch):
    """合法 arXiv id 下载：空白裁剪后传工具，成功返回 paper_id/job_id/parse 数据。"""
    calls = []

    def fake_tool(agent, tool, ctx, **kw):
        calls.append((tool, kw))
        if tool == "paper_download":
            return {"ok": True, "data": {"paper_id": "p1", "job_id": "j1"}}
        return {"ok": True, "data": {"status": "done", "message": ""}}

    monkeypatch.setattr(dr, "call_tool", fake_tool)
    r = client.post("/api/discover/download", json={"arxiv_id": " 1706.03762v7 "})
    assert r.status_code == 200
    assert r.json() == {"paper_id": "p1", "job_id": "j1",
                        "parse": {"status": "done", "message": ""}}
    assert calls == [
        ("paper_download", {"step_id": "discover-download",
                            "arxiv_id": "1706.03762v7", "pdf_url": ""}),
        ("pdf_parse", {"step_id": "discover-parse", "paper_id": "p1", "wait_s": 180}),
    ]


def test_discover_download_old_style_arxiv_id_is_accepted_after_validation(client, monkeypatch):
    """旧式分类/编号（cs.CL/0001001v2）通过白名单校验并传入下载工具。"""
    seen = {}

    def fake_tool(agent, tool, ctx, **kw):
        if tool == "paper_download":
            seen.update(kw)
            return {"ok": True, "data": {"paper_id": "p_old", "dedup": "exact_file",
                                         "existing_title": "Old"}}
        raise AssertionError("exact_file 不应触发解析")

    monkeypatch.setattr(dr, "call_tool", fake_tool)
    r = client.post("/api/discover/download", json={"arxiv_id": "cs.CL/0001001v2"})
    assert r.status_code == 200
    assert seen["arxiv_id"] == "cs.CL/0001001v2"
    assert r.json() == {"paper_id": "p_old", "dedup": "exact_file",
                        "existing_title": "Old", "job_id": None}


def test_discover_download_pdf_url_guard_called_only_when_arxiv_absent(client, monkeypatch):
    """pdf_url 单独使用必须先过 SSRF 护栏并裁剪空白；与 arxiv_id 同传时不走 URL 护栏。"""
    guard_seen = []
    tool_seen = []

    def fake_tool(agent, tool, ctx, **kw):
        tool_seen.append((tool, kw))
        if tool == "paper_download":
            return {"ok": True, "data": {"paper_id": "p_pdf", "dedup": "exact_file"}}
        raise AssertionError("不应触发解析")

    monkeypatch.setattr(dr, "ensure_public_http_url",
                        lambda url: guard_seen.append(url))
    monkeypatch.setattr(dr, "call_tool", fake_tool)
    r = client.post("/api/discover/download",
                    json={"pdf_url": " https://example.org/paper.pdf "})
    assert r.status_code == 200
    assert guard_seen == ["https://example.org/paper.pdf"]
    assert tool_seen[-1][1]["pdf_url"] == "https://example.org/paper.pdf"
    assert tool_seen[-1][1]["arxiv_id"] == ""
    # 同时给 arxiv_id 与 pdf_url：以 arXiv 为主，跳过 URL 护栏
    r2 = client.post("/api/discover/download", json={
        "arxiv_id": "1706.03762", "pdf_url": "https://example.org/paper.pdf"})
    assert r2.status_code == 200
    assert guard_seen == ["https://example.org/paper.pdf"], "传了 arxiv_id 不重复校验 URL"
    assert tool_seen[-1][1]["arxiv_id"] == "1706.03762"
    assert tool_seen[-1][1]["pdf_url"] == "https://example.org/paper.pdf"


def test_discover_download_rejects_illegal_arxiv_and_ssrf_guard_error(client, monkeypatch):
    """非法 arXiv 形态 400、护栏拒绝 400（均不触发下载工具）。"""
    called = []
    monkeypatch.setattr(dr, "call_tool", lambda *a, **k: called.append(a))
    for bad in ("../evil; rm", "1706.037", "1706.037612", "1706.03762v",
                "1706.03762 extra", "cs.CL/00010"):
        r = client.post("/api/discover/download", json={"arxiv_id": bad})
        assert r.status_code == 400 and "格式不合法" in r.json()["detail"], bad
    monkeypatch.setattr(dr, "ensure_public_http_url",
                        lambda url: (_ for _ in ()).throw(ValueError("不允许访问内网")))
    r2 = client.post("/api/discover/download",
                     json={"pdf_url": "http://127.0.0.1/x.pdf"})
    assert r2.status_code == 400
    assert "pdf_url 不可用：不允许访问内网" in r2.json()["detail"]
    assert called == []


def test_discover_download_remote_failure_returns_502(client, monkeypatch):
    """下载工具 ok=False → 502 带远端错误信息，不进入解析。"""
    tools = []

    def fake_tool(agent, tool, ctx, **kw):
        tools.append(tool)
        return {"ok": False, "error": "remote 404"}

    monkeypatch.setattr(dr, "call_tool", fake_tool)
    r = client.post("/api/discover/download", json={"arxiv_id": "1706.03762"})
    assert r.status_code == 502
    assert r.json()["detail"] == "下载失败：remote 404"
    assert tools == ["paper_download"]


# ---------- /api/sandbox/figure/{name} 与 /api/discover/repro ----------

def test_sandbox_figure_serves_existing_png(client, monkeypatch, tmp_path):
    """合法 12 位小写 hex 文件名且文件存在 → 200 image/png 原样返回。"""
    monkeypatch.setattr(dr, "DATA_DIR", tmp_path)
    sandbox = tmp_path / "figures" / "sandbox"
    sandbox.mkdir(parents=True)
    png = b"\x89PNG\r\n\x1a\nfake-figure"
    (sandbox / "0123456789ab.png").write_bytes(png)
    r = client.get("/api/sandbox/figure/0123456789ab.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content == png


def test_sandbox_figure_missing_wellformed_404_and_invalid_names_400(client, monkeypatch,
                                                                    tmp_path):
    """白名单通过但文件不存在 → 404；大写 hex/长度错/扩展名错/穿越 → 400。"""
    monkeypatch.setattr(dr, "DATA_DIR", tmp_path)
    assert client.get("/api/sandbox/figure/abcdef123456.png").status_code == 404
    for bad in ("ABCDEF123456.png", "abcdef12345.png", "abcdef1234567.png",
                "abcdef123456.jpg", "zzzzzzzzzzzz.png"):
        r = client.get(f"/api/sandbox/figure/{bad}")
        assert r.status_code == 400
        assert r.json()["detail"] == "非法文件名", bad
    # 穿越路径经 URL 规范化后可能先被路由掉，统一不允许 200
    traversal = client.get("/api/sandbox/figure/..%2fabcdef123456.png")
    assert traversal.status_code in (400, 404)


def test_discover_repro_delegates_to_github_repro(client, monkeypatch):
    """GET /api/discover/repro 透传 title 到 github_repro 工具并原样返回。"""
    from app.agents import tools as tools_mod
    seen = []

    def fake_repro(title):
        seen.append(title)
        return {"ok": True, "query": title, "repos": [], "source": "cache_offline"}

    monkeypatch.setattr(tools_mod, "_github_repro", fake_repro)
    r = client.get("/api/discover/repro", params={"title": "Gap Model"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "query": "Gap Model", "repos": [],
                        "source": "cache_offline"}
    assert seen == ["Gap Model"]
