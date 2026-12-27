"""tracking 路由补测（A4）：订阅增/查/删、重复订阅、50 条上限、单/全量刷新与上游
失败不丢订阅、条目忽略与 404。tracker.refresh_all 打桩，全程离线（独立 tmp_path 库）。"""
from __future__ import annotations

import threading

import pytest

from app import db
from app.agents import tracker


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


@pytest.fixture()
def fresh_db(monkeypatch, tmp_path):
    """每个用例独立 SQLite 文件（tmp_path）；结束后复位线程本地连接。"""
    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "a4_tracking.db"))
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


def _insert_sub(sub_id: str = "ts_a", *, name: str = "订阅 A", query_type: str = "keyword",
                value: str = "llm", created_at: float = 100.0, enabled: int = 1,
                last_run: float = 0.0) -> None:
    with db.tx() as c:
        c.execute("INSERT INTO tracking_subscriptions"
                  "(id,name,query_type,value,enabled,created_at,last_run)"
                  " VALUES(?,?,?,?,?,?,?)",
                  (sub_id, name, query_type, value, enabled, created_at, last_run))


def _insert_item(item_id: str, sub_id: str, arxiv_id: str, *, status: str = "new",
                 added_at: float = 100.0) -> None:
    with db.tx() as c:
        c.execute("INSERT INTO tracked_items(id,sub_id,arxiv_id,title,published,"
                  "authors,abstract,status,added_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (item_id, sub_id, arxiv_id, f"Title {arxiv_id}", "2026-11-08",
                   "[]", "", status, added_at))


# ---------- GET /api/tracking/subscriptions ----------

def test_list_subscriptions_counts_only_new_items_and_orders_newest_first(
        fresh_db, client):
    """列表按 created_at 倒序；new_count 只统计 status='new'（排除 dismissed/known）。"""
    _insert_sub("ts_a", name="旧订阅", created_at=100.0, last_run=12.0)
    _insert_sub("ts_b", name="新订阅", created_at=200.0)
    _insert_item("ti_a1", "ts_a", "2401.00001", status="new")
    _insert_item("ti_a2", "ts_a", "2401.00002", status="dismissed")
    _insert_item("ti_a3", "ts_a", "2401.00003", status="known")
    _insert_item("ti_b1", "ts_b", "2401.00004", status="new")
    _insert_item("ti_b2", "ts_b", "2401.00005", status="new")
    _insert_item("ti_b3", "ts_b", "2401.00006", status="dismissed")
    r = client.get("/api/tracking/subscriptions")
    assert r.status_code == 200
    subs = r.json()["subscriptions"]
    assert [s["id"] for s in subs] == ["ts_b", "ts_a"]
    assert subs[0]["new_count"] == 2 and subs[1]["new_count"] == 1
    assert subs[0]["name"] == "新订阅" and subs[0]["enabled"] == 1
    assert subs[0]["last_run"] == 0.0 and subs[1]["last_run"] == 12.0
    assert subs[0]["created_at"] == 200.0


def test_list_subscriptions_empty_returns_empty_list(fresh_db, client):
    """无订阅时返回空列表。"""
    r = client.get("/api/tracking/subscriptions")
    assert r.status_code == 200 and r.json() == {"subscriptions": []}


# ---------- POST /api/tracking/subscriptions ----------

def test_add_subscription_trims_fields_and_supports_three_types(fresh_db, client):
    """新增订阅：name/value 裁剪空白、默认 keyword，keyword/author/category 均接受。"""
    r = client.post("/api/tracking/subscriptions",
                    json={"name": " 大模型 ", "value": " llm "})
    assert r.status_code == 200
    body = r.json()
    sid = body["subscription"]["id"]
    assert body["ok"] is True and sid.startswith("ts_")
    assert body["subscription"] == {"id": sid, "name": "大模型",
                                    "query_type": "keyword", "value": "llm"}
    row = db.query("SELECT * FROM tracking_subscriptions WHERE id=?", (sid,))[0]
    assert row["name"] == "大模型" and row["value"] == "llm"
    assert row["query_type"] == "keyword" and row["enabled"] == 1
    assert row["last_run"] == 0.0 and row["created_at"] > 0
    for qtype, value in (("author", "Ashish Vaswani"), ("category", "cs.CL")):
        r2 = client.post("/api/tracking/subscriptions",
                         json={"name": f"订阅-{qtype}", "query_type": qtype,
                               "value": value})
        assert r2.status_code == 200
        assert r2.json()["subscription"]["query_type"] == qtype
        assert r2.json()["subscription"]["value"] == value
    assert db.query("SELECT COUNT(*) c FROM tracking_subscriptions")[0]["c"] == 3


