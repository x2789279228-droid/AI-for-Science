"""工具结果落盘缓存：data/tool_cache/{name}_{sha1[:12]}.json。

原 agents/tools.py 的缓存 IO（R2 迁出）：arXiv/S2/OpenAlex 等外部查询的成功结果
落盘，断网演示时离线回放（discovery 适配器与 tools 共用同一命名与格式——
**文件布局是对外可见状态，键名算法 sha1(key)[:12] 不可变**）。
"""
from __future__ import annotations

import hashlib
import json

from .config import DATA_DIR


def _cache_path(name: str, key: str):
    return DATA_DIR / "tool_cache" / f"{name}_{hashlib.sha1(key.encode()).hexdigest()[:12]}.json"


def tool_cache_read(name: str, key: str) -> dict | None:
    """离线回放缓存：上次成功结果存 data/tool_cache/，断网演示时兜底。"""
    path = _cache_path(name, key)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 —— 缓存损坏视同无缓存
            return None
    return None


def tool_cache_write(name: str, key: str, payload: dict) -> None:
    try:
        path = _cache_path(name, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
