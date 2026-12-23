"""P9 归因（性能优化方针 12-23 第一项交付）：LLM-off 并发问答「8.4s 花在哪」分解。

方法（方针 P9#1「先 profile，不要先改」）：
  A) 串行基线 ×1（显式选文，bench 同口径）——单请求各段净耗时；
  B) 并发 ×10（复现 bench_chat_concurrent）——写锁/线程调度放大效应；
  C) 串行 ×1 隐式全库（paper_ids=[]）——probe_doc_scope 挡在 SSE 之前的成本；
  D) cProfile 串行单请求（直接调 run_stream）——函数级 top 热点交叉印证。

插桩桶：prepare_chat 总 / probe_doc_scope / 检索 hybrid_search / 全局写锁（等待+持有，
= qa_logs+trace_events+线程表等全部 SQLite 写）/ SqliteSaver 检查点写 / trace_store.
append_trace / worker 启动排队延迟（spawn→线程真正开跑）；
残差 = 客户端 p50 − run_stream − prepare_chat − worker 排队 ≈ SSE 队列/HTTP/调度。

口径与 bench 一致：TestClient 进程内 ASGI、LLM/Embedding 强制 off（**注意 P9#5：
TestClient 10 线程 ≠ uvicorn 生产形态**，本表给出的是进程内线程池口径，作为归因
下界；上线前用真 uvicorn 复压验证）。ANSWER_CACHE_ENABLED=0——否则重复问题走缓存
回放，归因失真（这本身即 P6 短路生效的反证）。

用法：cd api && .venv/Scripts/python.exe scripts/profile_p9_attribution.py [--out ../docs/acceptance/p9-<date>]
"""
from __future__ import annotations