def test_add_subscription_rejects_bad_type_empty_fields_and_oversize(
        fresh_db, client):
    """输入校验：非法 query_type/空白 name 或 value → 400；超长字段 → 422；均不落库。"""
    r1 = client.post("/api/tracking/subscriptions",
                     json={"name": "x", "query_type": "doi", "value": "10.1/a"})
    assert r1.status_code == 400
    assert r1.json()["detail"] == "query_type 只支持 keyword | author | category"
    r2 = client.post("/api/tracking/subscriptions",
                     json={"name": "x", "query_type": "keyword", "value": "   "})
    assert r2.status_code == 400 and r2.json()["detail"] == "name/value 不能为空"
    r3 = client.post("/api/tracking/subscriptions",
                     json={"name": "   ", "query_type": "author", "value": "Vaswani"})
    assert r3.status_code == 400 and r3.json()["detail"] == "name/value 不能为空"
    r4 = client.post("/api/tracking/subscriptions",
                     json={"name": "n" * 81, "query_type": "keyword", "value": "x"})
    assert r4.status_code == 422
    r5 = client.post("/api/tracking/subscriptions",
                     json={"name": "n", "query_type": "keyword", "value": "v" * 201})
    assert r5.status_code == 422
    r6 = client.post("/api/tracking/subscriptions", json={"query_type": "keyword",
                                                          "value": "x"})
    assert r6.status_code == 422
    assert db.query("SELECT COUNT(*) c FROM tracking_subscriptions")[0]["c"] == 0


def test_add_subscription_max_50_limit_returns_413_then_allows_after_delete(
        fresh_db, client):
    """订阅总数上限 50：第 51 条 413；删除一条后可再新增。"""
    for i in range(50):
        _insert_sub(f"ts_{i}", name=f"订阅 {i}", created_at=float(i))
    r = client.post("/api/tracking/subscriptions",
                    json={"name": "第51条", "value": "x"})
    assert r.status_code == 413
    assert "订阅总数上限 50" in r.json()["detail"]
    assert db.query("SELECT COUNT(*) c FROM tracking_subscriptions")[0]["c"] == 50
    assert client.delete("/api/tracking/subscriptions/ts_0").status_code == 200
    r2 = client.post("/api/tracking/subscriptions",
                     json={"name": "第51条", "value": "x"})
    assert r2.status_code == 200
    assert db.query("SELECT COUNT(*) c FROM tracking_subscriptions")[0]["c"] == 50
    assert db.query("SELECT id FROM tracking_subscriptions WHERE name='第51条'")


def test_add_subscription_allows_duplicates_with_distinct_ids(fresh_db, client):
    """同名同值重复提交当前允许（不去重）：两次均成功且 id 不同、两条都保留。"""
    payload = {"name": "重复订阅", "query_type": "keyword", "value": "transformer"}
    r1 = client.post("/api/tracking/subscriptions", json=payload)
    r2 = client.post("/api/tracking/subscriptions", json=payload)
    assert r1.status_code == r2.status_code == 200
    id1 = r1.json()["subscription"]["id"]
    id2 = r2.json()["subscription"]["id"]
    assert id1 != id2
    ids = [s["id"] for s in client.get("/api/tracking/subscriptions").json()[
        "subscriptions"]]
    assert {id1, id2} <= set(ids)
    assert db.query("SELECT COUNT(*) c FROM tracking_subscriptions")[0]["c"] == 2


# ---------- DELETE /api/tracking/subscriptions/{id} ----------

def test_delete_subscription_removes_only_own_items_and_404_missing(fresh_db, client):
    """删除订阅级联清除其 tracked_items，不影响其他订阅；重复删/删不存在 → 404。"""
    _insert_sub("ts_a", name="A", created_at=1.0)
    _insert_sub("ts_b", name="B", created_at=2.0)
    _insert_item("ti_a1", "ts_a", "2401.00001")
    _insert_item("ti_a2", "ts_a", "2401.00002")
    _insert_item("ti_b1", "ts_b", "2401.00003")
    r = client.delete("/api/tracking/subscriptions/ts_a")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert db.query("SELECT id FROM tracking_subscriptions WHERE id='ts_a'") == []
    assert db.query("SELECT id FROM tracked_items WHERE sub_id='ts_a'") == []
    assert [r["id"] for r in db.query(
        "SELECT id FROM tracked_items WHERE sub_id='ts_b'")] == ["ti_b1"]
    r2 = client.delete("/api/tracking/subscriptions/ts_a")
    assert r2.status_code == 404 and r2.json()["detail"] == "订阅不存在"
    r3 = client.delete("/api/tracking/subscriptions/ts_nope")
    assert r3.status_code == 404


