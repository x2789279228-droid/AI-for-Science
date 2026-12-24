"""P9 动作4（性能优化方针 12-23）：真 uvicorn 形态 chat 并发基准（LLM-off，零付费）。

背景：归因表/回归基线全部走 fastapi TestClient（进程内 ASGI）——方针 P9#5 指出
「TestClient 10 线程不代表 uvicorn」。本脚本用 **uvicorn --workers 1 子进程**（真
HTTP 服务、真 socket）跑同款并发问答（LLM/Embedding 强制 off、answer_cache off，与
TestClient 归因同口径），产出 p50/p95/wall 并与 TestClient 数对照，验证归因结论在
真实服务形态下成立与否。纯本地回环，不调外部 API。

用法：cd api && .venv/Scripts/python.exe scripts/bench_uvicorn_chat.py [--n 10]
     [--out ../docs/acceptance/p9-2026-12-23-uvicorn]
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
REPO = API_DIR.parent

# 与 bench.py 同口径的确定性环境（导入 app / 起子进程前设置）
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_BASE_URL"] = ""
os.environ["DEEPSEEK_API_KEY"] = ""
os.environ["MINIMAX_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"
os.environ["ANSWER_CACHE_ENABLED"] = "0"    # P6 缓存会短路重复问题，测的是全链路

sys.path.insert(0, str(API_DIR))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _paper_id() -> str:
    db = REPO / "data" / "scholar.db"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    # 与 bench_chat_concurrent 同口径：取最早一篇**学术**论文（ORDER BY rowid LIMIT 1）——
    # 若命中 general 文档会被 doc_mode 混选校验 400（首轮实测踩到，修正选择条件）
    row = con.execute("SELECT id FROM papers WHERE status='active' AND docir_path!='' "
                      "AND COALESCE(doc_type,'paper')='paper' ORDER BY rowid LIMIT 1").fetchone()
    con.close()
    if not row:
        raise SystemExit("默认库无已解析论文，无法跑 chat 基准（先入库或改 --db 口径）")
    return str(row[0])


def _wait_ready(base: str, timeout_s: float = 90.0) -> None:
    import httpx
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            if httpx.get(f"{base}/api/health", timeout=2.0).status_code == 200:
                return
        except Exception:  # noqa: S110, BLE001 —— 服务未起时连接失败是预期轮询态
            pass
        time.sleep(0.3)
    raise SystemExit("uvicorn 服务未在时限内就绪")


def _one(base: str, pid: str, i: int, question: str | None = None) -> tuple[float, int]:
    import httpx
    t0 = time.time()
    try:
        with httpx.stream("POST", f"{base}/api/chat", timeout=120.0,
                          json={"question": question or "What is the model dimension d_model?",
                                "paper_ids": [pid], "agent": "reader",
                                "conversation_id": f"p9uv_{i}_{int(t0)}",
                                "eval_run": True}) as r:
            code = r.status_code
            for _ in r.iter_lines():
                pass
        return time.time() - t0, code
    except Exception:  # noqa: BLE001
        return time.time() - t0, 599


def _serve(port: int, env: dict) -> subprocess.Popen:
    log = open(os.devnull, "w", encoding="utf-8")   # noqa: SIM115 —— 句柄挂 proc 上，_kill 统一关闭
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--workers", "1", "--log-level", "warning"],
        cwd=str(API_DIR), env=env, stdout=log, stderr=log)
    proc._p9_log = log   # type: ignore[attr-defined]
    return proc


def _kill(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    getattr(proc, "_p9_log", None) and proc._p9_log.close()  # type: ignore[attr-defined]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--out", default=str(REPO / "docs" / "acceptance" / "p9-2026-12-23-uvicorn"))
    # 修复一轮#6：受控 A/B——同一 uvicorn 形态、同 n=10，交错轮次跑 CHECKPOINT_ASYNC_WRITES
    # × CHAT_WORKER_LIMIT 的 2×2 组合，报每组合各轮 p50 的中位数与 min-max（无偏统计的
    # 轻量 CI 替代）。LLM-off，零付费。用法：--ab --rounds 3
    ap.add_argument("--ab", action="store_true")
    ap.add_argument("--rounds", type=int, default=3)
    # 修复一轮#6 收尾：真实 LLM 下测满闸 429 行为。--llm-on 保留 .env 端点（会产生真实
    # 生成消耗，仅少数量请求）；--limit 设 CHAT_WORKER_LIMIT；--unique 每请求不同问题
    # （避免 P6 缓存命中把 worker 占用时间短路掉，测不出排队 429）。
    ap.add_argument("--llm-on", action="store_true")
    ap.add_argument("--limit", type=int, default=2)
    ap.add_argument("--unique", action="store_true")
    args = ap.parse_args()
    pid = _paper_id()

    env = os.environ.copy()
    if args.llm_on:
        # 脚本头部按 bench 口径清空了 LLM_*（env 优先级高于 .env，会把子进程钉死为无端点）；
        # --llm-on 必须剔除这些空值，让子进程回落到仓库 .env 的真实端点配置。
        for k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_PROVIDER", "DEEPSEEK_API_KEY",
                  "MINIMAX_API_KEY", "LLM_MODEL", "LLM_REASONING_MODEL"):
            env.pop(k, None)
        env.update({"EMBEDDING_BACKEND": "off", "MINERU_ENABLED": "off",
                    "ANSWER_CACHE_ENABLED": "0",
                    "CHAT_QUEUE_WAIT_S": os.environ.get("CHAT_QUEUE_WAIT_S", "1.5"),
                    "CHAT_WORKER_LIMIT": str(args.limit)})
    else:
        env.update({"LLM_API_KEY": "", "LLM_BASE_URL": "", "DEEPSEEK_API_KEY": "",
                    "MINIMAX_API_KEY": "", "EMBEDDING_BACKEND": "off",
                    "MINERU_ENABLED": "off", "ANSWER_CACHE_ENABLED": "0"})

    def _serve_round(tag: str, extra_env: dict) -> dict:
        """一轮完整起服→并发→统计。"""
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        env2 = dict(env)
        env2.update(extra_env)
        proc = _serve(port, env2)
        out: list[tuple[float, int]] = []
        lock = threading.Lock()

        def _w(i: int) -> None:
            qq = (f"第 {i} 问：transformer 的训练用了多少块 GPU？"
                  if (args.llm_on and args.unique) else None)
            r = _one(base, pid, i, question=qq)
            with lock:
                out.append(r)

        try:
            _wait_ready(base)
            t0 = time.time()
            with ThreadPoolExecutor(max_workers=args.n) as pool:
                list(pool.map(_w, range(args.n)))
            wall = time.time() - t0
        finally:
            _kill(proc)
        lats = sorted(x[0] for x in out)
        codes = [c for _, c in out]
        p50 = statistics.median(lats) * 1000
        p95 = lats[max(0, int(len(lats) * 0.95) - 1)] * 1000
        return {"tag": tag, "env": {k: v for k, v in extra_env.items()},
                "wall_s": round(wall, 1), "p50_ms": round(p50), "p95_ms": round(p95),
                "codes": sorted(set(codes)), "n_200": codes.count(200),
                "n_429": codes.count(429),
                "errors5xx": sum(1 for c in codes if c >= 500),
                "latencies_ms": [round(x * 1000) for x in lats]}

    if args.llm_on:
        # 修复一轮#6 收尾：真实 LLM 生成延迟（20–60s）下的满闸 429 行为——limit 个并发
        # 真实跑，其余请求排队 chat_queue_wait_s 后应得 429 + Retry-After（LLM-off 测不出）
        r = _serve_round("llm_on_429", {})
        result = {"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "form": "uvicorn --workers 1（真 HTTP 回环，真实 LLM）",
                  "mode": "llm_on_429（修复一轮#6）", "paper_id": pid,
                  "concurrency": args.n, "chat_worker_limit": args.limit,
                  **{k: r[k] for k in ("wall_s", "p50_ms", "p95_ms", "n_200", "n_429",
                                       "errors5xx", "codes", "latencies_ms")},
                  "expected_200": min(args.limit, args.n),
                  "expected_429": max(0, args.n - args.limit),
                  "note": "unique 问题防缓存短路；429 数=并发超 limit 且排队超 chat_queue_wait_s"}
        result["ok"] = (result["errors5xx"] == 0
                        and result["n_200"] >= result["expected_200"]
                        and result["n_429"] == result["expected_429"])
        outdir = Path(args.out)
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "p9_uvicorn_429.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[llm_on_429] 200={result['n_200']} 429={result['n_429']} "
              f"5xx={result['errors5xx']} p50={result['p50_ms']}ms -> ok={result['ok']}")
        return 0 if result["ok"] else 1

    if args.ab:
        # 2×2 组合、交错轮次（round-robin 消除时段暖化偏差）
        combos = [
            ("ckpt_on_gate_on", {"CHECKPOINT_ASYNC_WRITES": "1", "CHAT_WORKER_LIMIT": "8"}),
            ("ckpt_on_gate_off", {"CHECKPOINT_ASYNC_WRITES": "1", "CHAT_WORKER_LIMIT": "0"}),
            ("ckpt_off_gate_on", {"CHECKPOINT_ASYNC_WRITES": "0", "CHAT_WORKER_LIMIT": "8"}),
            ("ckpt_off_gate_off", {"CHECKPOINT_ASYNC_WRITES": "0", "CHAT_WORKER_LIMIT": "0"}),
        ]
        runs: dict[str, list[dict]] = {name: [] for name, _ in combos}
        for rd in range(max(1, args.rounds)):
            for name, extra in combos:        # 交错：每轮跑遍全部组合
                r = _serve_round(name, extra)
                runs[name].append(r)
                print(f"[round {rd + 1}] {name}: p50={r['p50_ms']}ms p95={r['p95_ms']}ms "
                      f"429={r['n_429']}")
        summary = {}
        for name, rr in runs.items():
            p50s = [x["p50_ms"] for x in rr]
            summary[name] = {"p50_median": statistics.median(p50s),
                             "p50_min": min(p50s), "p50_max": max(p50s),
                             "rounds": [x["p50_ms"] for x in rr],
                             "any_429": any(x["n_429"] for x in rr),
                             "any_5xx": any(x["errors5xx"] for x in rr)}
        result = {"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "form": "uvicorn --workers 1（真 HTTP 回环，LLM-off）",
                  "mode": "controlled A/B（修复一轮#6）",
                  "paper_id": pid, "concurrency": args.n, "rounds": args.rounds,
                  "summary": summary, "detail": runs,
                  "ok": all(not s["any_5xx"] for s in summary.values())}
        outdir = Path(args.out)
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "p9_uvicorn_ab.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n== A/B 汇总（p50 中位数[min–max]）==")
        for name, s in summary.items():
            print(f"  {name}: {s['p50_median']}ms [{s['p50_min']}–{s['p50_max']}]")
        print(f"已写出 {outdir / 'p9_uvicorn_ab.json'}")
        return 0 if result["ok"] else 1

    def _round(tag: str, worker_limit: int) -> dict:
        return _serve_round(tag, {"CHAT_WORKER_LIMIT": str(worker_limit)})

    result: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "form": "uvicorn --workers 1（真 HTTP 回环）",
                    "paper_id": pid, "concurrency": args.n,
                    "note": "对照基线：TestClient 进程内同数据 p50 1,448ms（p9-2026-12-23）/"
                            "938ms（动作1-3 后复跑，p9-2026-12-23-post）",
                    "rounds": []}
    for tag, lim in (("gate_off", 0), ("gate_8", 8)):
        r = _round(tag, lim)
        result["rounds"].append(r)
        print(f"[{tag} limit={lim}] wall={r['wall_s']}s p50={r['p50_ms']}ms "
              f"p95={r['p95_ms']}ms 200={r['n_200']} 429={r['n_429']} 5xx={r['errors5xx']}")

    ok = all(rd["errors5xx"] == 0 and (rd["n_200"] + rd["n_429"]) == args.n
             for rd in result["rounds"])
    result["ok"] = ok
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "p9_uvicorn_chat.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写出 {outdir / 'p9_uvicorn_chat.json'}  (ok={ok})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
