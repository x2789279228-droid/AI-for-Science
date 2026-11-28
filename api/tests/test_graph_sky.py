"""graph/sky 参考文献星野聚合（子午星图 P1 后端新增点，只读）：
- 空 paper_ids → 400
- 两篇论文共同引用同一外部条目 → 聚合 1 颗星：n=2、cited_by 两篇、年份如实
- 无 title_norm 条目 → 不成星，计入 stats.unresolved
- min_cited=1 / 默认 2 的过滤口径
"""
import pytest
from fastapi.testclient import TestClient


def _seed_paper(pid: str, title: str) -> None:
    from app import db
    with db.tx() as c:
        c.execute(
            "INSERT OR REPLACE INTO papers(id,title,arxiv_id,file_path,file_hash,"
            "page_count,docir_path,version,supersedes,created_at,meta_json,doc_type)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, title, "", f"data/uploads/{pid}.pdf", f"hash_{pid}", 1, "",
             "", "", 1730000000.0, "{}", "paper"))


def _seed_ref(rid: str, pid: str, idx: int, title: str, norm: str, year: int = 0) -> None:
    from app import db
    with db.tx() as c:
        c.execute(
            'INSERT OR REPLACE INTO "references"(id,paper_id,idx,raw,title,arxiv_id,doi,'
            "authors,year,venue,title_norm) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (rid, pid, idx, title, title, "", "", "", year, "", norm))


def _clean() -> None:
    from app import db
    with db.tx() as c:
        c.execute("DELETE FROM papers WHERE id LIKE 'sky_p%'")
        c.execute("DELETE FROM \"references\" WHERE id LIKE 'sky_r%' OR paper_id LIKE 'sky_p%'")


@pytest.fixture(autouse=True)
def _sky_cleanup():
    _clean()
    yield
    _clean()


def test_sky_empty_paper_ids_means_all():
    """/api/graph 系口径：paper_ids 缺省/空 = 全库（而非 400）；仅空库才 400。
    自给自足：先种一篇论文，避免依赖套件里其他用例的库状态。"""
    _seed_paper("sky_p9", "Sky All Papers Doc")
    from app.main import app
    client = TestClient(app)
    r = client.get("/api/graph/sky", params={"paper_ids": ""})
    assert r.status_code == 200
    body = r.json()
    assert "refs" in body and "stats" in body
    assert body["stats"]["papers"] >= 1


def test_sky_aggregates_multi_cited():
    _seed_paper("sky_p1", "Paper One")
    _seed_paper("sky_p2", "Paper Two")
    _seed_ref("sky_r1", "sky_p1", 1, "Attention Is All You Need",
              "attention is all you need", 2017)
    _seed_ref("sky_r2", "sky_p2", 1, "Attention  Is All You Need!",
              "attention is all you need", 2017)
    _seed_ref("sky_r3", "sky_p1", 2, "Only Cited By One", "only cited by one")
    _seed_ref("sky_r4", "sky_p1", 3, "", "")   # 无 title_norm：如实计 unresolved

    from app.main import app
    client = TestClient(app)
    r = client.get("/api/graph/sky", params={"paper_ids": "sky_p1,sky_p2"})
    assert r.status_code == 200
    data = r.json()
    assert data["stats"]["papers"] == 2
    assert data["stats"]["total_refs"] == 4
    assert data["stats"]["unresolved"] == 1
    stars = data["refs"]
    assert len(stars) == 1
    star = stars[0]
    assert star["k"] == "attention is all you need"
    assert star["n"] == 2
    assert star["cited_by"] == ["sky_p1", "sky_p2"]
    assert star["year"] == 2017
    assert "attention is all you need" in star["title"].lower()


def test_sky_min_cited_filter():
    _seed_paper("sky_p1", "Paper One")
    _seed_paper("sky_p2", "Paper Two")
    _seed_ref("sky_r1", "sky_p1", 1, "Solo Ref", "solo ref")
    from app.main import app
    client = TestClient(app)
    q = {"paper_ids": "sky_p1,sky_p2"}
    assert client.get("/api/graph/sky", params=q).json()["refs"] == []
    q1 = {"paper_ids": "sky_p1,sky_p2", "min_cited": 1}
    stars = client.get("/api/graph/sky", params=q1).json()["refs"]
    assert len(stars) == 1 and stars[0]["n"] == 1
