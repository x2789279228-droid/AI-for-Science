"""回填脚本 CLI 端到端补测（P2-A 任务3）：dry-run / --apply / 备份与原子写 / 幂等 /
匹配率阈值 / --paper 过滤 / --all-statuses / middle.json 缺失与不完整跳过。

所有数据根都 monkeypatch 到 tmp_path，并记录脚本的全部写入路径与数据库连接，
断言它们都位于 tmp_path 下（只看写入路径，不扫描真实数据目录）。"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import fitz
import pytest

_SCRIPT = (Path(__file__).resolve().parents[1] / "scripts"
           / "backfill_mineru_inline_math.py")
_spec = importlib.util.spec_from_file_location("backfill_mineru_inline_math_cli", _SCRIPT)
assert _spec and _spec.loader
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)


def _db_target_path(database) -> Path:
    """sqlite3.connect 的 database 参数（路径或 file: URI）→ 本地路径。"""
    raw = str(database).removeprefix("file:")
    return Path(raw.split("?", 1)[0])


@pytest.fixture(autouse=True)
def _isolated_data_root(monkeypatch, tmp_path):
    """把脚本 DATA_DIR 钉到 tmp_path；记录所有写入路径/DB 连接并断言都在 tmp_path 下。"""
    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setattr(_mod, "DATA_DIR", root)
    assert _mod.DATA_DIR == root and str(_mod.DATA_DIR).startswith(str(tmp_path))

    write_paths: list[Path] = []
    real_write = _mod._atomic_write_json

    def _record_write(path, data, backup_path):
        write_paths.append(Path(path))
        write_paths.append(Path(backup_path))
        return real_write(path, data, backup_path)

    monkeypatch.setattr(_mod, "_atomic_write_json", _record_write)

    db_paths: list[str] = []
    real_connect = _mod.sqlite3.connect

    def _record_connect(database, *args, **kwargs):
        db_paths.append(str(database))
        return real_connect(database, *args, **kwargs)

    # _mod.sqlite3 即全局 sqlite3 模块：本用例内所有连接（脚本 + 测试造库）都走记录器
    monkeypatch.setattr(_mod.sqlite3, "connect", _record_connect)
    yield root
    assert _mod.DATA_DIR == root
    root_resolved = tmp_path.resolve()
    for p in write_paths:
        assert p.resolve().is_relative_to(root_resolved), f"写入越出 tmp_path：{p}"
    for raw in db_paths:
        p = _db_target_path(raw)
        assert p.resolve().is_relative_to(root_resolved), f"DB 连接越出 tmp_path：{raw}"


def _blank_pdf(path: Path) -> None:
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.save(str(path))
    doc.close()


def _middle(page_count: int = 1) -> dict:
    """一页可复现 middle.json：标题 + 含行内公式段落 + 行间公式 + 含行内公式图注图片。"""
    pages = []
    for i in range(page_count):
        pages.append({"page_idx": i, "page_size": [595.0, 842.0], "preproc_blocks": [
            {"type": "title", "bbox": [72.0, 60.0, 400.0, 80.0],
             "lines": [{"spans": [{"type": "text", "content": "Intro"}]}]},
            {"type": "text", "bbox": [72.0, 100.0, 520.0, 160.0], "lines": [
                {"spans": [
                    {"type": "text", "content": "loss "},
                    {"type": "inline_equation", "content": "L(x)"},
                    {"type": "text", "content": " bonds"}]}]},
            {"type": "equation", "bbox": [200.0, 200.0, 395.0, 240.0], "lines": [
                {"spans": [{"type": "interline_equation", "content": "$E=mc^2$"}]}]},
            {"type": "image", "bbox": [300.0, 460.0, 520.0, 600.0], "blocks": [
                {"type": "image_body", "lines": [
                    {"spans": [{"type": "image", "image_path": "fig1.jpg"}]}]},
                {"type": "image_caption", "lines": [{"spans": [
                    {"type": "text", "content": "Figure 1: video "},
                    {"type": "inline_equation", "content": "x_t"}]}]},
            ]},
        ]})
    return {"pdf_info": pages}


def _ensure_db(root: Path) -> None:
    conn = sqlite3.connect(root / "scholar.db")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS papers ("
                     "id TEXT PRIMARY KEY, title TEXT, file_path TEXT, "
                     "docir_path TEXT, status TEXT)")
        conn.commit()
    finally:
        conn.close()


def _insert_paper(root: Path, pid: str, title: str, file_path: str,
                  docir_path: str, status: str) -> None:
    conn = sqlite3.connect(root / "scholar.db")
    try:
        conn.execute("INSERT INTO papers(id,title,file_path,docir_path,status)"
                     " VALUES(?,?,?,?,?)",
                     (pid, title, file_path, docir_path, status))
        conn.commit()
    finally:
        conn.close()


def _set_paper_field(root: Path, pid: str, field: str, value: str) -> None:
    conn = sqlite3.connect(root / "scholar.db")
    try:
        conn.execute(f"UPDATE papers SET {field}=? WHERE id=?", (value, pid))
        conn.commit()
    finally:
        conn.close()


def _add_paper(root: Path, pid: str, title: str, *, status: str = "active",
               docir_path_mode: str = "fallback", page_count: int = 1) -> dict:
    """造一份迷你论文：PDF + 伪造 MinerU middle.json + 旧版 DocIR + papers 行。"""
    _ensure_db(root)
    pdf = root.parent / "pdfs" / f"{pid}.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    _blank_pdf(pdf)
    auto = root.parent / "mineru" / pid / "auto"
    auto.mkdir(parents=True, exist_ok=True)
    middle_path = auto / f"{pid}_middle.json"
    middle = _middle(page_count)
    middle_path.write_text(json.dumps(middle, ensure_ascii=False), encoding="utf-8")

    fresh = _mod.middle_to_docir(middle, pdf, page_offset=0, base_dir=middle_path.parent)
    old_blocks = []
    for b in fresh["blocks"]:
        nb = dict(b)
        if nb["type"] == "paragraph":
            nb["text"] = "lossL(x)bonds"          # 旧映射：inline_equation content 未包 $
        old_blocks.append(nb)
    old_figures = []
    for f in fresh["figures"]:
        nf = dict(f)
        nf["caption"] = "Figure 1: video x_t"     # 旧图注缺 $ 定界符
        nf["image_path"] = "old/fig1.jpg"         # 旧路径必须原样保留
        old_figures.append(nf)
    old_docir = {
        "paper_id": fresh.get("paper_id", pid),
        "meta": {**fresh["meta"], "mineru_output": str(auto),
                 "custom": {"keep": [1, 2, 3]}},
        "toc": fresh["toc"],
        "outline": [{"level": 1, "title": "Intro", "page": 0}],
        "blocks": old_blocks,
        "tables": fresh["tables"],
        "figures": old_figures,
        "references": fresh["references"],
    }
    docir_dir = root / "docir"
    docir_dir.mkdir(parents=True, exist_ok=True)
    docir_path = docir_dir / f"{pid}.json"
    _write_docir(docir_path, old_docir)
    db_docir = str(docir_path) if docir_path_mode == "explicit" else ""
    _insert_paper(root, pid, title, str(pdf), db_docir, status)
    return {"id": pid, "title": title, "docir": old_docir, "docir_path": docir_path,
            "old_bytes": docir_path.read_bytes(), "pdf": pdf, "middle": middle_path,
            "auto": auto, "backup": Path(str(docir_path) + ".bak-inline-math")}


def _write_docir(path: Path, docir: dict) -> None:
    path.write_text(json.dumps(docir, ensure_ascii=False, indent=1), encoding="utf-8")


def _rewrite_old(paper: dict) -> None:
    _write_docir(paper["docir_path"], paper["docir"])
    paper["old_bytes"] = paper["docir_path"].read_bytes()


@pytest.fixture()
def mini_lib(_isolated_data_root):
    root = _isolated_data_root
    p1 = _add_paper(root, "p1", "Paper One", docir_path_mode="fallback")
    p2 = _add_paper(root, "p2", "Paper Two", docir_path_mode="explicit")
    return {"root": root, "p1": p1, "p2": p2}


# ---------- dry-run / apply / 幂等 ----------

def test_dry_run_default_leaves_bytes_unchanged_and_reports_would_update(
        mini_lib, capsys):
    """默认 dry-run：两篇文件字节不变、不产备份，输出报告将变更块数与汇总。"""
    p1, p2 = mini_lib["p1"], mini_lib["p2"]
    rc = _mod.main([])
    out = capsys.readouterr().out
    assert rc == 0
    assert p1["docir_path"].read_bytes() == p1["old_bytes"]
    assert p2["docir_path"].read_bytes() == p2["old_bytes"]
    assert not p1["backup"].exists() and not p2["backup"].exists()
    assert "DRY-RUN" in out
    assert "[dry-run] p1" in out and "[dry-run] p2" in out
    assert "将更新 1 块 text、1 条图注/表题" in out
    assert "== DRY-RUN 汇总：扫描 2，待更新 2，无需改 0，跳过 0 ==" in out
    assert "dry-run 未写文件" in out


def test_apply_updates_only_text_caption_preserves_fields_and_backs_up(mini_lib, capsys):
    """--apply：只改文本块 text / 图注 caption；id/bbox/meta/outline 逐字段不变；备份=旧字节。"""
    p1, p2 = mini_lib["p1"], mini_lib["p2"]
    rc = _mod.main(["--apply"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "[applied] p1" in out and "[applied] p2" in out
    assert "== APPLY 汇总：扫描 2，已更新 2，无需改 0，跳过 0 ==" in out
    for paper in (p1, p2):
        old_bytes = paper["old_bytes"]
        old_docir = json.loads(old_bytes.decode("utf-8"))
        new_bytes = paper["docir_path"].read_bytes()
        assert new_bytes != old_bytes, "apply 必须实际写回新文本"
        assert paper["backup"].exists()
        assert paper["backup"].read_bytes() == old_bytes, "备份必须是首次写入前的旧内容"
        new_docir = json.loads(new_bytes.decode("utf-8"))
        assert new_docir["meta"] == old_docir["meta"]
        assert new_docir["outline"] == old_docir["outline"]
        assert new_docir["tables"] == old_docir["tables"]
        assert new_docir["references"] == old_docir["references"]
        assert new_docir["toc"] == old_docir["toc"]
        assert len(new_docir["blocks"]) == len(old_docir["blocks"])
        for old_b, new_b in zip(old_docir["blocks"], new_docir["blocks"]):
            for k in set(old_b) | set(new_b):
                if k == "text":
                    continue
                assert new_b.get(k) == old_b.get(k), (old_b.get("id"), k)
        changed = next(b for b in new_docir["blocks"] if b["id"] == "b2")
        assert changed["text"] == "loss $L(x)$ bonds"
        heading = next(b for b in new_docir["blocks"] if b["id"] == "b1")
        assert heading["text"] == "Intro"
        old_formula = next(b for b in old_docir["blocks"] if b["type"] == "formula")
        new_formula = next(b for b in new_docir["blocks"] if b["type"] == "formula")
        assert new_formula == old_formula, "公式块不是回填目标，必须逐字段不变"
        assert len(new_docir["figures"]) == len(old_docir["figures"]) == 1
        old_f, new_f = old_docir["figures"][0], new_docir["figures"][0]
        assert new_f["caption"] == "Figure 1: video $x_t$"
        for k in set(old_f) | set(new_f):
            if k == "caption":
                continue
            assert new_f.get(k) == old_f.get(k), k
        assert new_f["image_path"] == "old/fig1.jpg", "旧 image_path 不得被新产物覆盖"


def test_second_apply_is_idempotent_and_keeps_original_backup(mini_lib, capsys):
    """连续两次 --apply：第二次零改动、文件字节不变、备份仍是首次写入前的旧内容。"""
    p1, p2 = mini_lib["p1"], mini_lib["p2"]
    _mod.main(["--apply"])
    capsys.readouterr()
    after_first = {p["id"]: p["docir_path"].read_bytes() for p in (p1, p2)}
    backups = {p["id"]: p["backup"].read_bytes() for p in (p1, p2)}
    assert backups == {p["id"]: p["old_bytes"] for p in (p1, p2)}

    rc = _mod.main(["--apply"])
    out = capsys.readouterr().out
    assert rc == 0
    for p in (p1, p2):
        assert p["docir_path"].read_bytes() == after_first[p["id"]]
        assert p["backup"].read_bytes() == backups[p["id"]] == p["old_bytes"]
    assert "[ok-unchanged] p1" in out and "[ok-unchanged] p2" in out
    assert "== APPLY 汇总：扫描 2，已更新 0，无需改 2，跳过 0 ==" in out
    assert "[applied]" not in out


# ---------- 阈值 / 过滤 / archived ----------

def test_low_match_rate_skips_paper_and_threshold_override_allows(mini_lib, capsys):
    """匹配率 < 阈值（默认 0.98）：该篇跳过不写且 --apply 返回 2（stderr 原因）；放行后返回 0。"""
    p2 = mini_lib["p2"]
    p2["docir"]["blocks"].append({
        "id": "b4", "type": "paragraph", "page": 0,
        "bbox": [0.1, 0.3, 0.5, 0.4], "text": "unmatched block", "latex": None})
    _rewrite_old(p2)
    p2_before = p2["old_bytes"]

    rc = _mod.main(["--apply"])
    captured = capsys.readouterr()
    out, err = captured.out, captured.err
    assert rc == 2, "有论文因低匹配被跳过，--apply 必须返回非 0"
    assert "[applied] p1" in out
    assert "[skip] p2" in out and "文本块匹配率 0.667 < 0.980" in out
    assert "文本块匹配率 0.667 < 0.980" in err, "stderr 必须写明未处理原因"
    assert p2["docir_path"].read_bytes() == p2_before
    assert not p2["backup"].exists()
    assert "已更新 1" in out and "跳过 1" in out

    capsys.readouterr()
    rc2 = _mod.main(["--apply", "--threshold", "0.6"])
    out2 = capsys.readouterr().out
    assert rc2 == 0
    assert "[applied] p2" in out2 and "文本块匹配率" not in out2
    new_docir = json.loads(p2["docir_path"].read_text(encoding="utf-8"))
    assert next(b for b in new_docir["blocks"]
                if b["id"] == "b2")["text"] == "loss $L(x)$ bonds"
    assert any(b["id"] == "b4" and b["text"] == "unmatched block"
               for b in new_docir["blocks"]), "未配对块原样保留"
    assert p2["backup"].read_bytes() == p2_before


def test_paper_filter_processes_only_selected_and_paper_id_alias(mini_lib, capsys):
    """--paper 只处理指定篇；--paper-id 为同义别名（dry-run 亦只扫描该篇）。"""
    p1, p2 = mini_lib["p1"], mini_lib["p2"]
    rc = _mod.main(["--apply", "--paper", "p2"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "[applied] p2" in out and "[applied] p1" not in out
    assert "== APPLY 汇总：扫描 1，已更新 1，无需改 0，跳过 0 ==" in out
    assert p1["docir_path"].read_bytes() == p1["old_bytes"]
    assert not p1["backup"].exists()
    assert p2["docir_path"].read_bytes() != p2["old_bytes"]

    capsys.readouterr()
    rc2 = _mod.main(["--paper-id", "p1"])          # dry-run 别名
    out2 = capsys.readouterr().out
    assert rc2 == 0
    assert "[dry-run] p1" in out2 and "[dry-run] p2" not in out2
    assert "== DRY-RUN 汇总：扫描 1，待更新 1，无需改 0，跳过 0 ==" in out2
    assert p1["docir_path"].read_bytes() == p1["old_bytes"]


def test_all_statuses_includes_archived_papers(mini_lib, capsys):
    """默认只处理 active；--all-statuses 才把 archived 论文纳入（未加时 archived 不写）。"""
    root, p1, p2 = mini_lib["root"], mini_lib["p1"], mini_lib["p2"]
    _set_paper_field(root, "p2", "status", "archived")

    rc = _mod.main(["--apply"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "[applied] p1" in out and "p2" not in out
    assert "== APPLY 汇总：扫描 1，已更新 1，无需改 0，跳过 0 ==" in out
    assert p2["docir_path"].read_bytes() == p2["old_bytes"]
    assert not p2["backup"].exists()
    p1_after = p1["docir_path"].read_bytes()

    capsys.readouterr()
    rc2 = _mod.main(["--apply", "--all-statuses"])
    out2 = capsys.readouterr().out
    assert rc2 == 0
    assert "[ok-unchanged] p1" in out2 and "[applied] p2" in out2
    assert "== APPLY 汇总：扫描 2，已更新 1，无需改 1，跳过 0 ==" in out2
    assert p1["docir_path"].read_bytes() == p1_after
    assert p2["docir_path"].read_bytes() != p2["old_bytes"]
    assert p2["backup"].read_bytes() == p2["old_bytes"]


# ---------- middle.json 缺失 / 不完整 / 其他缺失 ----------

def test_missing_middle_json_skips_without_writing(mini_lib, capsys):
    """middle.json 不存在：跳过不写不备份，输出原因；--apply 返回 2 且 stderr 给原因。"""
    p2 = mini_lib["p2"]
    p2["middle"].unlink()
    rc = _mod.main(["--apply", "--paper", "p2"])
    captured = capsys.readouterr()
    out, err = captured.out, captured.err
    assert rc == 2
    assert "[skip] p2: middle.json 不存在" in out
    assert "middle.json 不存在" in err, "stderr 必须写明未处理原因"
    assert "== APPLY 汇总：扫描 1，已更新 0，无需改 0，跳过 1 ==" in out
    assert p2["docir_path"].read_bytes() == p2["old_bytes"]
    assert not p2["backup"].exists()


def test_incomplete_middle_pages_skips_without_paper(mini_lib, capsys):
    """middle.json 页数少于 DocIR 记录页数（疑似分批产物）：无 --paper 时跳过、--apply 返回 2。"""
    p2 = mini_lib["p2"]
    p2["docir"]["meta"]["page_count"] = 2
    _rewrite_old(p2)
    p2_before = p2["old_bytes"]
    rc = _mod.main(["--apply"])
    captured = capsys.readouterr()
    out, err = captured.out, captured.err
    assert rc == 2
    assert "[applied] p1" in out
    assert "[skip] p2" in out and "middle.json 仅 1/2 页（疑似分批产物），跳过" in out
    assert "middle.json 仅 1/2 页" in err, "stderr 必须写明保护跳过原因"
    assert p2["docir_path"].read_bytes() == p2_before
    assert not p2["backup"].exists()


def test_incomplete_middle_pages_still_protected_with_paper_filter(mini_lib, capsys):
    """D4：--paper 不能绕过页数完整性保护；跳过不写、--apply 返回 2 且 stderr 说明原因。"""
    p2 = mini_lib["p2"]
    p2["docir"]["meta"]["page_count"] = 2
    _rewrite_old(p2)
    p2_before = p2["old_bytes"]
    rc = _mod.main(["--apply", "--paper", "p2"])
    captured = capsys.readouterr()
    out, err = captured.out, captured.err
    assert rc == 2
    assert "[skip] p2: middle.json 仅 1/2 页（疑似分批产物），跳过" in out
    assert "middle.json 仅 1/2 页" in err
    assert "== APPLY 汇总：扫描 1，已更新 0，无需改 0，跳过 1 ==" in out
    assert p2["docir_path"].read_bytes() == p2_before, "受保护论文文件不得改写"
    assert not p2["backup"].exists()


def test_missing_docir_and_missing_pdf_are_skipped_with_reasons(mini_lib, capsys):
    """DocIR 文件缺失 / PDF 路径不存在：dry-run 跳过并返回 0；--apply 跳过并返回 2（stderr 原因）。"""
    root, p1 = mini_lib["root"], mini_lib["p1"]
    p1["docir_path"].unlink()
    _set_paper_field(root, "p2", "file_path", str(root.parent / "nope.pdf"))
    rc = _mod.main([])
    captured = capsys.readouterr()
    out = captured.out
    assert rc == 0, "dry-run 恒返回 0"
    assert "[skip] p1: 无有效 DocIR 文件" in out
    assert "[skip] p2: PDF 不存在" in out
    assert "== DRY-RUN 汇总：扫描 2，待更新 0，无需改 0，跳过 2 ==" in out

    rc_apply = _mod.main(["--apply"])
    captured = capsys.readouterr()
    assert rc_apply == 2
    assert "无有效 DocIR 文件" in captured.err and "PDF 不存在" in captured.err
    assert p1["docir_path"].exists() is False
    assert not p1["backup"].exists() and not mini_lib["p2"]["backup"].exists()


def test_missing_database_returns_2(_isolated_data_root, capsys):
    """数据目录无 scholar.db：直接返回 2 并打印路径，不创建任何文件。"""
    root = _isolated_data_root
    assert not (root / "scholar.db").exists()
    rc = _mod.main([])
    out = capsys.readouterr().out
    assert rc == 2 and "数据库不存在" in out
    assert not (root / "scholar.db").exists()


# ---------- _atomic_write_json ----------

def test_atomic_write_json_replaces_backs_up_and_cleans_temp(tmp_path):
    """原子写：目标内容为新 JSON、备份仅首次复制旧内容、临时文件不残留。"""
    target = tmp_path / "docir.json"
    backup = tmp_path / "docir.json.bak-inline-math"
    old = b'{"old":1}'
    target.write_bytes(old)
    _mod._atomic_write_json(target, {"new": [1]}, backup)
    assert json.loads(target.read_text(encoding="utf-8")) == {"new": [1]}
    assert backup.read_bytes() == old
    assert list(tmp_path.glob("*.tmp")) == []
    _mod._atomic_write_json(target, {"new": [2]}, backup)
    assert json.loads(target.read_text(encoding="utf-8")) == {"new": [2]}
    assert backup.read_bytes() == old, "已存在的备份不得被后续写入覆盖"
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_json_failure_keeps_original_and_cleans_temp(tmp_path):
    """序列化失败：原文件字节不变、备份仍是旧内容、临时文件被清理。"""
    target = tmp_path / "docir.json"
    backup = tmp_path / "docir.json.bak-inline-math"
    old = b'{"old":1}'
    target.write_bytes(old)
    with pytest.raises(TypeError):
        _mod._atomic_write_json(target, {"bad": {1, 2}}, backup)
    assert target.read_bytes() == old
    assert backup.read_bytes() == old
    assert list(tmp_path.glob("*.tmp")) == []
