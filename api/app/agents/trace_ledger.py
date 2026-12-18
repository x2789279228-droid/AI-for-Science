"""Trace 记账代理（R6 自 runner.py 逐字迁出）：_TeeQueue 与 _save_trace。

TeeQueue：事件「先落本地列表（回放数据）再转发真实队列」；reasoning_delta 记账合并。
P1-1 回放竞态修复的 record_only 亦在此。
"""
from __future__ import annotations

import queue as queue_mod

from .. import trace_store


class _TeeQueue:
    """事件记账代理：put 先落本地列表（落盘 trace_events 用）再转发真实队列。

    节点侧只调用 q.put（鸭子类型），经 executor wrapper 的 configurable 白名单透传后
    行为与原 Queue 一致；capture 的 (kind, data) 序列即该线程的完整回放数据。
    """

    def __init__(self, sink: queue_mod.Queue) -> None:
        self._sink = sink
        self.captured: list[tuple] = []

    def put(self, item) -> None:
        # reasoning_delta 记账合并：连续思维链增量帧并入上一条（真实队列仍逐帧转发，
        # 流式不受影响）——防几百帧 delta 把 trace_events 回放数据撑爆
        if (item[0] == "reasoning_delta" and self.captured
                and self.captured[-1][0] == "reasoning_delta"):
            prev = self.captured[-1]
            self.captured[-1] = ("reasoning_delta",
                                 {"text": prev[1].get("text", "") + item[1].get("text", "")})
        else:
            self.captured.append(item)
        self._sink.put(item)

    def record_only(self, item) -> None:
        """只记账不转发（P1-1：done 先记账、trace 落盘后再由调用方转发，消回放竞态）。"""
        self.captured.append(item)


def _save_trace(tee: _TeeQueue, thread_id: str, conversation_id: str | None,
                turn: int | None, question: str, status: str) -> None:
    try:
        trace_store.append_trace(thread_id, conversation_id or "", turn or 0,
                                 question, status, tee.captured)
    except Exception:  # noqa: BLE001, S110 —— trace 落盘失败不阻塞主链路
        pass
