"""共享 HTTP 连接池（P5 · 性能优化方针 12-23）。

远程 TLS 端点每次新建连接要 100–300ms 握手，一轮问答 5–8 次 LLM 结构化/流式调用即
白扔 0.5–2s。这里持有一个进程级 `httpx.Client`（内置连接池，线程安全——FastAPI 同步
端点跑在线程池、runner 又起 worker 线程并发用），让 chat/stream_chat 复用 keep-alive。

约束：
- 只共享「传输层」连接，不缓存任何响应语义（业务降级/重试逻辑仍在各调用点）。
- 生命周期：`get()` 懒建（首次真实请求才建池），应用关停 `close_shared()` 释放。
- 上限按并发问答规模给足余量，打满会排队而非报错——按演示并发调 max_connections。
"""
from __future__ import annotations

import threading

import httpx

_lock = threading.Lock()
_client: httpx.Client | None = None


def get() -> httpx.Client:
    global _client
    c = _client
    if c is not None:
        return c
    with _lock:
        if _client is None:
            _client = httpx.Client(
                limits=httpx.Limits(max_keepalive_connections=32, max_connections=64),
                # 单请求超时由各调用点传入（_timeout()），客户端不设默认超时
                timeout=httpx.Timeout(None),
            )
        return _client


def close_shared() -> None:
    """应用关停时释放连接池（幂等）。"""
    global _client
    with _lock:
        if _client is not None:
            try:
                _client.close()
            except Exception:  # noqa: S110, BLE001 —— 关停尽力而为，池关闭失败不影响进程退出
                pass
            _client = None
