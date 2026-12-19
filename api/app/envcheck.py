"""运行环境自检：临时目录可用性（只读探测 + 如实上报，不改环境变量）。

背景：Git Bash 常见 TMPDIR=/tmp 泄漏，原生 Windows Python 解析不了该路径时
tempfile.gettempdir() **静默退回当前目录**——SQLite 临时文件、VACUUM 溢出、
pytest 的 basetemp 全部写进仓库或直接报 unable to open database file
（db/_runtime 的 temp_store=MEMORY 只挡住 SQLite 一处）。/api/health 与启动
日志消费本结果，让这类环境问题在演示前可见，而不是等某条链路随机炸掉。

S5 实测注记（2026-12-19）：曾试验「退回 cwd 时自动改写 TEMP 到系统临时目录」，
但本机 Python 对 C:\\Users\\<user>\\AppData\\Local\\Temp 的写入会挂起/失败
（Git Bash 写同一目录正常）——自动改写反而危险，已回退为只读探测。
缓解方式：从 CMD/PowerShell 启动，或启动前显式 `export TEMP=$(cygpath -w "$TMP")`。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def tempdir_ok() -> dict:
    """探测 tempfile.gettempdir() 可写性；同时报告「退回当前目录」症状。"""
    try:
        d = Path(tempfile.gettempdir())
        probe = d / f".meridian_probe_{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        writable = probe.read_text(encoding="utf-8") == "ok"
        probe.unlink(missing_ok=True)
        cwd = Path.cwd().resolve()
        return {"path": str(d), "writable": writable,
                "fell_back_to_cwd": d.resolve() == cwd}
    except OSError as e:
        return {"path": "", "writable": False, "fell_back_to_cwd": False,
                "error": str(e)}
