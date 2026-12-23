"""进程内缓存基建：线程安全 TTLCache + 全局数据版本（data_revision）。

单机 SQLite 项目不需要 Redis——热点只读载荷（文献列表/族视图/图谱/DocIR）
用进程内 TTL 缓存消除重复计算；写路径（上传/解析完成/删除/改名/去重决策）
bump data_revision，所有以 revision 为键的缓存自然失效。

设计约束：
- TTLCache 线程安全（get/set 加锁），供 FastAPI 请求线程与解析 worker 并发使用
- revision 以 meta 表为真相源（P6）：TTLCache 本身仍是进程内存（重启即空），
  但 data_revision / memory_revision 跨进程持久——答案级缓存 answer_cache 拿它做键维，
  重启后不会与旧版本行同键脏读
- 命中信息随载荷返回（cached/cache_age），答辩可展示「二次加载命中缓存」
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable
from typing import Any


class TTLCache:
    """TTL + 容量上限的线程安全缓存（get 不续期，set 刷新时间戳）。

    value_factory 模式：get_or_build 原子化「查→算→存」，并发同键请求
    可能重复计算（不排队），但结果一致且写回唯一——对只读缓存足够。
    实例自注册到 _ALL_CACHES（clear_all 供测试隔离/运维一键清空）。
    """

    def __init__(self, maxsize: int = 64, ttl: float = 60.0) -> None:
        self._maxsize = max(int(maxsize), 1)
        self._ttl = float(ttl)
        self._lock = threading.Lock()
        self._data: dict[Hashable, tuple[float, Any]] = {}
        with _registry_lock:
            _ALL_CACHES.append(self)

    def get(self, key: Hashable) -> tuple[Any, float] | None:
        """命中返回 (value, age_s)，未命中/过期返回 None（过期条目顺手清除）。"""
        now = time.monotonic()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            ts, value = item
            age = now - ts
            if age >= self._ttl:
                self._data.pop(key, None)
                return None
            return value, age

    def set(self, key: Hashable, value: Any) -> None:
        with self._lock:
            if len(self._data) >= self._maxsize and key not in self._data:
                # 淘汰最旧一条（时间戳最小）；容量是护栏不是 LRU 精确语义
                oldest = min(self._data, key=lambda k: self._data[k][0])
                self._data.pop(oldest, None)
            self._data[key] = (time.monotonic(), value)

    def get_or_build(self, key: Hashable, build: Callable[[], Any]) -> tuple[Any, float, bool]:
        """返回 (value, age_s, cached)；未命中时执行 build 并写回。"""
        hit = self.get(key)
        if hit is not None:
            return hit[0], hit[1], True
        value = build()
        self.set(key, value)
        return value, 0.0, False

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


_registry_lock = threading.Lock()
_ALL_CACHES: list[TTLCache] = []


def clear_all() -> None:
    """清空全部注册缓存（测试隔离 autouse fixture / 运维热刷新用）。"""
    with _registry_lock:
        caches = list(_ALL_CACHES)
    for c in caches:
        c.clear()


# ---- 全局数据版本（写路径 bump → 键含 revision 的缓存整体失效） ----

_revision_lock = threading.Lock()
_revision = 0
_rev_loaded = False           # P6：进程内值是否已从 meta 装载（懒，避免 import 期触库）
_mem_rev_lock = threading.Lock()
_mem_rev = 0
_mem_rev_loaded = False


# P6（性能优化方针 12-23）：revision 持久化到 meta 表。进程内 int 重启即归零，直接拿去
# 当答案级缓存（answer_cache）的键维必脏读；这里以 meta 为真相源——首次访问装载、bump 写回。
# 装载/写回失败（表未建、库锁）退回进程内口径：宁可多失效一轮，不可脏读。


def _persisted_rev(key: str, fallback: int) -> int:
    try:
        from . import db
        row = db.query("SELECT value FROM meta WHERE key=?", (key,))
        return int(row[0]["value"]) if row else fallback
    except Exception:  # noqa: BLE001 —— 元信息不可用不阻断问答
        return fallback


def _write_rev(key: str, value: int) -> None:
    try:
        from . import db
        with db.tx() as c:
            c.execute("INSERT INTO meta(key,value,ts) VALUES(?,?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value, ts=excluded.ts",
                      (key, str(value), db.now()))
    except Exception:  # noqa: S110, BLE001 —— 持久失败仍保持进程内 bump 生效
        pass


def get_revision() -> int:
    global _revision, _rev_loaded
    if not _rev_loaded:
        with _revision_lock:
            if not _rev_loaded:
                _revision = _persisted_rev("data_revision", _revision)
                _rev_loaded = True
    return _revision


def bump_revision() -> int:
    """数据变更后调用：返回新版本号（只增；P6 起持久化到 meta 表）。"""
    global _revision, _rev_loaded
    with _revision_lock:
        if not _rev_loaded:   # 先装载再自增，避免重启后从 0 与旧持久行同版本
            _revision = _persisted_rev("data_revision", _revision)
            _rev_loaded = True
        _revision += 1
        _write_rev("data_revision", _revision)
        return _revision


# ---- 模块七记忆版本（P6 答案缓存键的又一维：use_memory 轮次必须感知记忆变化） ----


def get_memory_revision() -> int:
    global _mem_rev, _mem_rev_loaded
    if not _mem_rev_loaded:
        with _mem_rev_lock:
            if not _mem_rev_loaded:
                _mem_rev = _persisted_rev("memory_revision", 0)
                _mem_rev_loaded = True
    return _mem_rev


def bump_memory_revision() -> int:
    """记忆事件写入后调用（memory/store.add_event）。"""
    global _mem_rev, _mem_rev_loaded
    with _mem_rev_lock:
        if not _mem_rev_loaded:
            _mem_rev = _persisted_rev("memory_revision", 0)
            _mem_rev_loaded = True
        _mem_rev += 1
        _write_rev("memory_revision", _mem_rev)
        return _mem_rev


def rev_key(*parts: Hashable) -> tuple:
    """把 revision 并入缓存键的便捷封装。"""
    return (get_revision(), *parts)
