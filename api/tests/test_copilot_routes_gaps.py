"""Copilot 路由补测（A4）：写作框架/计划/草稿/续跑 SSE、草稿读回（含坏 JSON 回落）、
_steps_for、CSV 上传（合法/非法/超限/截断）、拓扑图四格式与错误映射、中→英翻译
（文本/论文块/校验/LLM 失败）。LLM/翻译/渲染/工具均在边界打桩，全程离线。"""
from __future__ import annotations

import json
import threading
import time

import pytest

from app import db
from app.api_routes import copilot_routes as cr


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

    monkeypatch.setattr(cr.sse_mod, "spawn", _run_sync)
    yield
    leaked = [t for t in set(threading.enumerate()) - before
              if t.is_alive() and not _is_anyio_worker(t)]
    assert not leaked, f"测试结束后仍有新增存活线程: {[(t.name, t.ident) for t in leaked]}"


@pytest.fixture()
def fresh_db(monkeypatch, tmp_path):
    """每个用例独立 SQLite 文件（tmp_path，避免堆仓库目录）；结束后复位线程本地连接。"""
    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "a4_copilot.db"))
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def _parse_events(text: str) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    for block in text.split("\n\n"):
        ev = ""
        data = ""
        for line in block.splitlines():
            if line.startswith("event: "):
                ev = line[7:].strip()
            elif line.startswith("data: "):
                data = line[6:]
        if ev:
            try:
                out.append((ev, json.loads(data) if data else {}))
            except ValueError:
                out.append((ev, {}))
    return out


EV1 = {"chunk_id": "c1", "text": "evidence one", "page": 0, "paper_id": "p1"}
EV2 = {"chunk_id": "c2", "text": "evidence two", "page": 1, "paper_id": "p1"}


def _plan_payload(idea: str = "测试 idea", target_words=None) -> dict:
    return {
        "idea": idea,
        "perspectives": ["视角一"],
        "sections": [
            {"title": "Introduction", "questions": ["q1", "q2"],
             "evidence": [EV1, EV2], "evidence_count": 2},
            {"title": "Method", "questions": ["q3"],
             "evidence": [EV1], "evidence_count": 1},
        ],
        "guardrails": [],
        "target_words": target_words,
    }


def _draft_out(prompt_version: str = "pv-v6") -> dict:
    intro_claims = [{"text": "intro claim", "status": "supported"}]
    method_claims = [{"text": "method claim", "status": "supported"}]
    intro_cov = {"claims_n": 1, "supported_n": 1, "unsupported_n": 0}
    method_cov = {"claims_n": 1, "supported_n": 1, "unsupported_n": 0}
    sections = [
        {"title": "Introduction", "content": "Intro content [E1]. [R1]",
         "cited_refs": [1], "evidence_count": 2, "status": "done",
         "claims": intro_claims, "coverage": intro_cov},
        {"title": "Method", "content": "Method content [E1]. [R1]",
         "cited_refs": [1], "evidence_count": 1, "status": "done",
         "claims": method_claims, "coverage": method_cov},
        {"title": "References", "content": "[R1] Fake Ref 1 (2024)",
         "cited_refs": [1], "deterministic": True},
    ]
    return {
        "sections": sections,
        "references": {"used": [{"ref_id": 1, "title": "Fake Ref 1", "year": 2024}],
                       "unused_count": 0, "whitelist_size": 1},
        "claims_by_section": {"Introduction": intro_claims, "Method": method_claims},
        "coverage": {"Introduction": intro_cov, "Method": method_cov},
        "guardrails": [],
        "prompt_version": prompt_version,
        "content_md": "# 测试 idea\n\n## Introduction\n\nIntro content [E1]. [R1]",
        "outline": {"idea": "测试 idea", "sections": ["Introduction", "Method"],
                    "papers": 1, "whitelist_size": 1, "refs_used": 1},
    }


