"""tracked_items.citation_count 默认值回归：新入库必须为 NULL（待懒补），不得是 0。

背景：推荐 `recommend._enrich_tracked` 只对 `citation_count IS NULL` 的行做 S2 懒补；
0 会被 `_score_candidate` 当成已知引用数算出最低分且永远不会被回填。
本文件用 tmp_path 独立库（不碰 data/），feed 全打桩、不出网。
"""
from __future__ import annotations

import threading
import time

import pytest

from app import db
from app.agents import tracker
from app.config import settings


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """独立 tmp_path 库：init_db() 建全 schema（含 tracked_items 迁移列）。"""
    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tracked.db")
    old_local = rt._local
    rt._local = threading.local()
    db.init_db()
    yield tmp_path
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()
    rt._local = old_local


def _sub(sid: str = "ts_cit") -> dict:
    with db.tx() as c:
        c.execute("INSERT INTO tracking_subscriptions(id,name,query_type,value,created_at,"
                  "last_run) VALUES(?,?,?,?,?,?)",
                  (sid, "citation-default", "author", "Tester", time.time(), 0.0))
    return {"id": sid, "name": "citation-default", "query_type": "author",
            "value": "Tester", "last_run": 0.0}


def _item(arxiv_id: str = "2401.12345", title: str = "Graph Tracking Paper") -> dict:
    return {"arxiv_id": arxiv_id, "title": title, "authors": ["A Tester"],
            "published": "2026-12-20", "abstract": "Abstract text for the tracked item."}


def _stub_feed(monkeypatch, items: list[dict]) -> None:
    monkeypatch.setattr(tracker, "_fetch_sickle", lambda *a, **k: None)
    monkeypatch.setattr(tracker, "_fetch_atom", lambda *a, **k: list(items))
    monkeypatch.setattr(settings, "tracking_max_items", 20)


# 推荐懒补名单的 SELECT（与 app/agents/recommend.py 候选查询同形；NULL = 待回填）
_LAZY_SQL = ("SELECT id, arxiv_id, title, published, abstract, citation_count, venue "
             "FROM tracked_items WHERE status='new' ORDER BY added_at DESC LIMIT 60")


def test_tracker_refresh_new_row_has_null_citation_and_enters_lazy_backfill(
        fresh_db, monkeypatch):
    """从零 init_db 后走 tracker 入库：新行 citation_count IS NULL，且出现在推荐懒补名单。"""
    sub = _sub()
    _stub_feed(monkeypatch, [_item()])
    out = tracker.refresh_subscription(sub)
    assert out["added"] == 1 and out["deduped"] == 0

    row = db.query("SELECT arxiv_id, status, citation_count, abstract FROM tracked_items "
                   "WHERE sub_id=?", (sub["id"],))[0]
    assert row["arxiv_id"] == "2401.12345" and row["status"] == "new"
    assert row["citation_count"] is None, "新入库行必须 NULL（待 S2 懒补）"
    assert row["abstract"] == "Abstract text for the tracked item."

    candidates = db.query(_LAZY_SQL)
    missing = [r["arxiv_id"] for r in candidates
               if r["citation_count"] is None and r["arxiv_id"]][:20]
    assert "2401.12345" in missing, "新入库条目必须进入 recommend 的懒补名单"
    sql_missing = db.query("SELECT arxiv_id FROM tracked_items "
                           "WHERE citation_count IS NULL AND arxiv_id != ''")
    assert [r["arxiv_id"] for r in sql_missing] == ["2401.12345"]


def test_tracker_insert_two_rows_twice_keeps_citation_null(fresh_db, monkeypatch):
    """refresh 两次（两条目入库→去重跳过）：两行都存在且 citation_count 均为 NULL。"""
    sub = _sub()
    items = [_item("2401.11111", "Graph Paper A"), _item("2401.22222", "Graph Paper B")]
    _stub_feed(monkeypatch, items)

    first = tracker.refresh_subscription(sub)
    assert first["added"] == 2 and first["deduped"] == 0
    second = tracker.refresh_subscription(sub)
    assert second["added"] == 0 and second["deduped"] == 2, "UNIQUE(sub_id, arxiv_id) 去重"
    rows = db.query("SELECT arxiv_id, citation_count FROM tracked_items WHERE sub_id=? "
                    "ORDER BY arxiv_id", (sub["id"],))
    assert [r["arxiv_id"] for r in rows] == ["2401.11111", "2401.22222"]
    assert all(r["citation_count"] is None for r in rows)


def test_explicit_null_insert_overrides_old_default_zero_schema(fresh_db, monkeypatch):
    """按旧 schema（citation_count INTEGER DEFAULT 0）建表：新 INSERT 显式 NULL 仍覆盖默认值。"""
    with db.tx() as c:
        c.execute("DROP TABLE tracked_items")
        c.execute("""
        CREATE TABLE tracked_items (
          id TEXT PRIMARY KEY, sub_id TEXT NOT NULL, arxiv_id TEXT NOT NULL,
          title TEXT DEFAULT '', published TEXT DEFAULT '', authors TEXT DEFAULT '[]',
          status TEXT DEFAULT 'new', added_at REAL NOT NULL,
          abstract TEXT DEFAULT '', citation_count INTEGER DEFAULT 0,
          venue TEXT DEFAULT '', UNIQUE(sub_id, arxiv_id))""")
        c.execute("INSERT INTO tracked_items(id,sub_id,arxiv_id,title,published,authors,"
                  "status,added_at,abstract,venue) VALUES('ti_old','ts_old','1700.00001',"
                  "'Old Row','2020-01-01','[]','new',1.0,'','')")
    old_row = db.query("SELECT citation_count FROM tracked_items WHERE id='ti_old'")[0]
    assert old_row["citation_count"] == 0, "旧 schema 的 DEFAULT 0 对旧行生效（夹具前提）"

    sub = _sub("ts_new")
    _stub_feed(monkeypatch, [_item("2401.33333", "Graph Paper C")])
    out = tracker.refresh_subscription(sub)
    assert out["added"] == 1
    new_row = db.query("SELECT arxiv_id, citation_count FROM tracked_items "
                       "WHERE sub_id='ts_new'")[0]
    assert new_row["arxiv_id"] == "2401.33333"
    assert new_row["citation_count"] is None, "显式写 NULL，不依赖（也不受制于）建表默认值"
    lazy = db.query("SELECT arxiv_id FROM tracked_items WHERE citation_count IS NULL "
                    "AND arxiv_id != ''")
    assert [r["arxiv_id"] for r in lazy] == ["2401.33333"], "0 的旧行不进懒补名单，新行进"
