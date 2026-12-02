#!/usr/bin/env python
"""评测基线冻结（深挖工程 0.7）：把一次 full 评测的指标与门禁冻为 baseline.json。

产出 docs/acceptance/eval-baseline/baseline.json：提交号、日期、全部指标与门禁值——
此后所有阶段的「不回退」都相对它（eval-spec.md 门禁 v2 的基线−margin 规则）。
基线本身触碰安全线时不调阈值：记入 eval-spec.md「已知缺口」，由人定夺。

用法：cd api && uv run python scripts/freeze_baseline.py --eval ../docs/acceptance/<run>/eval_gold.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
DEST = ROOT / "docs" / "acceptance" / "eval-baseline" / "baseline.json"


def _git(*args: str) -> str:
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def main() -> int:
    ap = argparse.ArgumentParser(description="评测基线冻结")
    ap.add_argument("--eval", required=True, help="eval_gold.json 路径")
    args = ap.parse_args()
    data = json.loads(Path(args.eval).read_text(encoding="utf-8"))
    core = (data.get("core_retrieval") or {}).get("overall", {})
    gen = data.get("generative") or {}
    cmp_ = data.get("compare") or {}
    core_ans = data.get("core_answer") or {}
    baseline = {
        "frozen_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "date": time.strftime("%Y-%m-%d"),
        "commit": _git("rev-parse", "--short", "HEAD"),
        "branch": _git("branch", "--show-current"),
        "source_eval": str(Path(args.eval)),
        "profile": data.get("profile", ""),
        "goldset_note": "核心题库为阶段 0 冻结时的 69 题版；figure/formula/figure_trap "
                        "三类为阶段 3 增补，其相对基线在阶段 3 收尾另存（eval-spec 注明）",
        "metrics": {
            # 旧口径（legacy EN/ZH）
            "recall_at5": data.get("recall_at5"),
            "strict_recall_at5": data.get("strict_recall_at5"),
            "zh_top8_hit": data.get("zh_top8_hit"),
            # 核心题库（全类别）
            "core_recall_at5": core.get("recall_at5"),
            "core_strict_recall_at5": core.get("strict_recall_at5"),
            "core_mrr_at5": core.get("mrr_at5"),
            "core_per_category": (data.get("core_retrieval") or {}).get("per_category"),
            # 机械校验
            "supported_ratio": gen.get("supported_ratio"),
            "hallucination_rate": gen.get("hallucination_rate"),
            "anchor_precision": gen.get("anchor_precision"),
            "anchor_claims": gen.get("anchor_claims"),
            "gen_quote_unverified": gen.get("quote_unverified_rate"),
            "rubric8_pass_rate": (data.get("rubric") or {}).get("pass_rate"),
            "compare_gold_cell_acc": cmp_.get("gold_cell_acc"),
            "compare_cell_quote": cmp_.get("cell_quote_provenance"),
            "compare_missing_honest": cmp_.get("missing_honest"),
            "compare_unsupported": cmp_.get("unsupported_ratio"),
            # 判卷（未校准，列示）
            "correct_judged": core_ans.get("correct_judged"),
            "judge_failed_rate": core_ans.get("judge_failed_rate"),
        },
        "gates": data.get("gates") or {},
        "temporal": {k: (data.get("temporal") or {}).get(k) for k in
                     ("window_pipeline_acc", "negative_no_window", "in_window_evidence_ratio")},
        "dev_qa_logs": data.get("dev_qa_logs"),
        "archive_check": data.get("archive_check"),
    }
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    failed = [k for k, v in baseline["gates"].items() if not v]
    print(f"已冻结 {DEST}")
    print(f"commit={baseline['commit']} · gates {len(baseline['gates']) - len(failed)}"
          f"/{len(baseline['gates'])}" + (f" · 未过 {failed}" if failed else ""))
    if failed:
        print("注意：基线有未过门禁——按 0.7 规则不调阈值，记入 eval-spec.md 已知缺口，由人定夺。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
