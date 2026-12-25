#!/usr/bin/env python
"""G3a（修复一轮）：V9 译文保真检查（check_fidelity）在块级金标上的命中情况。

金标：scripts/goldset_translation_block.json（build_goldset_vfix.py translation_block 生成；
50 对「英文原文 / 中译」，三个事实标签——数值是否保留、专名是否保留、否定是否保留——
由两名模型标注员独立标注，非人工）。

被测：check_fidelity(src, dst) 的警告码。事实 → 警告码的对应：
- numbers_preserved 为 false ⇔ number_missing / number_extra
- entities_preserved 为 false ⇔ entity_missing
- negation_preserved 为 false ⇔ negation_drop / negation_extra
正类 = 「该事实被破坏」（即金标 false）。每个事实报混淆矩阵与 P/R，并和「恒判保留」的
基线准确率对比——金标里被破坏的样本很少时，准确率没有意义，要看召回。

扰动集（goldset 里的 perturbed，标签由构造方式给定，不是模型标注）：在干净译文上做确定性
扰动——删数字 / 改数字 / 删否定 / 换掉专名（目标事实应为 false，看检出率），以及中文数字、
百分数变小数、小时换天（等价写法，目标事实应为 true，看误报率）。

用法：cd api && python scripts/eval_translation_block.py \
    --goldset scripts/goldset_translation_block.json \
    --out ../docs/acceptance/vfix-round1-20261225/g3a_translation_block/eval_translation_block.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
FACTS = {
    "numbers_preserved": {"number_missing", "number_extra"},
    "entities_preserved": {"entity_missing"},
    "negation_preserved": {"negation_drop", "negation_extra"},
}


def main() -> int:
    ap = argparse.ArgumentParser(description="G3a：译文保真检查 vs 块级金标")
    ap.add_argument("--goldset", default=str(ROOT / "api" / "scripts" / "goldset_translation_block.json"))
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    from app.translate import check_fidelity

    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    items = gold.get("items") or []
    codes_of: dict[str, set[str]] = {}
    fidelity_ok: dict[str, bool] = {}
    for it in items:
        out = check_fidelity(it["src"], it["dst"])
        codes_of[it["id"]] = {str(w.get("code")) for w in out.get("warnings") or []}
        fidelity_ok[it["id"]] = bool(out.get("fidelity_ok"))
    per_fact: dict[str, dict] = {}
    rows = []
    for it in items:
        row = {"id": it["id"], "paper_id": it["paper_id"], "codes": sorted(codes_of[it["id"]])}
        for fact, codes in FACTS.items():
            row[f"pred_{fact}"] = not (codes & codes_of[it["id"]])
        row["fidelity_ok"] = fidelity_ok[it["id"]]
        row["any_violation"] = any(it[f] is False for f in FACTS)
        rows.append(row)
    for fact, codes in FACTS.items():
        # 正类 = 事实被破坏（金标 false）
        tp = sum(1 for it in items if it[fact] is False and codes & codes_of[it["id"]])
        fp = sum(1 for it in items if it[fact] is True and codes & codes_of[it["id"]])
        fn = sum(1 for it in items if it[fact] is False and not codes & codes_of[it["id"]])
        tn = sum(1 for it in items if it[fact] is True and not codes & codes_of[it["id"]])
        n_pos = tp + fn
        p = tp / (tp + fp) if tp + fp else None
        r = tp / (tp + fn) if tp + fn else None
        f1 = 2 * p * r / (p + r) if p is not None and r is not None and p + r else None
        per_fact[fact] = {
            "codes": sorted(codes), "n_violated_in_gold": n_pos, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": round(p, 3) if p is not None else None,
            "recall": round(r, 3) if r is not None else None,
            "f1": round(f1, 3) if f1 is not None else None,
            "acc": round((tp + tn) / len(items), 3) if items else None,
            "baseline_always_preserved_acc": round((tn + fp) / len(items), 3) if items else None,
            "false_alarms": [{"id": it["id"], "note": (it.get("labels_b") or {}).get("note")}
                             for it in items if it[fact] is True and codes & codes_of[it["id"]]],
            "missed": [{"id": it["id"], "note": (it.get("labels_b") or {}).get("note")}
                       for it in items if it[fact] is False and not codes & codes_of[it["id"]]],
        }
    # 块级：fidelity_ok（无 high 级警告）对「任一事实被破坏」
    tp = sum(1 for r in rows if r["any_violation"] and not r["fidelity_ok"])
    fp = sum(1 for r in rows if not r["any_violation"] and not r["fidelity_ok"])
    fn = sum(1 for r in rows if r["any_violation"] and r["fidelity_ok"])
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    # 扰动集：标签由构造方式给定。expected=false 的四种看检出率，expected=true 的三种（等价写法）看误报率
    pert: dict[str, dict] = {}
    for m in gold.get("perturbed") or []:
        codes = {str(w.get("code")) for w in check_fidelity(m["src"], m["dst"]).get("warnings") or []}
        flagged = bool(codes & FACTS[m["fact"]])
        d = pert.setdefault(m["perturbation"], {"fact": m["fact"], "expected": m["expected"], "n": 0,
                                                "flagged": 0, "codes": {}, "examples": []})
        d["n"] += 1
        d["flagged"] += int(flagged)
        if flagged:
            for c in sorted(codes & FACTS[m["fact"]]):
                d["codes"][c] = d["codes"].get(c, 0) + 1
        elif len(d["examples"]) < 3:
            d["examples"].append({"id": m["id"], "detail": m.get("detail"), "dst_head": m["dst"][:120]})
    for d in pert.values():
        rate = d["flagged"] / d["n"] if d["n"] else None
        d["detection_rate" if d["expected"] is False else "false_alarm_rate"] = round(rate, 3) if rate is not None else None
    report = {
        "goldset": str(args.goldset), "label_source": gold.get("label_source"),
        "annotator_agreement": gold.get("annotator_agreement"), "n": len(items),
        "per_fact": per_fact, "perturbed": pert,
        "block_level": {
            "definition": "fidelity_ok=false（有 high 级警告）对「金标里至少一个事实被破坏」",
            "n_violated_blocks_in_gold": sum(1 for r in rows if r["any_violation"]), "tp": tp, "fp": fp, "fn": fn,
            "precision": round(p, 3) if p is not None else None,
            "recall": round(r, 3) if r is not None else None,
            "f1": round(2 * p * r / (p + r), 3) if p is not None and r is not None and p + r else None,
        },
        "reading": ("数值比对是数字串多重集：million 译成「百万」、中文数字写法都会报 number_missing——"
                    "这是误报的主因，也是误报「方向保守」的来源。专名比对是全大写缩写/驼峰名的集合差，"
                    "译成通用中文名会报缺失。金标里的被破坏样本很少，召回的样本量小，结论要谨慎。"),
        "rows": rows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for fact, v in per_fact.items():
        print(f"{fact}: 金标被破坏 {v['n_violated_in_gold']} · P {v['precision']} · R {v['recall']} · "
              f"F1 {v['f1']} · 误报 {v['fp']} · 漏报 {v['fn']}（恒判保留 acc {v['baseline_always_preserved_acc']}）")
    b = report["block_level"]
    print(f"块级 fidelity_ok: 被破坏块 {b['n_violated_blocks_in_gold']} · P {b['precision']} · R {b['recall']}"
          f" · F1 {b['f1']}")
    for name, d in pert.items():
        key = "detection_rate" if d["expected"] is False else "false_alarm_rate"
        print(f"扰动 {name}（目标事实 {d['fact']}，应为 {'破坏' if d['expected'] is False else '保留'}）: "
              f"n {d['n']} · 触发 {d['flagged']} → {key} {d[key]} · 警告码 {d['codes']}")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
