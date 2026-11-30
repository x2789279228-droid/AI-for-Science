"""reimport_refs_from_docir.py 护栏单测（复检高1）：
- DocIR 空 references → 跳过不落库（不会先删光再插空）；
- 按 idx 同步**保留既有行 id**（不重新生成，重复执行不 churn 行身份）；
- 差异同步：缺的插入、多的删除。
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_ri_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_PROVIDER"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"

from app import db
from scripts.reimport_refs_from_docir import _sync_paper


@pytest.fixture()
def ri_paper() -> str:
    db.init_db()
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers (id,title,file_path,file_hash,created_at,"
                  "meta_json) VALUES ('ri_p','RI Paper','','h_ri',0,'{}')")
        c.execute('INSERT OR REPLACE INTO "references" (id,paper_id,idx,raw,title,year) '
                  "VALUES ('ri_keep1','ri_p',1,'old raw 1','T1',0),"
                  "('ri_keep2','ri_p',2,'old raw 2','T2',0)")
    yield "ri_p"
    with db.tx() as c:
        c.execute('DELETE FROM "references" WHERE paper_id=?', ("ri_p",))
        c.execute("DELETE FROM papers WHERE id=?", ("ri_p",))


def _docir_ref(idx: int, raw: str) -> dict:
    return {"index": idx, "raw": raw, "title": f"T{idx}", "title_norm": f"t{idx}",
            "authors": "", "venue": "", "arxiv_id": "", "doi": "", "year": 0, "anomaly": False}


def test_sync_preserves_row_ids(ri_paper):
    """idx 对齐更新：既有行 id 原样保留，raw 内容更新。"""
    with db.tx() as c:
        updated, inserted, deleted = _sync_paper(c, ri_paper,
                                                 [_docir_ref(1, "new raw 1"), _docir_ref(2, "new raw 2")])
    assert (updated, inserted, deleted) == (2, 0, 0)
    rows = {r["idx"]: r for r in db.query(
        'SELECT id, idx, raw FROM "references" WHERE paper_id=?', (ri_paper,))}
    assert set(rows) == {1, 2}
    assert rows[1]["id"] == "ri_keep1" and rows[2]["id"] == "ri_keep2", "既有 id 保留"
    assert rows[1]["raw"] == "new raw 1"


def test_sync_inserts_missing_and_deletes_extra(ri_paper):
    """缺的插入（新 id）、多的删除——与 DocIR 集合一致；删除数如实返回。"""
    with db.tx() as c:
        updated, inserted, deleted = _sync_paper(c, ri_paper,
                                                 [_docir_ref(2, "same idx 2"), _docir_ref(9, "brand new")])
    assert (updated, inserted, deleted) == (1, 1, 1), "idx 1 在 DocIR 中已不存在 → 删除 1 行"
    rows = {r["idx"]: r["id"] for r in db.query(
        'SELECT id, idx FROM "references" WHERE paper_id=?', (ri_paper,))}
    assert set(rows) == {2, 9}
    assert rows[2] == "ri_keep2", "同 idx 保留原 id"
    assert rows[9] != "ri_keep1" and rows[9].startswith("r_"), "新 idx 插入新行"


def test_sync_normalizes_string_idx(ri_paper):
    """DocIR 的 index 为字符串 "2" 时仍按整数对齐——不得把既有行当新行（id 被重生成）。"""
    ref = _docir_ref(2, "str idx raw")
    ref["index"] = "2"
    with db.tx() as c:
        updated, inserted, deleted = _sync_paper(c, ri_paper, [ref])
    assert (updated, inserted, deleted) == (1, 0, 1)
    rows = {r["idx"]: r["id"] for r in db.query(
        'SELECT id, idx FROM "references" WHERE paper_id=?', (ri_paper,))}
    assert rows == {2: "ri_keep2"}, "字符串 idx 归一后保留原 id；idx 1 被删"


def test_main_dry_run_previews_counts_without_writing(ri_paper, monkeypatch):
    """dry-run：给出 更新/插入/删除 预览计数，DB 一行不动，退出码 0。"""
    import contextlib
    import io
    import json
    import sys as _sys
    import tempfile

    import scripts.reimport_refs_from_docir as ri
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "ri_p.json").write_text(json.dumps(
            {"meta": {}, "references": [_docir_ref(1, "dry raw"), _docir_ref(7, "new")]}),
            encoding="utf-8")
        monkeypatch.setattr(ri, "DOCIR_DIR", Path(td))
        monkeypatch.setattr(_sys, "argv", ["reimport_refs_from_docir.py", "ri_p"])
        with contextlib.redirect_stdout(io.StringIO()) as f:
            rc = ri.main()
        out = f.getvalue()
    assert rc == 0
    assert "预览 更新 1 · 插入 1 · 删除 1" in out, "预览计数必须逐项给出"
    rows = {r["idx"]: r["raw"] for r in db.query(
        'SELECT idx, raw FROM "references" WHERE paper_id=?', (ri_paper,))}
    assert rows == {1: "old raw 1", 2: "old raw 2"}, "dry-run 不得落库"


def test_main_returns_nonzero_when_preview_fails(ri_paper, monkeypatch):
    """读库/预览失败 → 该篇不落库、计入失败、退出码 1（apply 模式同样保护）。"""
    import contextlib
    import io
    import json
    import sys as _sys
    import tempfile

    import scripts.reimport_refs_from_docir as ri
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "ri_p.json").write_text(json.dumps(
            {"meta": {}, "references": [_docir_ref(1, "x")]}), encoding="utf-8")
        monkeypatch.setattr(ri, "DOCIR_DIR", Path(td))

        def boom(pid, refs):
            raise RuntimeError("db down")

        monkeypatch.setattr(ri, "_plan", boom)
        monkeypatch.setattr(_sys, "argv", ["reimport_refs_from_docir.py", "ri_p", "--apply"])
        with contextlib.redirect_stdout(io.StringIO()) as f:
            rc = ri.main()
        out = f.getvalue()
    assert rc == 1 and "读库失败" in out and "失败 1" in out
    n = db.query('SELECT COUNT(*) n FROM "references" WHERE paper_id=?', (ri_paper,))[0]["n"]
    assert n == 2, "预览失败的篇目不得落库"


def test_sync_from_empty_docir_is_skipped_by_main_guard(ri_paper, monkeypatch):
    """DocIR 无 references → main 的空保护跳过（复检高1：不先删光再插空）。"""
    import contextlib
    import io
    import json
    import sys as _sys
    import tempfile

    import scripts.reimport_refs_from_docir as ri
    # 伪 DOCIR_DIR：ri_p 的 DocIR 文件没有 references 键
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "ri_p.json").write_text(json.dumps({"meta": {}, "blocks": []}),
                                            encoding="utf-8")
        monkeypatch.setattr(ri, "DOCIR_DIR", Path(td))
        refs_before = db.query('SELECT COUNT(*) n FROM "references" WHERE paper_id=?',
                               (ri_paper,))[0]["n"]
        assert refs_before == 2
        # monkeypatch 恢复 sys.argv——避免污染 pytest 进程的全局 argv
        monkeypatch.setattr(_sys, "argv", ["reimport_refs_from_docir.py", "ri_p", "--apply"])
        with contextlib.redirect_stdout(io.StringIO()) as f:
            ri.main()
        out = f.getvalue()
        refs_after = db.query('SELECT COUNT(*) n FROM "references" WHERE paper_id=?',
                              (ri_paper,))[0]["n"]
        assert "无 references" in out, "空 DocIR 应命中空保护"
        assert refs_after == refs_before == 2, "空保护下 DB 行不得被删除"
