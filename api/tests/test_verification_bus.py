"""V1 校验总线单测：包装不重写、不新增 LLM 调用、落库与导出闭环。

验收口径（纵向拓展方针 V1）：
- 总线只包装 verify_claims（原签名不动）；同输入下 claims/guardrails 与直调一致；
- 总线自身不新增 LLM 调用；
- 每次校验写一行 artifacts；GET /api/artifacts/{id}/manifest 返回 200 且 schema 对。
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.verification import bus


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    from app import db
    target = tmp_path / "bus.db"
    monkeypatch.setattr(db, "DB_PATH", target)
    import app.db._runtime as _db_rt
    _db_rt._local = threading.local()
    db.init_db()
    yield target
    import app.db._runtime as _db_rt
    _db_rt._local = threading.local()


@pytest.fixture()
def _stub_llm(monkeypatch):
    """替身：llm_claims / verify_claims 恒返回固定结果，计数 LLM 触达次数。"""
    calls = {"llm_claims": 0, "verify_claims": 0}

    def fake_llm_claims(text, hits):
        calls["llm_claims"] += 1
        return ([{"text": "论断 A。", "status": "supported",
                  "support": [{"eid": "E1", "page": 1, "chunk_id": "c1", "quote": "q"}]}],
                {1: {"text": "q 的证据", "page": 0, "section_path": "s",
                     "chunk_id": "c1", "block_ids": ["b1"]}})

    def fake_verify(claims, eid_map, timings=None):
        calls["verify_claims"] += 1
        if timings is not None:
            timings["l2_local"] = 1
        return claims, ["quote_unverified:0"]

    monkeypatch.setattr(bus, "llm_claims", fake_llm_claims)
    monkeypatch.setattr(bus, "verify_claims", fake_verify)
    return calls


HITS = [{"text": "q 的证据", "page": 0, "section_path": "s", "chunk_id": "c1",
         "paper_id": "p1", "block_ids": ["b1"]}]


def test_bus_wraps_not_rewrites(_stub_llm):
    """总线产出与直调对一致（包装语义）；总线本身不新增 LLM 调用（各计 1 次）。"""
    res = bus.verify_artifact("answer", "答案", HITS, paper_ids=["p1"],
                              model="m", prompt_version="1")
    direct_claims, direct_eid = bus.llm_claims("答案", HITS)
    direct, _g = bus.verify_claims(direct_claims, direct_eid)
    assert [c["text"] for c in res.claims] == [c["text"] for c in direct]
    assert res.guardrails == ["quote_unverified:0"]
    assert _stub_llm == {"llm_claims": 2, "verify_claims": 2}


def test_seal_and_manifest_roundtrip(fresh_db, _stub_llm):
    """校验 → 落库 → 读回 manifest：一行 artifacts，manifest 可复原。"""
    res = bus.verify_artifact("answer", "答案", HITS, paper_ids=["p1"],
                              model="m", prompt_version="1")
    artifact_id = bus.seal_artifact(res, text="答案", eid_map=res.eid_map,
                                    thread_id="t1")
    assert artifact_id.startswith("art_")
    from app import db
    rows = db.query("SELECT * FROM artifacts")
    assert len(rows) == 1, "每次校验写一行"
    row = rows[0]
    assert row["type"] == "answer" and row["thread_id"] == "t1"
    manifest = bus.artifact_manifest(artifact_id)
    assert manifest is not None
    assert manifest["artifact_type"] == "answer"
    assert manifest["text_sha256"] == res.manifest["text_sha256"]
    assert manifest["evidence"]["E1"]["chunk_id"] == "c1"


def test_manifest_route(fresh_db, _stub_llm):
    """GET /api/artifacts/{id}/manifest：200 + schema；未知 id 404。"""
    res = bus.verify_artifact("answer", "答案", HITS, paper_ids=["p1"],
                              model="m", prompt_version="1")
    aid = bus.seal_artifact(res, text="答案", eid_map=res.eid_map, thread_id="t1")
    from app.main import app
    client = TestClient(app)
    r = client.get(f"/api/artifacts/{aid}/manifest")
    assert r.status_code == 200
    body = r.json()
    for k in ("artifact_id", "artifact_type", "text_sha256", "evidence", "claims",
              "manifest_version", "manifest_sha256"):
        assert k in body, f"manifest 契约缺字段 {k}"
    assert body["artifact_id"] == aid
    assert client.get("/api/artifacts/art_missing/manifest").status_code == 404


def test_seal_deterministic_manifest(fresh_db, _stub_llm):
    """同一产物重复 seal：manifest 内容与指纹一致（键序无关），读回可复核。

    必须真调 seal_artifact——verify_artifact 阶段 manifest 还是空字典，旧写法比较的是
    两个 {}（恒真）。paper_ids 顺序扰动不应改变 manifest；换一个产物文本指纹必须不同
    （否则上面的「相等」没有区分力）。"""
    import json

    res = bus.verify_artifact("answer", "答案", HITS, paper_ids=["p1", "p2"],
                              model="m", prompt_version="1")
    aid1 = bus.seal_artifact(res, text="答案", thread_id="t1", paper_ids=["p1", "p2"],
                             model="m", prompt_version="1")
    res2 = bus.verify_artifact("answer", "答案", HITS, paper_ids=["p2", "p1"],
                               model="m", prompt_version="1")
    aid2 = bus.seal_artifact(res2, text="答案", thread_id="t1", paper_ids=["p2", "p1"],
                             model="m", prompt_version="1")
    assert aid1 != aid2, "两次落库是两行"
    assert res.manifest.get("claims"), "seal 之后 manifest 非空"
    assert json.dumps(res.manifest, sort_keys=True, ensure_ascii=False) == json.dumps(
        res2.manifest, sort_keys=True, ensure_ascii=False)
    m1, m2 = bus.artifact_manifest(aid1), bus.artifact_manifest(aid2)
    assert m1["manifest_sha256"] == m2["manifest_sha256"]
    # 读回的指纹对库内 manifest 复算一致——第三方重放的最小闭环
    assert m1["manifest_fingerprint_now"] == m1["manifest_sha256"]
    res3 = bus.verify_artifact("answer", "答案三", HITS, paper_ids=["p1"],
                               model="m", prompt_version="1")
    aid3 = bus.seal_artifact(res3, text="答案三", thread_id="t1", paper_ids=["p1"],
                             model="m", prompt_version="1")
    assert bus.artifact_manifest(aid3)["manifest_sha256"] != m1["manifest_sha256"]


# ---- F5：eval_run 跑批不入图 + claims_graph 关档 ----

def test_persist_claims_eval_run_skips_claims_but_keeps_artifacts(fresh_db, _stub_llm):
    res = bus.verify_artifact("answer", "答案", HITS, paper_ids=["p1"],
                              model="m", prompt_version="1")
    aid = bus.seal_artifact(res, text="答案", eid_map=res.eid_map, thread_id="t_eval",
                            eval_run=True)
    from app import db
    assert db.query("SELECT COUNT(*) n FROM claims")[0]["n"] == 0, "eval_run 不入 claims 图"
    assert db.query("SELECT COUNT(*) n FROM artifacts")[0]["n"] == 1, "artifacts 照写"
    assert db.query("SELECT id FROM artifacts")[0]["id"] == aid
    # 默认 eval_run=False 行为不变
    res2 = bus.verify_artifact("answer", "答案2", HITS, paper_ids=["p1"],
                               model="m", prompt_version="1")
    bus.seal_artifact(res2, text="答案2", eid_map=res2.eid_map, thread_id="t_prod")
    assert db.query("SELECT COUNT(*) n FROM claims")[0]["n"] >= 1


def test_claims_graph_off_zero_write(fresh_db, _stub_llm, monkeypatch):
    from app import db
    from app.config import settings
    monkeypatch.setattr(settings, "claims_graph", False)
    res = bus.verify_artifact("answer", "答案", HITS, paper_ids=["p1"],
                              model="m", prompt_version="1")
    bus.seal_artifact(res, text="答案", eid_map=res.eid_map, thread_id="t_off")
    assert db.query("SELECT COUNT(*) n FROM claims")[0]["n"] == 0
    assert db.query("SELECT COUNT(*) n FROM artifacts")[0]["n"] == 1


# ---- O3（修复三轮）：V1 轻量契约——translation / memory_brief 产物 seal ----

def test_translation_light_contract_manifest_and_no_claims(fresh_db, _stub_llm):
    """translation 产物：轻量契约 seal → artifacts 一行 type=translation、claims=[]、
    manifest.extra 带保真标志与源文指纹；不写 claims 表（不是论断结构）。"""
    from app import db
    from app.verification.light import seal_translation

    fid = {"fidelity_ok": False, "warnings": [
        {"code": "number_missing", "detail": "110M", "severity": "high"},
        {"code": "citation_count", "detail": "引用键", "severity": "medium"},
    ]}
    aid, res = seal_translation(text="该模型有参数。", fidelity=fid, src_hash="abc123",
                                lang="zh", mode="academic", block_id="b1",
                                paper_ids=["p1"], thread_id="translate:p1:zh|academic")
    assert aid.startswith("art_") and res.artifact_type == "translation"
    assert res.claims == [], "轻量契约不套 claim 结构"
    rows = db.query("SELECT type, thread_id, manifest_json FROM artifacts WHERE id=?", (aid,))
    assert len(rows) == 1 and rows[0]["type"] == "translation"
    import json as _json
    m = _json.loads(rows[0]["manifest_json"])
    ex = m["extra"]["translation"]
    assert ex["fidelity_ok"] is False and ex["fidelity_high_n"] == 1
    assert ex["fidelity_warnings_n"] == 2 and ex["src_hash"] == "abc123"
    assert ex["lang"] == "zh" and ex["mode"] == "academic" and ex["block_id"] == "b1"
    man = bus.artifact_manifest(aid)
    assert man["manifest_fingerprint_now"] == man["manifest_sha256"]
    assert db.query("SELECT COUNT(*) n FROM claims")[0]["n"] == 0, "译文不入 claims 图"


def test_memory_brief_light_contract_refs(fresh_db, _stub_llm):
    """memory_brief 产物：manifest.extra 带 M# 假设引用、memory_id 去重、engine 与判定分布。"""
    from app import db
    from app.verification.light import brief_text, seal_memory_brief

    brief = {
        "engine": "rule",
        "items": [
            {"hypothesis": {"id": "me_h1"}, "verdict": "supported",
             "evidence": [{"memory_id": "me_e2"}, {"memory_id": "me_e1"}, {"memory_id": "me_e2"}]},
            {"hypothesis": {"id": "me_h2"}, "verdict": "unverified", "evidence": []},
        ],
        "past_hypotheses": [{"id": "me_h0", "status": "refuted"}],
    }
    aid, res = seal_memory_brief(text=brief_text(brief), brief=brief,
                                 conversation_id="conv1", thread_id="memory_brief:conv1", record=True)
    assert aid.startswith("art_") and res.artifact_type == "memory_brief"
    assert res.claims == []
    import json as _json
    row = db.query("SELECT type, manifest_json FROM artifacts WHERE id=?", (aid,))[0]
    assert row["type"] == "memory_brief"
    ex = _json.loads(row["manifest_json"])["extra"]["memory_brief"]
    assert ex["m_refs"] == ["me_h1", "me_h2"]
    assert ex["memory_refs"] == ["me_e1", "me_e2"]
    assert ex["engine"] == "rule" and ex["n_items"] == 2 and ex["n_past"] == 1
    assert ex["verdicts"] == {"supported": 1, "unverified": 1}
    assert ex["conversation_id"] == "conv1"
    assert db.query("SELECT COUNT(*) n FROM claims")[0]["n"] == 0


