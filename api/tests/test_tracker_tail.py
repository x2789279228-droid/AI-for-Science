"""arXiv 追踪补测（A4-b 任务2）：Sickle 通道异常分类/空列表/限流/字段映射与类目降试、
Atom 回退去重时补齐摘要、调度循环一轮成功/失败后干净退出（无残留线程）、list_items
status 过滤、dismiss_item 存在/不存在/重复。全部打桩、不出网、独立 tmp_path SQLite。"""
from __future__ import annotations

import sys
import threading
import types

import pytest

from app import db
from app.agents import tracker


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """密闭：任何真实 socket 连接立即失败（Sickle/httpx 全部打桩）。"""
    import socket

    def _blocked(*args, **kwargs):
        raise AssertionError("测试禁止真实出网")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


@pytest.fixture()
def fresh_db(monkeypatch, tmp_path):
    """独立 tmp_path SQLite（含 tracked_items 的迁移列）；结束时关闭测试线程连接。"""
    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "a4b_tracker.db"))
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


# ---------- _fetch_sickle ----------

def _install_fake_sickle(monkeypatch, list_impl, init_log=None):
    """把 sys.modules['sickle'] 换成假模块：只暴露 Sickle，ListRecords 走 list_impl。"""
    class FakeSickle:
        def __init__(self, endpoint, **kw):
            if init_log is not None:
                init_log.append((endpoint, kw))

        def ListRecords(self, **kw):
            return list_impl(**kw)

    mod = types.SimpleNamespace(Sickle=FakeSickle)
    monkeypatch.setitem(sys.modules, "sickle", mod)


def _rec(identifier: str, *, deleted: bool = False, meta: dict | None = None):
    return types.SimpleNamespace(
        header=types.SimpleNamespace(identifier=identifier, deleted=deleted),
        metadata=meta if meta is not None else {})


def test_fetch_sickle_missing_dependency_returns_none(monkeypatch):
    """sickle 未安装（ImportError）→ 返回 None 交由 Atom 回退。"""
    monkeypatch.setitem(sys.modules, "sickle", None)
    assert tracker._fetch_sickle("cs.CL", "2026-11-01", 5) is None


def test_fetch_sickle_maps_records_and_skips_deleted_or_unparsable(monkeypatch):
    """正常记录映射字段（版本号剥离/作者截 8/摘要截 800）；deleted 与不可解析 id 跳过。"""
    inits = []
    records = [
        _rec("oai:arXiv.org:2401.00001v2", meta={
            "title": ["Graph Neural Tracking"],
            "creator": [f"A{i}" for i in range(10)],
            "date": ["2026-11-08T00:00:00Z"],
            "description": ["x" * 900]}),
        _rec("oai:arXiv.org:2401.00002v1", deleted=True,
             meta={"title": ["Deleted Paper"]}),
        _rec("oai:not-arxiv:12345", meta={"title": ["Other Repo"]}),
        _rec("oai:arXiv.org:2401.00003v1", meta=None),
    ]
    seen_kwargs = {}

    def list_impl(**kw):
        seen_kwargs.update(kw)
        return iter(records)

    _install_fake_sickle(monkeypatch, list_impl, inits)
    out = tracker._fetch_sickle("cs.CL", "2026-11-01", 10)
    assert out is not None and len(out) == 2
    assert inits and inits[0][0] == tracker._OAI_ENDPOINT
    assert inits[0][1] == {"max_retries": 1, "timeout": 30}
    assert seen_kwargs == {"metadataPrefix": "oai_dc", "set": "cs.CL", "from": "2026-11-01"}
    first, second = out
    assert first["arxiv_id"] == "2401.00001"
    assert first["title"] == "Graph Neural Tracking"
    assert first["authors"] == [f"A{i}" for i in range(8)] and len(first["authors"]) == 8
    assert first["published"] == "2026-11-08"
    assert len(first["abstract"]) == 800
    assert second["arxiv_id"] == "2401.00003"
    assert second["title"] == "" and second["authors"] == []
    assert second["published"] == "" and second["abstract"] == ""


def test_fetch_sickle_empty_records_returns_empty_list_not_none(monkeypatch):
    """Sickle 可用但暂无新记录：返回空列表（区别于失败 None，未触发回退）。"""
    _install_fake_sickle(monkeypatch, lambda **kw: iter([]))
    assert tracker._fetch_sickle("cs.CL", "2026-11-01", 5) == []


