#!/usr/bin/env python
"""G3b（修复一轮）：V9 句级对齐（align_sentences：标点切分 + 顺序贪心）在金标上的准确率。

金标：scripts/goldset_translation_align.json（build_goldset_vfix.py alignment 生成）。参考切分
是**本文件**的 split_src / split_dst（与被测实现的切分无关——实现怎么切本身就是被测的
一部分）；参考映射（英文句 → 中文句列表）由 deepseek-v4.1-flash 按含义给出，抽样块经
ZCode 会话内复核。模型标注，非人工。

评测办法：把实现的每对 (src 片段, dst 片段) 按字符位置映射到参考句单元上，得到预测的
单元对集合，与参考映射的单元对集合比。
- 分段一致率：实现的句数 == 参考句数（分别看英文、中文）；
- 对齐 P/R/F1：全部块汇总的微平均；
- 纯对齐（只看分段完全一致的块）：排除切分差异，看顺序贪心本身对不对；
- 置信度是否有信息量：confidence ≥0.5 与 <0.5 两档里预测对的比例。

用法：cd api && python scripts/eval_translation_align.py \
    --goldset scripts/goldset_translation_align.json \
    --out ../docs/acceptance/vfix-round1-20261225/g3b_translation_align/eval_translation_align.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
_MASK = [
    (re.compile(r"\b(?:e\.g|i\.e|et al|Fig|Figs|Tab|vs|cf|Eq|Eqs|Sec|Ref|Nos|No|ca|w\.r\.t|resp|approx)\.",
                re.IGNORECASE), lambda m: m.group(0)[:-1] + "§"),
    (re.compile(r"\b([A-Z])\.\s(?=[A-Z][a-z])"), lambda m: m.group(1) + "§ "),
]
_SRC_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'\[])")
_DST_SPLIT = re.compile(r"(?<=[。！？])")


def split_src(text: str) -> list[tuple[int, int]]:
    """英文参考切分 → [(start, end)]。先遮蔽常见缩写（等长替换，偏移不变）避免误切。"""
    masked = text
    for rx, rep in _MASK:
        masked = rx.sub(rep, masked)
    out, pos = [], 0
    for m in _SRC_SPLIT.finditer(masked):
        if masked[pos:m.start()].strip():
            out.append((pos, m.start()))
        pos = m.end()
    if masked[pos:].strip():
        out.append((pos, len(text)))
    return out


def split_dst(text: str) -> list[tuple[int, int]]:
    """中文参考切分 → [(start, end)]。"""
    out, pos = [], 0
    for m in _DST_SPLIT.finditer(text):
        out.append((pos, m.end()))
        pos = m.end()
    if text[pos:].strip():
        out.append((pos, len(text)))
    return out


def _units_of(part: str, text: str, spans: list[tuple[int, int]], pos: int) -> tuple[list[int], int]:
    """把实现的一个片段定位回原文（顺序查找），返回它覆盖的参考句单元序号。"""
    at = text.find(part, pos)
    if at < 0:
        return [], pos
    end = at + len(part)
    hit = [i for i, (s, e) in enumerate(spans) if at < e and end > s]
    return hit, end


def main() -> int:
    ap = argparse.ArgumentParser(description="G3b：句级对齐 vs 金标")
    ap.add_argument("--goldset", default=str(ROOT / "api" / "scripts" / "goldset_translation_align.json"))
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    from app.translate import align_sentences

    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    items = gold.get("items") or []
    n = len(items)
    tp = fp = fn = 0
    tpp = fpp = fnp = 0                      # 纯对齐（分段一致的块）
    n_seg_src = n_seg_dst = n_seg_both = n_exact = 0
    conf_hi = [0, 0]                         # [对, 错]
    conf_lo = [0, 0]
    rows = []
    for it in items:
        src, dst = it["src"], it["dst"]
        s_spans, d_spans = split_src(src), split_dst(dst)
        seg_note = {"n_src_ref": len(s_spans), "n_dst_ref": len(d_spans)}
        ref = {(int(s) - 1, d - 1) for s, ds in it["mapping"].items() for d in (ds or [])}
        out = align_sentences(src, dst)
        seg_src = out["n_src"] == len(s_spans)
        seg_dst = out["n_dst"] == len(d_spans)
        n_seg_src += int(seg_src)
        n_seg_dst += int(seg_dst)
        both = seg_src and seg_dst
        n_seg_both += int(both)
        pred: set[tuple[int, int]] = set()
        pos_s = pos_d = 0
        for p in out.get("pairs") or []:
            su, pos_s = _units_of(str(p.get("src") or ""), src, s_spans, pos_s)
            du, pos_d = _units_of(str(p.get("dst") or ""), dst, d_spans, pos_d)
            pred |= {(a, b) for a in su for b in du}
            if len(su) == 1 and len(du) == 1:
                bucket = conf_hi if (p.get("confidence") or 0) >= 0.5 else conf_lo
                bucket[0 if (su[0], du[0]) in ref else 1] += 1
        hit = pred & ref
        tp += len(hit)
        fp += len(pred - ref)
        fn += len(ref - pred)
        exact = pred == ref
        n_exact += int(exact)
        if both:
            tpp += len(hit)
            fpp += len(pred - ref)
            fnp += len(ref - pred)

        def prf(a: int, b: int, c: int) -> dict:
            p = a / (a + b) if a + b else None
            r = a / (a + c) if a + c else None
            f = 2 * p * r / (p + r) if p is not None and r is not None and p + r else None
            return {"precision": round(p, 3) if p is not None else None,
                    "recall": round(r, 3) if r is not None else None,
                    "f1": round(f, 3) if f is not None else None}
        rows.append({"id": it["id"], **seg_note, "n_src_impl": out["n_src"], "n_dst_impl": out["n_dst"],
                     "segmentation_identical": both, "exact": exact,
                     "n_ref_pairs": len(ref), "n_pred_pairs": len(pred), "n_hit": len(hit),
                     "unmatched_src": out.get("unmatched_src"), "unmatched_dst": out.get("unmatched_dst"),
                     "ref_mapping": it["mapping"]})
    report = {
        "goldset": str(args.goldset), "label_source": gold.get("label_source"),
        "annotator_agreement": gold.get("annotator_agreement"), "n_blocks": n,
        "segmentation_identical_rate": {"src": round(n_seg_src / n, 3) if n else None,
                                        "dst": round(n_seg_dst / n, 3) if n else None,
                                        "both": round(n_seg_both / n, 3) if n else None,
                                        "n_both": n_seg_both},
        "block_exact_rate": round(n_exact / n, 3) if n else None,
        "alignment_micro": prf(tp, fp, fn) | {"tp": tp, "fp": fp, "fn": fn},
        "alignment_micro_on_segmentation_identical_blocks": prf(tpp, fpp, fnp) | {"tp": tpp, "fp": fpp, "fn": fnp},
        "confidence_informativeness": {
            "ge_0.5": {"n": sum(conf_hi), "correct_rate": round(conf_hi[0] / sum(conf_hi), 3) if sum(conf_hi) else None},
            "lt_0.5": {"n": sum(conf_lo), "correct_rate": round(conf_lo[0] / sum(conf_lo), 3) if sum(conf_lo) else None},
        },
        "reading": ("顺序贪心假设译文句序与原文一致、句数相近；一句拆成两句、两句并成一句、或译文调整语序时"
                    "会整段错位。confidence 只由长度比和句数差算出，不反映语义是否对应。"
                    "参考映射是模型标注，不是人工真值。"),
        "rows": rows,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"块 {n} · 分段一致（英/中/两者）{report['segmentation_identical_rate']['src']}/"
          f"{report['segmentation_identical_rate']['dst']}/{report['segmentation_identical_rate']['both']}"
          f" · 块级全对 {report['block_exact_rate']} · 对齐微平均 {report['alignment_micro']} · "
          f"仅分段一致块 {report['alignment_micro_on_segmentation_identical_blocks']}")
    print(f"confidence: ≥0.5 {report['confidence_informativeness']['ge_0.5']} · "
          f"<0.5 {report['confidence_informativeness']['lt_0.5']}")
    print(f"已写出 {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
