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
