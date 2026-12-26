"""写入精度审计脚本 audit_memory_write.py 的单测（临时库，0 次 LLM、不触真实数据）。

钉住：只读打开（写操作必须被拒）/ 分层抽样可复现且不足 N 全量 / origin 纪律自动统计
（显式缺失、越界值、OWN_ONLY 违纪、文献摘录缺 e_refs）/ 重复率口径（本人陈述精确、
文献摘录 Jaccard）/ 导出 CSV 人工列留空 / --score 计分（unsure 不进分母）。
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import audit_memory_write as amw

now = 1_766_000_000.0

_DDL = """
CREATE TABLE memory_events (
  id TEXT PRIMARY KEY, user_id TEXT DEFAULT 'local', conversation_id TEXT DEFAULT '',
  turn INTEGER DEFAULT 0, thread_id TEXT DEFAULT '', ts REAL NOT NULL,
  kind TEXT NOT NULL, content TEXT NOT NULL, subject TEXT DEFAULT '',
  t_valid_from REAL, t_valid_to REAL, status TEXT NOT NULL DEFAULT 'active',
  confidence REAL DEFAULT 0.0, verdict_source TEXT DEFAULT '', importance INTEGER DEFAULT 5,
  access_count INTEGER DEFAULT 0, last_access REAL DEFAULT 0, strength REAL DEFAULT 0.5,
  layer TEXT DEFAULT 'LML', vec BLOB, source TEXT NOT NULL DEFAULT 'rule',
  meta_json TEXT DEFAULT '{}'
);
"""


def _mk_db(tmp_path: Path, events: list[dict]) -> str:
    path = tmp_path / "audit.db"
    conn = sqlite3.connect(path)
    conn.executescript(_DDL)
    for e in events:
        conn.execute(
            "INSERT INTO memory_events(id,user_id,conversation_id,turn,thread_id,ts,kind,"
            "content,subject,t_valid_from,t_valid_to,status,importance,source,meta_json) "
            "VALUES(:id,'local',:conversation_id,1,:thread_id,:ts,:kind,:content,'',"
            ":t_valid_from,:t_valid_to,:status,:importance,:source,:meta_json)", e)
    conn.commit()
    conn.close()
    return str(path)


def _ev(i: int, kind: str, content: str, origin: str | None, *, ts: float = 0.0,
        status: str = "active", e_refs: list | None = None,
        t_valid_to: float | None = None) -> dict:
    meta: dict = {}
    if origin is not None:
        meta["origin"] = origin
    if e_refs:
        meta["e_refs"] = e_refs
    return {"id": f"me_{i:03d}", "conversation_id": f"conv_{i:03d}", "thread_id": f"conv_{i:03d}:1",
            "ts": now + ts, "kind": kind, "content": content, "t_valid_from": None,
            "t_valid_to": t_valid_to, "status": status, "importance": 5, "source": "llm",
            "meta_json": json.dumps(meta, ensure_ascii=False)}


def _args(**kw) -> argparse.Namespace:
    return argparse.Namespace(db=kw["db"], n=kw.get("n", 100), seed=kw.get("seed", 20261225),
                              out=str(kw["out"]), score="")


# ---------- 只读铁律 ----------

def test_open_ro_rejects_writes(tmp_path):
    path = _mk_db(tmp_path, [_ev(1, "finding", "内容一", "user")])
    conn = amw.open_ro(path)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM memory_events")
    finally:
        conn.close()


# ---------- 导出与自动统计 ----------

def test_export_full_when_below_n_and_flags_violations(tmp_path):
    events = [
        _ev(1, "hypothesis", "我假设方法A能把显存占用降低40%", "user", ts=-100),
        _ev(2, "hypothesis", "我假设方法A能把显存占用降低40%", "user", ts=-90),   # 精确重复
        _ev(3, "finding", "稀疏注意力在长文本推理中把显存占用降低30%", "literature",
            ts=-80, e_refs=["E1"]),
        # 文献摘录 Jaccard 重复（一个词不同）+ e_refs 在
        _ev(4, "finding", "稀疏注意力在长文本推理内把显存占用降低30%", "literature",
            ts=-70, e_refs=["E1"]),
        _ev(5, "decision", "我决定用中文写综述", None, ts=-60),                    # origin 缺失（存量）
        _ev(6, "hypothesis", "我假设X方案更快", "literature", ts=-50),             # OWN_ONLY 违纪
        _ev(7, "finding", "某论文结论摘录", "literature", ts=-40),                 # 缺 e_refs 违纪
        _ev(8, "preference", "我喜欢中文回答", "weird", ts=-30),                   # 越界 origin 值
    ]
    db = _mk_db(tmp_path, events)
    report = amw.run_export(_args(db=db, out=tmp_path / "out"))
    assert report["n_exported"] == 8
    assert report["sampling"]["n_actual"] == 8
    assert "不超过抽样目标" in report["sampling"]["reason"]
    od = report["auto_stats"]["origin_discipline"]
    assert od["explicit_origin_rate"] == round(7 / 8, 3)
    assert od["origin_missing_n"] == 1
    assert od["invalid_origin_values"] and od["invalid_origin_values"][0]["origin"] == "weird"
    assert od["own_only_kind_marked_literature"] and od["own_only_kind_marked_literature"][0]["id"] == "me_006"
    assert od["literature_without_e_refs_n"] == 1
    assert od["discipline_ok"] is False
    dup = report["auto_stats"]["duplicate"]
    assert dup["n_exact"] == 1 and dup["n_jaccard"] == 1
    assert dup["duplicate_rate"] == round(2 / 8, 4)
    assert dup["duplicate_pass"] is False          # 2/8 = 0.25 > 0.05 线，如实判负
    # CSV：人工列留空、事件内容只在 gitignored 的导出目录
    with (tmp_path / "out" / "memory_audit_export.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 8
    assert all(r["label_correct"] == "" and r["annotator"] == "" and r["annotated_at"] == ""
               for r in rows)
    assert {r["event_id"] for r in rows} == {e["id"] for e in events}


def test_export_stratified_deterministic(tmp_path):
    events = [_ev(i, "hypothesis" if i % 2 else "finding", f"第{i}条陈述内容", "user", ts=-i)
              for i in range(60)]
    db = _mk_db(tmp_path, events)
    args = _args(db=db, n=20, out=tmp_path / "out")
    rep1 = amw.run_export(args)
    amw.run_export(args)
    assert rep1["sampling"]["n_actual"] == 20
    assert sum(rep1["sampling"]["quota"].values()) == 20
    ids1 = [r["event_id"] for r in csv.DictReader(
        (tmp_path / "out" / "memory_audit_export.csv").open(encoding="utf-8-sig"))]
    # 第二次导出同 seed：抽样可复现（覆盖写同一路径）
    ids2 = [r["event_id"] for r in csv.DictReader(
        (tmp_path / "out" / "memory_audit_export.csv").open(encoding="utf-8-sig"))]
    assert ids1 == ids2


def test_duplicate_ignores_closed_earlier_events(tmp_path):
    # 与已 superseded 的更早事件同内容：写入口径（只对活跃集去重）不算重复
    events = [_ev(1, "finding", "同内容结论甲", "user", ts=-100, status="superseded"),
              _ev(2, "finding", "同内容结论甲", "user", ts=-90)]
    db = _mk_db(tmp_path, events)
    report = amw.run_export(_args(db=db, out=tmp_path / "out"))
    assert report["auto_stats"]["duplicate"]["n_duplicate"] == 0


def test_iso_formatting():
    assert amw._iso(None) == ""
    assert amw._iso(now).endswith("Z") and "T" in amw._iso(now)


# ---------- --score 计分 ----------

def test_score_counts_unsure_out_of_denominator(tmp_path):
    db = _mk_db(tmp_path, [_ev(i, "finding", f"结论{i}", "user") for i in range(5)])
    amw.run_export(_args(db=db, out=tmp_path / "out"))
    csv_path = tmp_path / "out" / "memory_audit_export.csv"
    with csv_path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    labels = ["yes", "yes", "no", "unsure", ""]        # 2 yes / 1 no → 2/3；unsure 与空行不计
    for r, lab in zip(rows, labels):
        r["label_correct"] = lab
        r["annotator"] = "测试标注员" if lab else ""
        r["annotated_at"] = "2026-12-25T10:00:00Z" if lab else ""
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=amw.CSV_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    score = amw.run_score(argparse.Namespace(score=str(csv_path), out=str(tmp_path / "score.json")))
    assert score["n_labeled"] == 4 and score["n_yes"] == 2 and score["n_no"] == 1
    assert score["n_unsure"] == 1
    assert score["write_precision"] == round(2 / 3, 4)
    assert score["precision_pass"] is False            # 0.667 < 0.85 线，如实判负
    assert score["annotator"] == ["测试标注员"]
    assert json.loads((tmp_path / "score.json").read_text(encoding="utf-8")) == score


def test_score_empty_labels_reports_none(tmp_path):
    db = _mk_db(tmp_path, [_ev(1, "finding", "结论", "user")])
    amw.run_export(_args(db=db, out=tmp_path / "out"))
    csv_path = tmp_path / "out" / "memory_audit_export.csv"
    score = amw.run_score(argparse.Namespace(score=str(csv_path), out=str(tmp_path / "score.json")))
    assert score["n_labeled"] == 0 and score["write_precision"] is None
    assert score["precision_pass"] is False
    assert "为空" in score["annotator"][0]
