"""修复二轮#6（性能优化修复二轮.txt）：P8 rerank_mode auto/off 配对 A/B（检索质量隔离）。

二轮审查指出：eval 的检索层直接调 hybrid_search、不经过 fuse 的 rerank——RERANK_MODE
env 对 eval 指标零影响，P8 的「auto 跳过」没有 post-change 质量数字。本脚本对金标题库
做同池配对：每题同一 hybrid_search 候选池（top 16），两臂——

  off 臂  = 候选截断前 8（rerank_mode=off 语义）；
  auto 臂 = 候选 >8 时 rerank_hits 精排取前 8、≤8 时跳过截断（auto 语义逐字复刻）。

指标：宽口径 recall@5 / 严格 recall@5 / MRR@5，按题配对差值 + 按类别汇总；并统计
候选数分布 → auto 档在真实题目分布下的跳过率（生产命中率的金标侧估计）。只调 rerank
API（bge 快通道，免费档），不调 chat LLM，零生成消耗。

用法：cd api && .venv/Scripts/python.exe scripts/eval_rerank_mode_ab.py \
        [--out ../docs/acceptance/perf-20261223/rerank_mode_ab.json]
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
API = Path(__file__).resolve().parents[1]

import os

os.environ.setdefault("LLM_API_KEY", "")
os.environ.setdefault("LLM_BASE_URL", "")
# 注意：不覆盖 EMBEDDING_BACKEND——候选池必须与生产融合面同源（dense+bm25），
# off 会让 hybrid 退化纯 bm25，配对结果失去代表性。查询嵌入按题少量真实调用。
os.environ.setdefault("MINERU_ENABLED", "off")

from eval_gold import hit_by_block_or_quote, load_goldset, resolve_goldset_papers

# 修复二轮#6：与 eval_gold 同法隔离（data-real 副本；快照本体 12-18 缺 embed_ledger 等新表，
# 直连会 OperationalError——副本上 init_db 幂等补齐）。目录名含 _isolated 以复用 .gitignore。
ISO_DIR = REPO / "docs" / "acceptance" / "perf-20261223" / "rerank_ab" / "_isolated"

OUT_DEFAULT = REPO / "docs" / "acceptance" / "perf-20261223" / "rerank_mode_ab.json"


def _rank_metrics(hits8: list[dict], ev: list[dict]) -> dict:
    """与 eval_gold.core_retrieval_metrics 同判定口径的首命中名次（宽 + 严格）。"""
    rank = rank_s = 0
    for j, h in enumerate(hits8, 1):
        if not rank and hit_by_block_or_quote(ev, h):
            rank = j
        if not rank_s and hit_by_block_or_quote(ev, h, strict=True):
            rank_s = j
    return {"rank": rank, "rank_strict": rank_s,
            "hit5": bool(rank and rank <= 5), "strict5": bool(rank_s and rank_s <= 5)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--goldset-core", default=str(API / "scripts" / "goldset_core.json"))
    ap.add_argument("--pool", type=int, default=16, help="候选池大小（fuse 融合面 ~16-20）")
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    args = ap.parse_args()

    from app.rag.indexing import hybrid_search
    from app.rag.indexing import rerank as RR

    if not RR.rerank_available():
        print("rerank 未配置（RERANK_BASE_URL/RERANK_MODEL）——P8 A/B 需要真实精排端点")
        return 2

    entries = load_goldset(Path(args.goldset_core))
    usable = [e for e in entries if (e.get("evidence") or [])
              and resolve_goldset_papers(e.get("papers") or [])]
    rows: list[dict] = []
    t0 = time.time()
    for i, e in enumerate(usable, 1):
        pids = resolve_goldset_papers(e.get("papers") or [])
        ev = e.get("evidence") or []
        res = hybrid_search(pids, e["question"], top_k=args.pool)
        cands = res.get("hits", [])
        # off 臂：截断前 8（= fuse 在 rerank 关闭/跳过时的 fused[:8]）
        off_hits = cands[:8]
        # auto 臂：候选 ≤8 跳过（同截断），>8 精排（thinking=False = bge 快通道）
        if len(cands) <= 8:
            auto_hits, skip, rr_ms = cands[:8], True, None
        else:
            _t = time.monotonic()
            rr = RR.rerank_hits(e["question"], cands, top_k=8, thinking=False)
            rr_ms = int((time.monotonic() - _t) * 1000)
            if rr is None:
                auto_hits, skip = cands[:8], True   # 降级=融合排序截断（与 fuse 语义一致）
            else:
                auto_hits, skip = rr, False
        m_off, m_auto = (_rank_metrics(off_hits, ev), _rank_metrics(auto_hits, ev))
        rows.append({"id": e["id"], "category": e["category"], "n_cands": len(cands),
                     "auto_skipped": skip, "rerank_ms": rr_ms, "off": m_off, "auto": m_auto,
                     "d_rank": (m_auto["rank"] or 99) - (m_off["rank"] or 99)})
        if i % 20 == 0:
            print(f"  … {i}/{len(usable)}")

    def _sum(arm_rows: list[dict]) -> dict:
        n = len(arm_rows)
        return {"n": n,
                "recall_at5": round(sum(1 for r in arm_rows if r["hit5"]) / n, 3) if n else 0,
                "strict_recall_at5": round(sum(1 for r in arm_rows if r["strict5"]) / n, 3) if n else 0,
                "mrr_at5": round(sum(1 / r["rank"] for r in arm_rows if r["rank"]) / n, 3) if n else 0}
    by_cat: dict[str, dict] = collections.defaultdict(lambda: {"off": [], "auto": []})
    for r in rows:
        by_cat[r["category"]]["off"].append(r["off"])
        by_cat[r["category"]]["auto"].append(r["auto"])
    cats = {c: {"off": _sum(v["off"]), "auto": _sum(v["auto"])}
            for c, v in sorted(by_cat.items())}
    n_cands = [r["n_cands"] for r in rows]
    skipped = [r for r in rows if r["auto_skipped"]]
    improved = sum(1 for r in rows if r["auto"]["rank"] and r["auto"]["rank"] < (r["off"]["rank"] or 99))
    degraded = sum(1 for r in rows if r["off"]["rank"] and (r["auto"]["rank"] or 99) > r["off"]["rank"])
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "goldset_n": len(rows), "pool": args.pool,
        "overall": {"off": _sum([r["off"] for r in rows]),
                    "auto": _sum([r["auto"] for r in rows])},
        "by_category": cats,
        "pairwise": {"auto_better_rank": improved, "auto_worse_rank": degraded,
                     "unchanged_or_both_miss": len(rows) - improved - degraded,
                     "rerank_ms_p50": statistics.median([r["rerank_ms"] for r in rows
                                                         if r["rerank_ms"] is not None])
                     if any(r["rerank_ms"] is not None for r in rows) else None},
        "auto_skip_rate_emulated": round(len(skipped) / len(rows), 3) if rows else 0,
        "candidates": {"p50": _p50(n_cands), "min": min(n_cands) if n_cands else 0,
                       "max": max(n_cands) if n_cands else 0},
        "note": "off=候选截断前8；auto=候选>8 时 bge 精排（与 fuse auto 语义逐字一致，"
                "降级同截断）。金标侧配对，同池无漂移；eval 检索层不走 fuse，故须本脚本隔离测量。",
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["overall"], ensure_ascii=False))
    print(f"pairwise={report['pairwise']} skip_rate={report['auto_skip_rate_emulated']}")
    print(f"已写出 {out}（{(time.time() - t0):.0f}s）")
    return 0


def _p50(xs: list[int]) -> int:
    return int(statistics.median(xs)) if xs else 0


if __name__ == "__main__":
    sys.exit(main())
