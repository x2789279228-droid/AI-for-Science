#!/usr/bin/env python
"""并行 pytest（免依赖，不装 pytest-xdist）——全量套件从 ~5.7 分钟压到 ~1.5 分钟量级。

为什么不用 pytest-xdist 的负载分发：本套件的测试共用一个会话级开发库
（tests/conftest.py），有用例依赖「串行顺序下写脏数据的文件排在后面」才通过
（2026-12-25 实测 4 例跨文件污染：test_p0_regressions → test_backfill_ref_meta、
test_m1_metadata + test_eval_run_wiring → test_copilot 等）。所以默认 **contiguous**
模式：按串行收集顺序把测试文件切成 K 段**连续**区间，每段一个进程——段内顺序与
串行完全一致，跨段是不同进程、不同会话库，天然隔离。

用法（api/ 下）：
    uv run python scripts/pytest_parallel.py                     # 自动进程数、连续切片
    uv run python scripts/pytest_parallel.py -w 4                # 指定 4 个进程
    uv run python scripts/pytest_parallel.py -- -k "translate or reader"   # 透传 pytest 参数
    uv run python scripts/pytest_parallel.py --mode roundrobin  # 负载更均衡，但要求用例彼此独立
    uv run python scripts/pytest_parallel.py --dry-run           # 只打印分片

耗时来源：首次运行按文件数均分；每个分片写 junit XML，跑完把逐用例耗时汇总进
.pytest_cache/parallel_durations.json，之后按实测耗时做均衡切分（文件新增/删除自动兼容）。
分片关掉 cacheprovider（多进程共写 .pytest_cache 会互相覆盖 --lf 记录）。
"""
from __future__ import annotations

import argparse
import contextlib
import heapq
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from xml.etree import ElementTree

API_DIR = Path(__file__).resolve().parents[1]
TESTS_DIR = API_DIR / "tests"
WORK_DIR = API_DIR / ".pytest_cache" / "parallel"
DURATIONS_FILE = API_DIR / ".pytest_cache" / "parallel_durations.json"
KEEP_RUNS = 5                                   # .pytest_cache/parallel/ 下保留最近几次的日志
_SUMMARY_RE = re.compile(r" in ([\d.]+)s(?: \(.*\))?\s*$")
_COUNT_RE = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)")
_FAILED_RE = re.compile(r"^(FAILED|ERROR) (\S+)", re.MULTILINE)


def test_files() -> list[str]:
    """与 pytest 默认收集同序：tests/ 下递归、路径名升序（会话目录 _ses_* 不算）。"""
    found = [p for p in TESTS_DIR.rglob("test_*.py")
             if not any(part.startswith("_ses_") for part in p.parts)]
    return sorted((p.relative_to(API_DIR).as_posix() for p in found), key=str.lower)