def _seed_draft(draft_id: str, *, status: str = "planned", steps: list | None = None,
                sections: list | None = None, outline: dict | None = None,
                claims: dict | None = None, idea: str = "测试 idea") -> None:
    with db.tx() as c:
        c.execute("INSERT INTO writing_drafts(id,idea,paper_ids,outline,sections,"
                  "references_json,guardrails,status,steps,topic,claims_json,"
                  "coverage_json,prompt_version,model,created_at,updated_at)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (draft_id, idea, json.dumps(["p1"]),
                   json.dumps(outline if outline is not None else {}),
                   json.dumps(sections or []), "[]", "[]", status,
                   json.dumps(steps or []), idea[:120], json.dumps(claims or {}),
                   "{}", "", "", time.time(), time.time()))


# ---------- POST /api/copilot/writing（旧版框架 SSE） ----------

def test_writing_stream_success_emits_status_final_done_and_persists(
        fresh_db, client, monkeypatch):
    """写作框架成功：分节 progress → status，终态 final 落库 writing_drafts，末尾 done。"""
    calls = []
    out = {"outline": {"idea": "研究框架", "sections": ["Introduction", "Method"]},
           "sections": [{"title": "Introduction", "content": "x"},
                        {"title": "Method", "content": "y"}],
           "references": {"used": [], "unused_count": 0, "whitelist_size": 0},
           "guardrails": ["g1"]}

    def fake_framework(idea, paper_ids, *, sections=None, progress=None):
        calls.append((idea, paper_ids, sections))
        progress("Introduction")
        progress("Method")
        return out

    monkeypatch.setattr(cr.copilot_agent, "writing_framework", fake_framework)
    r = client.post("/api/copilot/writing", json={
        "idea": " 研究框架 ", "paper_ids": ["p1"], "sections": ["Introduction", "Method"]})
    assert r.status_code == 200
    events = _parse_events(r.text)
    assert [k for k, _ in events] == ["status", "status", "final", "done"]
    assert events[0][1] == {"stage": "section", "note": "起草：Introduction"}
    assert events[1][1] == {"stage": "section", "note": "起草：Method"}
    assert events[2][1] == out and events[3][1] == {}
    assert calls == [("研究框架", ["p1"], ["Introduction", "Method"])]
    rows = db.query("SELECT * FROM writing_drafts")
    assert len(rows) == 1
    row = rows[0]
    assert row["idea"] == " 研究框架 ", "落库保留提交原文（模型入参用 strip 后值）"
    assert json.loads(row["paper_ids"]) == ["p1"]
    assert json.loads(row["outline"]) == out["outline"]
    assert json.loads(row["sections"]) == out["sections"]
    assert json.loads(row["references_json"]) == out["references"]
    assert json.loads(row["guardrails"]) == ["g1"]
    assert row["created_at"] > 0


def test_writing_stream_framework_error_emits_error_and_done(fresh_db, client, monkeypatch):
    """写作框架返回 error（如白名单为空）→ error 事件 + done，不落库、不伪装 final。"""
    monkeypatch.setattr(cr.copilot_agent, "writing_framework",
                        lambda *a, **k: {"error": "whitelist_empty:无参考文献"})
    r = client.post("/api/copilot/writing", json={"idea": "研究", "paper_ids": ["p1"]})
    assert r.status_code == 200
    assert _parse_events(r.text) == [
        ("error", {"message": "whitelist_empty:无参考文献"}), ("done", {})]
    assert db.query("SELECT id FROM writing_drafts") == []


def test_writing_stream_exception_emits_error_with_type(fresh_db, client, monkeypatch):
    """写作框架抛异常 → error 事件带异常类型与消息，finally 仍发 done，不落库。"""

    def boom(*a, **k):
        raise RuntimeError("llm down")

    monkeypatch.setattr(cr.copilot_agent, "writing_framework", boom)
    r = client.post("/api/copilot/writing", json={"idea": "研究", "paper_ids": ["p1"]})
    assert r.status_code == 200
    assert _parse_events(r.text) == [
        ("error", {"message": "RuntimeError: llm down"}), ("done", {})]
    assert db.query("SELECT id FROM writing_drafts") == []


# ---------- /writing/plan 与 GET /writing/{id} ----------

