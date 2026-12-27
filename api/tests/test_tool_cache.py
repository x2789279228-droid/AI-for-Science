"""工具结果落盘缓存补测（A1）：tool_cache_read / tool_cache_write。

全部重定向到 tmp_path（monkeypatch tool_cache.DATA_DIR），不写会话数据目录；
文件布局（{name}_{sha1(key)[:12]}.json）是对外可见状态，单独钉住。
"""
from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import tool_cache


@pytest.fixture(autouse=True)
def _cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(tool_cache, "DATA_DIR", tmp_path)
    return tmp_path


def test_cache_path_layout_is_sha1_prefix_of_key(tmp_path):
    """键 → 文件名：{name}_{sha1(key)[:12]}.json，位于 DATA_DIR/tool_cache/。"""
    p = tool_cache._cache_path("arxiv", "mamba linear-time")
    expected = "arxiv_" + hashlib.sha1(b"mamba linear-time").hexdigest()[:12] + ".json"
    assert p == tmp_path / "tool_cache" / expected
    assert tool_cache._cache_path("arxiv", "another key") != p
    assert tool_cache._cache_path("s2", "mamba linear-time") != p


def test_write_then_read_roundtrip_preserves_unicode(tmp_path):
    """正常读写：payload 原样回放；中文不转义（ensure_ascii=False）。"""
    payload = {"ok": True, "entries": [{"title": "注意力机制", "year": 2017}]}
    tool_cache.tool_cache_write("arxiv", "attention", payload)
    path = tool_cache._cache_path("arxiv", "attention")
    assert path.exists()
    assert "注意力机制" in path.read_text(encoding="utf-8"), "中文应原样落盘"
    assert tool_cache.tool_cache_read("arxiv", "attention") == payload


def test_read_missing_key_returns_none():
    """缺文件 → None（调用方走在线请求/离线无缓存路径）。"""
    assert tool_cache.tool_cache_read("arxiv", "never-written") is None


def test_read_corrupt_json_returns_none_without_raising():
    """坏数据（非法 JSON）视同无缓存：返回 None 不抛。"""
    path = tool_cache._cache_path("arxiv", "corrupt")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not valid json", encoding="utf-8")
    assert tool_cache.tool_cache_read("arxiv", "corrupt") is None


def test_write_overwrites_previous_payload():
    """同一键重复写：后写覆盖前写（断网回放拿到最新结果）。"""
    tool_cache.tool_cache_write("s2_meta", "ARXIV:1706.03762", {"v": 1})
    tool_cache.tool_cache_write("s2_meta", "ARXIV:1706.03762", {"v": 2})
    assert tool_cache.tool_cache_read("s2_meta", "ARXIV:1706.03762") == {"v": 2}


def test_write_swallows_os_error(tmp_path, monkeypatch):
    """写盘 OSError（路径被文件占住）不得抛到调用方——缓存是加速器不是故障点。"""
    blocker = tmp_path / "blocked"
    blocker.write_text("i am a file", encoding="utf-8")
    monkeypatch.setattr(tool_cache, "DATA_DIR", blocker)
    tool_cache.tool_cache_write("arxiv", "k", {"ok": True})   # 不抛
    # 确认确实没写成（blocker/tool_cache 不存在）
    assert not (blocker / "tool_cache").exists()


def test_concurrent_writes_to_distinct_keys_all_readable():
    """并发写不同键：文件互不干扰，全部可完整回放（实现为整文件 write_text，非原子重命名）。"""
    def worker(i: int) -> None:
        tool_cache.tool_cache_write("arxiv", f"q-{i}", {"i": i, "text": f"结果{i}"})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(16)))
    for i in range(16):
        assert tool_cache.tool_cache_read("arxiv", f"q-{i}") == {"i": i, "text": f"结果{i}"}
