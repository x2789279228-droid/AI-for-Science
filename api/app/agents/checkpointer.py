"""LangGraph SqliteSaver 断点续跑底座：checkpointer 单例 + 带 checkpoint 的主图单例。

- checkpoint 落盘 data/checkpoints.db（与业务库 scholar.db 分文件），进程重启后仍可恢复
- 单连接 check_same_thread=False：FastAPI 在 daemon 线程里同步 invoke，SqliteSaver
  内部自带 threading.Lock 串行化，跨线程安全
- 子图（executor wrapper 手动 invoke）不挂 checkpointer：避免与父图在同一 thread_id
  上写 checkpoint 冲突；子图粒度的失败由父图节点重跑覆盖（检索幂等）
- 单例创建不加锁：竞态最多多建一个 saver（同文件多连接无害），换取零阻塞风险
审查批 #13：连接补 WAL + busy_timeout（与业务库同口径，多进程/并发写不再立刻
locked）；新增 prune_checkpoints——终态会话的冗余 checkpoint 修剪（由 main 经
memory worker 的维护钩子周期调用，CHECKPOINT_PRUNE=0 可关）。
"""
from __future__ import annotations

import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver

from ..config import CHECKPOINT_DB_PATH
from ..log import logger

_saver: SqliteSaver | None = None
_graph = None  # type: ignore[var-annotated]

# chat_threads 终态：不再可能 resume（running|done|failed 之外预留 cancelled 口径）
_TERMINAL_STATUSES = ("done", "failed", "cancelled")


def get_saver() -> SqliteSaver:
    global _saver
    if _saver is None:
        conn = sqlite3.connect(CHECKPOINT_DB_PATH, check_same_thread=False, timeout=10.0)
        # 审查批 #13：与业务库同口径——WAL 允许读写并发，busy_timeout 让并发写
        # 等锁而非立刻 OperationalError: database is locked（checkpoints.db 已 400MB+，
        # 写入频繁，裸连接在多线程下曾随机 locked）
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        # 临时存储走内存（与业务库同口径）。VACUUM（prune_checkpoints 的收尾）把整库拷进
        # 临时库，页缓存一溢出就要往系统临时目录写文件——环境里的 TMPDIR / TEMP 指向不存在的
        # 路径时（计划任务、bash 启动环境泄漏），生产实例每轮维护都报
        # 「VACUUM 失败 unable to open database file」：修剪删掉的页全留在文件里，
        # checkpoints.db 永远收不回来（日志里持续复现，文件停在 411MB）
        conn.execute("PRAGMA temp_store=MEMORY")
        _saver = SqliteSaver(conn)
        _saver.setup()  # 建表（幂等）
    return _saver


def get_graph():
    """带 checkpointer 的主图进程级单例（run_stream/resume 共用，断点才能续上）。"""
    global _graph
    if _graph is None:
        from .graph import build_graph
        _graph = build_graph(checkpointer=get_saver())
    return _graph


_prune_offset = 0   # 轮转游标：每轮从上次停下的位置继续，扫到尾再回头