def test_writing_plan_rejects_empty_idea_and_paper_ids(fresh_db, client, monkeypatch):
    """计划端点：idea 空白 / paper_ids 为空 → 400，不调用规划器。"""
    called = []
    monkeypatch.setattr(cr.copilot_agent, "writing_plan",
                        lambda *a, **k: called.append(1) or {})
    r1 = client.post("/api/copilot/writing/plan",
                     json={"idea": "   ", "paper_ids": ["p1"]})
    assert r1.status_code == 400 and "idea 为空" in r1.json()["detail"]
    r2 = client.post("/api/copilot/writing/plan", json={"idea": "x", "paper_ids": []})
    assert r2.status_code == 400 and "paper_ids 为空" in r2.json()["detail"]
    assert called == []


def test_plan_route_persists_planned_draft_and_get_roundtrips(
        fresh_db, client, monkeypatch):
    """计划落库 status=planned（steps 含 questions/evidence）；GET 读回解析后的全部字段。"""
    captured = {}

    def fake_plan(idea, paper_ids, *, sections=None, target_words=None):
        captured.update(idea=idea, paper_ids=paper_ids, sections=sections,
                        target_words=target_words)
        return _plan_payload(idea=idea, target_words=target_words)

    monkeypatch.setattr(cr.copilot_agent, "writing_plan", fake_plan)
    r = client.post("/api/copilot/writing/plan", json={
        "idea": "研究计划", "paper_ids": ["p1"],
        "sections": ["Introduction", "Method"], "target_words": 600})
    assert r.status_code == 200
    body = r.json()
    assert body["draft_id"].startswith("wd_") and body["status"] == "planned"
    assert captured == {"idea": "研究计划", "paper_ids": ["p1"],
                        "sections": ["Introduction", "Method"], "target_words": 600}
    assert body["sections"] == _plan_payload()["sections"]
    assert body["perspectives"] == ["视角一"]
    draft_id = body["draft_id"]
    g = client.get(f"/api/copilot/writing/{draft_id}")
    assert g.status_code == 200
    d = g.json()
    assert d["id"] == draft_id and d["idea"] == "研究计划"
    assert d["status"] == "planned" and d["topic"] == "研究计划"
    assert d["prompt_version"] == "" and d["model"] == ""
    assert d["created_at"] > 0 and d["updated_at"] > 0
    assert d["outline"] == {"idea": "研究计划", "sections": ["Introduction", "Method"],
                            "perspectives": ["视角一"], "target_words": 600}
    assert d["plan_sections"] == _plan_payload()["sections"]
    assert d["guardrails"] == []
    assert d["steps"] == [
        {"title": "Introduction", "status": "pending", "questions": ["q1", "q2"],
         "evidence": [EV1, EV2]},
        {"title": "Method", "status": "pending", "questions": ["q3"],
         "evidence": [EV1]},
    ]
    assert d["claims_by_section"] == {} and d["coverage"] == {}


def test_get_writing_draft_missing_404_and_corrupt_json_fallbacks(fresh_db, client):
    """草稿不存在 404；库内 JSON 列损坏时读回回落为空列表而非 500。"""
    r = client.get("/api/copilot/writing/wd_missing")
    assert r.status_code == 404 and "draft 不存在：wd_missing" in r.json()["detail"]
    with db.tx() as c:
        c.execute("INSERT INTO writing_drafts(id,idea,paper_ids,outline,sections,"
                  "references_json,guardrails,status,steps,topic,claims_json,"
                  "coverage_json,prompt_version,model,created_at,updated_at)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  ("wd_bad", "坏数据", "[]", "{bad", "notjson", "[]", "[]",
                   "partial", "{bad", "坏数据", "{bad", "{bad", "", "", 1.0, 2.0))
    g = client.get("/api/copilot/writing/wd_bad")
    assert g.status_code == 200
    d = g.json()
    for key in ("outline", "plan_sections", "guardrails", "steps",
                "claims_by_section", "coverage"):
        assert d[key] == [], key
    assert d["status"] == "partial" and d["created_at"] == 1.0
    assert d["updated_at"] == 2.0


# ---------- _steps_for ----------

