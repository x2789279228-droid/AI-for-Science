#!/usr/bin/env python
"""S7（修复一轮）：读数护栏（figure_readout_guard）的离线重放与有效性画像。

护栏规则（rag/verify.py::figure_readout_guard）：被引图块里「图说明（模型生成）：」之后
的数字是 VLM 读数；答案用到了读数数字、且该数字不在被引块的图注/正文部分或其他被引
块里 → readout_guardrail:n，相关 claim 降 needs_check。2026-12-24 全量轮 138 题触发 0 次。

0 次触发有两种可能：答案里没有未佐证读数（护栏无事可做），或护栏本身不生效。本脚本用
归档的 anchors（E# → chunk_id）到 data-real 库取回被引块原文，重建 eid_map 后重放护栏，
并报出中间量：
- 多少题引用了带读数的图块；
- 多少题的答案里出现了读数数字；
- 其中被图注/正文佐证的数量，与未佐证（护栏应触发）的数量；
- figure_trap 题逐题画像。

用法：cd api && python scripts/eval_readout_guard.py --eval <归档 eval_gold.json> \
    --db <data-real/scholar.db> --out <输出 json>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]


def _category_of(goldset: Path) -> dict[str, str]:
    """题面 → 检索类别（goldset_core.json 的 questions[].category）。"""
    data = json.loads(goldset.read_text(encoding="utf-8"))
    return {str(q.get("question")): str(q.get("category"))
            for q in (data.get("questions") or []) if q.get("question")}


def main() -> int:
    ap = argparse.ArgumentParser(description="S7：读数护栏离线重放")
    ap.add_argument("--eval", required=True)
    ap.add_argument("--db", required=True)
    ap.add_argument("--goldset", default=str(ROOT / "api" / "scripts" / "goldset_core.json"))
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    from app.rag.verify import _NUM_RE, _READOUT_MARK, figure_readout_guard

    data = json.loads(Path(args.eval).read_text(encoding="utf-8"))
    con = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    cat_of = _category_of(Path(args.goldset))
    rows: list[dict] = []
    n_fig = n_readout_cited = n_answer_uses_readout = n_corroborated = n_suspicious = 0
    n_guard = 0
    try:
        for q in data.get("per_question") or []:
            cat = cat_of.get(str(q.get("question")), "")
            if cat not in ("figure", "figure_trap"):
                continue
            n_fig += 1
            eid_map: dict[int, dict] = {}
            for k, v in (q.get("anchors") or {}).items():
                cid = str(v.get("chunk_id") or "")
                row = con.execute("SELECT text, page FROM chunks WHERE id = ?", (cid,)).fetchone()
                if row:
                    eid_map[int(str(k)[1:])] = {"text": row[0], "page": row[1] or 0}
            readout_nums: set[str] = set()
            corpus_nums: set[str] = set()
            for h in eid_map.values():
                text = str(h.get("text") or "")
                idx = text.find(_READOUT_MARK)
                if idx < 0:
                    corpus_nums |= set(_NUM_RE.findall(text.replace(",", "")))
                    continue
                head, readout = text[:idx], text[idx + len(_READOUT_MARK):]
                corpus_nums |= set(_NUM_RE.findall(head.replace(",", "")))
                readout_nums |= set(_NUM_RE.findall(readout.replace(",", "")))
            answer_nums = set(_NUM_RE.findall(str(q.get("answer") or "").replace(",", "")))
            used = answer_nums & readout_nums
            suspicious = used - corpus_nums
            if readout_nums:
                n_readout_cited += 1
            if used:
                n_answer_uses_readout += 1
                n_corroborated += 1 if used - suspicious else 0
            n_suspicious += 1 if suspicious else 0
            claims = [dict(c) for c in (q.get("claims") or [])]
            _, guards = figure_readout_guard(str(q.get("answer") or ""), claims, eid_map)
            fired = any(str(g).startswith("readout_guardrail") for g in guards)
            n_guard += int(fired)
            rows.append({
                "question": str(q.get("question"))[:70], "category": cat,
                "mode": q.get("mode"),
                "n_cited": len(eid_map),
                "cites_readout_chunk": bool(readout_nums),
                "n_readout_nums": len(readout_nums),
                "readout_nums_in_answer": sorted(used)[:12],
                "uncorroborated": sorted(suspicious)[:12],
                "guard_fired": fired,
                "archived_guardrail": [g for g in (q.get("guardrails") or [])
                                       if str(g).startswith("readout_guardrail")],
                "answer_head": str(q.get("answer") or "")[:160],
            })
    finally:
        con.close()
    report = {
        "eval": str(args.eval),
        "n_figure_questions": n_fig,
        "n_citing_readout_chunks": n_readout_cited,
        "n_answers_using_readout_numbers": n_answer_uses_readout,
        "n_all_readout_numbers_corroborated": n_corroborated,
        "n_with_uncorroborated_readout_numbers": n_suspicious,
        "n_guard_fired_replay": n_guard,
        "reading": (
            "n_with_uncorroborated_readout_numbers 为 0 → 护栏无事可做（答案没有用未佐证读数），"
            "不能据此声称护栏有效；大于 0 而 n_guard_fired_replay 为 0 → 护栏漏报。"
            "护栏「未佐证」的判定偏宽：数字串在任一被引块里出现即算佐证，不看单位与语境。"),
        "rows": rows,
    }
    dest = Path(args.out) if args.out else Path.cwd() / "s7_readout_guard.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"figure/figure_trap 题 {n_fig} · 引用了带读数图块 {n_readout_cited} · "
          f"答案用到读数数字 {n_answer_uses_readout}（全部被佐证 {n_corroborated}）· "
          f"含未佐证读数 {n_suspicious} · 重放触发 {n_guard}")
    for r in rows:
        if r["category"] == "figure_trap":
            print(f"  [trap] {r['question'][:46]} | 读数数字 {r['n_readout_nums']} | "
                  f"答案用到 {len(r['readout_nums_in_answer'])} | 未佐证 {len(r['uncorroborated'])}")
    print(f"已写出 {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
