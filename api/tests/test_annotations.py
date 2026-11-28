"""annotations 读书台注释层（子午星图 P5）：
- 新增划线 → 列表含 bbox（供 PDF 视图画矩形）
- 删除仅限本人（X-User-Id 分桶）
- 跨用户隔离：同一 paper 不同 user 互不可见
"""
import pytest
from fastapi.testclient import TestClient

HEADERS = {"X-User-Id": "tester_a"}


def _create(client, **kw):
    body = {"paper_id": "an_p1", "block_id": "blk_1", "page": 3,
            "quote": "We propose the Transformer", "note": "核心主张",
            "bbox": [0.1, 0.2, 0.8, 0.3]}
    body.update(kw)
    return client.post("/api/annotations", json=body, headers=HEADERS)


@pytest.fixture(autouse=True)
def _clean():
    from app.api_routes.annotation_routes import _ensure_table
    _ensure_table()
    from app import db
    with db.tx() as c:
        c.execute("DELETE FROM annotations WHERE paper_id LIKE 'an_p%'")
    yield
    with db.tx() as c:
        c.execute("DELETE FROM annotations WHERE paper_id LIKE 'an_p%'")


def test_create_list_delete():
    from app.main import app
    client = TestClient(app)
    r = _create(client)
    assert r.status_code == 200
    aid = r.json()["id"]
    lst = client.get("/api/annotations", params={"paper_id": "an_p1"},
                     headers=HEADERS).json()
    assert lst["n"] == 1
    it = lst["items"][0]
    assert it["id"] == aid and it["block_id"] == "blk_1"
    assert it["page"] == 3 and it["quote"].startswith("We propose")
    assert it["bbox"] == [0.1, 0.2, 0.8, 0.3]
    d = client.delete(f"/api/annotations/{aid}", headers=HEADERS)
    assert d.status_code == 200
    assert client.get("/api/annotations", params={"paper_id": "an_p1"},
                      headers=HEADERS).json()["n"] == 0


def test_user_isolation():
    from app.main import app
    client = TestClient(app)
    _create(client)
    other = client.get("/api/annotations", params={"paper_id": "an_p1"},
                       headers={"X-User-Id": "tester_b"})
    assert other.json()["n"] == 0
    # 别人删不了我的划线
    lst = client.get("/api/annotations", params={"paper_id": "an_p1"},
                     headers=HEADERS).json()
    d = client.delete(f"/api/annotations/{lst['items'][0]['id']}",
                      headers={"X-User-Id": "tester_b"})
    assert d.status_code == 404


def test_missing_paper_id_400():
    from app.main import app
    client = TestClient(app)
    r = client.post("/api/annotations", json={"paper_id": ""},
                    headers=HEADERS)
    assert r.status_code == 400