def test_steps_for_keeps_pending_plan_and_marks_done_with_extra_drafted():
    """有 steps_plan：保留全部计划节（含 pending），已起草节置 done，新增节追加；References 剔除。"""
    sections = [
        {"title": "Introduction", "status": "done"},
        {"title": "Method", "status": "llm_off"},
        {"title": "Discussion", "status": "done"},
        {"title": "References", "status": "done"},
    ]
    steps_plan = [
        {"title": "Introduction", "questions": ["q1"], "evidence": [{"chunk_id": "c1"}]},
        {"title": "Method", "questions": ["q2"]},
        {"title": "Results", "questions": ["q3"], "evidence": [{"chunk_id": "c3"}]},
    ]
    got = cr._steps_for(sections, steps_plan)
    assert got == [
        {"title": "Introduction", "status": "done", "questions": ["q1"],
         "evidence": [{"chunk_id": "c1"}]},
        {"title": "Method", "status": "pending", "questions": ["q2"], "evidence": []},
        {"title": "Results", "status": "pending", "questions": ["q3"],
         "evidence": [{"chunk_id": "c3"}]},
        {"title": "Discussion", "status": "done", "questions": [], "evidence": []},
    ]


def test_steps_for_without_plan_derives_from_sections_excluding_references():
    """无 steps_plan：从已起草 sections 派生（缺 status 默认 done），剔除 References。"""
    sections = [
        {"title": "Introduction", "status": "done"},
        {"title": "Method", "status": "llm_off"},
        {"title": "Bare"},
        {"title": "References", "status": "done"},
    ]
    assert cr._steps_for(sections, []) == [
        {"title": "Introduction", "status": "done", "questions": [], "evidence": []},
        {"title": "Method", "status": "llm_off", "questions": [], "evidence": []},
        {"title": "Bare", "status": "done", "questions": [], "evidence": []},
    ]


# ---------- /writing/{id}/draft 与 /resume ----------

def test_draft_and_resume_missing_or_done_status_http_errors(fresh_db, client):
    """草稿不存在 → 404；status=done 时 draft/resume 均 409 且提示当前状态。"""
    assert client.post("/api/copilot/writing/wd_missing/draft").status_code == 404
    assert client.post("/api/copilot/writing/wd_missing/resume").status_code == 404
    _seed_draft("wd_done", status="done")
    r1 = client.post("/api/copilot/writing/wd_done/draft")
    assert r1.status_code == 409 and "状态为 done" in r1.json()["detail"]
    r2 = client.post("/api/copilot/writing/wd_done/resume")
    assert r2.status_code == 409 and "不可续跑" in r2.json()["detail"]


def test_plan_draft_stream_progress_final_and_persisted_done(fresh_db, client, monkeypatch):
    """提纲→起草完整链路：stub 触发 progress/on_section，SSE 出 status/final/done，
    DB 置 done 并保存 sections/claims/coverage/prompt_version/steps。"""
    monkeypatch.setattr(
        cr.copilot_agent, "writing_plan",
        lambda idea, paper_ids, *, sections=None, target_words=None:
        _plan_payload(idea=idea, target_words=target_words))
    plan = client.post("/api/copilot/writing/plan", json={
        "idea": "测试 idea", "paper_ids": ["p1"],
        "sections": ["Introduction", "Method"]}).json()
    draft_id = plan["draft_id"]
    out = _draft_out()
    captured = {}

    def fake_draft(idea, paper_ids, plan_sections, **kw):
        captured["args"] = (idea, paper_ids, plan_sections)
        captured["kw"] = kw
        kw["progress"]("Introduction")
        kw["on_section"]({
            "sections": [out["sections"][0]],
            "claims_by_section": {"Introduction": out["claims_by_section"]["Introduction"]},
            "coverage": {"Introduction": out["coverage"]["Introduction"]},
            "guardrails": [],
        })
        kw["progress"]("Method")
        return out

    monkeypatch.setattr(cr.copilot_agent, "draft_verified_sections", fake_draft)
    r = client.post(f"/api/copilot/writing/{draft_id}/draft")
    assert r.status_code == 200
    events = _parse_events(r.text)
    assert [k for k, _ in events] == ["status", "status", "final", "done"]
    assert [d["note"] for k, d in events if k == "status"] == [
        "起草：Introduction", "起草：Method"]
    assert events[2][1] == out and events[3][1] == {}
    assert captured["args"][0] == "测试 idea" and captured["args"][1] == ["p1"]
    assert captured["args"][2] == [
        {"title": "Introduction", "questions": ["q1", "q2"], "evidence": [EV1, EV2]},
        {"title": "Method", "questions": ["q3"], "evidence": [EV1]},
    ]
    kw = captured["kw"]
    assert kw["done_titles"] == set() and kw["claims_by_section"] == {}
    assert kw["guardrails_all"] == [] and kw["target_words"] is None
    assert kw["draft_id"] == draft_id
    d = client.get(f"/api/copilot/writing/{draft_id}").json()
    assert d["status"] == "done"
    assert d["plan_sections"] == out["sections"]
    assert d["claims_by_section"] == out["claims_by_section"]
    assert d["coverage"] == out["coverage"]
    assert d["prompt_version"] == "pv-v6" and d["guardrails"] == []
    assert d["steps"] == [
        {"title": "Introduction", "status": "done", "questions": ["q1", "q2"],
         "evidence": [EV1, EV2]},
        {"title": "Method", "status": "done", "questions": ["q3"],
         "evidence": [EV1]},
    ]


