#!/usr/bin/env python
"""误检诊断（深挖工程 2.0）：把 fast 档检索未命中的题归类，指出病灶。

输入：eval_gold.json 的 core_retrieval.detail（每题前 10 命中 + 金标块 id）。
对每条未命中（金标块不在前 5）归类：
- 丢失（lost）：金标块不在任何已索引块的 block_ids 里（40 字下限/枚举拆项/概览独占）；
- 粒度（granularity）：top 命中的块与金标块在 DocIR 阅读顺序上相邻（±1）——切错了边界；
- 跑偏（drift）：top 命中是同篇论文的别的章节（离金标块很远）；
- 措辞（wording）：金标块在索引里，但词汇与语义都对不上、排不上来。

归类顺序：丢失 → 粒度 → 跑偏 → 措辞。产出 miss_report.json（含逐条明细与
多数类结论——措辞/跑偏占多数 → 上下文前缀可能有用；粒度占多数 → 需要父子块
（2.5）；丢失占多数 → 先修分块缺陷）。

用法：cd api && uv run python scripts/diagnose_misses.py \
        --eval ../docs/acceptance/<run>/eval_gold.json --out-dir ../docs/acceptance/.../
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db


def _block_order(pid: str) -> dict[str, int]:
    """DocIR 块阅读顺序（相邻判定用）。"""
    from app.rag.version_diff import load_docir_for
    docir = load_docir_for(pid) or {}
    return {b.get("id", ""): i for i, b in enumerate(docir.get("blocks", []))}


def _indexed_block_ids(pid: str) -> set[str]:
    out: set[str] = set()
    for r in db.query("SELECT block_ids FROM chunks WHERE paper_id=?", (pid,)):
        out.update(json.loads(r["block_ids"] or "[]"))
    return out


def classify_miss(rec: dict, indexed: dict[str, set], order: dict[str, dict]) -> tuple[str, str]:
    gold = rec.get("gold_block_ids") or []
    tops = rec.get("top10") or []
    gold_pids = {t.get("paper_id") for t in tops if t.get("paper_id")} or {""}
    # 丢失：金标块完全不在索引里
    known = set()
    for pid in gold_pids:
        known |= indexed.get(pid, set())
    if gold and not (set(gold) & known):
        return "lost", "金标块不在任何已索引块的 block_ids 里"
    # 粒度：top 命中块与金标块在 DocIR 顺序上相邻（±1）
    for t in tops[:5]:
        pid = t.get("paper_id") or ""
        pos = order.get(pid, {})
        for gb in gold:
            gi = pos.get(gb)
            for hb in t.get("block_ids") or []:
                hi = pos.get(hb)
                if gi is not None and hi is not None and abs(gi - hi) <= 1 and hi != gi:
                    return "granularity", f"命中块 {hb} 与金标 {gb} 相邻（块序 ±1）"
                if gi is not None and hi == gi:
                    break
    # 跑偏：top 命中是同篇论文但离金标块很远（块序差 > 3）
    for t in tops[:5]:
        pid = t.get("paper_id") or ""
        if not pid:
            continue
        pos = order.get(pid, {})
        for gb in gold:
            gi = pos.get(gb)
            for hb in t.get("block_ids") or []:
                hi = pos.get(hb)
                if gi is not None and hi is not None and abs(gi - hi) > 3:
                    return "drift", f"命中块 {hb} 距金标 {gb} 块序 {abs(gi - hi)}"
    return "wording", "金标块在索引里但未进前 5（措辞/语义不匹配）"


def main() -> int:
    ap = argparse.ArgumentParser(description="误检诊断")
    ap.add_argument("--eval", default="")
    ap.add_argument("--out-dir", default="")
    args = ap.parse_args()
    if args.eval:
        eval_path = Path(args.eval)
    else:
        cands = sorted(Path(__file__).resolve().parents[2].glob(
            "docs/acceptance/eval-*/**/eval_gold.json"),
            key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            print("找不到 eval_gold.json")
            return 1
        eval_path = cands[0]
    data = json.loads(eval_path.read_text(encoding="utf-8"))
    detail = (data.get("core_retrieval") or {}).get("detail") or []
    db.init_db()
    pids = {t.get("paper_id") for r in detail for t in (r.get("top10") or [])
            if t.get("paper_id")}
    indexed = {p: _indexed_block_ids(p) for p in pids}
    order = {p: _block_order(p) for p in pids}
    misses, cats = [], Counter()
    for rec in detail:
        if rec.get("hit5"):
            continue
        cat, why = classify_miss(rec, indexed, order)
        cats[cat] += 1
        misses.append({"id": rec.get("id"), "category": rec.get("category"),
                       "miss_class": cat, "why": why,
                       "first_hit_rank": rec.get("first_hit_rank"),
                       "gold_block_ids": rec.get("gold_block_ids"),
                       "top3": [{k: t.get(k) for k in
                                 ("chunk_id", "paper_id", "section_path", "block_ids")}
                                for t in (rec.get("top10") or [])[:3]]})
    report = {
        "source_eval": str(eval_path),
        "misses": len(misses),
        "classes": dict(cats),
        "majority": max(cats, key=cats.get) if cats else None,
        "guidance": {
            "wording_or_drift": "措辞/跑偏占多数 → 上下文前缀（2.3）可能有用",
            "granularity": "粒度占多数 → 需要父子块（2.5）",
            "lost": "丢失占多数 → 先修分块缺陷，本阶段目标要改",
        },
        "detail": misses,
    }
    out_dir = Path(args.out_dir) if args.out_dir else eval_path.parent
    dest = out_dir / "miss_report.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"未命中 {len(misses)} 条：{dict(cats)}（多数类 {report['majority']}）")
    print(f"已写出 {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
