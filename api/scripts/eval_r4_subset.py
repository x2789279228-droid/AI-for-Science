#!/usr/bin/env python
"""R4（修复一轮）：子集真跑的结果归档——把 subset/eval_gold.json 压成可读的数字，并与修前归档
（perf-closeout-20261224 的全量轮）在**同一批题**上逐项对照。

- 归档里同一道单跳题还有 gen / replay 两批副本；R4 只跑核心题库问答段（--only），
  所以对照只取归档里 tag == core_answer 的条目，两边口径一致。
- 护栏计数、conflicts、number_not_in_evidence 复用 eval_vfix_replay.py 的函数——
  与 before.json / after.json 是同一把尺子。
- 证据有效性：按计划 §7，结果里出现 rerank_degraded / timeout / llm_call_failed 就不能当证据。
- 逐对核对（answer_conflict_review）：修前归档被 answer_conflict 标的题逐题定性；修后新回答里
  未被报出的已知真差异单列。核对由模型会话完成，**不是人工**。

用法：cd api && python scripts/eval_r4_subset.py \
    --eval ../docs/acceptance/vfix-round1-20261225/subset/eval_gold.json \
    --out ../docs/acceptance/vfix-round1-20261225/subset/r4_summary.json
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "docs" / "acceptance" / "perf-closeout-20261224" / "eval-full" / "eval_gold.json"
WANT = ("single_hop", "table", "multi_hop", "figure", "figure_trap")
FOCUS = ("answer_conflict", "memory_conflict", "number_not_in_evidence", "readout_guardrail")
VALIDITY = ("rerank_degraded", "timeout", "llm_call_failed")

# 修前归档在这批题上被 answer_conflict 标的题，逐题定性（ZCode 会话核对；模型，非人工）
REVIEW_BEFORE = {
    "ALBERT-base 的参数量是多少？": (
        "false_alarm", ("同一主体在不同 embedding size 下的参数量并列（64→10M、128→12M、256→16M、"
                        "768→31M），是实验条件不同，不是矛盾")),
    "模型在 WMT14 英德翻译上拿到了多少 BLEU？": ("false_alarm", "base 27.3 对 big 28.4，不同主体"),
    "What BLEU score did the big Transformer achieve on EN-FR?": (
        "true_difference", "同主体同指标同模板，41.0 对 41.8（论文内两处记载）"),
}

# 修后新回答上被规则报出的对，逐对定性：(题, 短句, 长句) → (定性, 说明)。键在跑之前写不出的，
# 以「unreviewed」计。二轮实测（2026-12-25）：新回答里两句模板相同，上一轮漏掉的这处真差异被报出。
REVIEW_AFTER = {
    ("What BLEU score did the big Transformer achieve on EN-FR?",
     "big Transformer在WMT 2014英译法任务上取得的BLEU得分为41.0。",
     "big Transformer在WMT 2014英译法任务上取得的BLEU得分为41.8。"): (
        "true_difference", "与修前归档里那处真差异是同一处（论文内 41.0 / 41.8 两处记载）；回答正文也写明了两处不一致"),
}


def _review_after(c_after: dict) -> dict:
    """新回答上规则报出的对逐对查 REVIEW_AFTER。"""
    rows, n_fa, n_true, n_unrev = [], 0, 0, 0
    for pq in c_after.get("per_question") or []:
        for p in pq.get("pairs") or []:
            a, b = sorted((str(p.get("text_a")), str(p.get("text_b"))))
            verdict, note = REVIEW_AFTER.get((pq.get("question"), a, b), ("unreviewed", "未核对"))
            n_fa += verdict == "false_alarm"
            n_true += verdict == "true_difference"
            n_unrev += verdict == "unreviewed"
            rows.append({"question": pq.get("question"), "text_a": a, "text_b": b, "confidence": p.get("confidence"),
                         "verdict": verdict, "note": note})
    return {"n_false_alarm_after": n_fa, "n_true_after": n_true, "n_unreviewed_after": n_unrev, "pairs": rows}


def _name(g) -> str:
    return str(g).split(":")[0]


def _guard_counts(pq: list[dict]) -> tuple[dict, dict]:
    """(每个护栏名 → 被标的题数, 每个护栏名 → 出现次数)。"""
    per_q, occ = collections.Counter(), collections.Counter()
    for t in pq:
        names = [_name(g) for g in (t.get("guardrails") or [])]
        for n in set(names):
            per_q[n] += 1
        for n in names:
            occ[n] += 1
    return dict(sorted(per_q.items())), dict(sorted(occ.items()))


def _missed_true_difference(old_trace: dict, new_trace: dict) -> dict:
    """修前被判「真差异」的题，在修后的新回答里规则有没有报出来；没报的话差在哪。"""
    from app.rag.claims.relations import _template_and_numbers, rule_relation

    old_nums = set()
    for p in old_trace.get("conflict_pairs") or []:
        old_nums |= set(_template_and_numbers(str(p))[1])
    new_claims = [str(c.get("text") or "") for c in (new_trace.get("claims") or []) if c.get("text")]
    related = [c for c in new_claims if set(_template_and_numbers(c)[1]) & old_nums]
    flagged = [(a, b) for i, a in enumerate(related) for b in related[i + 1:]
               if (rule_relation(a, b) or {}).get("relation") == "contradicts"]
    answer = str(new_trace.get("answer") or "")
    return {
        "question": new_trace.get("question"),
        "flagged_by_rule_after": bool(flagged),
        "claims_carrying_the_numbers": [{"text": c, "template": _template_and_numbers(c)[0][:120],
                                         "numbers": _template_and_numbers(c)[1]} for c in related],
        "templates_identical": (len({_template_and_numbers(c)[0] for c in related}) == 1 if related else None),
        "rule_relation_first_pair": (rule_relation(related[0], related[1]) if len(related) >= 2 else None),
        "answer_discloses_inconsistency": any(k in answer.lower() for k in ("不一致", "inconsisten", "conflict")),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="R4：子集真跑结果归档 + 与修前归档同批对照")
    ap.add_argument("--eval", default=str(ROOT / "docs" / "acceptance" / "vfix-round1-20261225"
                                           / "subset" / "eval_gold.json"))
    ap.add_argument("--archive", default=str(ARCHIVE), help="修前归档的全量轮 eval_gold.json")
    ap.add_argument("--goldset-core", default=str(ROOT / "api" / "scripts" / "goldset_core.json"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "acceptance" / "vfix-round1-20261225"
                                         / "subset" / "r4_summary.json"))
    args = ap.parse_args()
    import eval_vfix_replay as R

    core = json.loads(Path(args.goldset_core).read_text(encoding="utf-8"))["questions"]
    cat_of = {e["question"]: e.get("category") for e in core}

    def pick(pq: list[dict], core_only: bool = False) -> list[dict]:
        return [t for t in pq if cat_of.get(t.get("question")) in WANT
                and (not core_only or t.get("tag") == "core_answer")]

    new = json.loads(Path(args.eval).read_text(encoding="utf-8"))
    old = json.loads(Path(args.archive).read_text(encoding="utf-8"))
    n_pq = pick(new.get("per_question") or [])
    o_pq = pick(old.get("per_question") or [], core_only=True)
    el = [float(t.get("elapsed_s") or 0) for t in n_pq]
    n_q, n_occ = _guard_counts(n_pq)
    o_q, o_occ = _guard_counts(o_pq)
    bad = {k: n_q.get(k, 0) for k in VALIDITY}
    bad["graph_error"] = sum(1 for t in n_pq if any("graph_error" in str(g) for g in t.get("guardrails") or []))
    gates = new.get("gates") or {}
    ca = new.get("core_answer") or {}
    new_by_q = {t.get("question"): t for t in n_pq}
    flagged_before = []
    for t in o_pq:
        g = next((str(x) for x in (t.get("guardrails") or []) if _name(x) == "answer_conflict"), "")
        if not g:
            continue
        verdict, note = REVIEW_BEFORE.get(t.get("question"), ("unreviewed", "未核对"))
        pairs = next((pq["pairs"] for pq in (R.eval_conflicts([t]).get("per_question") or [])), [])
        row = {"question": t.get("question"), "category": cat_of.get(t.get("question")),
               "guardrail_archive": g, "verdict": verdict, "note": note,
               "rule_now_on_archive_claims": len(pairs)}
        if verdict == "true_difference" and t.get("question") in new_by_q:
            row["after"] = _missed_true_difference(
                {"claims": t.get("claims"), "conflict_pairs": [p["text_a"] for p in pairs]
                 + [p["text_b"] for p in pairs]},
                new_by_q[t["question"]])
        flagged_before.append(row)
    n_missed = sum(1 for r in flagged_before
                   if r.get("verdict") == "true_difference" and r.get("after", {}).get("flagged_by_rule_after") is False)
    c_after, c_before = R.eval_conflicts(n_pq), R.eval_conflicts(o_pq)
    n_after = int(c_after.get("pairs") or 0)
    rev_after = _review_after(c_after)
    if n_after == 0:
        reading = "修后规则在这批新回答上 0 报出：没有误报"
    else:
        reading = (f"修后规则在这批新回答上报出 {n_after} 对：误报 {rev_after['n_false_alarm_after']}、真差异 "
                   f"{rev_after['n_true_after']}、未核对 {rev_after['n_unreviewed_after']}（逐对见 after_pairs）")
    if n_missed:
        reading += (f"；修前归档里 {n_missed} 处真差异在新回答上没报出——差在哪见 "
                    "answer_conflict_review[].after")
    out = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": {"after": str(args.eval), "before_archive": str(args.archive),
                   "note": "修前归档只取 tag == core_answer 的同批题；护栏 / conflicts / number 复用 eval_vfix_replay"},
        "git_head": new.get("git_head"), "dirty": new.get("dirty"), "profile": new.get("profile"),
        "eval_time": new.get("time"),
        "n_questions": len(n_pq), "n_questions_archive": len(o_pq),
        "by_category": dict(collections.Counter(cat_of[t["question"]] for t in n_pq)),
        "elapsed_s": {"min": min(el) if el else None, "median": statistics.median(el) if el else None,
                      "max": max(el) if el else None, "sum_min": round(sum(el) / 60, 1) if el else None,
                      "n_over_90s": sum(1 for x in el if x > 90)},
        "modes": dict(collections.Counter(str(t.get("mode")) for t in n_pq)),
        "evidence_validity": {
            "bad_guardrails": bad,
            "note": "计划 §7：结果里出现 rerank_degraded / timeout / llm_call_failed 就不能当证据，如实记录",
            "valid": not any(bad.values()),
        },
        "guardrails_after": {"questions": n_q, "occurrences": n_occ},
        "guardrails_before_archive": {"questions": o_q, "occurrences": o_occ},
        "focus_guardrails_before_after": {
            k: {"before_questions": o_q.get(k, 0), "after_questions": n_q.get(k, 0),
                "before_occurrences": o_occ.get(k, 0), "after_occurrences": n_occ.get(k, 0)}
            for k in FOCUS},
        "conflicts_after": c_after,
        "conflicts_before_archive": c_before,
        "conflicts_review": {
            "n_after": n_after,
            "n_false_alarm_after": rev_after["n_false_alarm_after"],
            "n_true_after": rev_after["n_true_after"],
            "n_unreviewed_after": rev_after["n_unreviewed_after"],
            "after_pairs": rev_after["pairs"],
            "n_missed_true_after": n_missed,
            "reviewer": "ZCode 会话逐条核对；模型，非人工",
            "reading": reading,
        },
        "answer_conflict_review": flagged_before,
        "number_not_in_evidence_after": R.eval_number_not_in_evidence(n_pq),
        "number_not_in_evidence_before_archive": R.eval_number_not_in_evidence(o_pq),
        "readout_guardrail_questions_after": [
            {"category": cat_of[t["question"]], "question": t["question"],
             "guardrails": [str(g) for g in t.get("guardrails") or []]}
            for t in n_pq if any(_name(g) == "readout_guardrail" for g in t.get("guardrails") or [])],
        "answer_quality_listed_only": {
            "note": "判卷器未校准，不进门禁，仅列示（judge_gates_activated=false）",
            "correct_judged_before_archive": (old.get("core_answer") or {}).get("correct_judged"),
            "correct_judged_after": ca.get("correct_judged"),
            "judge_failed_rate_after": ca.get("judge_failed_rate"),
            "unsupported_independent_after": (new.get("judge_metrics") or {}).get("unsupported_independent"),
        },
        "gates": gates,
        "gates_passed": sum(1 for v in gates.values() if v),
        # 核心题库检索的逐题明细很大（每题的命中清单），归档里只留汇总；完整明细在两份 eval_gold.json 里
        "core_retrieval_overall": {
            "before_archive": (old.get("core_retrieval") or {}).get("overall"),
            "after": (new.get("core_retrieval") or {}).get("overall")},
        "legacy_retrieval": {k: {"before_archive": old.get(k), "after": new.get(k)}
                             for k in ("recall_at5", "strict_recall_at5", "mrr_at5")},
        "archive_check": new.get("archive_check"),
        "dev_qa_logs": new.get("dev_qa_logs"),
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    e = out["elapsed_s"]
    print(f"题数 {out['n_questions']}（归档同批 {out['n_questions_archive']}）· 用时合计 {e['sum_min']} 分钟 · "
          f"单题 {e['min']}–{e['max']}s（中位 {e['median']}）")
    print("证据有效性:", "有效" if out["evidence_validity"]["valid"] else f"无效 {bad}")
    print("护栏（被标题数）修前 → 修后:")
    for k in sorted(set(o_q) | set(n_q)):
        print(f"  {k}: {o_q.get(k, 0)} → {n_q.get(k, 0)}")
    c_a, c_b = out["conflicts_after"], out["conflicts_before_archive"]
    print(f"conflicts 对数（当前保守规则重放）: 修前归档 {c_b['pairs']} 对 / {c_b['questions']} 题 → "
          f"修后 {c_a['pairs']} 对 / {c_a['questions']} 题")
    for r in flagged_before:
        print(f"  修前被标·{r['verdict']}: {r['question'][:50]} | {r['note'][:40]}"
              + (f" | 修后报出={r['after']['flagged_by_rule_after']}" if "after" in r else ""))
    nn_a, nn_b = out["number_not_in_evidence_after"], out["number_not_in_evidence_before_archive"]
    print(f"number_not_in_evidence: 修前归档 {nn_b['questions']} 题 / {nn_b['numbers']} 个 → "
          f"修后 {nn_a['questions']} 题 / {nn_a['numbers']} 个")
    print(f"门禁: {out['gates_passed']}/{len(gates)} 通过")
    print("correct_judged（仅列示）修前 → 修后:",
          {k: ((old.get("core_answer") or {}).get("correct_judged") or {}).get(k, "—")
           for k in (ca.get("correct_judged") or {})}, "→", ca.get("correct_judged"))
    print(f"已写出 {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
