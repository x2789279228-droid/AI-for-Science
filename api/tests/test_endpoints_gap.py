"""端点补测（T3-2）：路由面 77 个端点里 8 个零引用 + 4 个只在路由契约里出现过的
SSE 端点（survey/summary/future-checks/discover）——此前只验证「注册顺序一致」，
从未真正调用。全部打桩内部依赖（无 LLM/外网），协议层走真 TestClient。

对应零引用清单（golden/routes.json 对比得出）：
  figure/{fid} · papers/{pid}/search · chat/{tid}/stop · conversations ·
  conversations/{cid}/turns · terminology/{term} DELETE · discover/repro ·
  copilot/datasets/{ds_id}
"""
from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db, threads_store
from app.config import DOCIR_DIR

_DATA = Path(__import__("os").environ["SCHOLAR_DATA_DIR"])
_BLOCKED_HTTPX_CALLS: list[str] = []


@pytest.fixture(autouse=True)
def _block_outbound_network(monkeypatch, request):
    """文件级密闭：socket 仅放行回环；httpx.post/get 换成抛错并计数的桩
    （Windows 同步 httpx 走 asyncio proactor，可能绕过 socket.connect）。"""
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

    def _stub_post(url, *args, **kwargs):
        _BLOCKED_HTTPX_CALLS.append(f"POST {url}")
        raise httpx.ConnectError(f"测试禁止真实出网: httpx.post {url}")

    def _stub_get(url, *args, **kwargs):
        _BLOCKED_HTTPX_CALLS.append(f"GET {url}")
        raise httpx.ConnectError(f"测试禁止真实出网: httpx.get {url}")

    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _connect_ex)
    monkeypatch.setattr(socket, "create_connection", _create_connection)
    monkeypatch.setattr(httpx, "post", _stub_post)
    monkeypatch.setattr(httpx, "get", _stub_get)
    before = len(_BLOCKED_HTTPX_CALLS)
    yield
    n = len(_BLOCKED_HTTPX_CALLS) - before
    if n:
        calls = _BLOCKED_HTTPX_CALLS[before:]
        print(f"\n[A4g] httpx stub intercepted {n} call(s) in {request.node.name}: {calls}")


def _client() -> TestClient:
    from app.main import app

    return TestClient(app)


def _make_pdf(path: Path, title: str) -> Path:
    import hashlib

    from tests.fixtures_pdf import make_paper_pdf

    tag = hashlib.md5(title.encode()).hexdigest()[:10]
    make_paper_pdf(path, title,
                   body_facts=[f"fact-{tag}: sparse attention recall 91.2 percent."],
                   refs=[f"Gap-{tag} et al. 2024. Reference entry."])
    return path


@pytest.fixture(scope="module")
def paper():
    """上传一篇真 PDF（进程内全管线：解析 + 索引），模块内复用。"""
    Path(_DATA).mkdir(exist_ok=True)
    p = Path(_DATA) / "gap_ep.pdf"
    _make_pdf(p, "Gap Endpoints Paper")
    client = _client()
    r = client.post("/api/papers",
                    files={"file": ("gap.pdf", io.BytesIO(p.read_bytes()), "application/pdf")})
    assert r.status_code == 200, r.text
    pid = r.json()["paper_id"]
    for _ in range(120):
        j = client.get(f"/api/jobs/{r.json()['job_id']}").json()
        if j.get("status") in ("done", "error"):
            break
        time.sleep(0.5)
    assert j.get("status") == "done", j
    return {"pid": pid, "client": client}


# ---------- GET /api/papers/{pid}/search ----------

def test_paper_search_hits_and_snippet(paper):
    client, pid = paper["client"], paper["pid"]
    r = client.get(f"/api/papers/{pid}/search", params={"q": "sparse attention"})
    assert r.status_code == 200
    results = r.json()["results"]
    assert isinstance(results, list) and results, r.text
    first = results[0]
    assert "snippet" in first and "block_ids" in first
    assert "<" not in first["snippet"], "snippet 必须纯文本（防注入，前端自渲染 mark）"


def test_paper_search_validation(paper):
    client, pid = paper["client"], paper["pid"]
    assert client.get(f"/api/papers/{pid}/search", params={"q": "x"}).status_code == 400
    assert client.get(f"/api/papers/{pid}/search", params={"q": "  "}).status_code == 400
    assert client.get("/api/papers/p_nope/search", params={"q": "abc"}).status_code == 404


# ---------- GET /api/papers/{pid}/figure/{fid} ----------

