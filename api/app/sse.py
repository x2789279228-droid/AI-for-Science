"""SSE 流式响应统一 runner（R2）：线程 + 队列 + 生成器三件套的单一实现。

此前 11 个流式端点各拷贝一份样板（chat / resume / translate / discover×2 /
summary / survey / future-checks / ideas / writing）。差异只有四个正交维度，
全部参数化、逐字节保持原行为：

1. 超时秒数（300/180/600/900/1800）——协议值，见 tests/contract/test_sse_protocol_contract.py
2. 超时兜底报文：
   - chat 两端点：`final`（[执行超时] 形状，与基线逐字节一致）+ `done`
   - 其余端点：`error`（`{"message":"<端点专属文案>"}`）后直接 return（不发 done）
3. stop 事件（仅 translate）：超时前置位；生成器退出（含客户端断开）finally 置位
4. 事件序：正常路径 `event: {kind}` 逐条转发，`done` 到达即结束

worker 本体（业务逻辑）留在各端点，本模块只收样板。
"""
from __future__ import annotations

import json
import queue
import threading

from fastapi.responses import StreamingResponse

# chat 超时兜底（基线 routes.py /chat 的字面量原样；threads resume 的拼接版同字节）
CHAT_TIMEOUT_FINAL = ('event: final\ndata: {"answer":"[执行超时]","claims":[],"mode":"none",'
                      '"guardrails":["timeout"],"trace":[]}\n\n')
CHAT_TIMEOUT_DONE = "event: done\ndata: {}\n\n"

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def new_queue() -> queue.Queue:
    return queue.Queue()


def spawn(target, args=(), kwargs=None) -> None:
    """daemon 线程启动 worker（与基线 threading.Thread(target=..., daemon=True) 等价）。"""
    threading.Thread(target=target, args=args, kwargs=kwargs or {}, daemon=True).start()


def sse_response(q: queue.Queue, *, timeout_s: int, on_timeout: str = "error",
                 timeout_message: str = "", stop: threading.Event | None = None,
                 json_dumps=json.dumps) -> StreamingResponse:
    """把队列排空为 SSE 响应。

    on_timeout="chat"：超时 yield CHAT_TIMEOUT_FINAL + CHAT_TIMEOUT_DONE（chat 两端点）；
    on_timeout="error"：超时 yield error（timeout_message 为端点专属文案）后结束；
    stop 非空时：超时**前置位** stop，且生成器任何退出路径（含客户端断开）finally 置位。
    """
    def _drain():
        while True:
            try:
                kind, data = q.get(timeout=timeout_s)
            except queue.Empty:
                if stop is not None:
                    stop.set()
                if on_timeout == "chat":
                    yield CHAT_TIMEOUT_FINAL
                    yield CHAT_TIMEOUT_DONE
                else:
                    yield ('event: error\ndata: '
                           f'{{"message":"{timeout_message}"}}\n\n')
                return
            yield f"event: {kind}\ndata: {json_dumps(data, ensure_ascii=False)}\n\n"
            if kind == "done":
                return

    def gen():
        if stop is not None:
            try:
                yield from _drain()
            finally:
                stop.set()   # 客户端断开 → 续译靠缓存（基线 translate 语义）
        else:
            yield from _drain()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=_SSE_HEADERS)
