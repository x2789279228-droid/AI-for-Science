"""S2 外部被引计数缓存补测（A4-f）：`insights.common._external_citation_counts`
在打桩下覆盖成功解析/回写缓存/TTL 命中与过期重请求/失败降级/空输入/非法 meta_json/
id 去重与 strip。全程离线（httpx.post 打桩 + socket 拦截），独立 tmp_path SQLite。"""
from __future__ import annotations

import json
import threading
import time

import httpx
import pytest

from app import db
from app.agents.insights import common


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """密闭：任何真实 socket 连接立即失败（httpx.post 由各用例显式打桩）。"""
    import socket

    def _blocked(*args, **kwargs):
        raise AssertionError("测试禁止真实出网")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """独立 tmp_path 库（照 test_tracked_citation_default.fresh_db）：收尾关连接并恢复原 _local。"""
    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "insights_cit.db")
    old_local = rt._local
    rt._local = threading.local()
    db.init_db()
    yield tmp_path
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()
    rt._local = old_local


def _seed_paper(pid: str, arxiv_id: str, meta_json: str = "{}") -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,created_at,"
                  "arxiv_id,meta_json) VALUES(?,?,?,?,?,?,?)",
                  (pid, f"Paper {pid}", "", f"h_{pid}", 0.0, arxiv_id, meta_json))


class _Resp:
    def __init__(self, payload):
        self._payload = payload
        self.raise_called = False

    def raise_for_status(self):
        self.raise_called = True

    def json(self):
        return self._payload


def _meta(pid: str) -> dict:
    row = db.query("SELECT meta_json FROM papers WHERE id=?", (pid,))[0]
    return json.loads(row["meta_json"])


# ---------- 成功解析 + 回写缓存 ----------

def test_external_counts_parses_success_and_writes_cache(fresh_db, monkeypatch):
    """成功响应解析：null 与无 ArXiv 条目跳过；命中 id 返回计数并回写
    papers.meta_json.s2_citations={ts, counts}；调用参数为 S2 batch 协议。"""
    _seed_paper("p1", "1706.03762")
    calls = []

    def fake_post(url, **kw):
        calls.append((url, kw))
        return _Resp([
            {"externalIds": {"ArXiv": "1706.03762"}, "citationCount": 12345},
            None,
            {"externalIds": {"DOI": "10.x/no-arxiv"}, "citationCount": 999},
        ])

    monkeypatch.setattr(httpx, "post", fake_post)
    out = common._external_citation_counts(
        ["1706.03762", "1810.04805", "2401.11111"])
    assert out == {"1706.03762": 12345}
    assert len(calls) == 1
    url, kw = calls[0]
    assert url == "https://api.semanticscholar.org/graph/v1/paper/batch"
    assert kw["params"] == {"fields": "externalIds,citationCount"}
    assert kw["json"] == {"ids": ["ARXIV:1706.03762", "ARXIV:1810.04805",
                                  "ARXIV:2401.11111"]}
    assert kw["timeout"] == 25
    meta = _meta("p1")
    cache = meta["s2_citations"]
    assert cache["counts"] == {"1706.03762": 12345}
    assert isinstance(cache["ts"], float) and cache["ts"] > 0


# ---------- TTL 命中 / 过期重请求 ----------

def test_external_counts_ttl_hit_skips_request_and_expired_refetches(
        fresh_db, monkeypatch):
    """缓存未过期：再调不再发请求并返回缓存值；ts 过期后重请求并更新缓存。"""
    _seed_paper("p1", "1706.03762")
    calls = []

    def fake_post(url, **kw):
        calls.append(kw["json"]["ids"])
        count = 12345 if len(calls) == 1 else 54321
        return _Resp([{"externalIds": {"ArXiv": "1706.03762"},
                       "citationCount": count}])

    monkeypatch.setattr(httpx, "post", fake_post)
    first = common._external_citation_counts(["1706.03762"])
    assert first == {"1706.03762": 12345} and len(calls) == 1
    ts_fresh = _meta("p1")["s2_citations"]["ts"]

    second = common._external_citation_counts(["1706.03762"])
    assert second == {"1706.03762": 12345} and len(calls) == 1, "TTL 内不得再请求"
    assert _meta("p1")["s2_citations"]["ts"] == ts_fresh

    expired = {"s2_citations": {
        "ts": time.time() - common._S2_CIT_TTL - 1,
        "counts": {"1706.03762": 12345}}}
    with db.tx() as c:
        c.execute("UPDATE papers SET meta_json=? WHERE id=?",
                  (json.dumps(expired), "p1"))
    third = common._external_citation_counts(["1706.03762"])
    assert third == {"1706.03762": 54321} and len(calls) == 2, "过期必须重请求"
    cached = _meta("p1")["s2_citations"]
    assert cached["counts"] == {"1706.03762": 54321}
    assert cached["ts"] > time.time() - 60


# ---------- 失败降级 / 空输入 ----------

def test_external_counts_failure_returns_empty_dict_without_raising(
        fresh_db, monkeypatch):
    """httpx.ConnectError → 返回 {}、不抛出、不写缓存。"""
    _seed_paper("p1", "1706.03762")

    def fake_post(url, **kw):
        raise httpx.ConnectError("network down")

    monkeypatch.setattr(httpx, "post", fake_post)
    assert common._external_citation_counts(["1706.03762"]) == {}
    assert _meta("p1") == {}


def test_external_counts_empty_or_whitespace_ids_no_request(fresh_db, monkeypatch):
    """空列表 / 全空白 id → 直接返回 {}，零请求、零 DB 依赖。"""
    monkeypatch.setattr(httpx, "post",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("空输入不应请求 S2")))
    assert common._external_citation_counts([]) == {}
    assert common._external_citation_counts(["", "   ", "\t", None]) == {}


# ---------- 非法 meta_json / id 去重与 strip ----------

def test_external_counts_invalid_meta_json_row_skipped_and_repaired(
        fresh_db, monkeypatch):
    """meta_json 非法 JSON 的行被跳过解析（不崩），仍按未缓存 id 请求并在命中后写回合法缓存。"""
    _seed_paper("p_bad", "2401.00010", meta_json="{bad json")
    _seed_paper("p_good", "2401.00011", meta_json="{}")

    def fake_post(url, **kw):
        return _Resp([
            {"externalIds": {"ArXiv": "2401.00010"}, "citationCount": 7},
            {"externalIds": {"ArXiv": "2401.00011"}, "citationCount": 8},
        ])

    monkeypatch.setattr(httpx, "post", fake_post)
    out = common._external_citation_counts(["2401.00010", "2401.00011"])
    assert out == {"2401.00010": 7, "2401.00011": 8}
    assert _meta("p_bad")["s2_citations"]["counts"] == {"2401.00010": 7}
    assert _meta("p_good")["s2_citations"]["counts"] == {"2401.00011": 8}


def test_external_counts_dedups_and_strips_ids(fresh_db, monkeypatch):
    """输入 id 去空白/去重/跳过空白；只按唯一 id 请求一次 S2。"""
    _seed_paper("p1", "1706.03762")
    seen = []

    def fake_post(url, **kw):
        seen.append(kw["json"]["ids"])
        return _Resp([{"externalIds": {"ArXiv": "1706.03762"},
                       "citationCount": 12345}])

    monkeypatch.setattr(httpx, "post", fake_post)
    out = common._external_citation_counts(
        [" 1706.03762 ", "1706.03762", "   ", ""])
    assert out == {"1706.03762": 12345}
    assert seen == [["ARXIV:1706.03762"]]