def test_draft_failure_marks_partial_then_resume_completes(fresh_db, client, monkeypatch):
    """起草中途抛错：已落库节保留、状态 partial、SSE 出 error+done；resume 带上已完成节
    （done_titles/__drafted__）续跑并置 done。"""
    draft_id = "wd_a4_fail"
    _seed_draft(draft_id, steps=[
        {"title": "Introduction", "status": "pending", "questions": ["q1"],
         "evidence": [EV1, EV2]},
        {"title": "Method", "status": "pending", "questions": ["q3"],
         "evidence": [EV1]},
    ])
    out = _draft_out()
    intro_sec = dict(out["sections"][0])

    def failing_draft(idea, paper_ids, plan_sections, **kw):
        kw["progress"]("Introduction")
        kw["on_section"]({
            "sections": [intro_sec],
            "claims_by_section": {"Introduction": out["claims_by_section"]["Introduction"]},
            "coverage": {"Introduction": out["coverage"]["Introduction"]},
            "guardrails": [],
        })
        raise RuntimeError("killed at Method")

    monkeypatch.setattr(cr.copilot_agent, "draft_verified_sections", failing_draft)
    r = client.post(f"/api/copilot/writing/{draft_id}/draft")
    assert r.status_code == 200
    events = _parse_events(r.text)
    assert [k for k, _ in events] == ["status", "error", "done"]
    assert events[1][1] == {"message": "RuntimeError: killed at Method"}
    row = db.query("SELECT status, sections, steps FROM writing_drafts WHERE id=?",
                   (draft_id,))[0]
    assert row["status"] == "partial"
    assert [s["title"] for s in json.loads(row["sections"])] == ["Introduction"]
    steps_mid = json.loads(row["steps"])
    assert [(s["title"], s["status"]) for s in steps_mid] == [
        ("Introduction", "done"), ("Method", "pending")]

    seen = {}

    def resume_draft(idea, paper_ids, plan_sections, **kw):
        seen.update(kw)
        assert kw["done_titles"] == {"Introduction"}
        assert kw["claims_by_section"]["__drafted__"][0]["title"] == "Introduction"
        assert kw["claims_by_section"]["Introduction"] == \
            out["claims_by_section"]["Introduction"]
        kw["progress"]("Method")
        return {**out, "sections": [intro_sec, out["sections"][1], out["sections"][2]]}

    monkeypatch.setattr(cr.copilot_agent, "draft_verified_sections", resume_draft)
    r2 = client.post(f"/api/copilot/writing/{draft_id}/resume")
    assert r2.status_code == 200
    events2 = _parse_events(r2.text)
    assert [k for k, _ in events2] == ["status", "final", "done"]
    assert events2[0][1] == {"stage": "section", "note": "起草：Method"}
    assert events2[1][1]["sections"][0]["content"] == intro_sec["content"]
    assert seen["done_titles"] == {"Introduction"}
    row2 = db.query("SELECT status, sections, steps FROM writing_drafts WHERE id=?",
                    (draft_id,))[0]
    assert row2["status"] == "done"
    assert [s["title"] for s in json.loads(row2["sections"])] == [
        "Introduction", "Method", "References"]
    assert {s["title"]: s["status"] for s in json.loads(row2["steps"])} == {
        "Introduction": "done", "Method": "done"}