def test_light_contract_deterministic_manifest(fresh_db, _stub_llm):
    """同输入两次 seal 的 manifest 内容与指纹一致（去重排序后确定）。"""
    import json as _json

    from app.verification.light import brief_text, seal_memory_brief

    # 同一输入、键序扰动（items/evidence 字典键反向书写）→ manifest 仍逐字节一致
    b1 = {"engine": "rule", "items": [
        {"hypothesis": {"id": "h1"}, "verdict": "neutral", "evidence": [{"memory_id": "m1"}]},
        {"hypothesis": {"id": "h2"}, "verdict": "neutral", "evidence": [{"memory_id": "m2"}]}],
        "past_hypotheses": []}
    b2 = {"past_hypotheses": [], "items": [
        {"evidence": [{"memory_id": "m1"}], "verdict": "neutral", "hypothesis": {"id": "h1"}},
        {"evidence": [{"memory_id": "m2"}], "verdict": "neutral", "hypothesis": {"id": "h2"}}],
        "engine": "rule"}
    a1, r1 = seal_memory_brief(text=brief_text(b1), brief=b1, record=True)
    a2, r2 = seal_memory_brief(text=brief_text(b2), brief=b2, record=True)
    assert a1 != a2
    m1 = dict(r1.manifest)
    m2 = dict(r2.manifest)
    assert _json.dumps(m1, sort_keys=True, ensure_ascii=False) == _json.dumps(m2, sort_keys=True, ensure_ascii=False)
    assert m1["extra"]["memory_brief"]["m_refs"] == ["h1", "h2"]


