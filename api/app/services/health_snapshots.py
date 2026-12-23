"""健康分日快照（health_snapshots）：把「此刻健康分」变成时间序列。

- 表 DDL 在 db/schema.py（纳入 DDL 契约）；本模块只管读写。
- record：生成报告时按日 upsert（date 主键），当日已写入且未满 _MIN_GAP_S 则跳过——这是
  GET /api/health-report 的唯一副作用，幂等且可重放；样本不足 / 置灰的日子也记（total 为空）。
- history / change：近 30 天快照；最近一条有总分的快照 vs ≥7 天前最近一条有总分的快照即环比，
  跌幅超过 _REGRESSION_DELTA 标 regression，并按 权重×Δ值 给出归因（哪几个维度把分拉低了）。
- git_head：快照绑定代码版本，分数变化可归因到 commit；容器内无 git 时为空串。
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any

from .. import db

_MIN_GAP_S = 3600.0            # 当日快照最小重写间隔
_HISTORY_DAYS = 30
_CHANGE_GAP_DAYS = 7           # 环比基准：≥7 天前最近一条
_FRESH_S = 2 * 86400           # 最近一条有总分的快照超过 2 天 → 不出环比
_REGRESSION_DELTA = -0.05      # 总分较基准跌幅超过 5 分 → regression
_ROOT = Path(__file__).resolve().parents[3]
_GIT_HEAD: str | None = None


def git_head() -> str:
    """当前代码版本（短 hash，进程内缓存一次）；无 git / 非仓库 → 空串。"""
    global _GIT_HEAD
    if _GIT_HEAD is None:
        try:
            _GIT_HEAD = subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], cwd=_ROOT, text=True,
                stderr=subprocess.DEVNULL, timeout=2).strip()
        except (OSError, subprocess.SubprocessError):
            _GIT_HEAD = ""
    return _GIT_HEAD


def record(report: dict, now: float | None = None) -> bool:
    """把报告写进当日快照（当日已有且未满 _MIN_GAP_S 则跳过；返回是否写入）。
    任何失败都不抛：快照是增强，不能拖垮报告。"""
    now = time.time() if now is None else now
    date = time.strftime("%Y-%m-%d", time.localtime(now))
    scores = {k: {"value": s.get("value"), "n": s.get("n"), "state": s.get("state", "ok")}
              for k, s in (report.get("scores") or {}).items()}
    try:
        with db.tx() as c:
            row = c.execute("SELECT ts FROM health_snapshots WHERE date=?", (date,)).fetchone()
            if row and now - float(row["ts"] or 0) < _MIN_GAP_S:
                return False
            c.execute(
                "INSERT INTO health_snapshots(date, ts, total, runtime_total, coverage, "
                "scores_json, alerts_json, insufficient, greyed, git_head) "
                "VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(date) DO UPDATE SET ts=excluded.ts, total=excluded.total, "
                "runtime_total=excluded.runtime_total, coverage=excluded.coverage, "
                "scores_json=excluded.scores_json, alerts_json=excluded.alerts_json, "
                "insufficient=excluded.insufficient, greyed=excluded.greyed, "
                "git_head=excluded.git_head",
                (date, now, report.get("total"), report.get("runtime_total"),
                 report.get("coverage"), json.dumps(scores, ensure_ascii=False),
                 json.dumps(report.get("alerts") or [], ensure_ascii=False),
                 1 if report.get("insufficient") else 0,
                 1 if report.get("greyed") else 0, git_head()))
        return True
    except Exception:  # noqa: BLE001 —— 表不存在（旧库未 init）/ 写锁竞争：跳过
        return False


def _loads(s: str, default: Any) -> Any:
    try:
        return json.loads(s) if s else default
    except (TypeError, ValueError):
        return default


def history(now: float | None = None, days: int = _HISTORY_DAYS) -> list[dict]:
    """近 N 天快照（按时间升序）。"""
    now = time.time() if now is None else now
    try:
        rows = db.query(
            "SELECT date, ts, total, runtime_total, coverage, scores_json, alerts_json, "
            "insufficient, greyed, git_head FROM health_snapshots WHERE ts >= ? ORDER BY ts",
            (now - days * 86400,))
    except Exception:  # noqa: BLE001
        return []
    return [{"date": r["date"], "ts": r["ts"], "total": r["total"],
             "runtime_total": r["runtime_total"], "coverage": r["coverage"],
             "git_head": r["git_head"] or "", "insufficient": bool(r["insufficient"]),
             "greyed": bool(r["greyed"]), "scores": _loads(r["scores_json"], {}),
             "alerts": _loads(r["alerts_json"], [])} for r in rows]


def change(hist: list[dict], now: float | None = None,
           weights: dict | None = None) -> dict:
    """环比（纯函数）：最近一条有总分的快照 vs ≥7 天前最近一条有总分的快照。
    没有可比基准时如实说明原因，不编 0。"""
    now = time.time() if now is None else now
    out: dict[str, Any] = {"delta": None, "regression": False, "drivers": []}
    scored = [h for h in hist if h.get("total") is not None]
    if not scored:
        return {**out, "reason": "暂无可比快照（上线次日起累积）"}
    cur = scored[-1]
    if now - float(cur["ts"]) > _FRESH_S:
        return {**out, "reason": "近两天没有带总分的快照"}
    refs = [h for h in scored if float(h["ts"]) <= now - _CHANGE_GAP_DAYS * 86400]
    if not refs:
        return {**out, "reason": f"上线未满 {_CHANGE_GAP_DAYS} 天，暂无环比基准"}
    ref = refs[-1]
    delta = round(float(cur["total"]) - float(ref["total"]), 4)
    w = weights or {}
    contrib = []
    for key, s in (cur.get("scores") or {}).items():
        prev = ((ref.get("scores") or {}).get(key) or {}).get("value")
        val = s.get("value")
        if val is None or prev is None:
            continue
        dv = round(float(val) - float(prev), 4)
        contrib.append({"key": key, "delta_value": dv, "impact": round(dv * w.get(key, 0), 4)})
    contrib.sort(key=lambda c: c["impact"])       # 最拖后腿的在前
    return {**out,
            "delta": delta, "from": ref["total"], "to": cur["total"],
            "ref_date": ref["date"], "cur_date": cur["date"],
            "git_head": [ref.get("git_head") or "", cur.get("git_head") or ""],
            "regression": delta < _REGRESSION_DELTA,
            "drivers": [c for c in contrib if abs(c["impact"]) >= 0.005][:3]}