def test_fetch_sickle_limit_stops_iteration_early(monkeypatch):
    """limit=3 且 5 条有效记录：只输出前 3 条并在第 3 条后停止迭代。"""
    yielded = []

    def gen(**kw):
        for i in range(5):
            yielded.append(i)
            yield _rec(f"oai:arXiv.org:2401.0000{i+1}v1",
                       meta={"title": [f"T{i}"], "creator": ["A"],
                             "date": ["2026-11-01"], "description": ["d"]})

    _install_fake_sickle(monkeypatch, gen)
    out = tracker._fetch_sickle("cs.CL", "2026-11-01", 3)
    assert [e["title"] for e in out] == ["T0", "T1", "T2"]
    assert yielded == [0, 1, 2], "达到 limit 后应立即停止消费迭代器"


def test_fetch_sickle_timeout_http_error_and_feed_parse_failure_return_none(
        monkeypatch):
    """ListRecords 抛超时 / 非 200 / feed 解析失败：均返回 None 且不重试顶层类目。"""
    for exc in (TimeoutError("read timed out"), RuntimeError("HTTP 500 Internal"),
                Exception("xml syntax error in feed")):
        calls = []

        def list_impl(_exc=exc, _calls=calls, **kw):
            _calls.append(kw.get("set"))
            raise _exc

        _install_fake_sickle(monkeypatch, list_impl)
        out = tracker._fetch_sickle("cs.CL", "2026-11-01", 5)
        assert out is None, f"{type(exc).__name__} 应回退 Atom"
        assert calls == ["cs.CL"], "非 BadArgument 类错误不得降试顶层类目"


def test_fetch_sickle_bad_argument_retries_top_level_category(monkeypatch):
    """子类目 BadArgument/Set does not exist：自动降试顶层类目 cs 并成功返回。"""
    calls = []
    records = [_rec("oai:arXiv.org:2402.00001v1",
                    meta={"title": ["Top Level"], "creator": ["A"],
                          "date": ["2026-11-02"], "description": ["d"]})]

    def list_impl(**kw):
        calls.append(kw["set"])
        if kw["set"] == "cs.CL":
            raise RuntimeError("BadArgument: Set does not exist")
        return iter(records)

    _install_fake_sickle(monkeypatch, list_impl)
    out = tracker._fetch_sickle("cs.CL", "2026-11-01", 5)
    assert calls == ["cs.CL", "cs"]
    assert out is not None and len(out) == 1
    assert out[0]["title"] == "Top Level"


def test_fetch_sickle_top_level_retry_failure_still_returns_none(monkeypatch):
    """降试顶层类目后仍失败：停止尝试并返回 None，不再无限重试。"""
    calls = []

    def list_impl(**kw):
        calls.append(kw["set"])
        raise RuntimeError("BadArgument: Set does not exist")

    _install_fake_sickle(monkeypatch, list_impl)
    assert tracker._fetch_sickle("cs.CL", "2026-11-01", 5) is None
    assert calls == ["cs.CL", "cs"]


# ---------- refresh_subscription / list_items / dismiss_item ----------

def _seed_sub(sid: str = "ts_a", *, qtype: str = "category", value: str = "cs.CL") -> dict:
    with db.tx() as c:
        c.execute("INSERT INTO tracking_subscriptions(id,name,query_type,value,created_at,"
                  "last_run) VALUES(?,?,?,?,?,?)",
                  (sid, "订阅", qtype, value, 1.0, 0.0))
    return {"id": sid, "name": "订阅", "query_type": qtype, "value": value,
            "last_run": 0.0, "enabled": 1}


def test_refresh_subscription_fills_abstract_for_deduped_existing_item(
        fresh_db, monkeypatch):
    """已入库条目缺摘要且刷新再次遇到：INSERT OR IGNORE 跳过但补写 abstract（L156）。"""
    sub = _seed_sub()
    with db.tx() as c:
        c.execute("INSERT INTO tracked_items(id,sub_id,arxiv_id,title,published,authors,"
                  "abstract,status,added_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  ("ti_old", sub["id"], "2401.00001", "Old", "2026-11-01", "[]",
                   "", "new", 1.0))
    monkeypatch.setattr(tracker.settings, "tracking_max_items", 10)
    monkeypatch.setattr(tracker, "_fetch_sickle", lambda *a, **k: None)
    monkeypatch.setattr(tracker, "_fetch_atom", lambda *a, **k: [{
        "arxiv_id": "2401.00001", "title": "New Title", "authors": ["A"],
        "published": "2026-11-02", "abstract": "补齐的摘要"}])
    r = tracker.refresh_subscription(sub)
    assert r["added"] == 0 and r["deduped"] == 1 and r["channel"] == "atom"
    row = db.query("SELECT abstract, title FROM tracked_items WHERE id='ti_old'")[0]
    assert row["abstract"] == "补齐的摘要"
    assert row["title"] == "Old", "去重命中不覆盖旧标题/不改 id"
    assert db.query("SELECT COUNT(*) c FROM tracked_items")[0]["c"] == 1


