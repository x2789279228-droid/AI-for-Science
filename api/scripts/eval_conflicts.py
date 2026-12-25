#!/usr/bin/env python
"""G1（修复一轮）：回答内论断冲突规则（rule_relation）在金标上的 P/R/F1，修复前后对照。

金标：scripts/goldset_conflicts.json（build_goldset_vfix.py conflicts 生成）。标签是
**两名模型标注员**（deepseek-v4.1-flash + ZCode 会话内标注）独立标注、不一致处复核的
结果——不是人工真值，label_source 一律「模型标注（非人工）」。

- 修后预测 = rule_relation(text_a, text_b)["relation"] == "contradicts"（当前代码）。
- 修前基线 = 从 git 历史取修复一轮之前的 claims 包（relations + extract 两个文件）装成
  独立模块，在**同一批对**上跑（--baseline-ref，默认 2e210fa8^）。这样前后差异只来自
  规则本身，不混入两次运行答案不同的影响。
- 正例分两档报召回：模板相同（两句除数值外逐字一样）与模板不同（同义改述、语序不同）。
  修复一轮的保守版只在模板相同时判定；修复二轮放宽后模板不同的一档也能报——这一档要单独看。
- 修复二轮的规则是看着这份金标改的：这里的数字不是无偏数字，改述召回在真实回答上没有标注可测。

用法：cd api && python scripts/eval_conflicts.py --goldset scripts/goldset_conflicts.json \
    --out ../docs/acceptance/vfix-round1-20261225/g1_conflicts/eval_conflicts.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = (2 * p * r / (p + r)) if (p is not None and r is not None and p + r) else None
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 3) if p is not None else None,
            "recall": round(r, 3) if r is not None else None,
            "f1": round(f, 3) if f is not None else None}


def _load_baseline(ref: str):
    """从 git 历史装出修复前的 claims 包（只要 extract + relations 两个文件）。"""
    try:
        def show(name: str) -> str:
            return subprocess.run(
                ["git", "-C", str(ROOT), "show", f"{ref}:api/app/rag/claims/{name}.py"],
                capture_output=True, check=True).stdout.decode("utf-8")
        pkg = types.ModuleType("_vfix_old_claims")
        pkg.__path__ = []
        sys.modules["_vfix_old_claims"] = pkg
        for name in ("extract", "relations"):
            mod = types.ModuleType(f"_vfix_old_claims.{name}")
            mod.__package__ = "_vfix_old_claims"
            sys.modules[f"_vfix_old_claims.{name}"] = mod
            exec(compile(show(name), f"<{ref}:{name}.py>", "exec"), mod.__dict__)  # noqa: S102
        return sys.modules["_vfix_old_claims.relations"]
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"[warn] 基线 {ref} 装载失败，跳过修前对照：{type(e).__name__}: {str(e)[:120]}", file=sys.stderr)
        return None


def _evaluate(items: list[dict], rule) -> dict:
    flagged = {it["id"]: (rule(it["text_a"], it["text_b"]) or {}).get("relation") == "contradicts"
               for it in items}
    by_src: dict[str, dict] = {}
    for src in sorted({it.get("source", "") for it in items}):
        sub = [it for it in items if it.get("source", "") == src]
        by_src[src] = _prf(*[sum(1 for it in sub if flagged[it["id"]] and it["is_conflict"]),
                             sum(1 for it in sub if flagged[it["id"]] and not it["is_conflict"]),
                             sum(1 for it in sub if not flagged[it["id"]] and it["is_conflict"])])
    by_tpl: dict[str, dict] = {}
    for tpl_same in (True, False):
        sub = [it for it in items if it["is_conflict"] and bool(it.get("template_identical")) == tpl_same]
        hit = sum(1 for it in sub if flagged[it["id"]])
        by_tpl["template_identical" if tpl_same else "template_different"] = {
            "n_pos": len(sub), "hit": hit, "recall": round(hit / len(sub), 3) if sub else None}
    by_kind: dict[str, dict] = {}
    for kind in sorted({it.get("kind", "") for it in items}):
        sub = [it for it in items if it.get("kind", "") == kind]
        by_kind[kind] = {"n": len(sub), "gold_conflict": sum(1 for it in sub if it["is_conflict"]),
                         "flagged": sum(1 for it in sub if flagged[it["id"]])}
    return {
        "overall": _prf(*[sum(1 for it in items if flagged[it["id"]] and it["is_conflict"]),
                          sum(1 for it in items if flagged[it["id"]] and not it["is_conflict"]),
                          sum(1 for it in items if not flagged[it["id"]] and it["is_conflict"])]),
        "positive_recall_by_template": by_tpl, "by_source": by_src, "by_kind": by_kind,
        "fp": [{"id": it["id"], "kind": it.get("kind"), "text_a": it["text_a"], "text_b": it["text_b"]}
               for it in items if flagged[it["id"]] and not it["is_conflict"]],
        "fn": [{"id": it["id"], "kind": it.get("kind"), "template_identical": it.get("template_identical"),
                "text_a": it["text_a"], "text_b": it["text_b"]}
               for it in items if not flagged[it["id"]] and it["is_conflict"]],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="G1：论断冲突规则在金标上的 P/R（修复前后）")
    ap.add_argument("--goldset", default=str(ROOT / "api" / "scripts" / "goldset_conflicts.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--baseline-ref", default="2e210fa8^",
                    help="修复前的 git 版本（取该版本的 claims/relations.py + extract.py 作基线）")
    args = ap.parse_args()
    from app.rag.claims.relations import _template_and_numbers, rule_relation

    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    items = gold.get("items") or []
    for it in items:
        ta, _ = _template_and_numbers(str(it["text_a"] or ""))
        tb, _ = _template_and_numbers(str(it["text_b"] or ""))
        it["template_identical"] = bool(ta) and ta == tb
    report = {
        "goldset": str(args.goldset), "label_source": gold.get("label_source"),
        "annotator_agreement": gold.get("annotator_agreement"),
        "n": len(items), "n_conflict": sum(1 for it in items if it["is_conflict"]),
        "n_conflict_template_identical": sum(1 for it in items if it["is_conflict"] and it["template_identical"]),
        "after": _evaluate(items, rule_relation),
    }
    old = _load_baseline(args.baseline_ref)
    if old is not None:
        report["before"] = _evaluate(items, old.rule_relation)
        report["baseline_ref"] = args.baseline_ref
    report["reading"] = (
        "精确率看「规则报的对里有多少是真冲突」，召回看「真冲突里有多少被报出来」。before 是修复一轮之前的规则，"
        "after 是当前代码；修复二轮放宽后，模板不同（同义改述、语序不同）的一档也能报，这一档要单独看。"
        "标签来自两名模型标注员，不是人工真值；修复二轮的规则是看着这份金标改的，这里的数字不是无偏数字。")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for tag in ("before", "after"):
        if tag in report:
            o = report[tag]["overall"]
            print(f"[{tag}] P {o['precision']} · R {o['recall']} · F1 {o['f1']} "
                  f"(tp {o['tp']} / fp {o['fp']} / fn {o['fn']}) · "
                  f"正例召回 {report[tag]['positive_recall_by_template']}")
    print(f"金标 {report['n']} 对，冲突 {report['n_conflict']}（模板相同 {report['n_conflict_template_identical']}）"
          f"· 已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
