"""译文新鲜度体检脚本测试（A1）：纯函数统计 + CLI 退出码 + --json 结构。

全部用 tmp_path 造 SQLite 库与 DocIR，不碰 data/、data-real/；
以 file:...?mode=ro 只读打开也在此验证。
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest


def _load_audit_module():
    """用 importlib 直接加载脚本；脚本顶层 sys.path.insert 后立即恢复原 sys.path。"""
    path = Path(__file__).resolve().parents[1] / "scripts" / "audit_translation_freshness.py"
    spec = importlib.util.spec_from_file_location("audit_translation_freshness", path)
    module = importlib.util.module_from_spec(spec)
    saved = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = saved
    return module


_IMPORT_SYS_PATH = list(sys.path)
audit = _load_audit_module()
_IMPORT_SYS_PATH_UNCHANGED = sys.path == _IMPORT_SYS_PATH

from app.translate import src_hash


@pytest.fixture(autouse=True)
def _protect_sys_path(monkeypatch):
    """保护 sys.path：进入前快照，teardown 断言与进入前一致（防脚本顶层 insert 泄漏）。"""
    before = list(sys.path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield
    assert sys.path == before, "测试期间 sys.path 被修改且未恢复（进程级泄漏）"


def test_module_load_does_not_leak_sys_path():
    """脚本顶层 sys.path.insert(api) 在加载后被恢复：import 前后 sys.path 一致。"""
    assert _IMPORT_SYS_PATH_UNCHANGED

_SCHEMA = """
CREATE TABLE papers(id TEXT PRIMARY KEY, docir_path TEXT);
CREATE TABLE translations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id TEXT NOT NULL,
  block_id TEXT NOT NULL,
  lang TEXT NOT NULL DEFAULT 'zh',
  text TEXT NOT NULL,
  src_hash TEXT NOT NULL,
  format_ok INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL
);
"""


def _write_docir(path: Path, blocks: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"blocks": blocks}, ensure_ascii=False), encoding="utf-8")


def _seed(tmp_path: Path, *, stale: bool = True) -> Path:
    """造 4 篇论文：fresh / stale / orphan / 无 DocIR（行全计 orphan）。"""
    db_path = tmp_path / "scholar.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(_SCHEMA)
    docir_dir = tmp_path / "docir"
    # fresh：src_hash 与当前块一致
    _write_docir(docir_dir / "p_fresh.json", [{"id": "b1", "text": "current fresh text"}])
    conn.execute("INSERT INTO papers(id, docir_path) VALUES(?,?)",
                 ("p_fresh", str(docir_dir / "p_fresh.json")))
    conn.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,created_at) "
                 "VALUES(?,?,?,?,?,?)",
                 ("p_fresh", "b1", "zh|academic", "新鲜译文",
                  src_hash("current fresh text"), 1.0))
    # stale：块仍在，但 src_hash 指向旧源文本
    _write_docir(docir_dir / "p_stale.json", [{"id": "b1", "text": "current stale text"}])
    conn.execute("INSERT INTO papers(id, docir_path) VALUES(?,?)",
                 ("p_stale", str(docir_dir / "p_stale.json")))
    if stale:
        conn.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,created_at) "
                     "VALUES(?,?,?,?,?,?)",
                     ("p_stale", "b1", "zh|academic", "过期译文",
                      src_hash("old stale text"), 1.0))
    # orphan：块在当前 DocIR 里已不存在
    _write_docir(docir_dir / "p_orphan.json", [{"id": "b1", "text": "current orphan text"}])
    conn.execute("INSERT INTO papers(id, docir_path) VALUES(?,?)",
                 ("p_orphan", str(docir_dir / "p_orphan.json")))
    conn.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,created_at) "
                 "VALUES(?,?,?,?,?,?)",
                 ("p_orphan", "b_gone", "zh|academic", "孤儿译文",
                  src_hash("gone block"), 1.0))
    # 无 DocIR：无法核对 → 该行计 orphan（不抛错）
    conn.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,created_at) "
                 "VALUES(?,?,?,?,?,?)",
                 ("p_nodir", "b1", "zh|academic", "无主译文",
                  src_hash("whatever"), 1.0))
    conn.commit()
    conn.close()
    return db_path


def _by_paper(report: dict) -> dict[str, dict]:
    return {p["paper_id"]: p for p in report["papers"]}


def test_audit_counts_fresh_stale_orphan_per_paper(tmp_path):
    """纯函数：三类各一行 + 无 DocIR 计 orphan；按论文明细与总计口径一致。"""
    db_path = _seed(tmp_path)
    conn = audit.open_readonly(db_path)
    try:
        report = audit.audit_translations(conn, audit.make_docir_loader(conn, tmp_path))
    finally:
        conn.close()
    by_paper = _by_paper(report)
    assert by_paper["p_fresh"] == {"paper_id": "p_fresh", "rows": 1, "fresh": 1,
                                   "stale": 0, "orphan": 0}
    assert by_paper["p_stale"] == {"paper_id": "p_stale", "rows": 1, "fresh": 0,
                                   "stale": 1, "orphan": 0}
    assert by_paper["p_orphan"] == {"paper_id": "p_orphan", "rows": 1, "fresh": 0,
                                    "stale": 0, "orphan": 1}
    assert by_paper["p_nodir"]["orphan"] == 1
    assert report["totals"] == {"rows": 4, "fresh": 1, "stale": 1, "orphan": 2}


def test_docir_lookup_prefers_db_path_then_dir_fallback(tmp_path):
    """DocIR 定位：papers.docir_path 优先；DB 路径失效/缺失时回退数据目录 docir/；
    损坏 JSON 视同 DocIR 不可用（其行计 orphan）不抛错。"""
    db_path = tmp_path / "scholar.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(_SCHEMA)
    docir_dir = tmp_path / "docir"
    # p_pref：DB 路径文件写「current」，目录回退文件写「other」——DB 路径必须优先
    db_docir = tmp_path / "custom" / "pref.json"
    _write_docir(db_docir, [{"id": "b1", "text": "db path current"}])
    _write_docir(docir_dir / "p_pref.json", [{"id": "b1", "text": "dir fallback other"}])
    conn.execute("INSERT INTO papers(id, docir_path) VALUES(?,?)",
                 ("p_pref", str(db_docir)))
    conn.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,created_at) "
                 "VALUES(?,?,?,?,?,?)",
                 ("p_pref", "b1", "zh|academic", "译文",
                  src_hash("db path current"), 1.0))
    # p_fallback：DB 路径指向不存在的文件 → 回退 docir/p_fallback.json
    _write_docir(docir_dir / "p_fallback.json", [{"id": "b1", "text": "fallback current"}])
    conn.execute("INSERT INTO papers(id, docir_path) VALUES(?,?)",
                 ("p_fallback", str(tmp_path / "missing" / "nope.json")))
    conn.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,created_at) "
                 "VALUES(?,?,?,?,?,?)",
                 ("p_fallback", "b1", "zh|academic", "译文",
                  src_hash("fallback current"), 1.0))
    # p_corrupt：目录回退文件是坏 JSON → 视同不可用，行计 orphan
    docir_dir.mkdir(parents=True, exist_ok=True)
    (docir_dir / "p_corrupt.json").write_text("{not json", encoding="utf-8")
    conn.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,created_at) "
                 "VALUES(?,?,?,?,?,?)",
                 ("p_corrupt", "b1", "zh|academic", "译文", src_hash("x"), 1.0))
    conn.commit()
    conn.close()

    conn = audit.open_readonly(db_path)
    try:
        report = audit.audit_translations(conn, audit.make_docir_loader(conn, tmp_path))
    finally:
        conn.close()
    by_paper = _by_paper(report)
    assert by_paper["p_pref"]["fresh"] == 1, "papers.docir_path 必须优先于目录回退"
    assert by_paper["p_fallback"]["fresh"] == 1, "DB 路径失效时应回退 docir/ 目录"
    assert by_paper["p_corrupt"]["orphan"] == 1, "损坏 DocIR 不得让体检崩溃"


def test_open_readonly_rejects_writes(tmp_path):
    """file:...?mode=ro：连接确实拒绝任何写入。"""
    db_path = _seed(tmp_path)
    conn = audit.open_readonly(db_path)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute(
                "INSERT INTO translations(paper_id,block_id,lang,text,src_hash,created_at) "
                "VALUES('px','b','zh','t','h',0)")
    finally:
        conn.close()


def test_cli_text_output_and_exit_code_on_stale(tmp_path, capsys):
    """CLI 文本输出：每篇一行 + 总计；stale>0 退出码 1。"""
    _seed(tmp_path)
    rc = audit.main(["--data-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 1
    assert "p_fresh: rows=1 fresh=1 stale=0 orphan=0" in out
    assert "p_stale: rows=1 fresh=0 stale=1 orphan=0" in out
    assert "p_orphan: rows=1 fresh=0 stale=0 orphan=1" in out
    assert "总计: rows=4 fresh=1 stale=1 orphan=2" in out


def test_cli_json_output_structure(tmp_path, capsys):
    """--json：输出可解析 JSON，含 papers 明细与 totals，退出码仍按 stale 判断。"""
    _seed(tmp_path)
    rc = audit.main(["--data-dir", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert set(payload) == {"papers", "totals"}
    assert payload["totals"] == {"rows": 4, "fresh": 1, "stale": 1, "orphan": 2}
    rows = {p["paper_id"]: p for p in payload["papers"]}
    assert rows["p_stale"] == {"paper_id": "p_stale", "rows": 1, "fresh": 0,
                               "stale": 1, "orphan": 0}


def test_cli_exit_zero_without_stale_even_if_orphan(tmp_path, capsys):
    """无 stale（只有 fresh / orphan）→ 退出码 0（门禁只拦过期译文）。"""
    _seed(tmp_path, stale=False)
    rc = audit.main(["--data-dir", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["totals"]["stale"] == 0
    assert payload["totals"]["orphan"] == 2 and payload["totals"]["fresh"] == 1


def test_cli_empty_db_exit_zero(tmp_path, capsys):
    """空库（无表 / 无译文行）：输出全 0 且退出码 0。"""
    empty_path = tmp_path / "scholar.db"
    sqlite3.connect(empty_path).close()
    # 完全无表
    rc = audit.main(["--data-dir", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload == {"papers": [], "totals": {"rows": 0, "fresh": 0,
                                                "stale": 0, "orphan": 0}}
    # 有表无行
    conn = sqlite3.connect(empty_path)
    conn.executescript(_SCHEMA)
    conn.commit()
    conn.close()
    rc2 = audit.main(["--data-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc2 == 0
    assert "总计: rows=0 fresh=0 stale=0 orphan=0" in out
