"""记忆巩固 worker（模块七 P1，清单 §三#9）：仿 tracker/recovery——daemon 线程 +
`_stop.wait(interval)` 睡眠循环 + 退出 Event + `interval<=0` 关闭（不引入 APScheduler）。

周期任务：
1) FadeMem 强度重算 + 滞回层迁移（drift.recalculate_strengths，只改排序乘子不删数据）；
2) 假设 FSM 复核：proposed → active（出现同主题新证据，verdict_source=evidence）；
   同主题更新假设出现 → 旧 proposed/active 标 superseded（refuted/supported 判定留给
   briefing 显式触发——判定源可控可审计，worker 不代行 judge）；
3) 简报缓存预热：cached_brief 用户级 + 最近 3 个活跃会话级（judge 回填线程化不阻塞）。
   P7#2（性能优化方针 12-23）：`MEMORY_EVENT_WARM_ENABLED=1` 时改为事件驱动——新论文入库 /
   新记忆写入 / 会话产生新事件触发 `schedule_warm`（防抖+冷却合并），worker 轮只按
   `MEMORY_WARM_FALLBACK_TICKS` 低频兜底扫描（防事件遗漏致简报陈旧）。默认关=既往逐字行为。
4) 数据保鲜（默认关，env 显式开启）：qa_logs 超龄行 / 推荐孤儿反馈清理（_maintenance）。
"""
from __future__ import annotations

import logging
import threading
import time

from ..config import settings
from ..db import query as db_query
from . import briefing, drift, store

log = logging.getLogger("meridian.memory")

_stop = threading.Event()
_thread: threading.Thread | None = None

# 同主题假设判定：内容 bigram 包含度 ≥ 0.35（与 briefing._SIM_THRESHOLD 同族口径）
_HYP_SIM_THRESHOLD = 0.35


# ---- P7#2：事件驱动简报预热（默认关，flag 关时以下全部零副作用） ----
#
# 触发源：store.add_event（新记忆写入/抽取落库）、library 解析完成（新论文入库）。
# schedule_warm 只做「入队 + 防抖 Timer」，真正的 cached_brief 在 daemon Timer 线程跑，
# 请求路径零阻塞；同 key 冷却窗内的重复触发丢弃（一轮问答结束会连写多条记忆事件）。

_warm_lock = threading.Lock()
_warm_pending: dict[str, tuple[str, str]] = {}   # key → (user_id, conversation_id)
_warm_timer: threading.Timer | None = None
_warm_last: dict[str, float] = {}                # key → 上次真实预热时刻（冷却）
_tick = 0


def schedule_warm(conversation_id: str = "", *, user_id: str = "local") -> bool:
    """事件触发简报预热排队（flag 关 → 立即 False，无副作用）。返回 True=已排队。"""
    if not settings.memory_event_warm_enabled:
        return False
    key = f"{user_id}|{conversation_id}"
    cd = float(settings.memory_warm_cooldown_s or 0)
    with _warm_lock:
        if cd > 0 and time.time() - _warm_last.get(key, -1e12) < cd:
            return False
        _warm_pending[key] = (user_id, conversation_id)
        global _warm_timer
        if _warm_timer is not None:
            _warm_timer.cancel()
        _warm_timer = threading.Timer(
            max(0.01, float(settings.memory_warm_debounce_s or 1.0)), _flush_warm)
        _warm_timer.daemon = True
        _warm_timer.start()
    return True


def _flush_warm() -> None:
    global _warm_timer
    with _warm_lock:
        items = list(_warm_pending.values())
        _warm_pending.clear()
        _warm_timer = None
    now = time.time()
    for user_id, cid in items:
        with _warm_lock:
            _warm_last[f"{user_id}|{cid}"] = now
        try:
            if cid:
                briefing.cached_brief(conversation_id=cid, user_id=user_id)
            else:
                briefing.cached_brief(user_id=user_id)
        except Exception as e:  # noqa: BLE001 —— 预热失败由兜底扫描补
            log.warning("事件驱动预热失败（忽略）: %s: %s", type(e).__name__, e)


def cancel_pending_warm() -> None:
    """测试/关停钩子：撤销未刷出的防抖批次与冷却记录。"""
    global _warm_timer
    with _warm_lock:
        _warm_pending.clear()
        if _warm_timer is not None:
            _warm_timer.cancel()
            _warm_timer = None
        _warm_last.clear()


def start_memory_worker() -> bool:
    """启动巩固 worker；interval<=0 返回 False（关闭口径，仿 tracking worker）。"""
    global _thread
    if settings.memory_worker_interval_s <= 0:
        return False
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(settings.memory_worker_interval_s,),
                               daemon=True, name="memory-worker")
    _thread.start()
    return True


def stop_memory_worker() -> None:
    _stop.set()
    t = _thread
    if t is not None and t.is_alive():
        t.join(timeout=3.0)


def _loop(interval: int) -> None:
    # 先等后跑：启动即跑会拖慢首请求与测试（tracker 同款约定）
    while not _stop.wait(interval):
        try:
            summary = run_once()
            log.info("巩固 worker 一轮完成: %s", summary)
        except Exception as e:  # noqa: BLE001 —— 周期任务失败不中断循环
            log.warning("巩固 worker 一轮失败: %s: %s", type(e).__name__, e)