def test_list_items_filters_by_status_and_parses_authors(fresh_db):
    """list_items：status 条件生效（L209）；authors JSON 宽松解析；limit 钳制。"""
    with db.tx() as c:
        for i, (status, authors) in enumerate((("new", '["A","B"]'),
                                                ("dismissed", "not-json"))):
            c.execute("INSERT INTO tracked_items(id,sub_id,arxiv_id,title,published,"
                      "authors,abstract,status,added_at) VALUES(?,?,?,?,?,?,?,?,?)",
                      (f"ti_{i}", "ts_x", f"2401.0000{i}", f"T{i}", "2026-11-01",
                       authors, "", status, float(i)))
    new_only = tracker.list_items(status="new")
    assert [r["id"] for r in new_only] == ["ti_0"]
    assert new_only[0]["authors"] == ["A", "B"]
    all_rows = tracker.list_items()
    assert {r["id"] for r in all_rows} == {"ti_0", "ti_1"}
    bad = next(r for r in all_rows if r["id"] == "ti_1")
    assert bad["authors"] == [], "损坏的 authors JSON 宽松解析为空列表"
    assert len(tracker.list_items(limit=0)) == 1, "limit 下限钳到 1"
    assert len(tracker.list_items(limit=9999)) == 2


def test_dismiss_item_existing_repeat_and_missing(fresh_db):
    """dismiss_item：存在 → True 且状态 dismissed；再次 dismiss 仍幂等；不存在 → False。"""
    with db.tx() as c:
        c.execute("INSERT INTO tracked_items(id,sub_id,arxiv_id,title,published,"
                  "authors,abstract,status,added_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  ("ti_1", "ts_x", "2401.00001", "T", "2026-11-01", "[]", "",
                   "new", 1.0))
    assert tracker.dismiss_item("ti_1") is True
    row = db.query("SELECT status FROM tracked_items WHERE id='ti_1'")[0]
    assert row["status"] == "dismissed"
    assert tracker.dismiss_item("ti_1") is True, "已 dismiss 再 dismiss 仍命中该行，幂等"
    assert tracker.list_items(status="new") == []
    assert [i["status"] for i in tracker.list_items()] == ["dismissed"]
    assert tracker.dismiss_item("no_such_item") is False


# ---------- 调度 loop（一轮即停，无残留线程） ----------

class _OneRoundStop:
    """假停止事件：第一次 wait 返回 False（跑一轮），第二次返回 True（干净退出）。"""

    def __init__(self):
        self.calls = 0
        self.set_called = False

    def clear(self):
        pass

    def wait(self, timeout=None):
        self.calls += 1
        return self.calls > 1

    def set(self):
        self.set_called = True


def _run_worker_one_round(monkeypatch, refresh_impl):
    fake_stop = _OneRoundStop()
    monkeypatch.setattr(tracker, "_stop", fake_stop)
    monkeypatch.setattr(tracker, "_worker", None)
    monkeypatch.setattr(tracker.settings, "tracking_interval_s", 0.01)
    monkeypatch.setattr(tracker, "refresh_all", refresh_impl)
    before = set(threading.enumerate())
    assert tracker.start_tracking_worker() is True
    worker = tracker._worker
    assert worker is not None and worker.name == "arxiv-tracking"
    worker.join(timeout=3)
    assert not worker.is_alive(), "一轮后应干净退出（不留存活线程）"
    after = set(threading.enumerate())
    assert worker not in after and after - before == set(), "不得新增存活线程"
    assert fake_stop.calls == 2
    assert not fake_stop.set_called


def test_tracking_worker_loop_runs_one_round_and_exits_cleanly(monkeypatch):
    """loop 成功跑一轮 refresh_all（覆盖 L185-186）后停止事件置位并干净退出。"""
    calls = []
    _run_worker_one_round(monkeypatch, lambda: calls.append(1))
    assert calls == [1]


def test_tracking_worker_loop_swallows_round_exception_and_exits_cleanly(monkeypatch):
    """单轮 refresh_all 抛异常只记 warning，不断链也不抛（覆盖 L187-189），线程干净退出。"""
    calls = []

    def fail():
        calls.append(1)
        raise RuntimeError("upstream down")

    _run_worker_one_round(monkeypatch, fail)
    assert calls == [1]