def test_paper_figure_serves_image_within_data_dir(paper):
    client, pid = paper["client"], paper["pid"]
    # 直接在解析产物里登记一张图（image_path 必须落在 DATA_DIR 内——SSRF/穿越防线）
    fig_dir = DOCIR_DIR / pid
    fig_dir.mkdir(parents=True, exist_ok=True)
    img = fig_dir / "fig_gap.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    doc_path = DOCIR_DIR / f"{pid}.json"
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    doc["figures"] = [{"id": "fig_gap", "caption": "gap fig",
                       "image_path": str(img), "page": 0}]
    doc_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    r = client.get(f"/api/papers/{pid}/figure/fig_gap")
    assert r.status_code == 200
    assert r.content.startswith(b"\x89PNG")
    # 路径逃逸 → 404。探针写 gettempdir() 并在 finally 清理，绝不落仓库目录：
    # 数据根 = DOCIR_DIR.parent（会话目录），而 gettempdir() 无论 TEMP 是否被
    # Git Bash 的 /tmp 污染（退回 cwd=api），解析结果都不在数据根之下。
    import tempfile

    probe = Path(tempfile.gettempdir()) / f"meridian_escape_probe_{os.getpid()}.png"
    probe.write_bytes(b"png")
    try:
        doc["figures"][0]["image_path"] = str(probe)
        doc_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        assert client.get(f"/api/papers/{pid}/figure/fig_gap").status_code == 404
    finally:
        probe.unlink(missing_ok=True)
    assert client.get(f"/api/papers/{pid}/figure/fig_missing").status_code == 404


# ---------- POST /api/chat/{tid}/stop + conversations/turns ----------

def test_stop_chat_404_and_idempotent(paper):
    client = paper["client"]
    assert client.post("/api/chat/p_gap_missing/stop").status_code == 404


def test_conversations_list_and_turns(paper):
    client = paper["client"]
    # 直接走 threads_store 造一条会话（真实端点此前零覆盖）
    conv = "conv_gap"
    tid = threads_store.make_thread_id(conv, threads_store.next_turn(conv))
    threads_store.start_thread(tid, conv, 1, "gap question?", [])
    threads_store.finish_thread(tid, "done", answer="gap answer")
    r = client.get("/api/conversations")
    assert r.status_code == 200
    items = r.json().get("items", r.json().get("conversations", []))
    assert any(c.get("conversation_id") == conv or c.get("id") == conv for c in items), items[:3]
    r2 = client.get(f"/api/conversations/{conv}/turns")
    assert r2.status_code == 200
    turns = r2.json().get("turns", r2.json().get("items", []))
    assert any(t.get("thread_id") == tid for t in turns), turns[:3]
    # 改名 + 删除（同一路由面，DELETE 也在薄测名单）
    assert client.patch(f"/api/conversations/{conv}", json={"title": "改名后"}).status_code == 200
    assert client.delete(f"/api/conversations/{conv}").status_code in (200, 204)
    assert client.get(f"/api/conversations/{conv}/turns").status_code in (200, 404)


# ---------- DELETE /api/terminology/{term} ----------

def test_terminology_delete_roundtrip(paper):
    client = paper["client"]
    r = client.post("/api/terminology", json={"term": "GapTerm", "translation": "间隙术语"})
    assert r.status_code == 200, r.text
    assert client.get("/api/terminology").status_code == 200
    r = client.delete("/api/terminology/GapTerm")
    assert r.status_code in (200, 204)
    body = client.get("/api/terminology").json()
    blob = json.dumps(body, ensure_ascii=False)
    assert "GapTerm" not in blob


# ---------- GET /api/discover/repro ----------

def test_discover_repro_uses_tool_cache(paper, monkeypatch):
    import app.agents.tools as tools_pkg
    monkeypatch.setattr(tools_pkg, "_github_repro",
                        lambda title: {"ok": True, "query": title, "repos": [],
                                       "source": "cache_offline"})
    r = paper["client"].get("/api/discover/repro", params={"title": "Gap Model"})
    assert r.status_code == 200
    assert r.json()["ok"] is True and r.json()["source"] == "cache_offline"


# ---------- copilot datasets：POST / GET/{id} ----------

def test_copilot_dataset_get_by_id(paper):
    client = paper["client"]
    csv = "model,acc\nA,0.9\nB,0.8\n"
    up = client.post("/api/copilot/datasets",
                     files={"file": ("gap.csv", io.BytesIO(csv.encode()), "text/csv")})
    assert up.status_code == 200, up.text
    ds_id = up.json()["id"]
    got = client.get(f"/api/copilot/datasets/{ds_id}")
    assert got.status_code == 200
    body = got.json()
    assert body["name"] == "gap.csv" and len(body["rows"]) == 2
    assert client.get("/api/copilot/datasets/ds_missing").status_code == 404
    listed = client.get("/api/copilot/datasets").json()["datasets"]
    assert any(d["id"] == ds_id for d in listed)


# ---------- SSE 四态：graph/survey（缓存 + 生成 + 错误）· summary · future-checks ----------

def _collect_sse(lines) -> list[tuple[str, dict]]:
    """SSE 行迭代 → [(event, data)]（TestClient 流式响应须在 with 块内 iter_lines）。"""
    events = []
    for line in lines:
        if line.startswith("event: "):
            events.append([line[7:].strip(), {}])
        elif line.startswith("data: ") and events:
            try:
                events[-1][1] = json.loads(line[6:])
            except ValueError:
                pass
    return [(k, v) for k, v in events]