def load_durations() -> dict[str, float]:
    try:
        return {k: float(v) for k, v in
                json.loads(DURATIONS_FILE.read_text(encoding="utf-8"))["files"].items()}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def save_durations(files: dict[str, float], tests: dict[str, float]) -> None:
    DURATIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    DURATIONS_FILE.write_text(
        json.dumps({"files": {k: round(v, 4) for k, v in sorted(files.items())},
                    "tests": {k: round(v, 4) for k, v in sorted(tests.items())},
                    "updated": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False),
        encoding="utf-8")


def partition_contiguous(weights: list[float], k: int) -> list[list[int]]:
    """切成 k 段连续区间、最大段和最小（线性划分 DP）。返回各段的文件下标（升序）。"""
    n = len(weights)
    k = max(1, min(k, n))
    prefix = [0.0]
    for w in weights:
        prefix.append(prefix[-1] + w)
    inf = float("inf")
    best = [[inf] * (k + 1) for _ in range(n + 1)]
    cut = [[0] * (k + 1) for _ in range(n + 1)]
    best[0][0] = 0.0
    for j in range(1, k + 1):
        for i in range(j, n + 1):
            for left in range(j - 1, i):
                cand = max(best[left][j - 1], prefix[i] - prefix[left])
                if cand < best[i][j]:
                    best[i][j], cut[i][j] = cand, left
    shards: list[list[int]] = []
    i, j = n, k
    while j > 0:
        start = cut[i][j]
        shards.append(list(range(start, i)))
        i, j = start, j - 1
    return shards[::-1]


def partition_lpt(weights: list[float], k: int) -> list[list[int]]:
    """负载最优（LPT）：最重的文件先分给当前最闲的进程；各进程内保持原顺序。"""
    assign: dict[int, list[int]] = {}
    heap = [(0.0, w) for w in range(max(1, k))]
    heapq.heapify(heap)
    for i in sorted(range(len(weights)), key=lambda x: -weights[x]):
        load, w = heapq.heappop(heap)
        assign.setdefault(w, []).append(i)
        heapq.heappush(heap, (load + weights[i], w))
    return [sorted(assign.get(w, [])) for w in range(max(1, k)) if assign.get(w)]


def _file_of(classname: str, files: list[str]) -> str | None:
    """junit 的 classname（tests.test_x / contract.test_y）对回测试文件路径。"""
    for f in files:
        stem = f[len("tests/"):-3] if f.startswith("tests/") else f[:-3]
        if classname == stem or classname.endswith("." + stem):
            return f
    return None


def parse_junit(xml: Path, files: list[str]) -> tuple[dict[str, float], dict[str, float]]:
    per_file: dict[str, float] = {}
    per_test: dict[str, float] = {}
    if not xml.exists():
        return per_file, per_test
    try:
        root = ElementTree.fromstring(xml.read_bytes())
    except ElementTree.ParseError:
        return per_file, per_test
    for case in root.iter("testcase"):
        f = _file_of(case.get("classname") or "", files)
        if f is None:
            continue
        try:
            sec = float(case.get("time") or 0.0)
        except ValueError:
            sec = 0.0
        per_file[f] = per_file.get(f, 0.0) + sec
        per_test[f"{f}::{case.get('name')}"] = sec
    return per_file, per_test


def _summary_line(text: str) -> str | None:
    summary = None
    for line in text.splitlines():
        m = _SUMMARY_RE.search(line)
        if m and _COUNT_RE.search(line[:m.start()]):
            summary = line
    return summary


def parse_counts(text: str) -> dict[str, int]:
    """(-q 日志) → {passed, failed, errors, skipped}（failed 与 errors 分开，供汇总行）。"""
    summary = _summary_line(text)
    if summary is None:
        return {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    head = summary[:_SUMMARY_RE.search(summary).start()]
    nums = {word: int(num) for num, word in _COUNT_RE.findall(head)}
    return {"passed": int(nums.get("passed", 0)),
            "failed": int(nums.get("failed", 0)),
            "errors": int(nums.get("errors", nums.get("error", 0))),
            "skipped": int(nums.get("skipped", 0))}


def parse_log(text: str) -> tuple[int, int, float | None, list[str]]:
    """(-q 日志) → (passed, failed, 秒数, 失败用例清单)；没有汇总行 = 进程崩了。"""
    summary = _summary_line(text)
    if summary is None:
        return 0, 0, None, []
    counts = parse_counts(text)
    failed = counts["failed"] + counts["errors"]
    return (counts["passed"], failed, float(_SUMMARY_RE.search(summary).group(1)),
            [f"{a} {b}" for a, b in _FAILED_RE.findall(text)])


def main() -> int:
    ap = argparse.ArgumentParser(description="并行 pytest（连续切片多进程，免 pytest-xdist）")
    ap.add_argument("-w", "--workers", type=int, default=0, help="进程数（0=自动：CPU 逻辑核数的一半，2~6）")
    ap.add_argument("--mode", choices=["contiguous", "roundrobin"], default="contiguous",
                    help="contiguous=连续切片（默认，保持串行顺序语义）；roundrobin=负载最优（要求用例彼此独立）")
    ap.add_argument("--dry-run", action="store_true", help="只打印分片，不运行")
    ap.add_argument("--no-record", action="store_true", help="不用本次耗时更新耗时缓存")
    ap.add_argument("pytest_args", nargs="*", help="透传给 pytest 的参数（写在 -- 之后）")
    args = ap.parse_args()

    files = test_files()
    if not files:
        print("tests/ 下没有测试文件", file=sys.stderr)
        return 2
    k = args.workers or max(2, min(6, (os.cpu_count() or 4) // 2))
    known = load_durations()
    fallback = statistics.median(known.values()) if known else 1.0
    weights = [known.get(f, fallback) for f in files]
    shards = (partition_contiguous(weights, k) if args.mode == "contiguous"
              else partition_lpt(weights, k))
    est = [sum(weights[i] for i in s) for s in shards]
    for n, (s, e) in enumerate(zip(shards, est)):
        span = f"{files[s[0]]}" if len(s) == 1 else f"{files[s[0]]} … {files[s[-1]]}"
        print(f"[分片 {n}] {len(s):3d} 个文件 · 预计 {e:6.1f}s · {span}")
    if not known:
        print("（没有耗时缓存：本次按文件数均分，跑完自动记录到 "
              f"{DURATIONS_FILE.relative_to(API_DIR).as_posix()}）")
    if args.dry_run:
        return 0
    if args.pytest_args:
        print(f"[透传] {' '.join(args.pytest_args)}")
    if args.mode == "contiguous" and os.environ.get("PYTEST_ORDER_SEED"):
        print("[提示] 连续切片模式下忽略 PYTEST_ORDER_SEED（段内必须保持串行顺序）")

    if WORK_DIR.exists():
        for old in sorted((p for p in WORK_DIR.iterdir() if p.is_dir()),
                          key=lambda p: p.stat().st_mtime, reverse=True)[KEEP_RUNS - 1:]:
            shutil.rmtree(old, ignore_errors=True)
    out_dir = WORK_DIR / time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    if args.mode == "contiguous":
        env.pop("PYTEST_ORDER_SEED", None)     # 段内必须保持串行顺序
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    t0 = time.monotonic()
    with contextlib.ExitStack() as logs:
        procs = []
        for n, s in enumerate(shards):
            log, xml = out_dir / f"shard{n}.log", out_dir / f"shard{n}.xml"
            cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                   "--junitxml", str(xml), *(files[i] for i in s), *args.pytest_args]
            fh = logs.enter_context(open(log, "w", encoding="utf-8", errors="replace"))
            procs.append((subprocess.Popen(cmd, cwd=API_DIR, env=env, stdout=fh,
                                           stderr=subprocess.STDOUT), log, xml))
        print(f"[启动] {len(procs)} 个进程 · 日志 {out_dir.relative_to(API_DIR).as_posix()}")

        results: dict[int, tuple[int, int, float | None, list[str]]] = {}
        while any(p.poll() is None for p, *_ in procs):
            for n, (p, log, _xml) in enumerate(procs):
                if n not in results and p.poll() is not None:
                    passed, failed, secs, bad = parse_log(
                        log.read_text(encoding="utf-8", errors="replace"))
                    results[n] = (passed, failed, secs, bad)
                    state = f"{passed} passed" + (f" · {failed} failed" if failed else "") \
                        + (f" · {secs:.0f}s" if secs is not None else " · 无汇总行（进程异常退出）")
                    print(f"  [分片 {n}] 完成 · {state} · rc={p.returncode}", flush=True)
            time.sleep(0.2)
        # 收尾：轮询条件先看到「最后一个进程已退出」会直接跳出循环，这里补记它的结果
        for n, (p, log, _xml) in enumerate(procs):
            if n not in results:
                passed, failed, secs, bad = parse_log(log.read_text(encoding="utf-8", errors="replace"))
                results[n] = (passed, failed, secs, bad)
                print(f"  [分片 {n}] 完成 · {passed} passed"
                      + (f" · {failed} failed" if failed else "")
                      + (f" · {secs:.0f}s" if secs is not None else " · 无汇总行（进程异常退出）")
                      + f" · rc={p.returncode}", flush=True)
    elapsed = time.monotonic() - t0

    if not args.no_record:
        files_dur, tests_dur = dict(known), {}
        for _p, _log, xml in procs:
            pf, pt = parse_junit(xml, files)
            files_dur.update(pf)
            tests_dur.update(pt)
        if files_dur:
            save_durations(files_dur, tests_dur)

    totals = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    for _p, log, _xml in procs:
        c = parse_counts(log.read_text(encoding="utf-8", errors="replace"))
        for k in totals:
            totals[k] += c.get(k, 0)
    total_pass = totals["passed"]
    total_fail = totals["failed"]
    total_err = totals["errors"]
    total_skip = totals["skipped"]
    crashed = [n for n, r in results.items() if r[2] is None]
    print(f"\n并行合计：{total_pass} passed · {total_fail} failed · {total_err} errors · "
          f"{total_skip} skipped"
          + (f" · {len(crashed)} 个分片异常退出" if crashed else "")
          + f" · 墙钟 {elapsed:.0f}s（{len(procs)} 进程）")
    for n in range(len(procs)):
        if n not in results:
            print(f"  [分片 {n}] 未取到结果")
    if total_fail or total_err or crashed or len(results) < len(procs):
        print("\nshort test summary info")
        for n in sorted(results):
            for line in results[n][3]:
                print(line)
        print(f"日志目录：{out_dir}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
