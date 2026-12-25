#!/usr/bin/env python
"""G4（修复一轮）：记忆—论断冲突检测（detect_memory_conflicts）在合成金标上的 P/R/F1。

金标：scripts/goldset_memory_conflict.json（build_goldset_vfix.py memory_conflict 生成；
28 个合成案例 × 每案 3 条论断；标签是两名模型标注员独立标注、不一致处复核——非人工）。
预测 = detect_memory_conflicts([记忆事件], [论断]) 返回的 (案例, 论断位置) 集合；论断全部给
supported + 一条 support（检测器只收 supported/needs_check 的论断）。

同时报两件事：
- 「记忆检测器」与「回答内规则 rule_relation」在同一批对上的输出是否一致——两者共用规则，
  差异只应来自记忆文本的引导语剥离（标签 + 第一人称引导，F6）；
- F6 之前（只剥冒号标签）的检出数：把引导语剥离关掉再跑一遍，before/after 同脚本可得。

用法：cd api && python scripts/eval_memory_conflict.py \
    --goldset scripts/goldset_memory_conflict.json \
    --out ../docs/acceptance/vfix-round1-20261225/g4_memory_conflict/eval_memory_conflict.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p is not None and r is not None and p + r else None
    return {"precision": round(p, 3) if p is not None else None, "recall": round(r, 3) if r is not None else None,
            "f1": round(f, 3) if f is not None else None, "n_tp": tp, "n_fp": fp, "n_fn": fn,
            "n_returned": tp + fp}


def main() -> int:
    ap = argparse.ArgumentParser(description="G4：记忆—论断冲突检测 P/R")
    ap.add_argument("--goldset", default=str(ROOT / "api" / "scripts" / "goldset_memory_conflict.json"))
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    from app.memory import conflict as mc
    from app.rag.claims.relations import rule_relation

    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    items = gold.get("items") or []
    cases: dict[str, list[dict]] = {}
    for it in items:
        cases.setdefault(it["case_id"], []).append(it)

    def _predict() -> tuple[dict[str, bool], int]:
        pred, n_out = {}, 0
        for cid, its in cases.items():
            ordered = sorted(its, key=lambda x: int(x["id"].rsplit("-", 1)[1]))
            evs = [{"id": f"mem_{cid}", "content": its[0]["text_a"], "origin": "user", "t_valid_from": "2026-01-01"}]
            # claim_index 是传入论断列表里的 0 基位置；论断按金标序号排好，位置 = 序号 - 1
            cls = [{"text": it["text_b"], "status": "supported",
                    "support": [{"eid": f"E{j}", "chunk_id": f"c_{cid}_{j}", "page": 1}], "_idx": j}
                   for j, it in enumerate(ordered, 1)]
            out = mc.detect_memory_conflicts(evs, cls)
            n_out += len(out)
            for it in its:
                j = int(it["id"].rsplit("-", 1)[1])
                pred[it["id"]] = any(c.get("claim_index") == j - 1 for c in out)
        return pred, n_out

    def _score(pred: dict[str, bool]) -> dict:
        return _prf(sum(1 for it in items if pred[it["id"]] and it["is_conflict"]),
                    sum(1 for it in items if pred[it["id"]] and not it["is_conflict"]),
                    sum(1 for it in items if not pred[it["id"]] and it["is_conflict"]))

    pred, n_out = _predict()
    after = _score(pred)
    saved, mc._LEADIN_RE = mc._LEADIN_RE, re.compile(r"(?!x)x")   # F6 之前：只剥冒号标签
    try:
        before = _score(_predict()[0])
    finally:
        mc._LEADIN_RE = saved
    raw = {it["id"]: (rule_relation(it["text_a"], it["text_b"]) or {}).get("relation") == "contradicts"
           for it in items}
    stripped = {it["id"]: (rule_relation(mc._label_strip(it["text_a"]), it["text_b"]) or {}).get("relation")
                == "contradicts" for it in items}
    report = {
        "goldset": str(args.goldset), "label_source": gold.get("label_source"),
        "annotator_agreement": gold.get("annotator_agreement"),
        "n_cases": len(cases), "n_pairs": len(items),
        "n_conflict_pairs": sum(1 for it in items if it["is_conflict"]),
        "n_cases_with_conflict": sum(1 for its in cases.values() if any(it["is_conflict"] for it in its)),
        "conflicts_returned": n_out, **after,
        "before_F6_label_only": before,
        "same_as_answer_rule_on_stripped_memory": all(pred[it["id"]] == stripped[it["id"]] for it in items),
        "n_pairs_where_leadin_strip_changes_answer": sum(1 for it in items if raw[it["id"]] != stripped[it["id"]]),
        "false_positives": [{"id": it["id"], "text_a": it["text_a"], "text_b": it["text_b"]}
                            for it in items if pred[it["id"]] and not it["is_conflict"]],
        "false_negatives": [{"id": it["id"], "text_a": mc._label_strip(it["text_a"]), "text_b": it["text_b"]}
                            for it in items if not pred[it["id"]] and it["is_conflict"]],
        "reading": ("记忆冲突与回答内冲突共用同一条规则（记忆句先剥第一人称引导语）。F6 之前引导语不在剥离"
                    "范围内，而记忆都是从用户原话抽的，检测器对真实记忆形同虚设（before_F6_label_only）。"
                    "修复二轮放宽了改述的判定，剩下的漏报逐条列在 false_negatives。memory_conflict_detect 开关"
                    "默认关闭。案例是模型合成的，标签是模型标注，不是人工真值；修复二轮的规则是看着这份金标改的，"
                    "这里的数字不是无偏数字。"),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"案例 {report['n_cases']}（含冲突 {report['n_cases_with_conflict']}）· 对 {report['n_pairs']}"
          f"（冲突 {report['n_conflict_pairs']}）· P {after['precision']} · R {after['recall']} · F1 {after['f1']}"
          f" · 返回 {n_out}")
    print(f"F6 前（只剥冒号标签）: 返回 {before['n_returned']} · R {before['recall']} · "
          f"引导语剥离改变判定的对 {report['n_pairs_where_leadin_strip_changes_answer']} · "
          f"与回答内规则（剥引导语后）一致 {report['same_as_answer_rule_on_stripped_memory']}")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
