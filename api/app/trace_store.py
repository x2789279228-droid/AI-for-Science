"""Trace 事件流持久化（trace_events）：右侧 Trace 时间线回放的数据源。

- thread_id 即 trace_id（"{conversation_id}:{turn}"，与 chat_threads 一一对应）
- 首次执行与断点续跑的事件经 append_trace 追加进同一线程账本——回放即为完整历史
- 只存事件流账本，复用 db.py 的 tx()/query() 通用接口，不改动 db.py

P10（性能优化方针 12-23）·追加式改造：旧 `append_trace` 每次「读整段 events_json →
合并 → 写回」，写成本 O(历史长度) 且全程占着全局写锁——长会话/续跑轮次多时在并发
曲线上是可观的放大器（归因表当时 10ms/请求，541 页书的长账本会线性恶化）。现在：

- 新表 `trace_event_rows`：**只追加**（executemany O(新事件)），单行 JSON，不再读旧账；
- `trace_events.events_json` 变成**快照基座**（snapshot base）：新线程初始为 '[]'，
  旧库既有整段 JSON 天然兼容（继续作为 base 读取）；
- 追加行数超过 `_COMPACT_ROWS` 时**摊还压缩**：base + rows 合并回 events_json（含
  `_MAX_EVENTS` 截断标记）并清行——写放大被压缩频率摊薄，读侧只做 base + 少量行拼接；
- get_trace 读路径合并 base + 行，输出形状与旧实现逐字段一致（truncated 标记语义保留），
  删除/剪枝连带清行。
"""
from __future__ import annotations

import json
import sqlite3

from . import db

_DDL = """
CREATE TABLE IF NOT EXISTS trace_events (
  thread_id       TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL DEFAULT '',
  turn            INTEGER NOT NULL DEFAULT 0,
  question        TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL DEFAULT 'running',  -- running|done|failed
  events_json     TEXT NOT NULL DEFAULT '[]',
  n_events        INTEGER NOT NULL DEFAULT 0,
  updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trace_conv ON trace_events(conversation_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_trace_updated ON trace_events(updated_at);
CREATE TABLE IF NOT EXISTS trace_event_rows (
  rowid     INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_id TEXT NOT NULL,
  kind      TEXT NOT NULL,
  data_json TEXT NOT NULL,
  ts        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trace_rows_thread ON trace_event_rows(thread_id, rowid);
"""

_MAX_EVENTS = 2000   # 单线程事件账本上限（保留最后 N 条；截断时在账本头部写标记）
_COMPACT_ROWS = 256  # 未合并追加行数阈值：超过则在写入事务里顺带压缩进 events_json

_inited = False


