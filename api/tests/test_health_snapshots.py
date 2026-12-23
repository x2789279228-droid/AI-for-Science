"""health_snapshots（健康分日快照）口径测试。

- record：按日 upsert（date 主键），一小时内不重写；样本不足 / 置灰的日子也记（total 为空）；
  任何写入失败都不抛（快照是增强，不能拖垮报告）；
- history：近 30 天升序；
- change（纯函数）：最近一条有总分的快照 vs ≥7 天前最近一条有总分的快照；跌幅 > 0.05 标
  regression 并按 权重×Δ值 归因；没有可比基准时如实说明原因。
会话库共用：写入用 2030 年的日期，finally 清理。
"""
import time

import pytest

from app.services import health_snapshots as hs

_DAY = 86400
_W = {"grounded": 0.2, "performance": 0.1}


def _rep(total=0.9, **extra):
    return {"total": total, "runtime_total": 0.9,
            "coverage": 1.0, "scores": {"grounded": {"value": 0.8, "n": 10, "state": "ok"}},
            "alerts": [{"key": "k", "level": "warn", "detail": "d"}],
            "insufficient": total is None, "greyed": False, **extra}


def _wipe(dates):
    from app import db
    with db.tx() as c:
        for d in dates:
            c.execute("DELETE FROM health_snapshots WHERE date=?", (d,))


def test_record_is_idempotent_per_day_and_throttled():
    base = time.mktime((2030, 1, 1, 10, 0, 0, 0, 0, -1))
    dates = ("2030-01-01", "2030-01-02")
    try:
        assert hs.record(_rep(0.9), now=base) is True
        assert hs.record(_rep(0.95), now=base + 60) is False            # 一小时内不重写
        assert hs.record(_rep(0.95), now=base + 3601) is True           # 同日 upsert
        rows = hs.history(now=base + 7200)
        assert [r["date"] for r in rows] == ["2030-01-01"]
        assert rows[0]["total"] == 0.95 and rows[0]["git_head"] == hs.git_head()
        assert rows[0]["scores"]["grounded"] == {"value": 0.8, "n": 10, "state": "ok"}
        assert rows[0]["alerts"] == [{"key": "k", "level": "warn", "detail": "d"}]
        assert hs.record(_rep(None), now=base + _DAY) is True           # 次日新行；样本不足也记
        rows = hs.history(now=base + _DAY + 60)
        assert [r["date"] for r in rows] == list(dates)
        assert rows[1]["total"] is None and rows[1]["insufficient"] is True
        assert hs.history(now=base + 40 * _DAY) == []                   # 超过 30 天不取
    finally:
        _wipe(dates)


def test_record_and_history_swallow_db_failures(monkeypatch):
    """表缺失 / 写锁：快照失败不能拖垮报告。"""
    from app import db

    def boom():
        raise RuntimeError("no such table")
    monkeypatch.setattr(db, "tx", boom)
    monkeypatch.setattr(db, "query", boom)
    assert hs.record(_rep(0.5), now=time.time()) is False
    assert hs.history() == []


def test_git_head_is_short_hash_or_empty():
    head = hs.git_head()
    assert isinstance(head, str) and len(head) <= 12


def _snap(ts, total, grounded, performance):
    return {"date": time.strftime("%Y-%m-%d", time.localtime(ts)), "ts": ts, "total": total,
            "git_head": "abc0001",
            "scores": {"grounded": {"value": grounded}, "performance": {"value": performance}}}


def test_change_detects_regression_and_attributes_it():
    now = time.time()
    hist = [
        _snap(now - 8 * _DAY, 0.90, 0.85, 0.80),      # ≥7 天前最近一条 → 基准
        _snap(now - 3 * _DAY, 0.88, 0.84, 0.75),
        _snap(now - 3600, 0.84, 0.70, 0.60),          # 当前
    ]
    ch = hs.change(hist, now=now, weights=_W)
    assert ch["delta"] == -0.06 and ch["regression"] is True
    assert ch["from"] == 0.90 and ch["to"] == 0.84
    assert [d["key"] for d in ch["drivers"]] == ["grounded", "performance"]
    assert ch["drivers"][0] == {"key": "grounded", "delta_value": -0.15, "impact": -0.03}
    assert ch["drivers"][1]["impact"] == -0.02
    # 跌幅未超 5 分：不是回归
    flat = [hist[0], {**hist[2], "total": 0.87}]
    assert hs.change(flat, now=now, weights=_W)["regression"] is False


def test_change_is_honest_without_baseline():
    now = time.time()
    assert "暂无可比快照" in hs.change([], now=now)["reason"]
    only_new = [_snap(now - 3600, 0.9, 0.8, 0.8)]           # 上线未满 7 天
    ch = hs.change(only_new, now=now, weights=_W)
    assert ch["delta"] is None and ch["regression"] is False and "未满" in ch["reason"]
    stale_cur = [_snap(now - 9 * _DAY, 0.9, 0.8, 0.8), _snap(now - 3 * _DAY, 0.7, 0.5, 0.5)]
    ch2 = hs.change(stale_cur, now=now, weights=_W)
    assert ch2["delta"] is None and "近两天" in ch2["reason"]
    # 当日样本不足（total 为空）不算「当前」：取最近一条有总分的
    with_gap = [_snap(now - 8 * _DAY, 0.9, 0.8, 0.8), _snap(now - 3600, 0.85, 0.75, 0.8),
                _snap(now - 60, None, 0.75, 0.8)]
    assert hs.change(with_gap, now=now, weights=_W)["to"] == 0.85


@pytest.mark.parametrize("bad", [None, "not-json"])
def test_history_tolerates_corrupt_json(monkeypatch, bad):
    from app import db
    row = {"date": "2030-02-01", "ts": 1.0, "total": 0.5, "runtime_total": 0.5, "coverage": 1.0,
           "scores_json": bad, "alerts_json": bad, "insufficient": 0, "greyed": 0,
           "git_head": ""}
    monkeypatch.setattr(db, "query", lambda sql, *a, **k: [row])
    out = hs.history()
    assert out[0]["scores"] == {} and out[0]["alerts"] == []
