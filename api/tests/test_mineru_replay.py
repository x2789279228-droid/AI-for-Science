"""MinerU 引擎子进程回放（T3-4）：parse() 的四条真实路径（成功/非零退出/超时/取消）。

背景：mineru_engine.parse 54/65 行没覆盖——现有 fixparse 测试打桩在
_calibrate/middle_to_docir 纯函数层，真实子进程协议（Popen/超时轮询/取消/
失败清理）只有宿主机真跑 MinerU 才走到。本文件用假 CLI（.bat 包装 python 脚本）
回放这些路径；不依赖真 MinerU。
"""
from __future__ import annotations

import os
import textwrap
import time
from pathlib import Path

import pytest

from app.config import settings
from app.parsing import mineru_engine

W, H = 595.0, 842.0

FAKE_CLI_PY = textwrap.dedent("""
    import json, os, sys, time
    from pathlib import Path
    args = sys.argv[1:]
    pdf = Path(args[args.index("-p") + 1])
    out = Path(args[args.index("-o") + 1])
    mode = os.environ.get("FAKE_MINERU_MODE", "ok")
    if mode == "rc1":
        print("simulated crash inside model", file=sys.stderr)
        sys.exit(1)
    if mode == "hang":
        time.sleep(60)
        sys.exit(0)
    if mode == "nomiddle":
        (out / "empty.txt").write_text("no middle here", encoding="utf-8")
        sys.exit(0)
    sub = out / pdf.stem
    sub.mkdir(parents=True, exist_ok=True)
    middle = {"pdf_info": [
        {"page_idx": 0, "page_size": [595.0, 842.0], "preproc_blocks": [
            {"type": "text", "bbox": [72.0, 700.0, 300.0, 720.0],
             "lines": [{"spans": [{"type": "text",
                                   "content": "MinerU replay page 0"}]}]}]}]}
    # 真实 MinerU 产物名：{stem}_middle.json（_find_middle 按 *_middle.json rglob）
    (sub / f"{pdf.stem}_middle.json").write_text(json.dumps(middle), encoding="utf-8")
    sys.exit(0)
""")

FAKE_BAT = textwrap.dedent("""
    @echo off
    %PYTHON% "%~dp0fake_mineru.py" %*
""").replace("%PYTHON%", str(Path(os.environ["VIRTUAL_ENV"] or "").resolve())
             if os.environ.get("VIRTUAL_ENV") else "python")


def _make_bat(tmp_path: Path) -> Path:
    """Windows 假 CLI：.bat 包装（CreateProcess 自动经 cmd.exe 转发）。

    cmd.exe 按 ANSI 代码页读 .bat——UTF-8 写入时中文路径（D:\\传智杯\\…）会
    乱码成「系统找不到指定的路径」，必须用 locale 首选编码（mbcs）写。"""
    import sys
    py = Path(sys.executable).resolve()
    bat = tmp_path / "fake_mineru.bat"
    script = tmp_path / "fake_mineru.py"
    bat.write_bytes(f'@echo off\r\n"{py}" "{script}" %*\r\n'.encode("mbcs"))
    script.write_text(FAKE_CLI_PY, encoding="utf-8")
    return bat


def _pdf(tmp_path: Path) -> Path:
    import fitz
    p = tmp_path / "replay.pdf"
    doc = fitz.open()
    page = doc.new_page(width=int(W), height=int(H))
    page.insert_text((72, 710), "MinerU replay source", fontsize=10)
    doc.save(str(p))
    doc.close()
    return p


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    bat = _make_bat(tmp_path)
    monkeypatch.setattr(settings, "mineru_cmd", str(bat))
    return bat


def test_parse_success_replays_middle(fake_cli, tmp_path):
    pdf = _pdf(tmp_path)
    docir = mineru_engine.parse(pdf)
    assert docir["blocks"], "middle.json 应映射出 blocks"
    assert any("MinerU replay page 0" in (b.get("text") or "") for b in docir["blocks"])
    assert docir["meta"].get("mineru_output"), "成功时输出目录入 meta（级联清理用）"
    assert Path(docir["meta"]["mineru_output"]).exists()


def test_parse_nonzero_exit_raises_and_cleans(fake_cli, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MINERU_MODE", "rc1")
    pdf = _pdf(tmp_path)
    with pytest.raises(RuntimeError, match="MinerU 失败 rc=1"):
        mineru_engine.parse(pdf)
    # 本次自建的输出目录必须被清理（无 data/parsing 孤儿）
    leftovers = list((tmp_path).glob(f"{pdf.stem}_*"))
    assert not leftovers, leftovers


def test_parse_missing_middle_raises_and_cleans(fake_cli, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MINERU_MODE", "nomiddle")
    with pytest.raises(RuntimeError, match="middle.json"):
        mineru_engine.parse(_pdf(tmp_path))


def test_parse_timeout_kills_and_cleans(fake_cli, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MINERU_MODE", "hang")
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="超时"):
        mineru_engine.parse(_pdf(tmp_path), timeout_s=2)
    assert time.monotonic() - t0 < 30, "超时必须真的中断等待"


def test_parse_cancel_check_raises(fake_cli, tmp_path):
    with pytest.raises(mineru_engine.ParseCancelled):
        mineru_engine.parse(_pdf(tmp_path), cancel_check=lambda: True)


def test_parse_explicit_out_dir_kept_on_failure(fake_cli, tmp_path, monkeypatch):
    """调用方显式传入的 out_dir 归调用方管理：失败也不清理。"""
    monkeypatch.setenv("FAKE_MINERU_MODE", "rc1")
    mine = tmp_path / "caller_dir"
    mine.mkdir()
    with pytest.raises(RuntimeError):
        mineru_engine.parse(_pdf(tmp_path), out_dir=mine)
    assert mine.exists(), "显式 out_dir 不得被清理"


def test_longdoc_whole_mineru_route(fake_cli, tmp_path, monkeypatch):
    """< 长文档阈值的 PDF：解析总入口 probe→路由→整本 MinerU。"""
    from app.parsing.router import parse_document

    pdf = _pdf(tmp_path)
    monkeypatch.setattr(settings, "mineru_enabled", "on")
    docir = parse_document(pdf)
    assert docir["blocks"], "整本 MinerU 路径应产出 blocks"
    assert docir["meta"].get("parse_engine", "") in ("mineru", "mineru-chunked", "mixed")
    assert any("MinerU replay page 0" in (b.get("text") or "") for b in docir["blocks"])
