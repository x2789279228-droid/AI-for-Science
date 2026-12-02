#!/usr/bin/env python
"""分块上下文 A/B（深挖工程 2.4，规则预注册——本脚本只按规则出结论，不许事后解读）。

预注册规则（写于跑前，见 docs/acceptance/eval-spec.md §6）：
1. 采纳 llm：MRR@5 相对 legacy 提升 ≥ +0.03，且配对符号检验 p < 0.10，且召回@5
   不低于 legacy；
2. 否则采纳 title_section：同样的规则相对 legacy；
3. 否则保持 none，验收记录如实写「试过，无显著收益」。

两个题集：核心题库（goldset_core.json，主）与现有 45 题检索集（goldset_47q.json，
辅，关键词命中口径）。统计复用 eval_rerank_ab.paired_stats（胜/负/平、双侧符号
检验、差值 95% CI），按类别分别出。变体切换只改配置（chunk_context_mode），
不改库——前提是 reindex_chunks.py --with-context 已预建双套索引。

用法：cd api && uv run python scripts/eval_chunk_ctx_ab.py [--out ../docs/acceptance/chunk-context-<日期>]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import eval_gold as eg

from app import db
from app.config import settings
from app.rag.indexing import hybrid_search

VARIANT_MODE = {"legacy": "none", "ctx_title": "title_section", "ctx_llm": "llm"}
MIN_GAIN = 0.03
P_MAX = 0.10


def _rr(rank: int) -> float:
    return 1.0 / rank if rank and rank <= 5 else 0.0


def run_core(variant: str, entries: list[dict]) -> dict[str, dict]:
    settings.chunk_context_mode = VARIANT_MODE[variant]
    res = eg.core_retrieval_metrics(entries)
    return {d["id"]: d for d in res["detail"]}


def run_47q(variant: str, paper_id: str, path: Path) -> dict[str, dict]:
    """45 题检索集（关键词命中口径，A/B 辅题集）。"""
    settings.chunk_context_mode = VARIANT_MODE[variant]
    data = json.loads(path.read_text(encoding="utf-8"))
    qs = data.get("questions", data)
    out: dict[str, dict] = {}
    for i, item in enumerate(qs, 1):
        q, golds = item[0], item[1]
        hits = hybrid_search([paper_id], q, top_k=10).get("hits", [])
        rank = 0
        for j, h in enumerate(hits, 1):
            txt = (h.get("text") or "").lower()
            if any(g.lower() in txt for g in golds):
                rank = j
                break
        out[f"q{i:02d}"] = {"hit5": bool(rank and rank <= 5), "rank": rank}
    return out


def paired_rr(cand: dict[str, dict], base: dict[str, dict], ids: list[str]) -> dict:
    from eval_rerank_ab import paired_stats
    rr_c = [_rr(cand.get(i, {}).get("rank", 0) or cand.get(i, {}).get("first_hit_rank", 0))
            for i in ids]
    rr_b = [_rr(base.get(i, {}).get("rank", 0) or base.get(i, {}).get("first_hit_rank", 0))
            for i in ids]
    return paired_stats(rr_c, rr_b)


def decide(mrr_gain: float, p: float | None, recall_c: float, recall_b: float) -> bool:
    """预注册采纳判定（不许事后改）：gain≥0.03 且 p<0.10 且召回不低于 legacy。"""
    return (mrr_gain >= MIN_GAIN and p is not None and p < P_MAX
            and recall_c >= recall_b - 1e-9)


def main() -> int:
    ap = argparse.ArgumentParser(description="分块上下文 A/B（规则预注册）")
    ap.add_argument("--out", default="../docs/acceptance/chunk-context-ab")
    ap.add_argument("--goldset", default="scripts/goldset_core.json")
    ap.add_argument("--goldset47", default="scripts/goldset_47q.json")
    args = ap.parse_args()
    db.init_db()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    gp = Path(args.goldset)
    if not gp.is_absolute() and not gp.exists():
        gp = Path(__file__).resolve().parent / Path(args.goldset).name
    entries = eg.load_goldset(gp)
    att = eg.pick_paper()
    g47 = Path(args.goldset47)
    if not g47.is_absolute() and not g47.exists():
        g47 = Path(__file__).resolve().parent / Path(args.goldset47).name

    results: dict[str, dict] = {}
    t0 = time.time()
    for v in ("legacy", "ctx_title", "ctx_llm"):
        t1 = time.time()
        core = run_core(v, entries)
        q47 = run_47q(v, att, g47) if g47.exists() else {}
        results[v] = {"core": core, "q47": q47, "elapsed_s": round(time.time() - t1, 1)}
        print(f"[{v}] core {len(core)} 题 / 47q {len(q47)} 题 · {results[v]['elapsed_s']}s")
    core_ids = sorted(results["legacy"]["core"])
    q47_ids = sorted(results["legacy"]["q47"])

    def _agg(per_q: dict[str, dict], ids: list[str]) -> dict:
        ranks = [(per_q.get(i, {}).get("rank") or per_q.get(i, {}).get("first_hit_rank") or 0)
                 for i in ids]
        return {"n": len(ids),
                "recall_at5": round(sum(1 for r in ranks if r and r <= 5) / max(1, len(ids)), 3),
                "mrr_at5": round(sum(_rr(r) for r in ranks) / max(1, len(ids)), 3)}

    stats: dict[str, dict] = {}
    for v in ("ctx_title", "ctx_llm"):
        stats[v] = {
            "core_overall": paired_rr(results[v]["core"], results["legacy"]["core"], core_ids),
            "core_agg_cand": _agg(results[v]["core"], core_ids),
            "core_agg_base": _agg(results["legacy"]["core"], core_ids),
            "q47_overall": paired_rr(results[v]["q47"], results["legacy"]["q47"], q47_ids),
            "by_category": {},
        }
        cats = {e["category"] for e in entries if e.get("evidence")}
        for cat in sorted(cats):
            ids = [e["id"] for e in entries if e.get("category") == cat and e.get("evidence")]
            stats[v]["by_category"][cat] = paired_rr(results[v]["core"],
                                                     results["legacy"]["core"], ids)

    # ---- 预注册判定（主判据 = 核心题库 overall） ----
    def _try(v: str) -> dict:
        s = stats[v]["core_overall"]
        agg_c, agg_b = stats[v]["core_agg_cand"], stats[v]["core_agg_base"]
        gain = round(agg_c["mrr_at5"] - agg_b["mrr_at5"], 4)
        return {"variant": v, "mrr_gain": gain, "p": s.get("sign_test_p"),
                "recall_cand": agg_c["recall_at5"], "recall_base": agg_b["recall_at5"],
                "adopt": decide(gain, s.get("sign_test_p"), agg_c["recall_at5"],
                                agg_b["recall_at5"])}
    d_llm, d_title = _try("ctx_llm"), _try("ctx_title")
    if d_llm["adopt"]:
        decision, reason = "llm", "ctx_llm 达采纳线（gain≥0.03 且 p<0.10 且召回不降）"
    elif d_title["adopt"]:
        decision, reason = "title_section", "ctx_title 达采纳线（ctx_llm 未达）"
    else:
        decision, reason = "none", "两档均未达采纳线——试过，无显著收益（保持 none）"

    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pre_registered_rules": [
            f"采纳 llm：MRR@5 gain≥{MIN_GAIN} 且 p<{P_MAX} 且 recall@5 不低于 legacy",
            "否则采纳 title_section：同样的规则相对 legacy",
            "否则保持 none，如实写「试过，无显著收益」",
        ],
        "candidates": {"ctx_llm": d_llm, "ctx_title": d_title},
        "decision": decision,
        "reason": reason,
        "stats": stats,
        "aggregates": {v: {"core": _agg(results[v]["core"], core_ids),
                           "q47": _agg(results[v]["q47"], q47_ids)}
                       for v in results},
        "per_question": {v: results[v] for v in results},
        "elapsed_total_s": round(time.time() - t0, 1),
    }
    dest = out_dir / "ab.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"decision={decision}（{reason}）")
    print(f"已写出 {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
