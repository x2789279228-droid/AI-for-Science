"""V6 断点续跑 API 级测试：POST /api/copilot/writing/{id}/resume + 并发租约 + 节级落库。

F4 修复一轮：
- 桩下移到 llm.chat（按 module 分派），真实 llm_claims→verify_claims 跑起来；
- 每节完成落库（on_section → status=partial），第 3 节起草抛异常 → worker 退出 →
  resume → 前两节字节相同、LLM 调用只等于剩余节数；
- 并发：status=drafting 且租约未过期时 draft/resume 返回 409；租约 >15min 可接管。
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

HITS = [{"text": f"evidence {i} for transformer attention", "page": i,
         "section_path": "s", "chunk_id": f"c{i}", "paper_id": "p1"}
        for i in range(1, 4)]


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


def _stub_llm_chat(monkeypatch, *, fail_section: str = "", draft_text=None,
                   capture: dict | None = None):
    """按 module 分派桩：起草(copilot_writing_v6) / 合并校验(copilot_writing_check) /
    改写(copilot_writing_rewrite)。合并校验桩把草稿逐句拆成论断并全部判 yes——
    真实的本地复核层（L2/L3）照常跑。capture 传 dict 时记录起草提示词。返回调用计数。"""
    import re as _re

    import app.agents.copilot as cp
    calls = {"draft": 0, "sections": [], "check": 0}

    def fake_chat(messages, **kwargs):
        module = kwargs.get("module", "")
        content = messages[-1]["content"]
        if module == "copilot_writing_v6":
            calls["draft"] += 1
            if capture is not None:
                capture.setdefault("prompts", []).append(content)
            # 从 prompt 里取章节名（"章节：X\n"）
            sec = ""
            for ln in content.splitlines():
                if ln.startswith("章节："):
                    sec = ln.split("：", 1)[1].strip()
                    break
            calls["sections"].append(sec)
            if fail_section and sec == fail_section:
                raise RuntimeError(f"simulated kill at section {sec}")
            if draft_text is not None:
                txt = draft_text(sec) if callable(draft_text) else draft_text
            else:
                txt = f"{sec} 章节正文：transformer attention works [E1]."
            return {"text": txt}
        if module == "copilot_writing_check":
            calls["check"] += 1
            # 从 <draft> 里逐句抽论断：句内带 [E#] 就判 yes（桩口径：引了就算支撑）
            draft = content.split("<draft>", 1)[-1].split("</draft>", 1)[0]
            specs = []
            for sent in _re.split(r"(?<=[。！？.!?])\s*", draft):
                sent = sent.strip()
                if not sent:
                    continue
                txt = _re.sub(r"\[E\d+\]", "", sent).strip() or sent
                specs.append({"text": txt, "evidence_ids": [1],
                              "quote": "transformer attention", "support": "yes"})
            return {"text": json.dumps({"claims": specs}, ensure_ascii=False)}
        if module == "copilot_writing_rewrite":
            return {"text": "- 保守表述 [E1]."}
        return {"text": ""}

    monkeypatch.setattr(cp.llm, "chat", fake_chat)
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    monkeypatch.setattr(cp, "build_reference_whitelist", lambda paper_ids: WL)
    return calls


def _parse_final_sse(text: str) -> dict | None:
    for block in text.split("\n\n"):
        if block.startswith("event: final"):
            return json.loads(block.split("data: ", 1)[1].splitlines()[0])
    return None


def _parse_events(text: str) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    for block in text.split("\n\n"):
        ev = ""
        data = ""
        for ln in block.splitlines():
            if ln.startswith("event: "):
                ev = ln[7:].strip()
            elif ln.startswith("data: "):
                data = ln[6:]
        if ev:
            try:
                out.append((ev, json.loads(data) if data else {}))
            except ValueError:
                out.append((ev, {}))
    return out


def test_resume_byte_identical(fresh_db, monkeypatch):
    calls = _stub_llm_chat(monkeypatch)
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
    calls = _stub_llm_chat(monkeypatch)
    monkeypatch.setattr(cp, "writing_plan",
                        lambda idea, paper_ids, sections=None, target_words=None: {
                            "idea": idea, "perspectives": ["p"],
                            "sections": [{"title": "Method", "questions": ["q"],
                                          "evidence": [], "evidence_count": 0}],
                            "guardrails": [], "target_words": target_words})
    from app import db
    from app.main import app
    client = TestClient(app)
    r = client.post("/api/copilot/writing/plan",
                    json={"idea": "测试", "paper_ids": ["p1"]})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "planned" and body["draft_id"]
    assert calls["draft"] == 0, "计划阶段不起草"
    row = dict(db.query("SELECT status FROM writing_drafts WHERE id=?",
                        (body["draft_id"],))[0])
    assert row["status"] == "planned"


def test_kill_at_section3_resume_keeps_first_two_sections(fresh_db, monkeypatch):
    """F4 验收：第 3 节起草抛异常 → 前两节落库（status=partial）→ resume → 前两节
    字节相同，LLM 起草调用只等于剩余节数（1 次）。"""
    _stub_llm_chat(monkeypatch, fail_section="Results",
                   draft_text=lambda sec: f"{sec} 草稿内容 [E1]。")
    plan_secs = [
        {"title": "Introduction", "questions": ["q1"], "evidence": HITS[:3]},
        {"title": "Method", "questions": ["q2"], "evidence": HITS[:3]},
        {"title": "Results", "questions": ["q3"], "evidence": HITS[:3]},
    ]
    draft_id = _seed_draft_with_steps(fresh_db, plan_secs, [], {})
    from app import db
    from app.main import app
    client = TestClient(app)
    r = client.post(f"/api/copilot/writing/{draft_id}/draft")
    assert r.status_code == 200
    events = _parse_events(r.text)
    assert any(ev == "error" for ev, _ in events), "第 3 节异常应落 error 事件"
    row = dict(db.query("SELECT status, sections, steps FROM writing_drafts"
                        " WHERE id=?", (draft_id,))[0])
    assert row["status"] == "partial", f"异常路径状态应回 partial，实得 {row['status']}"
    sections_mid = json.loads(row["sections"])
    by_title_mid = {s["title"]: s for s in sections_mid}
    assert set(by_title_mid) >= {"Introduction", "Method"}, "前两节应已落库"
    first_two = {t: by_title_mid[t]["content"] for t in ("Introduction", "Method")}
    # 清桩：resume 只补 Results
    calls2 = _stub_llm_chat(monkeypatch, draft_text=lambda sec: f"{sec} 草稿内容 [E1]。")
    r2 = client.post(f"/api/copilot/writing/{draft_id}/resume")
    assert r2.status_code == 200
    final_data = _parse_final_sse(r2.text)
    assert final_data, "resume 应有 final"
    by_title = {s["title"]: s for s in final_data["sections"]}
    for t, content in first_two.items():
        assert by_title[t]["content"] == content, f"{t} 节字节应不变"
    assert calls2["draft"] == 1 and calls2["sections"] == ["Results"], \
        f"LLM 调用只等于剩余节数（1 次 Results），实得 {calls2}"
    row2 = dict(db.query("SELECT status FROM writing_drafts WHERE id=?",
                         (draft_id,))[0])
    assert row2["status"] == "done"


def test_concurrent_drafting_lease_returns_409(fresh_db, monkeypatch):
    """并发：status=drafting 且租约未过期 → draft / resume 均 409。"""
    plan_secs = [{"title": "Method", "questions": ["q"], "evidence": HITS[:3]}]
    draft_id = _seed_draft_with_steps(fresh_db, plan_secs, [], {})
    from app import db
    with db.tx() as c:
        c.execute("UPDATE writing_drafts SET status='drafting', updated_at=? WHERE id=?",
                  (time.time(), draft_id))
    from app.main import app
    client = TestClient(app)
    assert client.post(f"/api/copilot/writing/{draft_id}/draft").status_code == 409
    assert client.post(f"/api/copilot/writing/{draft_id}/resume").status_code == 409


def test_stale_drafting_lease_resumable(fresh_db, monkeypatch):
    """>15 分钟的 drafting 租约（进程已死）→ resume 可接管并完成。"""
    calls = _stub_llm_chat(monkeypatch, draft_text=lambda sec: f"{sec} 草稿 [E1]。")
    plan_secs = [{"title": "Method", "questions": ["q"], "evidence": HITS[:3]}]
    draft_id = _seed_draft_with_steps(fresh_db, plan_secs, [], {})
    from app import db
    with db.tx() as c:
        c.execute("UPDATE writing_drafts SET status='drafting', updated_at=? WHERE id=?",
                  (time.time() - 3600, draft_id))
    from app.main import app
    client = TestClient(app)
    r = client.post(f"/api/copilot/writing/{draft_id}/resume")
    assert r.status_code == 200
    assert _parse_final_sse(r.text), "过期租约应可接管完成"
    assert calls["draft"] == 1
    row = dict(db.query("SELECT status FROM writing_drafts WHERE id=?",
                        (draft_id,))[0])
    assert row["status"] == "done"



def test_target_words_persisted_and_in_prompt(fresh_db, monkeypatch):
    """V6 只增字段 target_words：plan 落库进 outline；draft 提示词带按节均摊的
    篇幅目标；不传时提示词无篇幅句（旧口径逐字节不变）。"""
    import app.agents.copilot as cp
    monkeypatch.setattr(cp, "hybrid_search",
                        lambda pids, q, top_k=3: {"hits": HITS})   # 让 plan 证据池 ≥3
    capture: dict = {}
    _stub_llm_chat(monkeypatch, draft_text=lambda sec: f"{sec} 草稿 [E1]。",
                   capture=capture)
    from app import db
    from app.main import app
    client = TestClient(app)
    r = client.post("/api/copilot/writing/plan",
                    json={"idea": "篇幅目标测试", "paper_ids": ["p1"],
                          "sections": ["Introduction", "Method"],
                          "target_words": 600})
    assert r.status_code == 200
    draft_id = r.json()["draft_id"]
    row = dict(db.query("SELECT outline, status FROM writing_drafts WHERE id=?",
                        (draft_id,))[0])
    assert json.loads(row["outline"]).get("target_words") == 600, "篇幅目标落库"
    r2 = client.post(f"/api/copilot/writing/{draft_id}/draft")
    assert r2.status_code == 200
    assert _parse_final_sse(r2.text), "起草应完成"
    prompts = "".join(capture.get("prompts", []))
    assert "篇幅目标：本节约 300 字" in prompts, "600 字 / 2 节 = 每节 300 字进提示词"
    # 不传 target_words：提示词不出现篇幅句（旧行为不变）
    capture2: dict = {}
    _stub_llm_chat(monkeypatch, draft_text=lambda sec: f"{sec} 草稿 [E1]。",
                   capture=capture2)
    r3 = client.post("/api/copilot/writing/plan",
                     json={"idea": "无长度要求测试", "paper_ids": ["p1"],
                           "sections": ["Introduction"]})
    draft_id2 = r3.json()["draft_id"]
    client.post(f"/api/copilot/writing/{draft_id2}/draft")
    assert all("篇幅目标" not in p for p in capture2.get("prompts", [])), \
        "不传 target_words 时提示词与旧版一致"
