r"""深挖工程 0.1：评测隔离运行与完整存档的单元测试。

- `_setup_isolation`：SQLite 备份接口复制库 + 目录整拷 + SCHOLAR_DATA_DIR 指向副本，
  必须在导入 app 之前生效（config 首次导入读 env）。
- `_archive_selfcheck`：随机抽 5 题验证存档是全文（>200 字或短回答未截断）。
- `qa_logs.run_tag` 迁移与归属：按 run_tag 能精确归集一次问答的 LLM 用量。
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_gold as eg


def _make_fake_src(tmp: Path) -> Path:
    src = tmp / "data-real"
    (src / "docir").mkdir(parents=True)
    conn = sqlite3.connect(src / "scholar.db")
    conn.execute("CREATE TABLE qa_logs (id INTEGER PRIMARY KEY, n TEXT)")
    conn.execute("INSERT INTO qa_logs(n) VALUES('a')")
    conn.commit()
    conn.close()
    (src / "docir" / "p1.json").write_text("{}", encoding="utf-8")
    return src


def test_setup_isolation_copies_db_and_dirs(tmp_path):
    src = _make_fake_src(tmp_path)
    out = tmp_path / "run1"
    out.mkdir()
    old = os.environ.get("SCHOLAR_DATA_DIR")
    try:
        iso = eg._setup_isolation(out, src=src)
        assert iso == out / "_isolated"
        assert os.environ["SCHOLAR_DATA_DIR"] == str(iso)
        # 库内容经 SQLite 备份接口完整复制
        conn = sqlite3.connect(iso / "scholar.db")
        rows = conn.execute("SELECT n FROM qa_logs").fetchall()
        conn.close()
        assert rows == [("a",)]
        # 文档目录整拷（评测语料与 data-real 同源）
        assert (iso / "docir" / "p1.json").exists()
    finally:
        if old is None:
            os.environ.pop("SCHOLAR_DATA_DIR", None)
        else:
            os.environ["SCHOLAR_DATA_DIR"] = old


def test_setup_isolation_idempotent_overwrite(tmp_path):
    src = _make_fake_src(tmp_path)
    out = tmp_path / "run2"
    out.mkdir()
    old = os.environ.get("SCHOLAR_DATA_DIR")
    try:
        eg._setup_isolation(out, src=src)   # 第二次调用覆盖旧副本不报错
        eg._setup_isolation(out, src=src)
    finally:
        if old is None:
            os.environ.pop("SCHOLAR_DATA_DIR", None)
        else:
            os.environ["SCHOLAR_DATA_DIR"] = old


def _trace(answer: str, answer_len: int | None = None) -> dict:
    return {"question": "q", "answer": answer,
            "answer_len": len(answer) if answer_len is None else answer_len}


def test_archive_selfcheck_passes_full_answers():
    traces = [_trace("长" * 300) for _ in range(6)]
    chk = eg._archive_selfcheck(traces)
    assert chk["pass"] and len(chk["sampled"]) == 5
    assert all(s["pass"] for s in chk["sampled"])


def test_archive_selfcheck_passes_short_complete_answer():
    # 短回答（拒答类）：全文存档（answer_len 一致）即通过
    traces = [_trace("未找到依据，无法回答。") for _ in range(6)]
    assert eg._archive_selfcheck(traces)["pass"]


def test_archive_selfcheck_rejects_excerpt():
    # 旧版 200 字摘录：截断后与全文长度不一致 → 自检失败
    traces = [_trace("长" * 200, answer_len=800) for _ in range(6)]
    chk = eg._archive_selfcheck(traces)
    assert not chk["pass"] and not chk["sampled"][0]["pass"]


def test_archive_selfcheck_requires_five_samples():
    assert not eg._archive_selfcheck([_trace("长" * 300)])["pass"]


def test_qa_logs_run_tag_attribution():
    """qa_logs.run_tag：同一题的多次调用可按 run_tag 归集（0.1 每题 LLM 用量）。"""
    from app import db as dbmod
    dbmod.init_db()
    t1 = dbmod.qa_run_tag.set("gold_t1")
    try:
        dbmod.log_qa(module="m", prompt_tokens=10, completion_tokens=2)
        dbmod.log_qa(module="m", prompt_tokens=5, completion_tokens=1)
        t2 = dbmod.qa_run_tag.set("gold_t2")
        try:
            dbmod.log_qa(module="m", prompt_tokens=7, completion_tokens=3)
        finally:
            dbmod.qa_run_tag.reset(t2)
    finally:
        dbmod.qa_run_tag.reset(t1)
    rows = dbmod.query(
        "SELECT COUNT(*) AS n, SUM(prompt_tokens) AS pt, SUM(completion_tokens) AS ct "
        "FROM qa_logs WHERE run_tag=?", ("gold_t1",))
    assert (rows[0]["n"], rows[0]["pt"], rows[0]["ct"]) == (2, 15, 3)
    rows2 = dbmod.query("SELECT COUNT(*) AS n FROM qa_logs WHERE run_tag=?", ("gold_t2",))
    assert rows2[0]["n"] == 1