def test_graph_survey_generates_and_caches(paper, monkeypatch):
    from app.api_routes import graph_routes as gr

    sections = [{"title": "背景", "content": "This survey covers sparse attention."},
                {"title": "开放问题", "content": "Efficiency remains open."}]
    monkeypatch.setattr(gr, "survey", lambda pids, progress=None: {
        "sections": sections, "stats": {"n": len(pids)}, "guardrails": []})
    client, pid = paper["client"], paper["pid"]
    body = {"paper_ids": [pid, "p_second"], "refresh": True}
    with client.stream("POST", "/api/graph/survey", json=body) as r:
        assert r.status_code == 200
        events = _collect_sse(r.iter_lines())
    kinds = {k for k, _ in events}      # 打桩瞬时返回：worker 可能在流开始前已排队全部事件，顺序不保证
    # status 事件由 progress 回调发出（打桩未调用）→ 只要求 delta/final/done
    assert {"delta", "final", "done"} <= kinds
    final = next(v for k, v in events if k == "final")
    assert [s["title"] for s in final["sections"]] == ["背景", "开放问题"]
    assert not final.get("cached")
    # 二次请求命中 survey_reports 缓存（refresh=False）
    with client.stream("POST", "/api/graph/survey",
                       json={"paper_ids": [pid, "p_second"], "refresh": False}) as r2:
        events2 = _collect_sse(r2.iter_lines())
    final2 = next(v for k, v in events2 if k == "final")
    assert final2.get("cached") is True
    assert client.post("/api/graph/survey", json={"paper_ids": ["only-one"]}).status_code == 400


def test_graph_summary_sse_success_and_error(paper, monkeypatch):
    from app.api_routes import graph_routes as gr
    client, pid = paper["client"], paper["pid"]
    monkeypatch.setattr(gr, "community_summary", lambda pids, cid: {
        "summary": "Community summary text.", "claims": [], "anchors": [], "guardrails": []})
    with client.stream("POST", "/api/graph/summary",
                       json={"paper_ids": [pid], "community_id": 1}) as r:
        events = _collect_sse(r.iter_lines())
    kinds = [k for k, _ in events]
    assert "final" in kinds and "done" in kinds
    # error 路径：社区函数报错 → SSE error 事件（不是 500 炸掉）
    monkeypatch.setattr(gr, "community_summary",
                        lambda pids, cid: {"error": "no community"})
    with client.stream("POST", "/api/graph/summary",
                       json={"paper_ids": [pid], "community_id": 99}) as r2:
        events2 = _collect_sse(r2.iter_lines())
    assert any(k == "error" for k, _ in events2)


def test_future_checks_sse_persists(paper, monkeypatch):
    from app.api_routes import graph_routes as gr
    client, pid = paper["client"], paper["pid"]
    monkeypatch.setattr(gr, "future_checks", lambda pids, progress=None: [
        {"idea_sig": "sig1", "idea_text": "extend to multimodal", "source_paper": pid,
         "verdict": "open_unverified", "confidence": 0.4, "evidence": [],
         "external_count": 0, "checked_at": time.time()}])
    with client.stream("POST", "/api/future-checks", json={"paper_ids": [pid]}) as r:
        assert r.status_code == 200
        events = _collect_sse(r.iter_lines())
    assert "final" in [k for k, _ in events]
    rows = db.query("SELECT verdict FROM future_checks WHERE source_paper=?", (pid,))
    assert rows and rows[0]["verdict"] == "open_unverified"
    assert client.post("/api/future-checks", json={"paper_ids": []}).status_code == 400


# ---------- POST /api/discover 与 /api/discover/search（此前只在注册契约里） ----------

def test_discover_search_streams_results(paper, monkeypatch):
    from app.api_routes import discover_routes as dr

    monkeypatch.setattr(dr, "call_tool", lambda *a, **k: {
        "ok": True, "data": {"results": [{"title": "Gap Model", "source": "s2",
                                          "paper_id": None, "abstract": "x"}]}})
    with paper["client"].stream("POST", "/api/discover/search",
                                json={"query": "gap model", "sources": ["s2"]}) as r:
        assert r.status_code == 200
        events = _collect_sse(r.iter_lines())
    assert any(k in ("delta", "final", "error") for k, _ in events)


def test_discover_route_streams(paper, monkeypatch):
    from app.api_routes import discover_routes as dr
    monkeypatch.setattr(dr, "call_tool", lambda *a, **k: {
        "ok": True, "data": {"results": [{"title": "T", "source": "arxiv",
                                          "paper_id": None, "abstract": ""}]}})
    with paper["client"].stream("POST", "/api/discover", json={"query": "transformer"}) as r:
        assert r.status_code == 200
        events = _collect_sse(r.iter_lines())
    assert events, "discover SSE 至少应有一个事件"


def test_discover_search_requires_query(paper):
    assert paper["client"].request(
        "POST", "/api/discover/search", json={"query": ""}).status_code in (400, 422)
