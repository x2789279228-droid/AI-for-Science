"""Trace 事件流持久化（trace_events）：右侧 Trace 时间线回放的数据源。

- thread_id 即 trace_id（"{conversation_id}:{turn}"，与 chat_threads 一一对应）
- 首次执行与断点续跑的事件经 append_trace 追加进同一行——回放即为「首次+续跑」完整历史
- 只存事件流账本，复用 db.py 的 tx()/query() 通用接口，不改动 db.py
"""
from __future__ import annotations

import json

from . import db

_DDL = """
CREATE TABLE IF NOT EXISTS trace_events (
  thread_id       TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL DEFAULT '',
  turn            INTEGER NOT NULL DEFAULT 0,
  question        TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL DEFAULT 'running',  -- running|done|failed
  events_json     TEXT NOT NULL DEFAULT '[]',
  updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trace_conv ON trace_events(conversation_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_trace_updated ON trace_events(updated_at);
"""

_MAX_EVENTS = 2000   # 单线程事件账本上限（保留最后 N 条；截断时在账本头部写标记）

_inited = False


def init() -> None:
    """建表（幂等）；进程内只执行一次。"""
    global _inited
    if _inited:
        return
    with db.tx() as c:
        c.executescript(_DDL)
    _inited = True


def append_trace(thread_id: str, conversation_id: str, turn: int, question: str,
                 status: str, events: list) -> None:
    """追加事件后落盘（同线程续跑时并入既有历史，回放保持完整时序）；行不存在则创建。

    读-并-写整体在一个写事务里（审查批 #3：进程内写经写锁串行化）——两个写者并发
    追加不再互相覆盖丢事件。账本超过 _MAX_EVENTS 时只保留最后 _MAX_EVENTS 条，并在
    账本头部写入 {"kind":"trace_truncated", ...} 标记事件（未知 kind 对既有读者
    health/audit/前端 TracePanel 均无害；get_trace 还原为顶层 truncated 字段）。"""
    init()
    with db.tx() as c:
        row = c.execute("SELECT events_json FROM trace_events WHERE thread_id=?",
                        (thread_id,)).fetchone()
        merged = json.loads(row["events_json"] or "[]") if row else []
        merged.extend({"kind": k, "data": d} for k, d in events)
        if len(merged) > _MAX_EVENTS:
            dropped = len(merged) - _MAX_EVENTS
            merged = [{"kind": "trace_truncated", "data": {"dropped": dropped}}] \
                + merged[-_MAX_EVENTS:]
        c.execute(
            "INSERT INTO trace_events(thread_id,conversation_id,turn,question,status,"
            "events_json,updated_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(thread_id) DO UPDATE SET status=excluded.status,"
            "events_json=excluded.events_json,updated_at=excluded.updated_at",
            (thread_id, conversation_id, turn, question[:500], status,
             json.dumps(merged, ensure_ascii=False), db.now()))


def get_trace(thread_id: str) -> dict | None:
    """回放数据源：{trace_id, question, status, events:[{kind,data}...]} 或 None。
    曾被截断的账本额外带顶层 truncated=true / truncated_dropped（标记事件本身
    不出现在 events 里，回放端事件序列与截断前形状一致）。"""
    init()
    rows = db.query("SELECT * FROM trace_events WHERE thread_id=?", (thread_id,))
    if not rows:
        return None
    d = dict(rows[0])
    d["trace_id"] = d.pop("thread_id")
    events = json.loads(d.pop("events_json") or "[]")
    if events and isinstance(events[0], dict) and events[0].get("kind") == "trace_truncated":
        d["truncated"] = True
        d["truncated_dropped"] = (events[0].get("data") or {}).get("dropped")
        events = events[1:]
    d["events"] = events
    return d


def delete_trace(thread_id: str) -> None:
    """删除单线程回放账本（删除会话时随 chat_threads 一并清理）。"""
    init()
    with db.tx() as c:
        c.execute("DELETE FROM trace_events WHERE thread_id=?", (thread_id,))


def delete_traces_by_conversation(conversation_id: str) -> None:
    """删除整会话回放账本（trace_events 与 chat_threads 同库同 conversation_id 键）。"""
    init()
    with db.tx() as c:
        c.execute("DELETE FROM trace_events WHERE conversation_id=?", (conversation_id,))
