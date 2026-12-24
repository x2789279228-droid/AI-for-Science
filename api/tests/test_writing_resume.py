"""V6 断点续跑 API 级测试：POST /api/copilot/writing/{id}/resume。

- 已完成节字节不变（SSE final 与库里 steps/status 一致）；
- 只补未完成节（LLM 调用计数：done 节 0 次）；
- 落库更新 claims_json/coverage_json/steps。
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WL = [{"ref_id": i + 1, "title": f"Fake Ref {i}", "year": 2024 - i} for i in range(5)]

HITS = [{"text": f"evidence {i}", "page": i, "section_path": "s",
         "chunk_id": f"c{i}", "paper_id": "p1"} for i in range(1, 4)]


def _seed_draft_with_steps(fresh_db, plan_secs: list[dict],
                           sections: list[dict], claims: dict) -> str:
    from app import db
    draft_id = "wd_test000001"
    with db.tx() as c:
        c.execute("INSERT INTO writing_drafts(id,idea,paper_ids,outline,sections,"
                  "references_json,guardrails,status,steps,topic,claims_json,"
                  "coverage_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (draft_id, "测试 idea", json.dumps(["p1"]),
                   json.dumps({"sections": [s["title"] for s in plan_secs]}),
                   json.dumps(sections), "[]", "[]", "planned",
                   json.dumps([{"title": s["title"],
                                "status": "done" if any(
                                    x["title"] == s["title"] and x.get("status") == "done"
                                    for x in sections) else "pending",
                                "questions": s.get("questions") or [],
                                "evidence": s.get("evidence") or []}
                               for s in plan_secs]),
                   "测试", json.dumps(claims), "{}", time.time(), time.time()))
    return draft_id


@pytest.fixture()
def fresh_db(monkeypatch):
    from app import db
    target = Path(tempfile.mkdtemp()) / "wr.db"
    monkeypatch.setattr(db, "DB_PATH", str(target))
    import app.db._runtime as _rt
    _rt._local = threading.local()
    db.init_db()
    yield target
    import app.db._runtime as _rt
    _rt._local = threading.local()


def _stub_llm_and_verify(monkeypatch):
    import app.agents.copilot as cp
    calls = {"draft": 0}

    def fake_chat(messages, **kwargs):
        calls["draft"] += 1
        return {"text": f"新草稿内容 {calls['draft']} [E1]。"}

    monkeypatch.setattr(cp.llm, "chat", fake_chat)
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    monkeypatch.setattr(cp, "build_reference_whitelist", lambda paper_ids: WL)
    claims = [{"text": "新草稿内容", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c1", "page": 1, "quote": "q"}]}]
    monkeypatch.setattr(cp, "_verify_text", lambda text, hits: claims)
    return calls


def _seed_draft(fresh_db, sections: list[dict], claims: dict) -> str:
    from app import db
    draft_id = "wd_test000001"
    with db.tx() as c:
        c.execute("INSERT INTO writing_drafts(id,idea,paper_ids,outline,sections,"
                  "references_json,guardrails,status,steps,topic,claims_json,"
                  "coverage_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (draft_id, "测试 idea", json.dumps(["p1"]),
                   json.dumps({"sections": [s["title"] for s in sections]}),
                   json.dumps(sections), "[]", "[]", "planned",
                   json.dumps([{"title": s["title"],
                                "status": s.get("status") or "pending"}
                               for s in sections]),
                   "测试", json.dumps(claims), "{}", time.time(), time.time()))
    return draft_id


def _parse_final_sse(text: str) -> dict | None:
    for block in text.split("\n\n"):
        if block.startswith("event: final"):
            return json.loads(block.split("data: ", 1)[1].splitlines()[0])
    return None


def test_resume_byte_identical(fresh_db, monkeypatch):
    calls = _stub_llm_and_verify(monkeypatch)
    done = {"title": "Introduction", "content": "已完成节 [E1]。一字不变。",
            "cited_refs": [1], "evidence_count": 3, "status": "done"}
    claims = {"Introduction": [{"text": "已完成节", "status": "supported",
                                "support": [{"eid": "E1", "chunk_id": "c1",
                                             "page": 1, "quote": "q"}]}]}
    plan_secs = [
        {"title": "Introduction", "questions": ["q1"], "evidence": HITS[:3]},
        {"title": "Method", "questions": ["q2"], "evidence": HITS[:3]},
    ]
    draft_id = _seed_draft_with_steps(fresh_db, plan_secs, [done], claims)
    from app import db
    from app.main import app
    client = TestClient(app)
    r = client.post(f"/api/copilot/writing/{draft_id}/resume")
    assert r.status_code == 200
    final_data = _parse_final_sse(r.text)
    assert final_data, "SSE 应有 final 事件"
    by_title = {s["title"]: s for s in final_data["sections"]}
    assert by_title["Introduction"]["content"] == done["content"], "已完成节字节不变"
    assert calls["draft"] == 1, "只补未完成节（1 次 LLM）"
    row = dict(db.query("SELECT status, steps, claims_json FROM writing_drafts"
                        " WHERE id=?", (draft_id,))[0])
    assert row["status"] == "done"
    steps = json.loads(row["steps"])
    assert {s["status"] for s in steps} == {"done"}
    assert "Introduction" in json.loads(row["claims_json"])


def test_plan_route_persists_planned(fresh_db, monkeypatch):
    """POST /writing/plan 只产出提纲不起草：status=planned、0 次起草 LLM。"""
    import app.agents.copilot as cp
    calls = _stub_llm_and_verify(monkeypatch)
    monkeypatch.setattr(cp, "writing_plan",
                        lambda idea, paper_ids, sections=None: {
                            "idea": idea, "perspectives": ["p"],
                            "sections": [{"title": "Method", "questions": ["q"],
                                          "evidence": [], "evidence_count": 0}],
                            "guardrails": []})
    from app.main import app
    client = TestClient(app)
    r = client.post("/api/copilot/writing/plan",
                    json={"idea": "测试", "paper_ids": ["p1"]})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "planned" and body["draft_id"]
    assert calls["draft"] == 0, "计划阶段不起草"
    from app import db
    row = dict(db.query("SELECT status FROM writing_drafts WHERE id=?",
                        (body["draft_id"],))[0])
    assert row["status"] == "planned"
