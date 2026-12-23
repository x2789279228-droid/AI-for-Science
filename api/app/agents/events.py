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


def emit_failure(config: dict | None, *, kind: str, detail: str = "",
                 **extra) -> None:
    """V4 轨迹评测：失败分类协议事件（retrieval_miss/tool_error/verification_fail/
    format_invalid/budget_exceeded/abstain 的产生点即发，恢复策略由 recover 事件给出）。
    超集新增 kind——既有事件序与形状不动（trace_store 账本按序追加）。"""
    evt: dict = {"kind": kind}
    if detail:
        evt["detail"] = detail[:160]
    evt.update(extra)
    _emit_event(config, "failure", evt)


def emit_recover(config: dict | None, *, count: int, kind: str, strategy: str,
                 route: str) -> None:
    """V4：恢复决策协议事件——失败分类 → 恢复策略映射的实测记录
    （eval_trace 据此算 recovery rate：收到 recover 且后续无同级 failure = 恢复成功）。"""
    _emit_event(config, "recover", {"count": count, "kind": kind or "unknown",
                                    "strategy": strategy or "noop", "route": route})