def test_translation_path_seals_one_artifact_per_block(fresh_db, _stub_llm, monkeypatch):
    """真实路径：translate_blocks 每译一块写一行 artifacts(type=translation)，manifest 带保真标志。"""
    from app import db, translate
    docir = {"blocks": [{"id": "b1", "type": "paragraph",
                         "text": "The model has 110M parameters.", "page": 0, "section_path": "1"}]}
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)
    monkeypatch.setattr(translate, "_llm_translate", lambda *a, **k: "该模型有参数。")
    stats = translate.translate_blocks("p_light_tr", ["b1"])
    assert stats["done"] == 1 and len(stats.get("artifact_ids") or []) == 1
    rows = db.query("SELECT id, type, manifest_json FROM artifacts WHERE type='translation'")
    assert len(rows) == 1
    import json as _json
    ex = _json.loads(rows[0]["manifest_json"])["extra"]["translation"]
    assert ex["fidelity_ok"] is False and ex["block_id"] == "b1" and ex["lang"] == "zh"
    assert db.query("SELECT COUNT(*) n FROM claims")[0]["n"] == 0
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_light_tr'")


def test_memory_brief_route_seals_artifact(fresh_db, _stub_llm, monkeypatch):
    """真实路径：POST /api/memory/brief 非空简报落一行 artifacts(type=memory_brief) 并返回 artifact_id。"""
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    from app.memory import briefing, store

    monkeypatch.setattr(briefing, "build_brief", lambda **kw: {
        "engine": "rule",
        "items": [{"hypothesis": {"id": "me_rt1"}, "verdict": "unverified", "evidence": []}],
        "past_hypotheses": [],
    })
    c = TestClient(app)
    r = c.post("/api/memory/brief", json={"conversation_id": "conv_o3"})
    assert r.status_code == 200
    body = r.json()
    aid = body.get("artifact_id")
    assert isinstance(aid, str) and aid.startswith("art_")
    row = db.query("SELECT type, manifest_json FROM artifacts WHERE id=?", (aid,))[0]
    assert row["type"] == "memory_brief"
    import json as _json
    ex = _json.loads(row["manifest_json"])["extra"]["memory_brief"]
    assert ex["m_refs"] == ["me_rt1"] and ex["engine"] == "rule"
    assert store is not None