def _review_hypotheses(*, user_id: str = "local") -> dict:
    """FSM 复核（清单 §2.2 触发器）：proposed→active 与同主题 superseded。"""
    promoted = superseded = 0
    # 只复核**本人**假设：文献摘录不充当假设（store.OWN_ONLY_KINDS / 来源纪律）
    hyps = [h for h in store.list_own_events(kind="hypothesis", user_id=user_id, limit=100)
            if h["status"] in ("proposed", "active")]
    hyps.sort(key=lambda h: h["ts"])          # 旧→新
    for i, h in enumerate(hyps):
        evidence = briefing.collect_new_evidence(h, user_id=user_id)
        if h["status"] == "proposed" and evidence:
            try:
                store.transition(h["id"], "active",
                                 why="worker 复核：出现同主题新证据", verdict_source="evidence")
                promoted += 1
            except store.FSMError:
                pass
        # 同主题更新假设 → 旧假设 superseded（append-only 演化史）
        for newer in hyps[i + 1:]:
            if newer["status"] not in ("proposed", "active"):
                continue
            from .briefing import _sim_to_hyp
            if _sim_to_hyp(h, newer["content"]) >= _HYP_SIM_THRESHOLD:
                store.supersede_event(h["id"], by_id=newer["id"],
                                      why="worker 复核：同主题更新假设提出", source="agent")
                superseded += 1
                break
    return {"promoted_to_active": promoted, "superseded": superseded}


_maintenance_hooks: list = []   # 启动时由 main 注入（worker 不认识 agents 层：R1 分层守卫）


def register_maintenance(fn) -> None:
    """登记一个维护钩子：每轮巩固后调用一次，返回的 dict 并入本轮 summary['maintenance']。
    钩子抛出的异常只记录，不中断循环。"""
    if fn not in _maintenance_hooks:
        _maintenance_hooks.append(fn)


def _maintenance() -> dict:
    """数据保鲜（审查批 #18；开关走 Settings，`.env` 即可配置）：
    - **默认关闭**（零写入）：QA_LOG_RETENTION_DAYS=<正整数> 删除超龄 qa_logs 审计行
      （0=永久保留）；TRACE_RETENTION_DAYS=<正整数> 删除超龄的 Trace 回放账本
      （trace_events，实测主库第二大表；0=永久保留）；
      PRUNE_ORPHAN_FEEDBACK=1 清理 rec_id 已不存在的推荐反馈孤儿行；
    - 已登记的维护钩子（如 checkpoint 修剪）每轮执行。
    失败只记不抛（周期任务口径：一轮失败不中断循环）。"""
    from ..db import prune_orphan_feedback, prune_qa_logs, prune_traces
    out: dict = {}
    try:
        days = int(settings.qa_log_retention_days or 0)
        if days > 0:
            out["qa_logs_pruned"] = prune_qa_logs(days)
    except Exception as e:  # noqa: BLE001
        out["qa_logs_prune_error"] = f"{type(e).__name__}: {e}"
    try:
        days = int(settings.trace_retention_days or 0)
        if days > 0:
            out["traces_pruned"] = prune_traces(days)
    except Exception as e:  # noqa: BLE001
        out["traces_prune_error"] = f"{type(e).__name__}: {e}"
    try:
        if settings.prune_orphan_feedback:
            out["orphan_feedback_pruned"] = prune_orphan_feedback()
    except Exception as e:  # noqa: BLE001
        out["orphan_feedback_error"] = f"{type(e).__name__}: {e}"
    for fn in _maintenance_hooks:
        name = getattr(fn, "__name__", "maintenance_hook")
        try:
            out.update(fn() or {})
        except Exception as e:  # noqa: BLE001
            out[f"{name}_error"] = f"{type(e).__name__}: {e}"
    return out


def run_once(*, user_id: str = "local") -> dict:
    """单轮巩固（可独立调用，测试与手动触发用）。

    P7#2：事件模式开启时（MEMORY_EVENT_WARM_ENABLED=1）预热块只按兜底节奏跑
    （每 MEMORY_WARM_FALLBACK_TICKS 轮一次全量兜底，防事件遗漏致简报陈旧）；
    关闭时与既往逐字一致（每轮用户级 + 最近 3 活跃会话预热）。
    """
    global _tick
    strengths = drift.recalculate_strengths(user_id=user_id)
    review = _review_hypotheses(user_id=user_id)
    _tick += 1
    event_mode = bool(settings.memory_event_warm_enabled)
    fb = int(settings.memory_warm_fallback_ticks or 1)
    fallback_due = fb <= 1 or _tick % fb == 0
    warmed = 0
    if not event_mode or fallback_due:
        warmed = 1
        briefing.cached_brief(user_id=user_id)                 # 用户级
        rows = db_query("SELECT DISTINCT conversation_id AS c FROM memory_events "
                        "WHERE user_id=? AND conversation_id!='' "
                        "ORDER BY rowid DESC LIMIT 3", (user_id,))
        for r in rows:
            briefing.cached_brief(conversation_id=r["c"], user_id=user_id)
            warmed += 1
    return {"strengths": strengths, "review": review, "briefs_warmed": warmed,
            "event_warm": event_mode, "warm_fallback_due": bool(event_mode and fallback_due),
            "maintenance": _maintenance()}
