"""重译 stale 译文 CLI 测试（A1-h）：干跑不调用 LLM/不写库、apply 写回同路径列、失败隔离与退出码。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sqlite3
from pathlib import Path

import pytest

from app import translate
from app.config import settings

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "retranslate_stale.py"
_SPEC = importlib.util.spec_from_file_location("retranslate_stale_cli", _SCRIPT)
_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_mod)

_STALE_OLD_MATH = "Stale paragraph one x."       # 旧源文本（无 $ 无空格），与当前构成 inline-math 回填
_STALE_CUR_MATH = "Stale paragraph one $x$."


def _sh(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _insert_row(db_path: Path, paper_id: str, block_id: str, lang: str, text: str,
                src_hash: str, created_at: float) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
            "created_at) VALUES(?,?,?,?,?,?,?)",
            (paper_id, block_id, lang, text, src_hash, 1, created_at))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """迷你库：p1 有 5 行 stale + 1 fresh + 1 orphan，p2 有 1 行 stale；无外部依赖。"""
    data = tmp_path / "data"
    docir_dir = data / "docir"
    docir_dir.mkdir(parents=True)
    db_path = data / "scholar.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
    CREATE TABLE papers(id TEXT PRIMARY KEY, title TEXT, docir_path TEXT);
    CREATE TABLE translations(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      paper_id TEXT NOT NULL, block_id TEXT NOT NULL,
      lang TEXT NOT NULL DEFAULT 'zh', text TEXT NOT NULL, src_hash TEXT NOT NULL,
      format_ok INTEGER NOT NULL DEFAULT 1,
      fidelity_json TEXT, fidelity_ok INTEGER, alignment_json TEXT,
      created_at REAL NOT NULL,
      UNIQUE(paper_id, block_id, lang));
    CREATE TABLE terminology(term TEXT PRIMARY KEY, translation TEXT NOT NULL,
      source TEXT DEFAULT '', created_at REAL DEFAULT 0);
    """)
    p1_docir = {
        "meta": {"title": "Paper One"},
        "blocks": [
            {"id": "b_stale_math", "type": "paragraph", "text": _STALE_CUR_MATH},
            {"id": "b_stale_plain", "type": "paragraph",
             "text": "Stale paragraph two with [1]."},
            {"id": "b_fresh", "type": "paragraph", "text": "Fresh paragraph stays."},
            {"id": "b_fail", "type": "paragraph", "text": "Stale fail me please."},
            {"id": "h_stale", "type": "heading", "text": "Stale heading."},
        ],
        "tables": [],
        "figures": [{"id": "f_stale", "page": 0,
                     "caption": "  Figure 1: caption $y$  "}],
    }
    _write_json(docir_dir / "p1.json", p1_docir)
    # 备份 DocIR（b_stale_math 的旧源文本 = 无 $ 无空格版本 → inline-math-backfill 成因）
    _write_json(docir_dir / "p1.json.bak-inline-math", {
        "blocks": [{"id": "b_stale_math", "type": "paragraph", "text": _STALE_OLD_MATH}],
        "tables": [], "figures": [],
    })
    _write_json(docir_dir / "p2.json", {
        "meta": {"title": "Paper Two"},
        "blocks": [{"id": "b1", "type": "paragraph", "text": "Second paper stale text."}],
        "tables": [], "figures": [],
    })
    conn.executemany("INSERT INTO papers(id,title,docir_path) VALUES(?,?,?)", [
        ("p1", "Paper One", str(docir_dir / "p1.json")),
        ("p2", "Paper Two", ""),                         # 走 data_dir/docir 目录回退
    ])
    rows = [
        ("p1", "b_stale_math", "zh|academic", "旧数学译文", _sh(_STALE_OLD_MATH), 100.0),
        ("p1", "b_stale_plain", "zh|academic", "旧纯文本译文", _sh("Old plain source."), 101.0),
        ("p1", "b_fresh", "zh|academic", "旧新鲜译文", _sh("Fresh paragraph stays."), 102.0),
        ("p1", "b_gone", "zh|academic", "孤儿旧译文", _sh("gone block"), 103.0),
        ("p1", "b_fail", "zh|academic", "旧失败译文", _sh("Old fail source."), 104.0),
        ("p1", "h_stale", "zh|academic", "旧标题译文", _sh("Old heading."), 105.0),
        ("p1", "f_stale", "zh|academic", "旧图注译文", _sh("Figure 1: old caption"), 106.0),
        ("p2", "b1", "zh|academic", "旧第二篇译文", _sh("Old p2 source."), 107.0),
    ]
    conn.executemany(
        "INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,created_at) "
        "VALUES(?,?,?,?,?,1,?)", rows)
    conn.commit()
    conn.close()

    monkeypatch.setattr(settings, "verification_manifest", False)
    monkeypatch.setattr(settings, "translation_fidelity_check", True)
    monkeypatch.setattr(translate.time, "sleep", lambda *_: None)
    return {"data": data, "db": db_path, "docir": docir_dir}


