"""downloads/ 真素材目录解析（修复五轮 P0-3 路径解耦）。

查找顺序：
  1) 环境变量 SCHOLAR_DOWNLOADS_DIR（显式指定优先，空值忽略）；
  2) 仓库根 scholar-agent/downloads/（存在时）；
  3) 仓库上一级 downloads/（旧布局：传智杯/downloads/）。
脚本不再硬编码 D:/传智杯；换机器 / 全新克隆只需放对目录或设环境变量。
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]   # scholar-agent/


def downloads_dir() -> Path:
    env = (os.environ.get("SCHOLAR_DOWNLOADS_DIR") or "").strip()
    if env:
        return Path(env)
    repo_local = ROOT / "downloads"
    if repo_local.exists():
        return repo_local
    return ROOT.parent / "downloads"