# ---------- POST /api/tracking/refresh ----------

def test_refresh_all_and_single_delegate_to_tracker(fresh_db, client, monkeypatch):
    """手动刷新：无参传 sub_id=None（全部启用）；带 sub_id 校验启用后透传。"""
    _insert_sub("ts_a", name="A", created_at=1.0)
    _insert_sub("ts_b", name="B", created_at=2.0)
    _insert_sub("ts_disabled", name="停用", enabled=0, created_at=3.0)
    calls = []
    stub = [{"sub_id": "ts_a", "channel": "atom", "fetched": 3, "added": 1,
             "deduped": 2}]

    def fake_refresh_all(sub_id=None):
        calls.append(sub_id)
        return stub

    monkeypatch.setattr(tracker, "refresh_all", fake_refresh_all)
    r1 = client.post("/api/tracking/refresh")
    assert r1.status_code == 200 and r1.json() == {"results": stub}
    assert calls == [None]
    r2 = client.post("/api/tracking/refresh", params={"sub_id": "ts_a"})
    assert r2.status_code == 200 and r2.json() == {"results": stub}
    assert calls == [None, "ts_a"]
    r3 = client.post("/api/tracking/refresh", params={"sub_id": "ts_b"})
    assert r3.status_code == 200 and calls[-1] == "ts_b"
    assert "ts_disabled" not in calls


def test_refresh_missing_or_disabled_subscription_returns_404(
        fresh_db, client, monkeypatch):
    """刷新不存在的订阅 / 已停用（enabled=0）的订阅 → 404，不调用 refresh_all。"""
    _insert_sub("ts_disabled", name="停用", enabled=0)
    calls = []
    monkeypatch.setattr(tracker, "refresh_all", lambda sub_id=None: calls.append(sub_id))
    r1 = client.post("/api/tracking/refresh", params={"sub_id": "ts_missing"})
    assert r1.status_code == 404 and r1.json()["detail"] == "订阅不存在"
    r2 = client.post("/api/tracking/refresh", params={"sub_id": "ts_disabled"})
    assert r2.status_code == 404
    assert calls == []


def test_refresh_upstream_failure_returns_502_and_keeps_subscription(
        fresh_db, client, monkeypatch):
    """发现层刷新抛错 → 502 带异常类型；订阅记录原样保留（不因上游失败丢订阅）。"""
    _insert_sub("ts_a", name="保留我", value="llm", created_at=1.0)
    monkeypatch.setattr(tracker, "refresh_all",
                        lambda sub_id=None: (_ for _ in ()).throw(
                            RuntimeError("upstream down")))
    r = client.post("/api/tracking/refresh")
    assert r.status_code == 502
    assert r.json()["detail"] == "刷新失败：RuntimeError: upstream down"
    subs = client.get("/api/tracking/subscriptions").json()["subscriptions"]
    assert [(s["id"], s["name"], s["value"]) for s in subs] == [
        ("ts_a", "保留我", "llm")]


# ---------- /items 与 dismiss ----------

def test_dismiss_item_marks_dismissed_and_missing_returns_404(fresh_db, client):
    """忽略条目：状态置 dismissed 且从 new 列表消失；不存在条目 404。"""
    _insert_sub("ts_a", name="A")
    _insert_item("ti_1", "ts_a", "2401.00001", status="new")
    _insert_item("ti_2", "ts_a", "2401.00002", status="new")
    r = client.post("/api/tracking/items/ti_1/dismiss")
    assert r.status_code == 200 and r.json() == {"ok": True}
    row = db.query("SELECT status FROM tracked_items WHERE id='ti_1'")[0]
    assert row["status"] == "dismissed"
    items_new = client.get("/api/tracking/items",
                           params={"sub_id": "ts_a", "status": "new"}).json()["items"]
    assert [i["id"] for i in items_new] == ["ti_2"]
    r2 = client.post("/api/tracking/items/ti_missing/dismiss")
    assert r2.status_code == 404 and r2.json()["detail"] == "条目不存在"
