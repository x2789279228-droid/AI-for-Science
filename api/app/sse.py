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

# 心跳间隔（秒）。流里长时间没有任何字节时定期发一行 SSE 注释（`: keep-alive`）：
# ① Nginx 的 proxy_read_timeout（样例 300s）按「两次读之间的间隔」计——翻译 / 综述 /
#    外部核查端点自身的空闲上限是 900~1800s，中间一段静默就足以被代理掐断；
# ② 服务端只有往外写时才会发现客户端已经断开——没有心跳，断开的连接要等到下一个
#    事件或空闲超时（最长 30 分钟）才收尾，这期间响应生成器与事件队列一直挂着。
# 注释行对所有消费者透明：浏览器 EventSource 忽略；本项目全部解析器（前端共享解析器、
# 各域内联循环、Python 脚本与测试）只认 `event: ` / `data: ` 前缀行。
HEARTBEAT_S = 15.0


class EventQueue(queue.Queue):
    """SSE 事件队列：响应生成器退出（发完 done / 超时 / 客户端断开）后关闭。

    关闭后 put 直接丢弃、已缓冲的事件清空——此前除 translate 外的流式端点在客户端断开后
    worker 仍把全部事件堆进无人消费的队列（一次长问答 / 综述可堆到几十 MB）。worker 本身
    继续跑完（chat 的断点续跑语义要求如此；其余端点的结果也落库缓存），只是不再占内存。
    """
    closed: bool = False

    def put(self, item, block=True, timeout=None):
        if self.closed:
            return
        return super().put(item, block, timeout)

    def close(self) -> None:
        self.closed = True
        with self.mutex:
            self.queue.clear()


def new_queue() -> queue.Queue:
    return EventQueue()


def spawn(target, args=(), kwargs=None) -> None:
    """daemon 线程启动 worker（与基线 threading.Thread(target=..., daemon=True) 等价）。"""
    threading.Thread(target=target, args=args, kwargs=kwargs or {}, daemon=True).start()


# ---- P9 归因动作2：chat/resume worker 有界并发闸（p95 保护） ----
#
# 满闸时先在**请求线程**里等 `chat_queue_wait_s` 秒抢名额（不占 worker 名额、SSE 未开始），
# 仍抢不到 → 返回 False，路由层据此发 429 + Retry-After。名额在 worker 线程 finally 释放。
# limit<=0 = 关闭闸门（spawn_unbounded 回退旧行为）。闸状态单例按 (limit, wait) 缓存，
# settings 变更后自动重建——避免热更新残留旧信号量计数。

class ChatGate:
    def __init__(self, limit: int, wait_s: float) -> None:
        self.limit = limit
        self.wait_s = wait_s
        self._sem = threading.Semaphore(limit)
        self._lock = threading.Lock()
        self._inflight = 0
        self._rejected = 0

    def try_spawn(self, target, args=(), kwargs=None) -> bool:
        """抢名额（带排队）→ 成功启动 worker 返回 True；超时返回 False（调用方发 429）。"""
        if not self._sem.acquire(timeout=self.wait_s):
            with self._lock:
                self._rejected += 1
            return False
        kw = kwargs or {}
        with self._lock:
            self._inflight += 1

        def _run() -> None:
            try:
                target(*args, **kw)
            finally:
                with self._lock:
                    self._inflight -= 1
                self._sem.release()

        threading.Thread(target=_run, daemon=True).start()
        return True

    def status(self) -> dict:
        with self._lock:
            return {"limit": self.limit, "inflight": self._inflight,
                    "queued_wait_s": self.wait_s, "rejected": self._rejected}


_gate: ChatGate | None = None
_gate_key: tuple[int, float] | None = None
_gate_lock = threading.Lock()