def _stub_llm(monkeypatch, *, fail_marker: str | None = None):
    """LLM chat 边界桩：保留占位符，返回固定中文译文；fail_marker 命中时返回错误。"""
    calls: list[str] = []

    def fake_chat(messages, **kw):
        content = messages[-1]["content"]
        calls.append(content)
        if fail_marker and fail_marker in content:
            return {"text": "", "error": "stub_down"}
        ph = re.findall(r"⟦\d+⟧", content)
        return {"text": "重译" + "".join(ph) + "。", "model": "stub"}

    monkeypatch.setattr(translate.llm, "chat", fake_chat)
    return calls


def _rows(db_path: Path) -> dict[tuple[str, str, str], dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return {(r["paper_id"], r["block_id"], r["lang"]): dict(r)
                for r in conn.execute("SELECT * FROM translations")}
    finally:
        conn.close()


def test_dry_run_lists_stale_without_calling_llm_or_writing(env, capsys, monkeypatch):
    """干跑：列出 stale 行与汇总，不调用翻译/LLM，库文件字节前后一致。"""
    def boom(*a, **k):
        raise AssertionError("dry-run 不得调用翻译或 LLM")

    monkeypatch.setattr(translate, "translate_blocks", boom)
    monkeypatch.setattr(translate.llm, "chat", boom)
    before = env["db"].read_bytes()
    rc = _mod.main(["--data-dir", str(env["data"])])
    out = capsys.readouterr().out
    assert rc == 0
    assert "DRY-RUN" in out
    assert "缓存行 8" in out and "stale 6" in out and "orphan 1" in out
    assert "p1 | b_stale_math | paragraph" in out and "inline-math-backfill" in out
    assert "p1 | b_stale_plain | paragraph" in out
    assert "p2 | b1 | paragraph" in out
    assert "p1 | b_fresh" not in out and "p1 | b_gone" not in out
    assert "预计 LLM 调用：6 次" in out
    assert "未调用 LLM、未写数据库" in out
    assert env["db"].read_bytes() == before, "干跑不得改写数据库文件"


def test_apply_retranslates_stale_updates_hash_columns_and_keeps_other_rows(env, capsys, monkeypatch):
    """--apply 桩翻译：stale 改写 + src_hash 更新 + fidelity/alignment 落列；fresh/orphan 不动。"""
    calls = _stub_llm(monkeypatch)
    report = env["data"].parent / "report.json"
    rc = _mod.main(["--apply", "--data-dir", str(env["data"]), "--concurrency", "2",
                    "--report", str(report), "--progress-every", "2"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "APPLY 汇总" in out and "成功 6" in out and "失败 0" in out and "跳过 0" in out
    rows = _rows(env["db"])
    # stale p1
    r = rows[("p1", "b_stale_math", "zh|academic")]
    assert r["text"] == "重译$x$。" and r["src_hash"] == _sh(_STALE_CUR_MATH)
    assert r["fidelity_ok"] is not None and r["alignment_json"] is not None
    assert r["created_at"] > 106.0
    r = rows[("p1", "b_stale_plain", "zh|academic")]
    assert r["text"] == "重译[1]。" and r["src_hash"] == _sh("Stale paragraph two with [1].")
    r = rows[("p1", "h_stale", "zh|academic")]
    assert r["text"] == "重译。" and r["src_hash"] == _sh("Stale heading.")
    r = rows[("p1", "f_stale", "zh|academic")]
    assert r["text"] == "重译$y$。" and r["src_hash"] == _sh("Figure 1: caption $y$")
    r = rows[("p2", "b1", "zh|academic")]
    assert r["text"] == "重译。" and r["src_hash"] == _sh("Second paper stale text.")
    # fresh 与 orphan 原样保留
    fresh = rows[("p1", "b_fresh", "zh|academic")]
    assert fresh["text"] == "旧新鲜译文" and fresh["created_at"] == 102.0
    orphan = rows[("p1", "b_gone", "zh|academic")]
    assert orphan["text"] == "孤儿旧译文" and orphan["created_at"] == 103.0
    assert len(calls) >= 6
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["summary"]["success"] == 6 and data["summary"]["failed"] == 0
    assert data["summary"]["remaining_stale"] == 0
    assert all(x["status"] == "success" for x in data["rows"])

    # 第二次 --apply：stale 集合为空，0 行处理，行内容不变
    before = {k: dict(v) for k, v in rows.items()}
    rc2 = _mod.main(["--apply", "--data-dir", str(env["data"])])
    out2 = capsys.readouterr().out
    assert rc2 == 0
    assert "stale 0" in out2 and "成功 0" in out2
    assert _rows(env["db"]) == before


def test_apply_single_row_failure_preserves_old_row_reports_reason_and_exit_2(env, capsys, monkeypatch):
    """单行 LLM 失败：旧译文/旧 hash 保留，其余行成功，报告有原因，退出码 2。"""
    _stub_llm(monkeypatch, fail_marker="fail me")
    report = env["data"].parent / "report-fail.json"
    rc = _mod.main(["--apply", "--data-dir", str(env["data"]), "--report", str(report)])
    out = capsys.readouterr().out
    assert rc == 2
    assert "失败 1" in out and "成功 5" in out
    assert "translate_llm_failed:stub_down" in out
    rows = _rows(env["db"])
    failed = rows[("p1", "b_fail", "zh|academic")]
    assert failed["text"] == "旧失败译文", "失败行必须保留旧译文"
    assert failed["src_hash"] == _sh("Old fail source.")
    assert failed["created_at"] == 104.0
    # 其它 stale 成功更新
    assert rows[("p1", "b_stale_math", "zh|academic")]["src_hash"] == _sh(_STALE_CUR_MATH)
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["summary"]["failed"] == 1 and data["summary"]["success"] == 5
    assert data["summary"]["remaining_stale"] == 1
    failed_rows = [r for r in data["rows"] if r["status"] == "failed"]
    assert len(failed_rows) == 1 and failed_rows[0]["block_id"] == "b_fail"
    assert "translate_llm_failed:stub_down" in failed_rows[0]["reason"]
    assert any("translate_llm_failed:stub_down" in k
               for k in data["summary"]["failure_reasons"])


def test_paper_and_limit_filters_select_exact_rows(env, capsys, monkeypatch):
    """--paper 只选该篇；--limit 截断选中行并计跳过；--apply 只写选中行。"""
    rc = _mod.main(["--data-dir", str(env["data"]), "--paper", "p2"])
    out = capsys.readouterr().out
    assert rc == 0 and "选中 1" in out and "stale 6" in out
    assert "p2 | b1" in out and "p1 |" not in out

    rc = _mod.main(["--data-dir", str(env["data"]), "--paper", "p1", "--limit", "1"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "p1 | b_fail | paragraph" in out, "p1 内按 (block_id) 排序 b_fail 在最前"
    assert "p1 | b_stale_math" not in out, "--limit 1 只列一行"
    assert "过滤跳过 5" in out

    _stub_llm(monkeypatch)
    rc2 = _mod.main(["--apply", "--data-dir", str(env["data"]), "--paper", "p2"])
    assert rc2 == 0
    rows = _rows(env["db"])
    assert rows[("p2", "b1", "zh|academic")]["src_hash"] == _sh("Second paper stale text.")
    assert rows[("p1", "b_stale_math", "zh|academic")]["src_hash"] == _sh(_STALE_OLD_MATH)


def test_missing_database_returns_2(tmp_path, capsys):
    """--data-dir 下无 scholar.db：返回 2 并提示，不创建文件。"""
    rc = _mod.main(["--data-dir", str(tmp_path / "missing")])
    err = capsys.readouterr().err
    assert rc == 2 and "数据库不存在" in err
    assert not (tmp_path / "missing" / "scholar.db").exists()
