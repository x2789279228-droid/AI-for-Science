"""运行环境自检：临时目录可用性（只读探测 + 如实上报，不改环境变量）。

背景：Git Bash 常见 TMPDIR=/tmp 泄漏，原生 Windows Python 解析不了该路径时
tempfile.gettempdir() **静默退回当前目录**——SQLite 临时文件、VACUUM 溢出、
pytest 的 basetemp 全部写进仓库或直接报 unable to open database file
（db/_runtime 的 temp_store=MEMORY 只挡住 SQLite 一处）。/api/health 与启动
日志消费本结果，让这类环境问题在演示前可见，而不是等某条链路随机炸掉。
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