import argparse
import cProfile
import io
import json
import os
import pstats
import statistics
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# 与 bench.py 同口径的外部依赖关闭（导入 app 之前）
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_BASE_URL"] = ""
os.environ["DEEPSEEK_API_KEY"] = ""
os.environ["MINIMAX_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"
os.environ["ANSWER_CACHE_ENABLED"] = "0"   # P6 缓存会让重复请求失真（置 0 强制全链路）

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class Acc:
    """线程安全累计器：bucket → {n, ms_sum, ms_max}。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.d: dict[str, dict[str, float]] = defaultdict(lambda: {"n": 0, "ms": 0.0, "max": 0.0})

    def add(self, key: str, ms: float) -> None:
        with self._lock:
            e = self.d[key]
            e["n"] += 1
            e["ms"] += ms
            e["max"] = max(e["max"], ms)

    def snapshot(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {k: dict(v) for k, v in self.d.items()}

    def reset(self) -> None:
        with self._lock:
            self.d.clear()


ACC = Acc()


def _timed(name: str, fn):
    def wrapper(*a, **k):
        t0 = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            ACC.add(name, (time.perf_counter() - t0) * 1000)
    wrapper.__name__ = getattr(fn, "__name__", name)   # type: ignore[attr-defined]
    wrapper.__doc__ = fn.__doc__
    return wrapper


class _TimingLock:
    """包 threading.Lock：记「等锁时长」与「持锁时长」（tx() 的 with 即持有段）。

    只服务观测：非 with 用法（本进程里 _write_lock 仅 tx() 使用）保守透传。
    """

    def __init__(self, real, wait_key: str, hold_key: str) -> None:
        self._real = real
        self._wait_key = wait_key
        self._hold_key = hold_key
        self._local = threading.local()

    def acquire(self, *a, **k):
        t0 = time.perf_counter()
        r = self._real.acquire(*a, **k)
        ACC.add(self._wait_key, (time.perf_counter() - t0) * 1000)
        return r

    def release(self) -> None:
        ms = (time.perf_counter() - getattr(self._local, "t", time.perf_counter())) * 1000
        ACC.add(self._hold_key, ms)
        self._real.release()

    def __enter__(self):
        self.acquire()
        self._local.t = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def install_probes() -> dict:
    """打桩六个观测面。返回还原用 dict（本脚本跑完即弃，仍保留显式还原表便于复用）。"""
    from app.db import _runtime
    from app.rag import indexing

    orig = {}

    # 1) 全局写锁（qa_logs / trace_events / chat_threads / memory 等全部写事务）
    orig["write_lock"] = _runtime._write_lock
    _runtime._write_lock = _TimingLock(orig["write_lock"],
                                       "db_write_lock_wait", "db_write_tx_hold")

    # 2) trace_store 读-并-写
    from app import trace_store
    orig["append_trace"] = trace_store.append_trace
    trace_store.append_trace = _timed("trace_store.append_trace", orig["append_trace"])

    # 3) 检查点写（SqliteSaver 类级打桩，覆盖 put/put_writes）
    from langgraph.checkpoint.sqlite import SqliteSaver
    orig["saver_put"], orig["saver_pw"] = SqliteSaver.put, SqliteSaver.put_writes
    SqliteSaver.put = _timed("checkpointer.put", orig["saver_put"])
    SqliteSaver.put_writes = _timed("checkpointer.put_writes", orig["saver_pw"])

    # 4) 检索（fan-out 每路一次；包属性面覆盖 indexing.hybrid_search 调用点）
    orig["hybrid"] = indexing.hybrid_search
    indexing.hybrid_search = _timed("retrieval.hybrid_search", orig["hybrid"])

    # 5) prepare_chat（路由命名空间引用面）+ probe_doc_scope（services 命名空间）
    from app.api_routes import chat_routes
    from app.services import chat as chat_svc
    orig["prepare"] = chat_routes.prepare_chat
    chat_routes.prepare_chat = _timed("prepare_chat.total", orig["prepare"])
    orig["probe"] = chat_svc.probe_doc_scope
    chat_svc.probe_doc_scope = _timed("probe_doc_scope", orig["probe"])
    return orig


def install_worker_probes():
    """worker 线程观测：spawn 打时间戳 → run_stream 开跑 = 线程调度排队；总时长单独计。"""
    from app import sse as sse_mod
    from app.agents import runner

    orig_spawn, orig_run = sse_mod.spawn, runner.run_stream

    def spawn(target, args=(), kwargs=None):
        try:
            if len(args) >= 3 and hasattr(args[2], "put"):
                args[2]._p9_spawned_at = time.perf_counter()   # type: ignore[attr-defined]
        except Exception:  # noqa: S110, BLE001 —— 观测性打点，失败不影响请求
            pass
        return orig_spawn(target, args, kwargs)

    def run_stream(question, paper_ids, q, **kw):
        t0 = getattr(q, "_p9_spawned_at", None)
        if t0 is not None:
            ACC.add("worker_start_delay", (time.perf_counter() - t0) * 1000)
        return _timed("run_stream.total", orig_run)(question, paper_ids, q, **kw)

    sse_mod.spawn = spawn
    runner.run_stream = run_stream
    return {"spawn": orig_spawn, "run": orig_run}


# ---------- 请求驱动（与 bench._chat_once 同构） ----------

def _chat_once(client, paper_id: str, i: int, tag: str, explicit: bool = True):
    t0 = time.time()
    body = {"question": "What is the model dimension d_model?",
            "paper_ids": [paper_id] if explicit else [],
            "agent": "reader", "conversation_id": f"p9_{tag}_{i}"}
    try:
        with client.stream("POST", "/api/chat", json=body) as r:
            code = r.status_code
            for _ in r.iter_lines():
                pass
        return time.time() - t0, code
    except Exception:  # noqa: BLE001
        return time.time() - t0, 599


def run_serial(n: int = 1, *, explicit: bool = True, tag: str = "serial"):
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    pid = db.query("SELECT id FROM papers WHERE status='active' AND docir_path!='' LIMIT 1")[0]["id"]
    client = TestClient(app)
    res = [_chat_once(client, pid, i, tag, explicit) for i in range(n)]
    return res


def run_concurrent(n: int = 10, *, tag: str = "conc"):
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    pid = db.query("SELECT id FROM papers WHERE status='active' AND docir_path!='' LIMIT 1")[0]["id"]
    out: list[tuple[float, int]] = []
    lock = threading.Lock()

    def _w(i: int) -> None:
        c = TestClient(app)
        r = _chat_once(c, pid, i, tag)
        with lock:
            out.append(r)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=n) as pool:
        list(pool.map(_w, range(n)))
    wall = time.time() - t0
    return out, wall


def cprofile_serial() -> str:
    """直接调 run_stream（同线程），cProfile 全量函数级热点。"""
    from app import db
    from app import sse as sse_mod
    from app.agents import runner
    pid = db.query("SELECT id FROM papers WHERE status='active' AND docir_path!='' LIMIT 1")[0]["id"]
    q = sse_mod.new_queue()
    pr = cProfile.Profile()
    t0 = time.time()
    pr.enable()
    try:
        runner.run_stream("What is the model dimension d_model?", [pid], q,
                          thread_id=None, conversation_id=f"p9_cprof_{t0:.0f}", turn=None,
                          forced_agent="reader", thinking_effort="off", cache_key="")
    finally:
        pr.disable()
    buf = io.StringIO()
    pstats.Stats(pr, stream=buf).sort_stats("cumulative").print_stats(28)
    return buf.getvalue()


def bucket_table(snap: dict, requests: int) -> list[dict]:
    rows = []
    for k in sorted(snap, key=lambda x: -snap[x]["ms"]):
        v = snap[k]
        rows.append({"bucket": k, "calls": int(v["n"]),
                     "sum_ms": round(v["ms"], 0),
                     "per_req_ms": round(v["ms"] / max(requests, 1), 0),
                     "avg_call_ms": round(v["ms"] / max(v["n"], 1), 1),
                     "max_call_ms": round(v["max"], 1)})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="../docs/acceptance/p9-2026-12-23")
    ap.add_argument("--n", type=int, default=10)
    # P9 动作5：回归门禁阈值（默认按方针：p50 ≤ 2500ms、checkpointer 每请求 ≤ 600ms）。
    # 任一超标 → 脚本退出码 1，可直接挂进 CI / round 门禁。--no-gate 关闭退出码（仅出表）。
    ap.add_argument("--gate-p50-ms", type=int, default=2500)
    ap.add_argument("--gate-ckpt-ms", type=int, default=600)
    ap.add_argument("--no-gate", action="store_true")
    args = ap.parse_args()
    from app import db
    db.init_db()

    orig = install_probes()
    install_worker_probes()

    print("== A) 串行基线 ×2（显式选文，bench 口径，LLM off）==")
    ACC.reset()
    a = run_serial(2, tag="A")
    a_tab = bucket_table(ACC.snapshot(), 2)
    a_lat = [round(x[0] * 1000) for x in a]
    print(f"  单请求客户端延迟 ms: {a_lat}")
    for r in a_tab:
        print(f"   {r['bucket']:<28} calls={r['calls']:<3} 每请求均值={r['per_req_ms']:>8}ms 单次最大={r['max_call_ms']:>8}ms")

    print(f"\n== B) 并发 ×{args.n}（复现 bench_chat_concurrent）==")
    ACC.reset()
    b, wall = run_concurrent(args.n, tag="B")
    b_tab = bucket_table(ACC.snapshot(), args.n)
    lats = sorted(x[0] for x in b)
    p50 = statistics.median(lats)
    p95 = lats[max(0, int(len(lats) * 0.95) - 1)]
    errs = sum(1 for _, c in b if c >= 500)
    print(f"  wall={wall:.1f}s p50={p50 * 1000:.0f}ms p95={p95 * 1000:.0f}ms errors={errs}")
    for r in b_tab:
        print(f"   {r['bucket']:<28} calls={r['calls']:<3} 每请求均值={r['per_req_ms']:>8}ms 单次最大={r['max_call_ms']:>8}ms")

    print("\n== C) 串行 ×1 隐式全库（probe_doc_scope 路径）==")
    ACC.reset()
    c = run_serial(1, explicit=False, tag="C")
    c_tab = bucket_table(ACC.snapshot(), 1)
    print(f"  单请求延迟 ms: {[round(x[0] * 1000) for x in c]}")
    for r in c_tab:
        print(f"   {r['bucket']:<28} calls={r['calls']:<3} 每请求均值={r['per_req_ms']:>8}ms 单次最大={r['max_call_ms']:>8}ms")

    print("\n== D) cProfile 串行单请求（函数级 top）==")
    prof = cprofile_serial()
    print(prof[:3500])

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "deterministic(LLM off, embedding off, answer_cache off)",
        "method": "TestClient in-process (同 bench P9#5 口径告警：≠ uvicorn)",
        "A_serial": {"latency_ms": a_lat, "buckets": a_tab},
        "B_concurrent": {"n": args.n, "wall_s": round(wall, 1),
                         "p50_ms": round(p50 * 1000), "p95_ms": round(p95 * 1000),
                         "errors": errs, "buckets": b_tab},
        "C_implicit_scope": {"latency_ms": [round(x[0] * 1000) for x in c], "buckets": c_tab},
        "D_cprofile_top": prof.splitlines()[:30],
    }
    (outdir / "p9_attribution.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写出 {outdir / 'p9_attribution.json'}")

    # ---- P9 动作5：回归门禁（非零退出，可直接入 CI/round） ----
    ckpt_per_req = sum(r["per_req_ms"] for r in b_tab
                       if r["bucket"].startswith("checkpointer."))
    p50_ms = round(p50 * 1000)
    breaches = []
    if p50_ms > args.gate_p50_ms:
        breaches.append(f"p50 {p50_ms}ms > {args.gate_p50_ms}ms")
    if ckpt_per_req > args.gate_ckpt_ms:
        breaches.append(f"checkpointer {ckpt_per_req:.0f}ms/请求 > {args.gate_ckpt_ms}ms")
    if errs:
        breaches.append(f"{errs} 个并发请求 5xx")
    gate = {"enabled": not args.no_gate, "p50_ms": p50_ms,
            "gate_p50_ms": args.gate_p50_ms, "ckpt_per_req_ms": round(ckpt_per_req),
            "gate_ckpt_ms": args.gate_ckpt_ms, "errors": errs,
            "breaches": breaches, "pass": not breaches}
    (outdir / "p9_attribution.json").write_text(
        json.dumps({**report, "gate": gate}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 门禁（动作5）== p50={p50_ms}ms(≤{args.gate_p50_ms}) "
          f"checkpointer={ckpt_per_req:.0f}ms/请求(≤{args.gate_ckpt_ms}) errors={errs}")
    print("GATE:", "PASS" if not breaches else "FAIL -> " + "; ".join(breaches))

    # 还原（脚本进程即弃，但保持可导入复用）
    from app.db import _runtime
    _runtime._write_lock = orig["write_lock"]
    if gate["enabled"] and breaches:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
