"""P0-3 路径解耦：downloads_dir 解析顺序（环境变量 → 仓库根 downloads/ → 上级 downloads/）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import downloads_dir as dd


def test_env_wins(monkeypatch, tmp_path):
    target = tmp_path / "custom"
    monkeypatch.setenv("SCHOLAR_DOWNLOADS_DIR", str(target))
    assert dd.downloads_dir() == target


def test_repo_root_downloads(monkeypatch, tmp_path):
    monkeypatch.delenv("SCHOLAR_DOWNLOADS_DIR", raising=False)
    repo = tmp_path / "scholar-agent"
    (repo / "downloads").mkdir(parents=True)
    monkeypatch.setattr(dd, "ROOT", repo)
    assert dd.downloads_dir() == repo / "downloads"


def test_parent_downloads_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("SCHOLAR_DOWNLOADS_DIR", raising=False)
    repo = tmp_path / "scholar-agent"
    repo.mkdir()
    monkeypatch.setattr(dd, "ROOT", repo)
    assert dd.downloads_dir() == tmp_path / "downloads"
