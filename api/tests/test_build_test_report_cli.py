"""回归：`scripts/build_test_report.py` CLI 契约（argparse help 的 `%` 转义 + `--stats` 只读输出）。

背景：`--cov-modules` 的 help 文案曾写 `85%`（未转义），argparse 把 `%` 当格式符导致 `--help` 直接
抛 ValueError 崩溃；本文件用子进程钉住 `--help` 退出码与主要命令可见，以及 `--stats` 的只读契约。
不 import `app.*`、不读 `.env`、不写盘；子进程 cwd 为仓库根（`Path(__file__).resolve().parents[2]`）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = "scripts/build_test_report.py"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, SCRIPT, *args], check=False, cwd=str(REPO_ROOT),
        capture_output=True, timeout=120)


# --help：退出码 0（未转义 % 时 argparse 会崩），stdout 含 --backfill / --cov-modules / --stats
def test_help_exits_zero_and_lists_commands():
    proc = _run("--help")
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    out = proc.stdout.decode("utf-8", errors="replace")
    for flag in ("--backfill", "--cov-modules", "--stats"):
        assert flag in out


# --stats：只读统计，退出码 0 或 1（有缺口时本应 1），stdout 必含「用例总数」
def test_stats_exit_code_and_reports_total():
    proc = _run("--stats")
    assert proc.returncode in (0, 1), proc.stderr.decode("utf-8", errors="replace")
    out = proc.stdout.decode("utf-8", errors="replace")
    assert "用例总数" in out