def test_draft_worker_tolerates_corrupt_steps_and_outline_json(
        fresh_db, client, monkeypatch):
    """草稿行 steps/outline 是坏 JSON：worker 回退 sections 列、target_words=None，不崩。"""
    draft_id = "wd_corrupt"
    with db.tx() as c:
        c.execute("INSERT INTO writing_drafts(id,idea,paper_ids,outline,sections,"
                  "references_json,guardrails,status,steps,topic,claims_json,"
                  "coverage_json,prompt_version,model,created_at,updated_at)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (draft_id, "坏 JSON", json.dumps(["p1"]), "{bad",
                   json.dumps([{"title": "Introduction", "questions": ["q1"],
                                "evidence": [EV1]}]), "[]", "[]", "planned",
                   "{bad", "坏 JSON", "{}", "{}", "", "", 1.0, 1.0))
    captured = {}

    def fake_draft(idea, paper_ids, plan_sections, **kw):
        captured["plan_sections"] = plan_sections
        captured["target_words"] = kw["target_words"]
        return _draft_out()

    monkeypatch.setattr(cr.copilot_agent, "draft_verified_sections", fake_draft)
    r = client.post(f"/api/copilot/writing/{draft_id}/draft")
    assert r.status_code == 200
    assert any(k == "final" for k, _ in _parse_events(r.text))
    assert [s["title"] for s in captured["plan_sections"]] == ["Introduction"]
    assert captured["target_words"] is None
    row = db.query("SELECT status FROM writing_drafts WHERE id=?", (draft_id,))[0]
    assert row["status"] == "done"


def test_draft_worker_agent_error_out_marks_partial_and_emits_error(
        fresh_db, client, monkeypatch):
    """draft_verified_sections 返回 {error}：状态回 partial 并落 error 事件（不落 final）。"""
    draft_id = "wd_errout"
    _seed_draft(draft_id, steps=[{"title": "Introduction", "status": "pending",
                                  "questions": [], "evidence": [EV1]}])
    monkeypatch.setattr(cr.copilot_agent, "draft_verified_sections",
                        lambda *a, **k: {"error": "whitelist_empty:无"})
    r = client.post(f"/api/copilot/writing/{draft_id}/draft")
    assert r.status_code == 200
    assert _parse_events(r.text) == [
        ("error", {"message": "whitelist_empty:无"}), ("done", {})]
    row = db.query("SELECT status FROM writing_drafts WHERE id=?", (draft_id,))[0]
    assert row["status"] == "partial"


# ---------- POST /api/copilot/datasets ----------

def test_upload_dataset_valid_and_over_100k_truncation_note(fresh_db, client):
    """CSV 上传：合法小文件直接返回；>10 万行截断并附 note、truncated 计数。"""
    r = client.post("/api/copilot/datasets", files={
        "file": ("small.csv", b"model,acc\nA,0.9\nB,0.8\n", "text/csv")})
    assert r.status_code == 200
    body = r.json()
    assert body["row_count"] == 2 and body["truncated"] == 0
    assert "note" not in body
    big = ("x,y\n" + "1,2\n" * 100_005).encode()
    r2 = client.post("/api/copilot/datasets",
                     files={"file": ("big.csv", big, "text/csv")})
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["row_count"] == 100_000 and b2["truncated"] == 5
    assert b2["note"] == "行数超 10 万，已截断保留前 100000 行"


