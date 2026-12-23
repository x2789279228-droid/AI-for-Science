"""GET /api/kg 与 /api/kg/entity/{id}（实体图只读端点）：
- 未构建：200 + 空节点 + stats.built=False（不 500、不编造）；实体详情 404
- 载荷形状：节点字段 / 边两端闭合 / 论文范围 / 社区 / 统计；孤立实体不进载荷；按加权度降序
- type 过滤：合法类型过滤（大小写不敏感），非法值忽略
- top_n 钳制；实体详情：别名 / 论文 / 相邻实体 / 证据块 / 社区
- 缓存：二次命中 cached=True；ETag → 304；data_revision 变化后失效
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import cache, db
from app.rag import kg
from tests import fixtures_kg as fx

P1, P2, P3 = fx.PIDS


@pytest.fixture()
def client():
    from app.main import app
    return TestClient(app)


@pytest.fixture()
def built(monkeypatch):
    fx.wipe_corpus()
    pids = fx.seed_corpus()
    real_load = kg.build._load_corpus
    monkeypatch.setattr(kg.build, "_load_corpus", lambda: fx.only_papers(real_load(), pids))
    kg.build_all(use_llm=False, now=1000.0)
    yield
    fx.wipe_corpus()


def _ids(body: dict) -> set[str]:
    return {n["id"] for n in body["nodes"]}


def _names(body: dict) -> set[str]:
    return {n["name"] for n in body["nodes"]}


def test_kg_unbuilt_library_is_empty_not_error(client):
    fx.wipe_kg_tables()
    r = client.get("/api/kg")
    assert r.status_code == 200
    body = r.json()
    assert body["nodes"] == [] and body["edges"] == [] and body["communities"] == []
    assert body["stats"]["built"] is False and body["stats"]["entities"] == 0
    assert body["types"] == ["method", "model", "dataset", "task", "metric", "other"]
    assert body["cached"] is False
    assert client.get("/api/kg/entity/kge_nope").status_code == 404
    fx.wipe_kg_tables()


def test_kg_payload_shape_scope_and_isolated_dropped(client, built):
    body = client.get("/api/kg", params={"paper_ids": f"{P1},{P2}"}).json()
    ids = _ids(body)
    assert ids and all({"id", "name", "type", "degree", "paper_count", "mention_count", "aliases",
                        "community", "source"} <= set(n) for n in body["nodes"])
    assert all(n["type"] in body["types"] for n in body["nodes"])
    assert all(e["src"] in ids and e["dst"] in ids and e["weight"] > 0 and e["relation"]
               for e in body["edges"])
    linked = {e["src"] for e in body["edges"]} | {e["dst"] for e in body["edges"]}
    assert ids == linked, "孤立实体（没有任何边）不进载荷"
    # 范围：只含这两篇论文提及的实体
    in_scope = {r["entity_id"] for r in db.query(
        "SELECT DISTINCT entity_id FROM kg_mentions WHERE paper_id IN (?,?)", (P1, P2))}
    assert ids <= in_scope and body["stats"]["entities_in_scope"] == len(in_scope)
    assert body["stats"]["isolated_dropped"] == len(in_scope) - len(ids)
    assert "RoBERTa" in _names(body) and "ImageNet" not in _names(body)
    degrees = [n["degree"] for n in body["nodes"]]
    assert degrees == sorted(degrees, reverse=True)
    assert body["stats"]["built"] is True and body["stats"]["papers"] == 3
    assert body["communities"] and all(c["label"] and c["member_count"] == len(c["members"])
                                       for c in body["communities"])


def test_kg_type_filter_ignores_unknown_values(client, built):
    base = _ids(client.get("/api/kg").json())
    ds = client.get("/api/kg", params={"type": "dataset"}).json()
    assert ds["nodes"] and {n["type"] for n in ds["nodes"]} == {"dataset"}
    assert _ids(ds) <= base
    assert _ids(client.get("/api/kg", params={"type": "DATASET ,method"}).json()) \
        == _ids(client.get("/api/kg", params={"type": "dataset,method"}).json())
    assert _ids(client.get("/api/kg", params={"type": "bogus, "}).json()) == base, "全非法 = 不过滤"


def test_kg_top_n_is_clamped(client, built):
    assert len(client.get("/api/kg", params={"top_n": 1}).json()["nodes"]) <= 1
    assert len(client.get("/api/kg", params={"top_n": 0}).json()["nodes"]) <= 1
    assert len(client.get("/api/kg", params={"top_n": 100000}).json()["nodes"]) \
        == len(client.get("/api/kg", params={"top_n": 1000}).json()["nodes"]) > 1


def test_kg_entity_detail_and_404(client, built):
    eid = db.query("SELECT id FROM kg_entities WHERE name='RoBERTa'")[0]["id"]
    r = client.get(f"/api/kg/entity/{eid}")
    assert r.status_code == 200
    d = r.json()
    assert d["name"] == "RoBERTa" and d["type"] == "model" and d["source"] == "seed"
    assert d["papers"] and {p["id"] for p in d["papers"]} == {P2}
    assert d["papers"][0]["title"] == fx.TITLES[P2] and d["papers"][0]["mentions"] > 0
    assert d["neighbors"] and all(nb["id"] != eid and nb["name"] and nb["relation"]
                                  for nb in d["neighbors"])
    assert d["chunks"] and all(c["paper_id"] == P2 and c["chunk_id"].startswith(P2) and c["page"] >= 1
                               and c["text"] for c in d["chunks"])
    assert all(c["section_path"] != "References" for c in d["chunks"]), "证据块不取参考文献段"
    assert isinstance(d["aliases"], list) and "community_info" in d
    assert client.get("/api/kg/entity/kge_missing").status_code == 404
    r304 = client.get(f"/api/kg/entity/{eid}", headers={"If-None-Match": r.headers["ETag"]})
    assert r304.status_code == 304


def test_kg_cache_etag_and_revision_invalidation(client, built):
    r1 = client.get("/api/kg", params={"paper_ids": P3})
    assert r1.json()["cached"] is False
    r2 = client.get("/api/kg", params={"paper_ids": P3})
    assert r2.json()["cached"] is True
    assert r1.json()["nodes"] == r2.json()["nodes"]
    assert client.get("/api/kg", params={"paper_ids": P3},
                      headers={"If-None-Match": r1.headers["ETag"]}).status_code == 304
    assert client.get("/api/kg", params={"paper_ids": P1}).json()["cached"] is False, "键含论文范围"
    cache.bump_revision()
    assert client.get("/api/kg", params={"paper_ids": P3}).json()["cached"] is False
