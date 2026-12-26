#!/usr/bin/env python
"""V2 修复四轮：claim 关系五分类（supports/extends/contradicts/replicates/none）
在 goldset_relations.json 上的 P/R/F1——规则档与可选 LLM 档。

- 规则档（0 次 LLM，默认）：逐对跑 rule_relation，判不出记 none；
  按关系类型与整体给 one-vs-rest P/R/F1 + macro-F1 + 混淆计数。
- --with-llm：对规则判不出（None）的候选对走惰性 LLM 档（relations.llm_relation_tier，
  批量、按对缓存、失败回退 None）。**需要同时满足**：
    1) 环境变量 CLAIMS_RELATION_LLM=1（settings.claims_relation_llm，默认关）；
    2) LLM 端点可用。
  开关没开时脚本如实记录 llm.gate_on=false、llm_calls=0，LLM 档指标 = 规则档（不硬跑）。
  真跑由主控统一执行，本脚本自身不设 key。

诚实口径（与金标文件一致）：
- 金标是模型标注/模型构建的合成对（见 goldset_relations.json 的 label_source），
  这里的数字是规则档回归基线，不是方案 V2 的人工验收数字；
- supports/extends 规则是看着这些对设计的，macro-F1 不是无偏数字。

用法：cd api && python scripts/eval_relations.py \
        [--goldset scripts/goldset_relations.json] [--out 路径.json] [--with-llm]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
RELATIONS = ("supports", "extends", "contradicts", "replicates", "none")


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = round(tp / (tp + fp), 3) if tp + fp else None
    r = round(tp / (tp + fn), 3) if tp + fn else None
    f1 = round(2 * p * r / (p + r), 3) if p and r else (0.0 if p is not None or r is not None else None)
    return {"precision": p, "recall": r, "f1": f1, "tp": tp, "fp": fp, "fn": fn}


def _evaluate(items: list[dict], preds: dict[str, str]) -> dict:
    """按关系类型 one-vs-rest P/R/F1 + macro-F1。preds: item_id -> 预测关系。"""
    per, conf = {}, []
    f1s = []
    for rel in RELATIONS:
        tp = sum(1 for it in items if it["relation"] == rel and preds[it["id"]] == rel)
        fp = sum(1 for it in items if it["relation"] != rel and preds[it["id"]] == rel)
        fn = sum(1 for it in items if it["relation"] == rel and preds[it["id"]] != rel)
        m = _prf(tp, fp, fn)
        m["n_gold"] = sum(1 for it in items if it["relation"] == rel)
        m["n_pred"] = sum(1 for it in items if preds[it["id"]] == rel)
        per[rel] = m
        if m["f1"] is not None:
            f1s.append(m["f1"])
        conf.append({"gold": rel, "pred": preds[it["id"]]}
                    for it in items if it["relation"] != preds[it["id"]])
    macro_f1 = round(sum(f1s) / len(f1s), 3) if f1s else None
    acc = round(sum(1 for it in items if preds[it["id"]] == it["relation"]) / len(items), 3)
    # 混淆清单：只记 (gold, pred) 计数与涉及的 item id（可读、可追溯）
    confusion = Counter((it["relation"], preds[it["id"]]) for it in items
                        if it["relation"] != preds[it["id"]])
    return {
        "per_relation": per, "macro_f1": macro_f1, "accuracy": acc,
        "pred_distribution": dict(Counter(preds.values())),
        "confusions": [{"gold": g, "pred": p, "n": n,
                        "ids": [it["id"] for it in items
                                if it["relation"] == g and preds[it["id"]] == p]}
                       for (g, p), n in confusion.most_common()],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="V2 修复四轮：claim 关系五分类 P/R/F1（规则档 + 可选 LLM 档）")
    ap.add_argument("--goldset", default=str(ROOT / "api" / "scripts" / "goldset_relations.json"))
    ap.add_argument("--out", default="")
    ap.add_argument("--with-llm", action="store_true",
                    help="对规则判不出的候选对追加 LLM 档（需 CLAIMS_RELATION_LLM=1 且端点可用）")
    args = ap.parse_args()
    from app.config import settings
    from app.rag.claims.relations import llm_relation_tier, rule_relation

    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    items = gold.get("items") or []
    assert all(i["relation"] in RELATIONS for i in items), "金标出现未知关系标签"

    # ---- 规则档 ----
    t0 = time.perf_counter()
    rule_preds = {it["id"]: ((rule_relation(it["text_a"], it["text_b"]) or {})
                             .get("relation") or "none") for it in items}
    rule_s = time.perf_counter() - t0
    rule_eval = _evaluate(items, rule_preds)
    rule_eval["judge_seconds"] = round(rule_s, 4)

    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "goldset": str(args.goldset), "label_source": gold.get("label_source"),
        "n": len(items), "relation_counts": dict(Counter(i["relation"] for i in items)),
        "rule": rule_eval, "llm": None,
    }

    # ---- 可选 LLM 档（惰性：只补规则判不出的对）----
    if args.with_llm:
        gate_on = bool(settings.claims_relation_llm)
        rest = [it for it in items if rule_preds[it["id"]] == "none"]
        t1 = time.perf_counter()
        # 门控在 llm_relation_tier 内部：开关没开 → {} 且零调用（不硬跑）
        verdicts = llm_relation_tier([(it["text_a"], it["text_b"]) for it in rest],
                                     use_llm=True)
        llm_s = time.perf_counter() - t1
        from app.rag.claims.relations import _pair_key
        llm_preds = dict(rule_preds)
        detail = []
        for it in rest:
            key = _pair_key(it["text_a"], it["text_b"])
            v = verdicts.get(key)
            if v:
                llm_preds[it["id"]] = v["relation"]
                detail.append({"id": it["id"], "relation": v["relation"],
                               "reason": v.get("reason", "")})
        llm_eval = _evaluate(items, llm_preds)
        report["llm"] = {
            **llm_eval,
            "requested": True, "gate_on": gate_on,
            "candidate_pairs_rule_none": len(rest),
            "llm_verdicts": len(verdicts),
            "llm_calls_note": "开关未开（CLAIMS_RELATION_LLM=0）→ 0 次调用，LLM 档 = 规则档"
                              if not gate_on else
                              f"批量调用（每批 ≤20 对）判定 {len(verdicts)}/{len(rest)} 个候选对，"
                              "未返回的对 = LLM 不可用/解析失败/非法值，按 None 回退",
            "judge_seconds": round(llm_s, 4),
            "verdicts_detail": detail,
        }

    report["reading"] = (
        "规则档：supports/extends 是修复四轮新增的保守档（只接原先判 None 的对），"
        "contradicts/replicates 行为与既往冻结口径一致。金标为模型标注/合成对（非人工），"
        "且 supports/extends 规则参照这些对设计——数字是回归基线不是无偏验收。"
        "已知诚实漏报：supports 里「与…之间」区间、同帧约等（被冻结的 contradicts 契约先判）"
        "两对记 FN；replicates 里语序改述三对（difflib<0.90）记 FN——正是 LLM 档的目标场景。")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写 {out}")
    r = rule_eval
    print(f"金标 {len(items)} 对 · label_source={str(gold.get('label_source'))[:36]}…")
    for rel in RELATIONS:
        m = r["per_relation"][rel]
        print(f"[规则/{rel:<11}] P {m['precision']} · R {m['recall']} · F1 {m['f1']} "
              f"(gold {m['n_gold']} / pred {m['n_pred']})")
    print(f"[规则/整体] macro-F1 {r['macro_f1']} · accuracy {r['accuracy']} · "
          f"{round(rule_s, 3)}s")
    if report["llm"]:
        l = report["llm"]
        print(f"[LLM 档] gate_on={l['gate_on']} · 候选(规则None) {l['candidate_pairs_rule_none']} · "
              f"LLM 判定 {l['llm_verdicts']} · macro-F1 {l['macro_f1']} · accuracy {l['accuracy']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