def test_upload_dataset_invalid_csv_returns_400(fresh_db, client):
    """空文件 / 只有表头 → store_dataset ValueError 映射为 400 带原因。"""
    r1 = client.post("/api/copilot/datasets",
                     files={"file": ("empty.csv", b"", "text/csv")})
    assert r1.status_code == 400 and r1.json()["detail"] == "empty_csv"
    r2 = client.post("/api/copilot/datasets",
                     files={"file": ("hdr.csv", b"only_header\n", "text/csv")})
    assert r2.status_code == 400
    assert r2.json()["detail"] == "csv_needs_header_and_one_row"


def test_upload_dataset_over_limit_returns_413(fresh_db, client, monkeypatch):
    """上传超过 _MAX_DATASET（缩小上限验证护栏）→ 413，不进入解析。"""
    monkeypatch.setattr(cr, "_MAX_DATASET", 32)
    r = client.post("/api/copilot/datasets",
                    files={"file": ("big.csv", b"a,b\n" + b"1,2\n" * 100, "text/csv")})
    assert r.status_code == 413 and "5MB" in r.json()["detail"]


# ---------- POST /api/copilot/diagram ----------

def test_diagram_route_passes_stripped_description_and_all_formats(client, monkeypatch):
    """拓扑图各格式（all/mermaid/dot/tikz/matplotlib）原样透传渲染器结果。"""
    seen = []

    def fake_generate(desc, fmt):
        seen.append((desc, fmt))
        return {"spec": {"nodes": [], "edges": []},
                "sources": {"mermaid": f"graph TD %% {fmt}"},
                "matplotlib": {"ok": fmt in ("all", "matplotlib")},
                "validation": {}}

    monkeypatch.setattr(cr.diagram, "generate_diagram", fake_generate)
    formats = ("all", "mermaid", "dot", "tikz", "matplotlib")
    for fmt in formats:
        r = client.post("/api/copilot/diagram", json={
            "description": "  Query -> Retriever  ", "fmt": fmt})
        assert r.status_code == 200
        assert r.json()["sources"]["mermaid"] == f"graph TD %% {fmt}"
    assert seen == [("Query -> Retriever", fmt) for fmt in formats]


def test_diagram_route_maps_errors_and_scrubs_absolute_paths(client, monkeypatch):
    """渲染器异常映射：RuntimeError→503、ValueError→400、其他→502 且脱敏 DATA_DIR/ROOT。"""
    from app.config import DATA_DIR, ROOT
    state = {"exc": RuntimeError("renderer unavailable")}

    def fake_generate(desc, fmt):
        raise state["exc"]

    monkeypatch.setattr(cr.diagram, "generate_diagram", fake_generate)
    r1 = client.post("/api/copilot/diagram", json={"description": "A -> B"})
    assert r1.status_code == 503 and r1.json()["detail"] == "renderer unavailable"
    state["exc"] = ValueError("bad node id")
    r2 = client.post("/api/copilot/diagram", json={"description": "A -> B"})
    assert r2.status_code == 400 and r2.json()["detail"] == "spec 无效：bad node id"
    state["exc"] = TypeError(f"boom at {DATA_DIR}/x and {ROOT}/y")
    r3 = client.post("/api/copilot/diagram", json={"description": "A -> B"})
    assert r3.status_code == 502
    detail = r3.json()["detail"]
    assert "<data>" in detail and "<root>" in detail
    assert str(DATA_DIR) not in detail and str(ROOT) not in detail


# ---------- POST /api/copilot/translate ----------

def test_translate_text_success_and_llm_failure_passthrough(client, monkeypatch):
    """中→英文本翻译：去空白后调 translate_selection(target=en, academic)；
    LLM 失败（ok=False 空译文）原样返回不 500。"""
    seen = []
    monkeypatch.setattr(cr.translate, "detect_lang", lambda text: "zh")
    fail = {"translation": "", "term_hit": None, "ok": False}

    def fake_selection(text, *, target_lang="zh", mode="academic"):
        seen.append((text, target_lang, mode))
        return fail

    monkeypatch.setattr(cr.translate, "translate_selection", fake_selection)
    r = client.post("/api/copilot/translate", json={"text": " 注意力机制 "})
    assert r.status_code == 200 and r.json() == fail
    assert seen == [("注意力机制", "en", "academic")]
    ok = {"translation": "Attention mechanism", "term_hit": None, "ok": True}
    monkeypatch.setattr(cr.translate, "translate_selection", lambda *a, **k: ok)
    r2 = client.post("/api/copilot/translate", json={"text": "注意力机制"})
    assert r2.status_code == 200 and r2.json() == ok


