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
- --fast：只从缓存 trace 重算指标，0 次 LLM——两次输出指标段逐字节一致。

用法：
  cd api
  SCHOLAR_REACT_EXTERNAL=1 python scripts/eval_trace.py --out ../docs/acceptance/v4-trace-20261224
  python scripts/eval_trace.py --fast --out ../docs/acceptance/v4-trace-20261224   # 重算
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
GOLDSET = Path(__file__).resolve().parent / "goldset_trace.json"
# get_meta 是元信息查询，不计入主工具选择（rubric：first-tool 排除）
META_TOOLS = {"get_meta"}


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
    abstained = (final.get("mode") in ("refusal", "none") or "未找到依据" in answer
                 or final.get("partial_missing"))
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


# ---------------------------------------------------------------- 主流程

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
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    traces_dir = out / "traces"
    traces_dir.mkdir(exist_ok=True)
    goldset = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    tasks = goldset.get("tasks") or []
    if args.tasks:
        want = {t.strip() for t in args.tasks.split(",") if t.strip()}
        tasks = [t for t in tasks if t["id"] in want]
        if not tasks:
            print("没有命中的任务 id")
            return 1

    if args.fast:
        rows = [parse_run(load_dump(traces_dir / f"{t['id']}.json"), t) for t in tasks]
        report = compute_report(rows, {"mode": "fast_replay（缓存 trace 重算，0 次 LLM）"})
        dest = out / "eval_trace_fast.json"
        dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        _print_report(report)
        print(f"已写出 {dest}")
        return 0

    # ---- 实跑：SCHOLAR_DATA_DIR 必须在 app 导入前就位（config 首次导入时读）----
    cand = Path(args.data_dir)
    data_dir = (cand if cand.is_absolute()
                else ROOT / cand if (ROOT / cand).exists()
                else Path.cwd() / cand if (Path.cwd() / cand).exists()
                else cand.resolve())
    # 一次性隔离副本（同 eval_gold 的隔离动机）：评测写入（qa_logs/threads）不进
    # data-real 演示快照；副本跨轮复用，--fresh 重建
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
    runs_meta: dict = {"mode": "live", "data_dir": str(data_dir),
                       "external_tools": bool(args.external)}
    if args.external:
        os.environ["SCHOLAR_REACT_EXTERNAL"] = "1"
    fails = 0
    rows: list[dict] = []
    for i, t in enumerate(tasks, 1):
        t0 = time.monotonic()
        try:
            run = run_task_live(t, timeout_s=args.timeout)
        except Exception as e:  # noqa: BLE001 —— 单任务失败不拖垮整轮（timeout/queue.Empty）
            print(f"[{i}/{len(tasks)}] {t['id']} 采集失败：{type(e).__name__}: {e}")
            fails += 1
            run = {"task": t["id"], "events": [], "final": {},
                   "elapsed_s": round(time.monotonic() - t0, 1)}
        (traces_dir / f"{t['id']}.json").write_text(
            json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
        row = parse_run(run, t)
        rows.append(row)
        print(f"[{i}/{len(tasks)}] {t['id']} · calls={row['n_calls']} "
              f"(meta {row['n_meta']}) · seen={row['seen']} · "
              f"F1行: hits {row['n_hits']}/{row['n_expected']} · "
              f"recover={row['recovery_expected'] or '-'}:{row['recovered']} · "
              f"{row['elapsed_s']}s")
    report = compute_report(rows, runs_meta)
    if fails:
        report["n_collect_failed"] = fails
    dest = out / "eval_trace.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    _print_report(report)
    print(f"已写出 {dest} + {traces_dir}/")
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
