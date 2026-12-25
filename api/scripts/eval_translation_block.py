#!/usr/bin/env python
"""G3a（修复一轮 / 二轮）：V9 译文保真检查（check_fidelity）在块级金标上的命中情况，修复前后对照。

金标：scripts/goldset_translation_block.json（build_goldset_vfix.py translation_block 生成；
50 对「英文原文 / 中译」，三个事实标签——数值是否保留、专名是否保留、否定是否保留——
由两名模型标注员独立标注，非人工）。

被测：check_fidelity(src, dst) 的警告码。事实 → 警告码的对应：
- numbers_preserved 为 false ⇔ number_missing / number_extra
- entities_preserved 为 false ⇔ entity_missing
- negation_preserved 为 false ⇔ negation_drop / negation_extra
正类 = 「该事实被破坏」（即金标 false）。每个事实报混淆矩阵与 P/R，并和「恒判保留」的
基线准确率对比——金标里被破坏的样本很少时，准确率没有意义，要看召回。

- 修后 = 当前代码的 check_fidelity。
- 修前基线 = 从 git 历史取某一段 check_fidelity，在**同一批样本**上跑：
  --baseline-ref（默认 F3 之前的 0f7b589b^）→ 报告里的 before_F3；
  --round1-ref（默认修复一轮收尾的 cdbdad23）→ 报告里的 round1。
  前后差异只来自检查本身。

扰动集（goldset 里的 perturbed，标签由构造方式给定，不是模型标注）：在干净译文上做确定性
扰动——删数字 / 改数字 / 删否定 / 换掉专名（目标事实应为 false，看检出率），以及中文数字、
百分数变小数、小时换天（等价写法，目标事实应为 true，看误报率）。

扰动集的三个口径（修复二轮起）：
- flagged：该事实的警告码触发（与一轮相同的口径）；
- flagged_any：任意警告码触发（引用键里的数字被删 / 被改，报的是 citation_count）；
- 真丢失子集：删的是引用标记里的数字（引用序号 / 年份键）不算真丢——那属于引用问题，另有
  citation_count；专名被换掉后译文别处还在（部分丢失）不算真丢。只在这个子集上算检出率。

用法：cd api && python scripts/eval_translation_block.py \
    --goldset scripts/goldset_translation_block.json \
    --out ../docs/acceptance/vfix-round1-20261225/g3a_translation_block/eval_translation_block.json
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
FACTS = {
    "numbers_preserved": {"number_missing", "number_extra"},
    "entities_preserved": {"entity_missing"},
    "negation_preserved": {"negation_drop", "negation_extra"},
}
# 引用标记（方括号 / 回填后的 ⟦⟧，内容 ≤ 24 字符，与 check_fidelity 的上限一致）
_CITE_SPAN = re.compile(r"\[[^\[\]]{0,24}\]|⟦[^⟧]{0,24}⟧")
_LATEX_JUNK = re.compile(r"\\[A-Za-z]+|[{}^+]")


def _outside_cites(text: str) -> str:
    """去掉引用标记后的文本：先清 LaTeX 残骸、压空白（残骸会把引用键拉长到上限之外）。"""
    return _CITE_SPAN.sub(" ", re.sub(r"\s+", " ", _LATEX_JUNK.sub("", text)))


def _load_check(ref: str):
    """从 git 历史取某一段 check_fidelity：只要 _NUM … check_fidelity 这一段（纯规则，依赖只有 re / Counter / itertools）。"""
    try:
        src = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:api/app/translate.py"],
                             capture_output=True, check=True).stdout.decode("utf-8")
        start = src.index("_NUM = re.compile(")
        end = src.index("\ndef align_sentences(")
        ns = {"re": re, "Counter": Counter, "itertools": itertools}
        exec(compile(src[start:end], f"<{ref}:translate.py check_fidelity>", "exec"), ns)  # noqa: S102
        return ns["check_fidelity"]
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError) as e:
        print(f"[warn] 基线 {ref} 装载失败，跳过修前对照：{type(e).__name__}: {str(e)[:120]}", file=sys.stderr)
        return None


def _rate(num: int, den: int):
    return round(num / den, 3) if den else None


def _true_loss(m: dict, base_dst: str) -> bool:
    """扰动是否造成「集合意义上」的真丢失：删的是引用标记里的数字不算；专名被换掉后译文别处还在
    （部分丢失）不算；删否定一律算。"""
    kind = str(m.get("perturbation") or "")
    detail = str(m.get("detail") or "")
    if kind == "negation_drop":
        return True
    if kind == "entity_drop":
        return detail.split(" → ")[0].lower() not in m["dst"].lower()
    tok = re.search(r"删除 (\S+)|(\S+) → (\S+)", detail)
    t = (tok.group(1) or tok.group(2)) if tok else ""
    if not t:
        return True
    pat = re.compile(rf"(?<![0-9A-Za-z.]){re.escape(t)}(?![0-9]|\.\d)")
    return len(pat.findall(_outside_cites(base_dst))) > len(pat.findall(_outside_cites(m["dst"])))


def _score(check, items: list[dict], perturbed: list[dict]) -> dict:
    """对一个 check_fidelity 实现打分：自然集逐事实混淆矩阵 + 块级 fidelity_ok + 扰动集检出/误报。"""
    codes_of: dict[str, set[str]] = {}
    ok_of: dict[str, bool] = {}
    for it in items:
        out = check(it["src"], it["dst"])
        codes_of[it["id"]] = {str(w.get("code")) for w in out.get("warnings") or []}
        ok_of[it["id"]] = bool(out.get("fidelity_ok"))
    per_fact: dict[str, dict] = {}
    for fact, codes in FACTS.items():
        # 正类 = 事实被破坏（金标 false）
        hit = {it["id"]: bool(codes & codes_of[it["id"]]) for it in items}
        tp = sum(1 for it in items if it[fact] is False and hit[it["id"]])
        fp = sum(1 for it in items if it[fact] is True and hit[it["id"]])
        fn = sum(1 for it in items if it[fact] is False and not hit[it["id"]])
        tn = sum(1 for it in items if it[fact] is True and not hit[it["id"]])
        p, r = _rate(tp, tp + fp), _rate(tp, tp + fn)
        f1 = (round(2 * p * r / (p + r), 3) if p is not None and r is not None and p + r else None)
        per_fact[fact] = {
            "codes": sorted(codes), "n_violated_in_gold": tp + fn, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": p, "recall": r, "f1": f1,
            "acc": _rate(tp + tn, len(items)),
            "baseline_always_preserved_acc": _rate(tn + fp, len(items)),
            "false_alarms": [{"id": it["id"], "note": (it.get("labels_b") or {}).get("note")}
                             for it in items if it[fact] is True and hit[it["id"]]],
            "missed": [{"id": it["id"], "note": (it.get("labels_b") or {}).get("note")}
                       for it in items if it[fact] is False and not hit[it["id"]]],
        }
    # 块级：fidelity_ok（无 high 级警告）对「任一事实被破坏」
    broken = {it["id"]: any(it[f] is False for f in FACTS) for it in items}
    tp = sum(1 for it in items if broken[it["id"]] and not ok_of[it["id"]])
    fp = sum(1 for it in items if not broken[it["id"]] and not ok_of[it["id"]])
    fn = sum(1 for it in items if broken[it["id"]] and ok_of[it["id"]])
    p, r = _rate(tp, tp + fp), _rate(tp, tp + fn)
    block_level = {
        "definition": "fidelity_ok=false（有 high 级警告）对「金标里至少一个事实被破坏」",
        "n_violated_blocks_in_gold": sum(broken.values()), "n_clean_blocks": len(items) - sum(broken.values()),
        "tp": tp, "fp": fp, "fn": fn,
        "precision": p, "recall": r,
        "f1": (round(2 * p * r / (p + r), 3) if p is not None and r is not None and p + r else None),
    }
    # 扰动集：标签由构造方式给定。expected=false 的四种看检出率，expected=true 的三种（等价写法）看误报率
    by_id = {it["id"]: it for it in items}
    pert: dict[str, dict] = {}
    for m in perturbed:
        codes = {str(w.get("code")) for w in check(m["src"], m["dst"]).get("warnings") or []}
        flagged = bool(codes & FACTS[m["fact"]])
        d = pert.setdefault(m["perturbation"], {
            "fact": m["fact"], "expected": m["expected"], "n": 0, "flagged": 0, "flagged_any": 0,
            "true_loss_n": 0, "true_loss_flagged": 0, "codes": {}, "other_codes": {}, "examples": [],
            "true_loss_missed": []})
        d["n"] += 1
        d["flagged"] += int(flagged)
        d["flagged_any"] += int(bool(codes))
        if flagged:
            for c in sorted(codes & FACTS[m["fact"]]):
                d["codes"][c] = d["codes"].get(c, 0) + 1
        for c in sorted(codes - FACTS[m["fact"]]):
            d["other_codes"][c] = d["other_codes"].get(c, 0) + 1
        if m["expected"] is False and _true_loss(m, by_id[m["id"][:4]]["dst"]):
            d["true_loss_n"] += 1
            d["true_loss_flagged"] += int(flagged)
            if not flagged and len(d["true_loss_missed"]) < 8:
                d["true_loss_missed"].append({"id": m["id"], "detail": m.get("detail"),
                                              "codes": sorted(codes)})
        elif not flagged and len(d["examples"]) < 3:
            d["examples"].append({"id": m["id"], "detail": m.get("detail"), "dst_head": m["dst"][:120]})
    for d in pert.values():
        rate = _rate(d["flagged"], d["n"])
        d["detection_rate" if d["expected"] is False else "false_alarm_rate"] = rate
        d["any_warning_rate"] = _rate(d["flagged_any"], d["n"])
        d["true_loss_detection_rate"] = _rate(d["true_loss_flagged"], d["true_loss_n"])
    # codes_of / ok_of 是逐条结果，给调用方拼 rows 用；写报告前由调用方 pop 掉
    return {"per_fact": per_fact, "block_level": block_level, "perturbed": pert,
            "codes_of": codes_of, "ok_of": ok_of}


def _print(tag: str, s: dict) -> None:
    for fact, v in s["per_fact"].items():
        print(f"  [{tag}] {fact}: 金标被破坏 {v['n_violated_in_gold']} · P {v['precision']} · R {v['recall']} · "
              f"F1 {v['f1']} · 误报 {v['fp']} · 漏报 {v['fn']}（恒判保留 acc {v['baseline_always_preserved_acc']}）")
    b = s["block_level"]
    print(f"  [{tag}] 块级 fidelity_ok: 被破坏块 {b['n_violated_blocks_in_gold']} / 干净块 {b['n_clean_blocks']} · "
          f"P {b['precision']} · R {b['recall']} · F1 {b['f1']}")
    for name, d in s["perturbed"].items():
        key = "detection_rate" if d["expected"] is False else "false_alarm_rate"
        extra = (f" · 真丢失子集 {d.get('true_loss_flagged')}/{d.get('true_loss_n')}"
                 f"（{_rate(d.get('true_loss_flagged'), d.get('true_loss_n'))}）"
                 if d["expected"] is False else "")
        print(f"  [{tag}] 扰动 {name}（目标事实 {d['fact']}，应为 {'破坏' if d['expected'] is False else '保留'}）: "
              f"n {d['n']} · 触发 {d['flagged']} → {key} {d[key]} · 任一警告 "
              f"{d.get('flagged_any')}{extra} · 警告码 {d['codes']}")


def main() -> int:
    ap = argparse.ArgumentParser(description="G3a：译文保真检查 vs 块级金标（修复前后）")
    ap.add_argument("--goldset", default=str(ROOT / "api" / "scripts" / "goldset_translation_block.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--baseline-ref", default="0f7b589b^",
                    help="F3 之前的 git 版本（取该版本 translate.py 里的 check_fidelity 作基线）")
    ap.add_argument("--round1-ref", default="cdbdad23",
                    help="修复一轮收尾的 git 版本（同一批样本上再跑一遍作一轮对照；空串跳过）")
    args = ap.parse_args()
    from app.translate import check_fidelity

    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    items = gold.get("items") or []
    perturbed = gold.get("perturbed") or []
    after = _score(check_fidelity, items, perturbed)
    rows = []
    for it in items:
        codes = after["codes_of"][it["id"]]
        row = {"id": it["id"], "paper_id": it["paper_id"], "codes": sorted(codes),
               "fidelity_ok": after["ok_of"][it["id"]],
               "any_violation": any(it[f] is False for f in FACTS)}
        for fact, want in FACTS.items():
            row[f"pred_{fact}"] = not (codes & want)
        rows.append(row)
    for key in ("codes_of", "ok_of"):
        after.pop(key)
    report = {
        "goldset": str(args.goldset), "label_source": gold.get("label_source"),
        "annotator_agreement": gold.get("annotator_agreement"), "n": len(items),
        **after,
        "reading": ("数值比对是数字多重集，写法等价（百万 / 中文数字 / 英文数词 / 上下标 / 引用键）不算丢失。"
                    "专名比对是缩写、驼峰名的集合差，整段人名、机构名译成汉字不算。否定比出现性和含否定的句子数。"
                    "自然集里被破坏的块极少（数值 1 块、专名 0、否定 0），自然集上的召回没有统计意义，"
                    "召回看扰动集的「真丢失子集」；扰动集是确定性构造的，覆盖面窄，结论要谨慎。"),
        "rows": rows,
    }
    old = _load_check(args.baseline_ref)
    if old is not None:
        before = _score(old, items, perturbed)
        for key in ("codes_of", "ok_of"):
            before.pop(key)
        report["before_F3"] = before
        report["baseline_ref"] = args.baseline_ref
    if args.round1_ref:
        r1 = _load_check(args.round1_ref)
        if r1 is not None:
            report["round1"] = _score(r1, items, perturbed)
            for key in ("codes_of", "ok_of"):
                report["round1"].pop(key)
            report["round1_ref"] = args.round1_ref
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    _print("修后", after)
    if old is not None:
        _print(f"修前 {args.baseline_ref}", report["before_F3"])
    if "round1" in report:
        _print(f"一轮 {args.round1_ref}", report["round1"])
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
