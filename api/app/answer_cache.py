"""P6（性能优化方针 12-23）：答案级缓存——重复问题 0 次 LLM。

键 = sha256(归一化问题 + sorted(paper_ids) + doc_mode + thinking_effort + model +
prompt_version指纹 + data_revision + memory_revision)，**精确归一化键**（方针的取舍：
语义近似键后置——embedding 误命中会把别的问题的答案端出来）。失效口径：

- `data_revision` / `memory_revision`：meta 表持久行（cache.py P6 起），重启/重索引后
  必不命中旧行；
- prompt 指纹：全目录 `module:version` 的 hash——任一提示词版本变化整库失效（宁可多
  失效，不可脏读）；
- TTL（`ANSWER_CACHE_TTL_S`，默认 24h）+ 行数上限（`ANSWER_CACHE_MAX_ROWS`）：写入时
  顺带 prune。

读写位置（与方针一致）：`services/chat.prepare_chat` 命中短路（不发 LLM），
`agents/runner.run_stream` 拿到 final 后写。命中率经 `/api/health` 暴露。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading

from . import cache, db
from .config import settings
from .log import logger

_counters: dict[str, int] = {"hits": 0, "misses": 0, "errors": 0}
_lock = threading.Lock()

# 修复一轮#7：命中计数不再每 hit 一次 `db.tx()` 写库（并发命中会把写锁竞争重新引回，
# 部分抵消 P9）——内存累计，store() 事务里批量落库（顺带 flush_hits() 供关停调用）。
_hits_pending: dict[str, int] = {}

_WS = re.compile(r"\s+")


def normalize_question(q: str) -> str:
    """归一化：strip + 小写 + 空白折叠。刻意保守——同形不同义不做归并（精确键宁缺勿脏）。"""
    return _WS.sub(" ", (q or "").strip()).lower()


def prompt_fingerprint() -> str:
    """全提示词目录版本指纹（module:version 排序后 hash）。任一语义版本 bump → 键变。"""
    from .llm import prompts
    try:
        cat = prompts.catalog()
        parts = sorted(f"{c.get('module', '?')}:{c.get('version', '?')}" for c in cat)
    except Exception:  # noqa: BLE001 —— 目录读取失败退到进程内标识（本轮不缓存旧行）
        parts = ["unavailable"]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def make_key(question: str, paper_ids: list[str], doc_mode: str, thinking_effort: str,
             model: str, use_memory: bool) -> str:
    """请求级缓存键（prepare_chat 与 runner 共用同一函数——键只算一次，避免两处口径漂移）。"""
    mem_rev = cache.get_memory_revision() if use_memory else -1
    raw = json.dumps([normalize_question(question), sorted(p for p in paper_ids if p),
                      doc_mode, thinking_effort, model or "", prompt_fingerprint(),
                      cache.get_revision(), mem_rev],
                     ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def lookup(key: str) -> dict | None:
    """命中返回可回放的 final 载荷 dict（含 data_revision 标签），未命中/过期/关闭返回 None。

    DB 异常一律按 miss 处理并计数——缓存是加速器，绝不能成为问答的故障点。
    """
    if not settings.answer_cache_enabled:
        return None
    try:
        row = db.query(
            "SELECT * FROM answer_cache WHERE key=?", (key,))
        if not row:
            _bump("misses")
            return None
        r = dict(row[0])
        age = db.now() - float(r.get("created_at") or 0)
        if age > float(settings.answer_cache_ttl_s or 0):
            # TTL 过期顺手删除（下次同问会真实跑一遍并覆盖写回）
            with db.tx() as c:
                c.execute("DELETE FROM answer_cache WHERE key=?", (key,))
            _bump("misses")
            return None
        # 修复一轮#7：命中计数走内存累计（store 事务/flush 钩子批量落库）——旧实现每
        # hit 一次 UPDATE 事务，并发命中会把写锁竞争重新引回，部分抵消 P9。
        with _lock:
            _hits_pending[key] = _hits_pending.get(key, 0) + 1
        _bump("hits")
        return {
            "answer": r.get("answer", ""),
            "claims": json.loads(r.get("claims_json") or "[]"),
            "guardrails": json.loads(r.get("guardrails_json") or "[]"),
            "mode": r.get("mode") or "generative",
            "anchors": json.loads(r.get("anchors_json") or "{}"),
            "trace": json.loads(r.get("trace_json") or "[]"),
            "cached": True,
            "cache_age_s": int(age),
            "data_revision": int(r.get("data_revision") or 0),
        }
    except Exception as e:  # noqa: BLE001 —— 缓存故障降级为 miss，不打断问答
        _bump("errors")
        logger.warning(f"answer_cache lookup 失败（降级直答）: {type(e).__name__}: {e}",
                       module="answer_cache")
        return None


def store(key: str, final: dict, *, question: str, paper_ids: list[str], doc_mode: str,
          thinking_effort: str, model: str, use_memory: bool) -> None:
    """写缓存（runner 拿到 final 后调用）。不可缓存的轮次如实跳过：

    - 全局开关关闭；
    - 执行失败轮（mode=none / 空答案 / 以「[执行失败」开头的图级异常文案）；
    - 用户中途停止的轮（guardrail 含 user_stopped——半截答案不该被重复端出）。
    """
    if not settings.answer_cache_enabled:
        return
    answer = str(final.get("answer") or "")
    guards = list(final.get("guardrails") or [])
    if (not answer.strip() or str(final.get("mode") or "none") == "none"
            or answer.lstrip().startswith("[执行失败")
            or any(str(g).startswith("user_stopped") for g in guards)):
        return
    try:
        mem_rev = cache.get_memory_revision() if use_memory else -1
        # 修复一轮#7：截断不再静默——被裁掉内容时写入 answer_cache_truncated:* 标记，
        # 回放轮会在 guardrails 里如实呈现（前端徽标链路既有）。
        stored_guards = sorted(set(guards))
        claims_blob = json.dumps(final.get("claims") or [], ensure_ascii=False)
        if len(answer) > 8000:
            stored_guards.append("answer_cache_truncated:answer")
        if len(claims_blob) > 200000:
            stored_guards.append("answer_cache_truncated:claims")
        with db.tx() as c:
            c.execute(
                "INSERT INTO answer_cache(key,question,paper_ids_json,doc_mode,"
                "thinking_effort,model,prompt_version,data_revision,memory_revision,"
                "answer,claims_json,guardrails_json,mode,anchors_json,trace_json,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET answer=excluded.answer, "
                "claims_json=excluded.claims_json, guardrails_json=excluded.guardrails_json, "
                "mode=excluded.mode, anchors_json=excluded.anchors_json, "
                "trace_json=excluded.trace_json, created_at=excluded.created_at, hits=0",
                (key, normalize_question(question), json.dumps(sorted(paper_ids)),
                 doc_mode, thinking_effort, model or "", prompt_fingerprint(),
                 cache.get_revision(), mem_rev, answer[:8000],
                 claims_blob[:200000],
                 json.dumps(stored_guards, ensure_ascii=False),
                 str(final.get("mode") or ""),
                 json.dumps(final.get("anchors") or {}, ensure_ascii=False),
                 json.dumps(final.get("trace") or [], ensure_ascii=False),
                 db.now()))
            # 顺带把内存累计的 hits 批量落库（同一事务，省独立写锁窗口）
            _flush_hits_into(c)
            _prune(c)
    except Exception as e:  # noqa: BLE001 —— 写失败只影响下一轮命中率
        logger.warning(f"answer_cache 写入失败: {type(e).__name__}: {e}", module="answer_cache")


def _flush_hits_into(c) -> int:
    """把未落库的命中计数写进 hits 列（store 事务内调用；返回落库条数）。"""
    with _lock:
        items = list(_hits_pending.items())
        _hits_pending.clear()
    for k, n in items:
        c.execute("UPDATE answer_cache SET hits = hits + ? WHERE key=?", (n, k))
    return len(items)


def flush_hits() -> int:
    """独立落库钩子（关停/周期用）：无待落计数时零写入。"""
    with _lock:
        if not _hits_pending:
            return 0
    try:
        with db.tx() as c:
            return _flush_hits_into(c)
    except Exception:  # noqa: BLE001 —— 观测性落库尽力而为
        return 0


def _prune(conn) -> None:
    """TTL + 行数上限回收（写入事务里顺带做；上限按方针留了最大行数护栏）。"""
    ttl = float(settings.answer_cache_ttl_s or 86400)
    conn.execute("DELETE FROM answer_cache WHERE created_at < ?", (db.now() - ttl,))
    mx = int(settings.answer_cache_max_rows or 0)
    if mx > 0:
        conn.execute(
            "DELETE FROM answer_cache WHERE key IN ("
            " SELECT key FROM answer_cache ORDER BY created_at ASC"
            " LIMIT MAX(0, (SELECT COUNT(*) FROM answer_cache) - ?))", (mx,))


def _bump(name: str) -> None:
    with _lock:
        _counters[name] += 1


def stats() -> dict:
    """`/api/health` 观测面：命中率（进程内口径——lookup 在进程里发生即计数）+ 库内行数。"""
    with _lock:
        hits, misses, errors = _counters["hits"], _counters["misses"], _counters["errors"]
    try:
        rows = db.query("SELECT COUNT(*) n FROM answer_cache")[0]["n"]
    except Exception:  # noqa: BLE001
        rows = -1
    total = hits + misses
    return {"enabled": bool(settings.answer_cache_enabled),
            "entries": int(rows), "hits": hits, "misses": misses, "errors": errors,
            "hit_rate": round(hits / total, 4) if total else None,
            "ttl_s": int(settings.answer_cache_ttl_s or 0),
            "max_rows": int(settings.answer_cache_max_rows or 0)}


def reset_stats() -> None:
    with _lock:
        for k in _counters:
            _counters[k] = 0
