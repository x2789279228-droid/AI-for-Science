#!/usr/bin/env python
"""V3 充分性评测（离线代理口径）：对已归档全量轮的 per_question 存档重放
assess_sufficiency，对照存档中的行为真值（非新建标注集）。

真值口径（来自管线自身行为，非人工标注——证据等级如实登记）：
- 存档 partial_missing 非空 → 期望 partial（分级作答实际发生的面缺失）；
- mode ∈ {refusal, none} → 期望 insufficient（整体无据拒答）；
- 其余（generative 且无缺失面）→ 期望 sufficient。
指标：verdict 准确率（acc ≥0.80 验收线）/ 假「不充分」率（sufficient 判成
insufficient，≤0.10）/ 缺失面召回（存档 missing 面在报告 missing 中的占比 ≥0.85）。

冲突检测：对存档 784 claims 跑 detect_conflicts，报告命中数与样例（规则口径
无误报真值对照——改述不误报由单测钉住，真实 P/R 待 20 对冲突金标轮，如实登记）。

用法：cd api && python scripts/eval_sufficiency.py \
        --eval ../docs/acceptance/perf-20261223_full/eval_gold.json \
        [--out ../docs/acceptance/v3-sufficiency-20261224]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]


def expected_verdict(t: dict) -> str | None:
    """存档行为真值：partial_missing→partial；拒答→insufficient；其余→sufficient。"""
    if t.get("partial_missing"):
        return "partial"
    if (t.get("mode") or "") in ("refusal", "none"):
        return "insufficient"
    if (t.get("mode") or "") == "generative":
        return "sufficient"
    return None   # compare/graph/replay 等无充分性口径，不入评测


def main() -> int:
    ap = argparse.ArgumentParser(description="V3 充分性评测（离线代理口径）")
    ap.add_argument("--eval", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    eval_path = (Path(args.eval) if args.eval else
                 max(ROOT.glob("docs/acceptance/*/eval_gold.json"),
                     key=lambda p: p.stat().st_mtime))
    data = json.loads(eval_path.read_text(encoding="utf-8"))
    out_dir = Path(args.out) if args.out else eval_path.parent

    from app.rag.sufficiency import assess_sufficiency, detect_conflicts

    rows: list[dict] = []
    n_expected = n_missing_hit = n_false_insufficient = n_sufficient_truth = 0
    for t in data.get("per_question") or []:
        want = expected_verdict(t)
        if want is None:
            continue
        rep = assess_sufficiency(
            t.get("question") or "", _aspects_of(t), t.get("retrieval_hits") or [],
            t.get("claims") or [])
        rows.append({"question": (t.get("question") or "")[:60], "want": want,
                     "got": rep["verdict"], "missing": rep["missing"]})
        n_expected += 1
        if rep["verdict"] == want:
            continue
        if want == "sufficient" and rep["verdict"] == "insufficient":
            n_false_insufficient += 1
    acc = sum(1 for r in rows if r["want"] == r["got"]) / len(rows) if rows else None
    false_insuff_rate = (n_false_insufficient /
                         max(1, sum(1 for r in rows if r["want"] == "sufficient")))
    # 缺失面召回：真值 partial 的行，报告 missing 与存档 partial_missing 的交集占比
    for t in (data.get("per_question") or []):
        if not t.get("partial_missing"):
            continue
        n_expected += 0
        archived = [m for m in t["partial_missing"] if m]
        if not archived:
            continue
        rep = assess_sufficiency(t.get("question") or "", archived,
                                 t.get("retrieval_hits") or [], t.get("claims") or [])
        hit = sum(1 for m in archived if m in rep["missing"])
        n_missing_hit += hit
        n_sufficient_truth += len(archived)
    missing_recall = (round(n_missing_hit / n_sufficient_truth, 3)
                      if n_sufficient_truth else None)
    n_conflicts = sum(len(detect_conflicts(t.get("claims") or []))
                      for t in (data.get("per_question") or []))
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "eval": str(eval_path),
        "evidence_level": ("离线代理口径：真值来自管线自身行为存档（partial_missing/"
                           "refusal），非人工标注金标——方案 30 题充分性金标轮待做，如实登记"),
        "n": len(rows),
        "verdict_accuracy": round(acc, 3) if acc is not None else None,
        "acc_line": 0.80,
        "acc_pass": bool(acc is not None and acc >= 0.80),
        "false_insufficient_rate": round(false_insuff_rate, 3),
        "false_line": 0.10,
        "missing_recall": missing_recall,
        "missing_recall_line": 0.85,
        "n_conflicts_rule_hits": n_conflicts,
        "verdict_dist": dict(Counter(r["got"] for r in rows)),
        "known_gaps": [
            ("方案验收「20 对冲突金标 P/R≥0.80/0.75」「改述/版本差异误报≤1」需专门冲突金标集——"
             "当前冲突检测为确定性规则（复用 V2 rule_relation），改述不误报由单测钉住，"
             "真实 P/R 未测，如实登记。"),
            "LLM 语义冲突档未启用（source=rule）；版本差异/实验条件区分需 claim 级版本元数据。",
        ],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / "eval_sufficiency.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"n={len(rows)} · verdict acc={report['verdict_accuracy']} (线 0.80: "
          f"{report['acc_pass']}) · 假不充分={report['false_insufficient_rate']} "
          f"(线 0.10) · 缺失面召回={missing_recall} (线 0.85) · 规则冲突命中 {n_conflicts}")
    print(f"已写出 {dest}")
    return 0


def _aspects_of(t: dict) -> list[str]:
    """存档 per_question 无 aspects 字段——从检索命中块的 aspects 标签重建。"""
    seen: list[str] = []
    for h in t.get("retrieval_hits") or []:
        for a in (h.get("aspects") or [h.get("aspect")]):
            if a and a not in seen:
                seen.append(a)
    return seen


if __name__ == "__main__":
    sys.exit(main())