def init() -> None:
    """建表（幂等）；进程内只执行一次。旧库补 n_events 列（追加式账本的总量计数）。"""
    global _inited
    if _inited:
        return
    with db.tx() as c:
        c.executescript(_DDL)
        try:   # 老库升级：CREATE IF NOT EXISTS 不会给既有表补列
            c.execute("ALTER TABLE trace_events ADD COLUMN n_events INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass   # 列已存在
        try:   # 旧库首次升级：以行表 + base 估算总量（base 长度无法白拿，近似无害——
               # 只影响压缩时机，get_trace 读侧仍按 _MAX_EVENTS 封顶）
            c.execute("UPDATE trace_events SET n_events = "
                      "(SELECT COUNT(*) FROM trace_event_rows r WHERE r.thread_id = trace_events.thread_id) "
                      "WHERE n_events = 0")
        except sqlite3.Error:
            pass
    _inited = True


def _append_rows(c, thread_id: str, events: list) -> None:
    ts = db.now()
    c.executemany(
        "INSERT INTO trace_event_rows(thread_id,kind,data_json,ts) VALUES(?,?,?,?)",
        [(thread_id, k, json.dumps(d, ensure_ascii=False), ts) for k, d in events])


def _compact(c, thread_id: str) -> None:
    """base + 未合并行 → 回写 events_json（带截断标记），删行。压缩后账本回到纯 base。"""
    row = c.execute("SELECT events_json FROM trace_events WHERE thread_id=?",
                    (thread_id,)).fetchone()
    merged = json.loads(row["events_json"] or "[]") if row else []
    for r in c.execute("SELECT kind, data_json FROM trace_event_rows WHERE thread_id=?"
                       " ORDER BY rowid", (thread_id,)):
        merged.append({"kind": r["kind"], "data": json.loads(r["data_json"])})
    if len(merged) > _MAX_EVENTS:
        dropped = len(merged) - _MAX_EVENTS
        merged = [{"kind": "trace_truncated", "data": {"dropped": dropped}}] \
            + merged[-_MAX_EVENTS:]
    c.execute("UPDATE trace_events SET events_json=?, n_events=? WHERE thread_id=?",
              (json.dumps(merged, ensure_ascii=False), len(merged), thread_id))
    c.execute("DELETE FROM trace_event_rows WHERE thread_id=?", (thread_id,))


def load_extra_events(thread_ids: list[str]) -> dict[str, list]:
    """批量取未合并的追加行（供直读 events_json 的老消费者补全，如 health 聚合、
    /qa/recent）：{thread_id: [event,…]} 按写入序；无行返回空列表。base 由调用方从
    trace_events.events_json 自行解析（两者顺序拼接即完整账本）。"""
    init()
    out: dict[str, list] = {}
    ids = [t for t in dict.fromkeys(thread_ids) if t]
    if not ids:
        return out
    qm = ",".join("?" * len(ids))
    try:
        for r in db.query(f"SELECT thread_id, kind, data_json FROM trace_event_rows "
                          f"WHERE thread_id IN ({qm}) ORDER BY thread_id, rowid", tuple(ids)):
            try:
                out.setdefault(r["thread_id"], []).append(
                    {"kind": r["kind"], "data": json.loads(r["data_json"])})
            except ValueError:
                continue
    except sqlite3.Error:
        return out   # 表未建（从未用过新实现）：无增量
    return out


def append_trace(thread_id: str, conversation_id: str, turn: int, question: str,
                 status: str, events: list) -> None:
    """追加事件（P10：追加式行存储，不再读改写整段 JSON）。行不存在则创建。

    单事务内完成「summary upsert + executemany 追加 + 阈值压缩」：进程内写经全局写锁
    串行化（审查批 #3 语义不变），但持锁时长从 O(历史) 降到 O(新事件)——摘要/续跑多批
    追加不再逐次搬运整本账。压缩触发二选一：未合并行数 > `_COMPACT_ROWS`（读侧效率），
    或总事件数 > `_MAX_EVENTS`（保持旧实现的**存储侧封顶**语义：账本超上限即折进
    events_json，头部写 {"kind":"trace_truncated",...} 标记；get_trace 还原顶层
    truncated 字段）。"""
    init()
    with db.tx() as c:
        c.execute(
            "INSERT INTO trace_events(thread_id,conversation_id,turn,question,status,"
            "events_json,n_events,updated_at) VALUES(?,?,?,?,?,'[]',0,?) "
            "ON CONFLICT(thread_id) DO UPDATE SET status=excluded.status,"
            "updated_at=excluded.updated_at",
            (thread_id, conversation_id, turn, question[:500], status, db.now()))
        if events:
            _append_rows(c, thread_id, events)
            c.execute("UPDATE trace_events SET n_events = n_events + ? WHERE thread_id=?",
                      (len(events), thread_id))
            row = c.execute("SELECT n_events FROM trace_events WHERE thread_id=?",
                            (thread_id,)).fetchone()
            n = c.execute("SELECT COUNT(*) FROM trace_event_rows WHERE thread_id=?",
                          (thread_id,)).fetchone()[0]
            total = int(row[0]) if row else n
            if n > _COMPACT_ROWS or total > _MAX_EVENTS:
                _compact(c, thread_id)


def get_trace(thread_id: str) -> dict | None:
    """回放账本：{trace_id, question, status, events:[{kind,data}...]} 或 None。
    events = 快照 base（含旧库整段 JSON / 压缩后账本）+ 未合并的追加行，按序合并；
    截断标记还原为顶层 truncated=true / truncated_dropped（标记事件本身不进 events）。"""
    init()
    rows = db.query("SELECT * FROM trace_events WHERE thread_id=?", (thread_id,))
    if not rows:
        return None
    d = dict(rows[0])
    d["trace_id"] = d.pop("thread_id")
    events = json.loads(d.pop("events_json") or "[]")
    for r in db.query("SELECT kind, data_json FROM trace_event_rows WHERE thread_id=?"
                      " ORDER BY rowid", (thread_id,)):
        events.append({"kind": r["kind"], "data": json.loads(r["data_json"])})
    truncated = False
    dropped = None
    if events and isinstance(events[0], dict) and events[0].get("kind") == "trace_truncated":
        truncated = True
        dropped = (events[0].get("data") or {}).get("dropped")
        events = events[1:]
    # 未压缩尾部可能短暂超出上限（行先追加、下个批次才压缩）：读侧按同一口径裁剪，
    # 保证任何时刻 get_trace 的形状与旧实现（≤_MAX_EVENTS + 标记）一致。
    if len(events) > _MAX_EVENTS:
        dropped = (dropped or 0) + len(events) - _MAX_EVENTS
        events = events[-_MAX_EVENTS:]
        truncated = True
    if truncated:
        d["truncated"] = True
        d["truncated_dropped"] = dropped
    d["events"] = events
    return d


def delete_trace(thread_id: str) -> None:
    """删除单线程回放账本（删除会话时随 chat_threads 一并清理）；追加行同删。"""
    init()
    with db.tx() as c:
        c.execute("DELETE FROM trace_events WHERE thread_id=?", (thread_id,))
        c.execute("DELETE FROM trace_event_rows WHERE thread_id=?", (thread_id,))


def delete_traces_by_conversation(conversation_id: str) -> None:
    """删除整会话回放账本（trace_events 与 chat_threads 同库同 conversation_id 键）。"""
    init()
    with db.tx() as c:
        c.execute("DELETE FROM trace_event_rows WHERE thread_id IN "
                  "(SELECT thread_id FROM trace_events WHERE conversation_id=?)",
                  (conversation_id,))
        c.execute("DELETE FROM trace_events WHERE conversation_id=?", (conversation_id,))
