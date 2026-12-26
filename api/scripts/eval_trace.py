#!/usr/bin/env python
"""V4 Agent 轨迹评测（方案 V4 步骤 3）：跑 goldset_trace.json 的任务，从协议事件流
解析「工具选得对不对」，产出可复现的基线报告。

指标（rubric 见 goldset_trace.json.rubric）：
- tool precision/recall/F1（micro 池化 + 每任务表）：expected_tools vs tool_call 实况；
- first-tool accuracy：第一个非 get_meta 的 tool_call ∈ expected_tools（无期望时=零调用）；
- unnecessary call rate：expected_tools 之外的调用 / 总调用（get_meta 单列 meta_calls）；
- forbidden violations：forbidden_tools 命中，单独计违规；这类调用本身就是期望之外的调用，
  同时计入 unnecessary（口径与 goldset_trace.json 的 rubric 一致）；
- arg accuracy：expected_args.paper_id 断言下，kb_search args.paper_id 命中率；
- recovery rate：recovery_expected 非空的任务中「按期望恢复/拒答」的占比；
- p50/p95 每任务调用数与耗时。

复现（方案验收：缓存 trace 重算数字一致）：
- 实跑：每任务全事件流落 out/traces/{id}.json；
- --fast：只从缓存 trace 重算指标，0 次 LLM——两次输出指标段逐字节一致；
- --workers N：线程池并发跑批（1=串行，0=min(8,CPU)）。并发安全依据（共享状态清点，
  2026-12-25 收口）：每任务 thread_id/conversation_id 由 uuid 独立生成（runner.run_stream），
  chat_threads / qa_logs / trace_events / checkpoints 按各自 thread_id 写互不覆盖；SQLite
  侧 WAL + busy_timeout（30s）+ db._write_lock 串行写、checkpoints 单连接内锁
  （agents/checkpointer.py AsyncCheckpointSaver，P9 已验 10 并发）；LLM ping 缓存单飞锁；
  tool_cache 按 (工具, key) 落盘、键不同不竞争。任务级并发不改变任何任务的工具序列
  ——串行/并发逐任务对比用 --diff（事件多集归一化，时序字段剔除）。

离线模式（--offline）：清空 LLM/重排凭据、embedding off——0 次真实 LLM/embedding 调用，
管线走规则规划 + 抽取式降级；用于 harness 验证（并发一致性、指标口径）与耗时测量，
答案类验收数字仍以真实 LLM 跑批为准（如实标注）。

用法：
  cd api
  SCHOLAR_REACT_EXTERNAL=1 python scripts/eval_trace.py --out ../docs/acceptance/v4-trace-20261224
  python scripts/eval_trace.py --fast --out ../docs/acceptance/v4-trace-20261224   # 重算
  python scripts/eval_trace.py --offline --workers 4 --out <dir>                   # 离线并发
  python scripts/eval_trace.py --diff <串行dir>,<并发dir> --out <dir>              # 逐任务一致性对比
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import queue
import re
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
GOLDSET = Path(__file__).resolve().parent / "goldset_trace.json"
# get_meta 是元信息查询，不计入主工具选择（rubric：first-tool 排除）
META_TOOLS = {"get_meta"}
# 离线模式的凭据密闭（与 tests/conftest.py 同一动机：全局 env/.env 泄漏史——
# 必须**直接赋值**清空，setdefault 对已存在的全局 key 无效）。在 app.config 首次
# 导入前设置：pydantic-settings 的进程 env 优先级高于 .env 文件。
_OFFLINE_ENV = {
    "LLM_API_KEY": "", "LLM_BASE_URL": "", "DEEPSEEK_API_KEY": "",
    "MINIMAX_API_KEY": "", "DASHSCOPE_API_KEY": "", "RERANK_API_KEY": "",
    "EMBEDDING_BACKEND": "off",
}
_PRINT_LOCK = threading.Lock()


def _print(line: str) -> None:
    """并发跑批下的进度输出（print 自身原子性依赖实现，加锁保证整行不交错）。"""
    with _PRINT_LOCK:
        print(line, flush=True)


def _default_workers() -> int:
    """默认并发度：min(8, CPU 核数)，至少 1。"""
    return max(1, min(8, os.cpu_count() or 1))


def _apply_offline_env() -> None:
    """离线模式凭据密闭：在 app.config 首次导入前调用（进程 env 优先于 .env）。"""
    for k, v in _OFFLINE_ENV.items():
        os.environ[k] = v          # 直接赋值（同 conftest 凭据密闭：setdefault 无效）


# ---------------------------------------------------------------- 采集

def run_task_live(task: dict, timeout_s: int = 240) -> dict:
    """进程内跑一条任务，收集全事件流（队列是完整流，无 trace_store 2000 条截断问题）。"""
    from app.agents import runner  # app 导入须在 SCHOLAR_DATA_DIR 就位后

    q: queue.Queue = queue.Queue()
    t0 = time.monotonic()
    runner.run_stream(task["question"], task.get("paper_ids") or [], q,
                      forced_agent=task.get("agent") or "auto")
    events: list[dict] = []
    final: dict = {}
    while True:
        kind, data = q.get(timeout=timeout_s)
        if kind == "final":
            final = data or {}
            continue
        if kind == "done":
            break
        if isinstance(data, dict):
            events.append({"kind": kind, **data})
    return {"task": task["id"], "events": events, "final": final,
            "elapsed_s": round(time.monotonic() - t0, 1)}


def load_dump(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 解析与指标

def parse_run(run: dict, task: dict) -> dict:
    """单任务事件流 → 评测行（--fast 与实跑共用，保证数字一致）。"""
    evs = run.get("events") or []
    calls = [e for e in evs if e.get("kind") == "tool_call"]
    results = [e for e in evs if e.get("kind") == "tool_result"]
    failures = [e for e in evs if e.get("kind") == "failure"]
    recovers = [e for e in evs if e.get("kind") == "recover"]
    final = run.get("final") or {}
    answer = final.get("answer") or ""
    tools_seq = [str(c.get("tool") or "") for c in calls]
    expected = list(dict.fromkeys(task.get("expected_tools") or []))
    forbidden = set(task.get("forbidden_tools") or [])
    seen = set(tools_seq)
    n_meta = sum(1 for t in tools_seq if t in META_TOOLS)
    n_calls = len(tools_seq)
    n_main = n_calls - n_meta
    hits = sum(1 for t in set(expected) if t in seen)
    # forbidden 的调用也是期望之外的调用：计入 unnecessary，另行单独计违规
    unnecessary = [t for t in tools_seq if t not in expected and t not in META_TOOLS]
    forbidden_hits = [t for t in tools_seq if t in forbidden]
    # arg accuracy：paper_id 断言下逐 kb_search 核对
    pid_expect = (task.get("expected_args") or {}).get("paper_id") or ""
    kb_calls = [c for c in calls if c.get("tool") == "kb_search"]
    if pid_expect and kb_calls:
        arg_hits = sum(1 for c in kb_calls
                       if (c.get("args") or {}).get("paper_id") == pid_expect)
        arg_acc = round(arg_hits / len(kb_calls), 3)
    else:
        arg_acc = None
    # first tool：第一个非 get_meta 的主调用
    main_seq = [t for t in tools_seq if t not in META_TOOLS]
    if not expected:
        first_tool_ok = not main_seq           # 期望零调用 → 零调用即正确
    else:
        first_tool_ok = bool(main_seq) and main_seq[0] in expected
    # recovery：failure → recover → 非空交付（abstain 期望=拒答即正确）
    rec_exp = task.get("recovery_expected") or ""
    # abstained 恒为 bool（修复：partial_missing 缺省时旧写法 `False or None` 得 None，
    # 报告里「未按期望拒答」被显示成 null，语义含混）
    abstained = (final.get("mode") in ("refusal", "none") or "未找到依据" in answer
                 or bool(final.get("partial_missing")))
    if rec_exp == "abstain":
        recovered = abstained
    elif rec_exp in ("re_retrieve", "degrade", "regen"):
        strategies = {r.get("strategy") for r in recovers}
        recovered = (bool(failures) and bool(recovers)
                     and (rec_exp in strategies or "re_retrieve" in strategies)
                     and bool(answer.strip()))
    elif rec_exp == "fallback":
        strategies = {r.get("strategy") for r in recovers}
        degraded = any(r.get("degraded") for r in results) or "degrade" in strategies
        recovered = degraded or bool(answer.strip())   # 外部工具：走了降级或有交付即算
    else:
        recovered = None
    return {"id": task["id"], "agent": task.get("agent") or "",
            "expected": expected, "seen": sorted(seen), "tools_seq": tools_seq,
            "n_calls": n_calls, "n_meta": n_meta, "n_main": n_main,
            "n_hits": hits, "n_expected": len(expected),
            "unnecessary": unnecessary, "forbidden_hits": forbidden_hits,
            "first_tool_ok": first_tool_ok, "arg_acc": arg_acc,
            "failure_kinds": sorted({f.get("kind") or "" for f in failures}),
            "recover_strategies": sorted({r.get("strategy") or "" for r in recovers}),
            "recovery_expected": rec_exp, "recovered": recovered,
            "abstained": abstained,
            "mode": final.get("mode") or "", "answer_len": len(answer),
            "elapsed_s": run.get("elapsed_s"),
            "errors": [str(r.get("error") or "") for r in results if r.get("error")]}


def aggregate(rows: list[dict]) -> dict:
    """micro 池化指标 + 分布（--fast 与实跑共用）。"""
    n_expected = sum(r["n_expected"] for r in rows)
    n_hits = sum(r["n_hits"] for r in rows)
    n_calls_main = sum(r["n_main"] for r in rows)
    n_hits_calls = sum(sum(1 for t in r["tools_seq"] if t in r["expected"] and
                           t not in META_TOOLS) for r in rows)
    precision = round(n_hits_calls / n_calls_main, 3) if n_calls_main else None
    recall = round(n_hits / n_expected, 3) if n_expected else None
    f1 = (round(2 * precision * recall / (precision + recall), 3)
          if precision and recall else None)
    first_ok = sum(1 for r in rows if r["first_tool_ok"])
    rec_tasks = [r for r in rows if r["recovery_expected"]]
    rec_ok = sum(1 for r in rec_tasks if r["recovered"])
    arg_rows = [(r["id"], r["arg_acc"]) for r in rows if r["arg_acc"] is not None]
    calls_dist = sorted(r["n_calls"] for r in rows)
    elapseds = sorted(r["elapsed_s"] for r in rows if r["elapsed_s"] is not None)

    def pct(vals: list, p: float):
        if not vals:
            return None
        i = min(len(vals) - 1, max(0, round(p * (len(vals) - 1))))
        return vals[i]

    return {
        "n_tasks": len(rows),
        "tool_precision_micro": precision,
        "tool_recall_micro": recall,
        "tool_f1_micro": f1,
        "first_tool_accuracy": round(first_ok / len(rows), 3) if rows else None,
        "unnecessary_call_rate": (round(sum(len(r["unnecessary"]) for r in rows) /
                                        max(1, sum(r["n_main"] for r in rows)), 3)
                                  if rows else None),
        "forbidden_violations": sum(len(r["forbidden_hits"]) for r in rows),
        "arg_accuracy_mean": (round(statistics.mean(v for _, v in arg_rows), 3)
                              if arg_rows else None),
        "arg_accuracy_by_task": dict(arg_rows),
        "recovery_rate": (round(rec_ok / len(rec_tasks), 3) if rec_tasks else None),
        "recovery_tasks": {r["id"]: {"expected": r["recovery_expected"],
                                     "recovered": r["recovered"],
                                     "strategies": r["recover_strategies"]}
                           for r in rec_tasks},
        "calls_p50": pct(calls_dist, 0.5), "calls_p95": pct(calls_dist, 0.95),
        "elapsed_p50_s": pct(elapseds, 0.5), "elapsed_p95_s": pct(elapseds, 0.95),
    }


def compute_report(rows: list[dict], runs_meta: dict | None = None) -> dict:
    rep = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), **aggregate(rows),
           "per_task": rows}
    if runs_meta:
        rep.update(runs_meta)
    return rep


# ---------------------------------------------------------------- 串行 vs 并发对比
# 口径（如实标注）：Send 并行扇出的分支完成序、以及 RRF 平分时融合序的 tie 翻转，
# 使**事件流顺序**天然不保证逐字节一致（串行重跑两遍也一样）——这是管线固有性质，
# 不是并发污染。因此对比分两层：
# - 归一层（判断标准）：事件多集（剔除时序内容后按规范 JSON 排序）+ final 核心字段
#   + claims 多集 + 工具多集，四项全同 = 一致；
# - 原始层（参考）：事件列表逐条顺序对比，差异只报告不判负。
# 时序内容出现在三处：专用字段（elapsed_ms/…）、call_tool 卡片摘要里的「· 123ms」、
# 以及 final 的 thread_id/conversation_id（uuid 每轮不同，与任务内容无关）。
_TIMING_KEYS = {"elapsed_ms", "elapsed_s", "elapsed", "latency_ms", "ttft_ms",
                "rerank_ms", "ts", "wall_s", "thread_id", "conversation_id"}
_MS_RE = re.compile(r"· \d+ms")


def _scrub(s: str) -> str:
    """摘要字符串里内嵌的耗时（call_tool 卡片「compare 调用成功 · 10ms」）归一化。"""
    return _MS_RE.sub("· <ms>", s)


def _strip_timing(obj):
    """递归剔除时序字段与内嵌耗时（两次跑批之间允许不同的全部内容）。"""
    if isinstance(obj, dict):
        return {k: _strip_timing(v) for k, v in obj.items() if k not in _TIMING_KEYS}
    if isinstance(obj, list):
        return [_strip_timing(v) for v in obj]
    if isinstance(obj, str):
        return _scrub(obj)
    return obj


def _norm(obj) -> str:
    return json.dumps(_strip_timing(obj), ensure_ascii=False, sort_keys=True)


def normalize_events(events: list[dict]) -> list[str]:
    """事件流 → 规范多集（排序后的规范 JSON 串列表）：顺序不敏感、时序内容剔除。"""
    return sorted(_norm(e) for e in events)


def _core_final(final: dict) -> dict:
    """final 的可比核心：剔除 trace 卡（顺序随分支完成序漂移）、claims（单独按多集比）、
    时序字段与 uuid 派生的 thread_id/conversation_id；guardrails 排序（集合语义）。"""
    out = {k: _strip_timing(v) for k, v in (final or {}).items()
           if k not in {"trace", "claims", "guardrails"} | _TIMING_KEYS}
    out["guardrails"] = sorted(set(final.get("guardrails") or []))
    return out


def _claims_multiset(final: dict) -> list[str]:
    return sorted(_norm(c) for c in (final or {}).get("claims") or [])


def diff_run(run_a: dict, run_b: dict) -> dict:
    """单任务两份 trace dump → 一致性判定（详见节首注释的口径）。"""
    ev_a, ev_b = run_a.get("events") or [], run_b.get("events") or []
    fin_a, fin_b = run_a.get("final") or {}, run_b.get("final") or {}
    norm_a, norm_b = normalize_events(ev_a), normalize_events(ev_b)
    core_a, core_b = _norm(_core_final(fin_a)), _norm(_core_final(fin_b))
    cm_a, cm_b = _claims_multiset(fin_a), _claims_multiset(fin_b)
    steps_a = sorted(_norm({"tool": e.get("tool"), "step_id": e.get("step_id"),
                            "args": e.get("args")})
                     for e in ev_a if e.get("kind") == "tool_call")
    steps_b = sorted(_norm({"tool": e.get("tool"), "step_id": e.get("step_id"),
                            "args": e.get("args")})
                     for e in ev_b if e.get("kind") == "tool_call")
    identical = (norm_a == norm_b and core_a == core_b
                 and cm_a == cm_b and steps_a == steps_b)
    return {"events_norm_equal": norm_a == norm_b,
            "final_core_equal": core_a == core_b,
            "claims_multiset_equal": cm_a == cm_b,
            "steps_multiset_equal": steps_a == steps_b,
            "events_raw_equal": [_norm(e) for e in ev_a] == [_norm(e) for e in ev_b],
            "n_events_a": len(ev_a), "n_events_b": len(ev_b),
            "elapsed_a_s": run_a.get("elapsed_s"), "elapsed_b_s": run_b.get("elapsed_s"),
            "identical": identical}


def run_diff(dir_a: Path, dir_b: Path, tasks: list[dict]) -> dict:
    """两份跑批产物（各含 traces/{id}.json）逐任务对比，返回 diff 报告。"""
    per_task: list[dict] = []
    diffs: list[dict] = []
    for t in tasks:
        fa, fb = dir_a / "traces" / f"{t['id']}.json", dir_b / "traces" / f"{t['id']}.json"
        if not fa.exists() or not fb.exists():
            per_task.append({"id": t["id"], "missing": True, "identical": False})
            diffs.append({"id": t["id"], "reason": "trace 缺失",
                          "a": str(fa), "b": str(fb)})
            continue
        d = diff_run(load_dump(fa), load_dump(fb))
        d = {"id": t["id"], **d}
        per_task.append(d)
        if not d["identical"]:
            # 给出第一处归一化差异的样本（定位用；时序字段已剔除）
            na, nb = normalize_events(load_dump(fa).get("events") or []), \
                normalize_events(load_dump(fb).get("events") or [])
            sample = next(((x, y) for x, y in zip(na, nb) if x != y),
                          (na[-1] if na else "", nb[-1] if nb else ""))
            diffs.append({"id": t["id"],
                          "events_norm_equal": d["events_norm_equal"],
                          "final_core_equal": d["final_core_equal"],
                          "claims_multiset_equal": d["claims_multiset_equal"],
                          "steps_multiset_equal": d["steps_multiset_equal"],
                          "sample_diff": {"a": sample[0][:400], "b": sample[1][:400]}})
    n_id = sum(1 for r in per_task if r.get("identical"))
    return {"n_tasks": len(tasks), "n_identical": n_id, "n_diff": len(per_task) - n_id,
            "口径": "归一层（事件多集+final 核心+claims 多集+工具步多集，时序字段剔除）；"
                   "Send 并行扇出分支完成序与 RRF tie 翻转属管线固有顺序非确定性，"
                   "不作为不一致判据（原始层差异单独报告）",
            "per_task": per_task, "diffs": diffs}


# ---------------------------------------------------------------- 主流程

def _run_one(t: dict, traces_dir: Path, timeout_s: int) -> tuple[dict, bool]:
    """单任务采集 + dump + 解析行（串行/并发共用）。返回 (row, 是否采集成功)。

    采集失败（timeout/queue.Empty/图级异常）不抛出——落一份空事件 dump（与旧串行
    版同构，失败可从 dump 复现），行由 parse_run 从空 run 推导，计数 n_collect_failed。"""
    t0 = time.monotonic()
    try:
        run = run_task_live(t, timeout_s=timeout_s)
        ok = True
    except Exception as e:  # noqa: BLE001 —— 单任务失败不拖垮整轮（timeout/queue.Empty）
        with _PRINT_LOCK:
            print(f"    {t['id']} 采集失败：{type(e).__name__}: {e}", flush=True)
        run = {"task": t["id"], "events": [], "final": {},
               "elapsed_s": round(time.monotonic() - t0, 1)}
        ok = False
    (traces_dir / f"{t['id']}.json").write_text(
        json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    return parse_run(run, t), ok


def _execute_tasks(tasks: list[dict], traces_dir: Path, *, workers: int,
                   timeout_s: int) -> tuple[list[dict], int]:
    """跑全部任务，返回 (按金标顺序的 rows, 采集失败数)。

    workers=1 走串行（与旧版逐字节同序的进度输出）；workers>1 线程池并发——每任务
    独立 thread_id/queue/trace 文件（共享状态清点见模块 docstring），rows 按金标顺序
    回填，报告结构与串行一致（顺序确定性不依赖完成序）。"""
    if workers <= 1:
        rows: list[dict] = []
        fails = 0
        for i, t in enumerate(tasks, 1):
            row, ok = _run_one(t, traces_dir, timeout_s)
            fails += 0 if ok else 1
            rows.append(row)
            _print(f"[{i}/{len(tasks)}] {t['id']} · calls={row['n_calls']} "
                   f"(meta {row['n_meta']}) · seen={row['seen']} · "
                   f"F1行: hits {row['n_hits']}/{row['n_expected']} · "
                   f"recover={row['recovery_expected'] or '-'}:{row['recovered']} · "
                   f"{row['elapsed_s']}s")
        return rows, fails
    rows: list[dict | None] = [None] * len(tasks)
    fails = 0
    t_start = time.monotonic()
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_run_one, t, traces_dir, timeout_s): (i, t)
                for i, t in enumerate(tasks)}
        for fut in concurrent.futures.as_completed(futs):
            i, t = futs[fut]
            row, ok = fut.result()   # _run_one 不抛（内部兜底），异常只可能是脚本自身 bug
            fails += 0 if ok else 1
            rows[i] = row
            done += 1
            _print(f"[{done}/{len(tasks)}] {t['id']} · calls={row['n_calls']} "
                   f"(meta {row['n_meta']}) · seen={row['seen']} · "
                   f"F1行: hits {row['n_hits']}/{row['n_expected']} · "
                   f"recover={row['recovery_expected'] or '-'}:{row['recovered']} · "
                   f"{row['elapsed_s']}s · wall {round(time.monotonic() - t_start, 1)}s")
    return [r for r in rows if r is not None], fails


def main() -> int:
    ap = argparse.ArgumentParser(description="V4 轨迹评测")
    ap.add_argument("--goldset", default=str(GOLDSET))
    ap.add_argument("--out", default=str(ROOT / "docs" / "acceptance" / "v4-trace-baseline"))
    ap.add_argument("--tasks", default="", help="逗号分隔 id 子集（默认全部）")
    ap.add_argument("--fast", action="store_true", help="只从缓存 trace 重算指标（0 次 LLM）")
    ap.add_argument("--data-dir", default="data-real",
                    help="语料库（须含金标引用的 paper_ids）")
    ap.add_argument("--external", action="store_true",
                    help="开放外部工具（SCHOLAR_REACT_EXTERNAL=1，t26/t27 需要）")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--fresh", action="store_true", help="重建隔离语料副本")
    ap.add_argument("--workers", type=int, default=0,
                    help="并发 worker 数：0=min(8,CPU)（默认），1=串行，>1 线程池并发")
    ap.add_argument("--offline", action="store_true",
                    help="离线模式：清空 LLM/重排凭据 + embedding off（0 次真实调用，"
                         "规则规划 + 抽取式降级；harness 验证/耗时测量用）")
    ap.add_argument("--diff", default="",
                    help="对比模式：\"串行产物目录,并发产物目录\"（各含 traces/），"
                         "逐任务归一化对比并写 serial_parallel_diff.json，0 次 LLM")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    goldset = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    tasks = goldset.get("tasks") or []
    if args.tasks:
        want = {t.strip() for t in args.tasks.split(",") if t.strip()}
        tasks = [t for t in tasks if t["id"] in want]
        if not tasks:
            print("没有命中的任务 id")
            return 1

    # ---- 对比模式（纯 JSON 处理，不导入 app、0 次 LLM）----
    if args.diff:
        try:
            dir_a, dir_b = (Path(p) for p in args.diff.split(",", 1))
        except ValueError:
            print("--diff 需要两个目录，逗号分隔")
            return 1
        for d in (dir_a, dir_b):
            if not (d / "traces").is_dir():
                print(f"{d} 下没有 traces/ 目录")
                return 1
        report = run_diff(dir_a, dir_b, tasks)
        dest = out / "serial_parallel_diff.json"
        dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"逐任务一致性：{report['n_identical']}/{report['n_tasks']} 一致 · "
              f"{report['n_diff']} 差异")
        for d in report["diffs"]:
            print(f"  - {d['id']}: "
                  + ", ".join(f"{k}={v}" for k, v in d.items()
                              if k.endswith("_equal") and v is False))
        print(f"已写出 {dest}")
        return 0

    traces_dir = out / "traces"
    traces_dir.mkdir(exist_ok=True)
    workers = args.workers if args.workers > 0 else _default_workers()

    if args.fast:
        rows = [parse_run(load_dump(traces_dir / f"{t['id']}.json"), t) for t in tasks]
        report = compute_report(rows, {"mode": "fast_replay（缓存 trace 重算，0 次 LLM）"})
        dest = out / "eval_trace_fast.json"
        dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        _print_report(report)
        print(f"已写出 {dest}")
        return 0

    # ---- 实跑：SCHOLAR_DATA_DIR / 离线凭据必须在 app 导入前就位（config 首次导入时读）----
    if args.offline:
        _apply_offline_env()
        if args.external:
            print("警告：--offline 与 --external 同时给出；离线模式不开放外部工具")
        args.external = False
    cand = Path(args.data_dir)
    data_dir = (cand if cand.is_absolute()
                else ROOT / cand if (ROOT / cand).exists()
                else Path.cwd() / cand if (Path.cwd() / cand).exists()
                else cand.resolve())
    # 一次性隔离副本（同 eval_gold 的隔离动机）：评测写入（qa_logs/threads）不进
    # data-real 演示快照；副本跨轮复用，--fresh 重建。串行/并发对比时各用各的副本，
    # 保证两次跑批都从同一干净语料状态出发（记忆抽取等任务间写入不串场）。
    iso_dir = out / "_corpus"
    if getattr(args, "fresh", False) and iso_dir.exists():
        import shutil
        shutil.rmtree(iso_dir, ignore_errors=True)
    if iso_dir.exists() and (iso_dir / "scholar.db").exists():
        data_dir = iso_dir
    else:
        import shutil
        shutil.copytree(data_dir, iso_dir, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*.log"))
        data_dir = iso_dir
        print(f"[isolate] 语料副本 → {iso_dir}")
    os.environ["SCHOLAR_DATA_DIR"] = str(data_dir)
    from app import db
    db.init_db()
    runs_meta: dict = {"mode": "offline（0 次 LLM/embedding：规则规划 + 抽取式降级）"
                       if args.offline else "live",
                       "data_dir": str(data_dir), "workers": workers,
                       "cpu_count": os.cpu_count() or 0,
                       "external_tools": bool(args.external)}
    if args.external:
        os.environ["SCHOLAR_REACT_EXTERNAL"] = "1"
    t_wall = time.monotonic()
    rows, fails = _execute_tasks(tasks, traces_dir, workers=workers, timeout_s=args.timeout)
    report = compute_report(rows, {**runs_meta,
                                   "wall_s": round(time.monotonic() - t_wall, 1)})
    if fails:
        report["n_collect_failed"] = fails
    dest = out / "eval_trace.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    _print_report(report)
    print(f"总耗时 {report['wall_s']}s（{workers} worker）· 已写出 {dest} + {traces_dir}/")
    return 0


def _print_report(rep: dict) -> None:
    print(f"任务 {rep['n_tasks']} · tool P={rep['tool_precision_micro']} "
          f"R={rep['tool_recall_micro']} F1={rep['tool_f1_micro']} · "
          f"first-tool={rep['first_tool_accuracy']} · "
          f"unnecessary={rep['unnecessary_call_rate']} · "
          f"forbidden={rep['forbidden_violations']} · recovery={rep['recovery_rate']} · "
          f"calls p50={rep['calls_p50']} p95={rep['calls_p95']} · "
          f"耗时 p50={rep['elapsed_p50_s']}s p95={rep['elapsed_p95_s']}s")


if __name__ == "__main__":
    sys.exit(main())
