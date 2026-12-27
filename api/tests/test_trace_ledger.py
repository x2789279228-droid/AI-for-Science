"""Trace 记账代理补测（A1）：_TeeQueue.put / record_only 与 _save_trace。

trace_store.append_trace 打桩在边界上（不落库）；不启动任何后台线程。
"""
from __future__ import annotations

import queue

from app.agents import trace_ledger
from app.agents.trace_ledger import _save_trace, _TeeQueue


def test_tee_queue_put_captures_and_forwards_in_order():
    """put：先落本地 captured（回放数据）再原样转发真实队列，顺序一致。"""
    sink = queue.Queue()
    tee = _TeeQueue(sink)
    items = [("trace", {"n": 1}), ("delta", {"t": "a"}), ("final", {"answer": "A"})]
    for item in items:
        tee.put(item)
    assert tee.captured == items
    forwarded = [sink.get_nowait() for _ in range(3)]
    assert forwarded == items and sink.empty()


def test_tee_queue_merges_consecutive_reasoning_delta_for_capture_only():
    """连续 reasoning_delta 合并进上一条 captured；真实队列仍逐帧转发。"""
    sink = queue.Queue()
    tee = _TeeQueue(sink)
    frames = [
        ("reasoning_delta", {"text": "先"}),
        ("reasoning_delta", {"text": "想"}),
        ("reasoning_delta", {}),                     # 缺 text → 默认空串
        ("trace", {"n": 1}),                         # 非 delta → 隔断
        ("reasoning_delta", {"text": "再想"}),
    ]
    for item in frames:
        tee.put(item)
    assert tee.captured == [
        ("reasoning_delta", {"text": "先想"}),
        ("trace", {"n": 1}),
        ("reasoning_delta", {"text": "再想"}),
    ]
    assert [sink.get_nowait() for _ in range(5)] == frames, "流式转发不得合并"


def test_tee_queue_reasoning_delta_with_empty_capture_is_not_merged():
    """captured 为空时首个 reasoning_delta 直接记录，不触发越界合并。"""
    sink = queue.Queue()
    tee = _TeeQueue(sink)
    tee.put(("reasoning_delta", {"text": "首帧"}))
    assert tee.captured == [("reasoning_delta", {"text": "首帧"})]
    assert sink.get_nowait() == ("reasoning_delta", {"text": "首帧"})


def test_tee_queue_record_only_appends_without_forwarding():
    """record_only：只记账不转发（done 先记账、trace 落盘后再由调用方转发）。"""
    sink = queue.Queue()
    tee = _TeeQueue(sink)
    tee.put(("trace", {"n": 1}))
    tee.record_only(("done", {}))
    assert tee.captured == [("trace", {"n": 1}), ("done", {})]
    assert sink.get_nowait() == ("trace", {"n": 1})
    assert sink.empty(), "record_only 不得写入真实队列"


def test_save_trace_delegates_full_event_capture(monkeypatch):
    """_save_trace：把 captured 与元数据完整交给 trace_store.append_trace。"""
    calls: list[tuple] = []
    monkeypatch.setattr(trace_ledger.trace_store, "append_trace",
                        lambda *args: calls.append(args))
    sink = queue.Queue()
    tee = _TeeQueue(sink)
    tee.put(("trace", {"n": 1}))
    tee.put(("final", {"answer": "A"}))
    # None 的会话 id / turn 归一为 "" / 0
    _save_trace(tee, "tid_1", None, None, "问题一", "done")
    assert calls == [("tid_1", "", 0, "问题一", "done", tee.captured)]
    # 显式值原样透传
    _save_trace(tee, "tid_2", "conv_2", 3, "问题二", "failed")
    assert calls[-1] == ("tid_2", "conv_2", 3, "问题二", "failed", tee.captured)


def test_save_trace_swallows_trace_store_failure(monkeypatch):
    """trace 落盘失败不阻塞主链路（异常在 _save_trace 内吞掉）。"""
    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(trace_ledger.trace_store, "append_trace", boom)
    tee = _TeeQueue(queue.Queue())
    tee.put(("trace", {"n": 1}))
    assert _save_trace(tee, "tid", "c", 1, "q", "done") is None