def prune_checkpoints(*, keep_last_per_thread: int = 1, max_threads: int = 200,
                      vacuum_min_free_mb: int = 0) -> dict:
    """终态会话的冗余 checkpoint 修剪（保守、幂等，由维护钩子周期调用）。

    背景：SqliteSaver 每次 invoke/续跑都追加新 checkpoint 行且从不删除（本机
    checkpoints.db 已 411MB / 2.6 万条），而 done/failed 会话的旧 checkpoint 永远不会
    再被读到。修剪规则：
    - 只动 chat_threads 中终态（done/failed/cancelled）线程；running 一律不碰；
    - 每个 (thread_id, checkpoint_ns) 只保留最新 keep_last_per_thread 条
      （SqliteSaver.get_tuple 取「最新」就是 ORDER BY checkpoint_id DESC LIMIT 1——
      保留字典序最大的即保留完整恢复语义）；
    - 被删 checkpoint 在 writes 表的对应行一并删除（防孤儿膨胀），保留组的不动；
    - 经 saver.cursor(transaction=True) 持锁执行并在退出时提交（与 saver 自身
      写路径同一把锁）。

    分页是**轮转**的：每轮最多看 max_threads 个线程（updated_at 旧→新），下一轮从
    上次的偏移继续，扫到尾再回头——只取「最早的 N 个」的话，线程数一旦超过 N，
    后来的线程永远轮不到清理。实测（真实库副本）：1950 线程一轮全量 2.1s，
    删 22,445 checkpoint + 115,225 writes，表占用 391MB → 109MB，integrity ok。

    vacuum_min_free_mb > 0：修剪后空闲页超过该值就 VACUUM 一次把文件收回去
    （需要约等于库大小的临时空间，期间写入等待；失败只记日志）。
    返回 {"threads_scanned", "threads_pruned", "checkpoints_deleted", "writes_deleted",
    "vacuumed", "offset"}。
    """
    global _prune_offset
    if keep_last_per_thread < 1:
        raise ValueError("keep_last_per_thread 必须 >= 1")
    from .. import db, threads_store  # infra 层（惰性导入，与文件内既有风格一致）

    threads_store.init()
    limit = max(1, int(max_threads))
    rows = db.query(
        "SELECT thread_id FROM chat_threads WHERE status IN (?,?,?) "
        "ORDER BY updated_at ASC, thread_id LIMIT ? OFFSET ?",
        (*_TERMINAL_STATUSES, limit, int(_prune_offset)))
    _prune_offset = 0 if len(rows) < limit else _prune_offset + len(rows)
    summary = {"threads_scanned": len(rows), "threads_pruned": 0,
               "checkpoints_deleted": 0, "writes_deleted": 0,
               "vacuumed": False, "offset": _prune_offset}
    saver = get_saver()
    if rows:
        with saver.cursor(transaction=True) as cur:
            for r in rows:
                tid = str(r["thread_id"])
                cur.execute("SELECT checkpoint_ns, checkpoint_id FROM checkpoints WHERE thread_id=?",
                            (tid,))
                by_ns: dict[str, list[str]] = {}
                for ns, cid in cur.fetchall():
                    by_ns.setdefault(str(ns), []).append(str(cid))
                drop: list[str] = []
                for ids in by_ns.values():
                    ids.sort()
                    drop.extend(ids[:-keep_last_per_thread])
                if not drop:
                    continue
                qm = ",".join("?" * len(drop))
                cur.execute(f"DELETE FROM checkpoints WHERE thread_id=? AND checkpoint_id IN ({qm})",
                            (tid, *drop))
                n_cp = max(cur.rowcount, 0)
                cur.execute(f"DELETE FROM writes WHERE thread_id=? AND checkpoint_id IN ({qm})",
                            (tid, *drop))
                n_wr = max(cur.rowcount, 0)
                summary["checkpoints_deleted"] += n_cp
                summary["writes_deleted"] += n_wr
                if n_cp or n_wr:
                    summary["threads_pruned"] += 1
    if vacuum_min_free_mb > 0:
        try:
            with saver.cursor(transaction=False) as cur:
                # freelist_count / page_size 是 PRAGMA 不是 SQL 函数，逐条读
                free_pages = cur.execute("PRAGMA freelist_count").fetchone()[0]
                page_size = cur.execute("PRAGMA page_size").fetchone()[0]
                if int(free_pages) * int(page_size) >= int(vacuum_min_free_mb) * 1024 * 1024:
                    cur.execute("VACUUM")   # 不在事务里跑（saver 连接此刻无未提交事务）
                    summary["vacuumed"] = True
        except sqlite3.Error as e:   # 收不回文件只是磁盘占用，不影响功能
            logger.warning(f"checkpoint 库 VACUUM 失败（忽略）: {type(e).__name__}: {e}",
                           module="checkpoint")
    return summary
