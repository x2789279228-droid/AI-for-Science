"""检索层微基准（方案 §三 第 0 步：基线实测，不改行为）。

对金标题组目标论文（Attention Is All You Need）循环 15 道内置题（复用
eval_gold 题组），分别计时：
- query_vec   ：查询向量往返（每次清 LRU → 真实 embedding API 往返）
- dense_cold  ：dense_search 冷（每次清全部缓存 → 读库 + 查询向量）
- dense_warm  ：dense_search 热（缓存全暖；矩阵缓存落地后这里应明显下降）
- hybrid_warm ：hybrid_search 热（BM25+dense+RRF 全链）
- rerank_20   ：rerank_hits（20 块候选，top_k=8，与生产 fuse_node 口径一致）

输出 p50/p95/mean/min/max + 失败数，外加库侧画像（chunk 数 / vec IS NULL 数 /
向量维度分布）——「微基准前后对比」的前后两份 JSON 各跑一次本脚本即可。

用法：cd api && ./.venv/Scripts/python scripts/bench_retrieval.py \
        --out ../docs/acceptance/<轮次>/bench_before.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import eval_gold


def _pct(sorted_ms: list[float], p: float) -> float:
    if not sorted_ms:
        return 0.0
    k = (len(sorted_ms) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(sorted_ms) - 1)
    return round(sorted_ms[lo] + (sorted_ms[hi] - sorted_ms[lo]) * (k - lo), 1)


def _stats(ms: list[float], failures: int) -> dict:
    s = sorted(ms)
    return {"runs": len(ms), "failures": failures,
            "p50": _pct(s, 0.50), "p95": _pct(s, 0.95),
            "mean": round(sum(s) / len(s), 1) if s else 0.0,
            "min": round(s[0], 1) if s else 0.0, "max": round(s[-1], 1) if s else 0.0}


def _db_profile() -> dict:
    from app import db
    rows = db.query("SELECT COUNT(*) n, SUM(vec IS NULL) n_null FROM chunks")
    papers = db.query("SELECT COUNT(DISTINCT paper_id) n FROM chunks")[0]["n"]
    dims: dict[str, int] = {}
    for r in db.query("SELECT vec FROM chunks WHERE vec IS NOT NULL"):
        dims[str(len(r["vec"]) // 4)] = dims.get(str(len(r["vec"]) // 4), 0) + 1
    return {"chunks": rows[0]["n"], "vec_null": rows[0]["n_null"] or 0,
            "papers_with_chunks": papers, "vec_dims": dims}


def main() -> int:
    ap = argparse.ArgumentParser(description="检索层微基准（dense/hybrid/查询向量/rerank）")
    ap.add_argument("--out", default="", help="JSON 报告输出路径")
    ap.add_argument("--runs", type=int, default=50)
    ap.add_argument("--paper", default="", help="指定 paper_id（默认金标题组目标论文）")
    ap.add_argument("--skip-rerank", action="store_true")
    args = ap.parse_args()

    from app import cache, db
    from app.config import settings
    from app.rag import indexing

    db.init_db()
    paper_id = args.paper or eval_gold.pick_paper()
    queries = [q for q, _ in eval_gold._EN_FACTS] + [q for q, _ in eval_gold._ZH_FACTS]

    def _clear_caches() -> None:
        cache.clear_all()                     # TTL 缓存（矩阵缓存落地后也在此）
        indexing._query_vec_cache.clear()     # 查询向量 LRU（非 TTLCache，手动清）

    timings: dict[str, dict] = {}
    report: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "paper_id": paper_id,
                    "runs": args.runs, "queries": len(queries),
                    "embedding_model": settings.embedding_model,
                    "rerank_model": settings.rerank_model}

    # --- 查询向量往返（冷：每次清 LRU） ---
    ms, fails = [], 0
    for i in range(args.runs):
        indexing._query_vec_cache.clear()
        t0 = time.perf_counter()
        vec = indexing._query_vector(queries[i % len(queries)])
        ms.append((time.perf_counter() - t0) * 1000)
        fails += vec is None
    timings["query_vec_cold"] = _stats(ms, fails)
    print(f"  query_vec_cold   p50={timings['query_vec_cold']['p50']}ms "
          f"p95={timings['query_vec_cold']['p95']}ms fail={fails}")

    # --- dense_search 冷/热 ---
    for name, clear in (("dense_cold", True), ("dense_warm", False)):
        ms, fails = [], 0
        for i in range(args.runs):
            if clear:
                _clear_caches()
            t0 = time.perf_counter()
            hits = indexing.dense_search([paper_id], queries[i % len(queries)], top_k=10)
            ms.append((time.perf_counter() - t0) * 1000)
            fails += not hits
        timings[name] = _stats(ms, fails)
        print(f"  {name:<16} p50={timings[name]['p50']}ms p95={timings[name]['p95']}ms fail={fails}")

    # --- hybrid_search 热（查询向量已暖；每问不同文本 → 各自一次嵌入） ---
    _clear_caches()
    ms, fails = [], 0
    for i in range(args.runs):
        t0 = time.perf_counter()
        res = indexing.hybrid_search([paper_id], queries[i % len(queries)], top_k=10)
        ms.append((time.perf_counter() - t0) * 1000)
        fails += not res.get("hits")
    timings["hybrid_warm"] = _stats(ms, fails)
    print(f"  hybrid_warm      p50={timings['hybrid_warm']['p50']}ms "
          f"p95={timings['hybrid_warm']['p95']}ms fail={fails}")

    # --- rerank_hits（20 块候选，top_k=8；候选 = hybrid top-20，逐问预取） ---
    if args.skip_rerank or not settings.rerank_api_key:
        print("  rerank_20        跳过（--skip-rerank 或未配 RERANK_API_KEY）")
    else:
        cands = [indexing.hybrid_search([paper_id], q, top_k=20)["hits"] for q in queries]
        ms, fails = [], 0
        for i in range(args.runs):
            q, hits = queries[i % len(queries)], cands[i % len(queries)]
            t0 = time.perf_counter()
            out = indexing.rerank_hits(q, hits, top_k=8)
            ms.append((time.perf_counter() - t0) * 1000)
            fails += out is None
        timings["rerank_20"] = _stats(ms, fails)
        print(f"  rerank_20        p50={timings['rerank_20']['p50']}ms "
              f"p95={timings['rerank_20']['p95']}ms fail={fails}")

    report["timings_ms"] = timings
    report["db"] = _db_profile()
    print(f"\n库侧画像：{report['db']}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写出：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