def _current_gate() -> ChatGate | None:
    """按当前 settings 取/建闸；limit<=0 返回 None（不限流）。"""
    from .config import settings
    limit = int(settings.chat_worker_limit or 0)
    if limit <= 0:
        return None
    key = (limit, float(settings.chat_queue_wait_s))
    global _gate, _gate_key
    if _gate_key == key and _gate is not None:
        return _gate
    with _gate_lock:
        if _gate_key != key or _gate is None:
            _gate = ChatGate(limit, key[1])
            _gate_key = key
    return _gate


def spawn_chat(target, args=(), kwargs=None) -> bool:
    """受闸的 chat/resume worker 启动：返回 False 表示满闸排队超时，路由应回 429。
    闸门关闭（limit<=0）时退化为无界 spawn 并返回 True（旧行为）。"""
    gate = _current_gate()
    if gate is None:
        spawn(target, args, kwargs)
        return True
    return gate.try_spawn(target, args, kwargs)


def chat_gate_status() -> dict:
    """观测面（/health）：闸门关闭时 limit=0。"""
    gate = _current_gate()
    return gate.status() if gate else {"limit": 0, "inflight": 0,
                                       "queued_wait_s": 0, "rejected": 0}


def reset_chat_gate() -> None:
    """测试钩子：强制按当前 settings 重建闸（清 inflight/rejected 计数）。"""
    global _gate, _gate_key
    with _gate_lock:
        _gate, _gate_key = None, None


def saturated_response():
    """P9 动作2：worker 满闸且排队超时 → 429 + Retry-After（SSE 未开始，直接 JSON）。"""
    from fastapi.responses import JSONResponse

    from .config import settings
    return JSONResponse(
        status_code=429,
        headers={"Retry-After": str(max(1, int(settings.chat_retry_after_s or 2)))},
        content={"detail": "问答并发已满，请稍后重试", "kind": "chat_saturated",
                 "retry_after_s": int(settings.chat_retry_after_s or 2)})


def sse_response(q: queue.Queue, *, timeout_s: int, on_timeout: str = "error",
                 timeout_message: str = "", stop: threading.Event | None = None,
                 json_dumps=json.dumps) -> StreamingResponse:
    """把队列排空为 SSE 响应。

    on_timeout="chat"：超时 yield CHAT_TIMEOUT_FINAL + CHAT_TIMEOUT_DONE（chat 两端点）；
    on_timeout="error"：超时 yield error（timeout_message 为端点专属文案）后结束；
    stop 非空时：超时**前置位** stop，且生成器任何退出路径（含客户端断开）finally 置位。
    timeout_s 始终是「连续无事件的空闲上限」：等待窗口取 min(心跳间隔, 剩余额度)，
    窗口空转且额度未用完时发一行心跳注释后继续等——超时短于心跳间隔时行为与原先逐字节一致。
    """
    def _drain():
        idle_left = float(timeout_s)
        while True:
            wait = min(HEARTBEAT_S, idle_left)
            try:
                kind, data = q.get(timeout=max(wait, 0.0))
            except queue.Empty:
                idle_left -= wait
                if idle_left > 1e-6:      # 额度没用完：只是一次心跳窗口空转
                    yield ": keep-alive\n\n"
                    continue
                if stop is not None:
                    stop.set()
                if on_timeout == "chat":
                    yield CHAT_TIMEOUT_FINAL
                    yield CHAT_TIMEOUT_DONE
                else:
                    yield ('event: error\ndata: '
                           f'{{"message":"{timeout_message}"}}\n\n')
                return
            idle_left = float(timeout_s)
            yield f"event: {kind}\ndata: {json_dumps(data, ensure_ascii=False)}\n\n"
            if kind == "done":
                return

    def gen():
        try:
            yield from _drain()
        finally:
            # 客户端断开 / done / 超时：停止事件置位（续译靠缓存，基线 translate 语义），
            # 并关闭队列——之后 worker 的 put 不再累积
            if stop is not None:
                stop.set()
            if isinstance(q, EventQueue):
                q.close()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=_SSE_HEADERS)
