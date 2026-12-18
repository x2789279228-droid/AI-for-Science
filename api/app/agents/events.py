"""Agent 事件出口（R5）：SSE 队列推送的唯一实现。

原 agents/nodes.py 的 _queue/_emit_event/_emit（逐字迁出）。tools 与 specialists
此前经「惰性导入 nodes._emit_event」绕环——事件出口独立成模块后，各方直接导入，
nodes 包保留同名 re-export（导入面契约不变）。
"""
from __future__ import annotations

import queue as queue_mod


def _queue(config: dict | None) -> queue_mod.Queue | None:
    return ((config or {}).get("configurable") or {}).get("queue")


def _emit_event(config: dict | None, kind: str, data: dict) -> None:
    """向 SSE 队列推送协议事件（kind: trace/plan/tool_call/tool_result/evidence/verifier…）。"""
    q = _queue(config)
    if q is not None:
        q.put((kind, data))


def _emit(config: dict | None, card: dict) -> None:
    _emit_event(config, "trace", card)