def test_translate_text_validation_400_413_and_language_guard(client, monkeypatch):
    """文本翻译校验：空文本 400、超 2 万字符 413、非中文 400、缺论文 404。"""
    r1 = client.post("/api/copilot/translate", json={"text": "   "})
    assert r1.status_code == 400 and "至少一个" in r1.json()["detail"]
    r2 = client.post("/api/copilot/translate", json={"text": "中" * 20_001})
    assert r2.status_code == 413 and "text 过长" in r2.json()["detail"]
    monkeypatch.setattr(cr.translate, "detect_lang", lambda text: "en")
    r3 = client.post("/api/copilot/translate", json={"text": "This is English."})
    assert r3.status_code == 400 and "不是中文" in r3.json()["detail"]

    def missing(paper_id):
        raise FileNotFoundError(paper_id)

    monkeypatch.setattr(cr.translate, "load_blocks", missing)
    r4 = client.post("/api/copilot/translate",
                     json={"paper_id": "p_no_such", "scope": "full"})
    assert r4.status_code == 404 and "论文未解析或不存在" in r4.json()["detail"]


def test_translate_paper_blocks_abstract_slices_and_progress_collects(client, monkeypatch):
    """论文翻译：abstract 取前 6 块、full 取全部；progress 回调收集译文到 blocks。"""
    monkeypatch.setattr(cr.translate, "load_blocks",
                        lambda pid: {"blocks": [{"id": "b1"}]})
    select_calls = []
    all_ids = ["b1", "b2", "b3", "b4", "b5", "b6", "b7"]

    def fake_select(docir, *, include_extras=False):
        select_calls.append(include_extras)
        return list(all_ids)

    monkeypatch.setattr(cr.translate, "select_block_ids", fake_select)
    seen = {}

    def fake_translate(paper_id, ids, *, lang="zh", mode="academic", progress=None):
        seen.update(paper_id=paper_id, ids=list(ids), lang=lang, mode=mode)
        for n, bid in enumerate(ids, 1):
            progress(n, len(ids), bid, f"EN {bid}", True)
        return {"done": len(ids), "cached": 0, "failed": 0, "format_bad": 0}

    monkeypatch.setattr(cr.translate, "translate_blocks", fake_translate)
    r = client.post("/api/copilot/translate", json={"paper_id": "p1",
                                                    "scope": "abstract"})
    assert r.status_code == 200
    body = r.json()
    assert body["stats"] == {"done": 6, "cached": 0, "failed": 0, "format_bad": 0}
    assert body["blocks"] == {f"b{i}": f"EN b{i}" for i in range(1, 7)}
    assert select_calls == [False]
    assert seen == {"paper_id": "p1", "ids": all_ids[:6], "lang": "en",
                    "mode": "academic"}
    r2 = client.post("/api/copilot/translate", json={"paper_id": "p1",
                                                     "scope": "full"})
    assert r2.status_code == 200
    assert set(r2.json()["blocks"]) == set(all_ids)
    assert seen["ids"] == all_ids


def test_translate_paper_no_translatable_blocks_404(client, monkeypatch):
    """论文无任何可译块 → 404「论文无可译块」（不调 translate_blocks）。"""
    monkeypatch.setattr(cr.translate, "load_blocks", lambda pid: {"blocks": []})
    monkeypatch.setattr(cr.translate, "select_block_ids",
                        lambda docir, include_extras=False: [])
    called = []
    monkeypatch.setattr(cr.translate, "translate_blocks",
                        lambda *a, **k: called.append(1) or {})
    r = client.post("/api/copilot/translate", json={"paper_id": "p1",
                                                    "scope": "full"})
    assert r.status_code == 404 and r.json()["detail"] == "论文无可译块"
    assert called == []
