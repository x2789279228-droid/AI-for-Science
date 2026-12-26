#!/usr/bin/env python
"""V3 充分性评测（真跑金标）：30 题充分性集 → /api/chat → 对照设计真值。

真值口径（设计标签，不是模型判的）：每个子问题都对回 goldset_core.json 的一道单跳题——
kind=answer（可答）或 abstain_in_corpus（全文无此内容，qsearch 已验）。两类子问题组合出三种题：
- sufficient：全部子问题可答；
- partial：部分可答（期望 verdict=partial，缺失的子问题应出现在 sufficiency.missing / partial_missing）；
- insufficient：全部不可答（期望 verdict=insufficient，或 mode=refusal 的整体如实拒答）。
指标（验收线）：verdict 准确率 ≥0.80；缺失子问题召回 ≥0.85；假「不充分」≤0.10
（sufficient 题被判 partial/insufficient 的比例）。调参集 / 留出集各报一份，合计为验收口径。

金标：scripts/goldset_sufficiency.json（authored_by=agent(design)：可答性继承自 goldset_core 的
agent(model-prelabel) 条目，人工复核栏为空——证据等级如实登记，不冒充人工标注）。

用法：cd api && python scripts/eval_sufficiency.py --out ../docs/acceptance/<dir> \
        [--thinking-effort auto|deep|off|low] [--split tune|holdout|all]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
ACC_LINE, RECALL_LINE, FALSE_LINE = 0.80, 0.85, 0.10


def _score(rows: list[dict]) -> dict:
    n = len(rows)
    acc = sum(r["correct"] for r in rows) / n if n else None
    suff = [r for r in rows if r["want"] == "sufficient"]
    false_insuff = (sum(1 for r in suff if r["got"] != "sufficient") / len(suff)) if suff else None
    missing_total = sum(r["n_missing"] for r in rows)
    missing_hit = sum(r["n_missing_hit"] for r in rows)
    recall = missing_hit / missing_total if missing_total else None
    return {"n": n, "verdict_accuracy": round(acc, 3) if acc is not None else None,
            "acc_line": ACC_LINE, "acc_pass": bool(acc is not None and acc >= ACC_LINE),
            "missing_recall": round(recall, 3) if recall is not None else None,
            "missing_recall_line": RECALL_LINE,
            "missing_recall_pass": bool(recall is not None and recall >= RECALL_LINE),
            "false_insufficient_rate": (round(false_insuff, 3) if false_insuff is not None else None),
            "false_line": FALSE_LINE,
            "false_pass": bool(false_insuff is not None and false_insuff <= FALSE_LINE),
            "confusion": dict(Counter(f"{r['want']}→{r['got']}" for r in rows)),
            "elapsed_p50_s": (round(statistics.median(r["elapsed_s"] for r in rows), 1) if rows else None),
            "llm_calls_p50": (statistics.median(r["llm_calls"] for r in rows) if rows else None)}


def main() -> int:
    ap = argparse.ArgumentParser(description="V3 充分性评测（30 题设计金标，真跑）")
    ap.add_argument("--goldset", default=str(Path(__file__).resolve().parent / "goldset_sufficiency.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--thinking-effort", default="auto", dest="effort",
                    choices=["", "auto", "off", "low", "deep"])
    ap.add_argument("--split", default="all", choices=["tune", "holdout", "all"])
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    import eval_gold

    eval_gold._setup_isolation(out)              # 隔离库必须在导入 app 之前就位
    eval_gold._EFFORT = args.effort
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    from app.rag.sufficiency import _matches, parse_unanswered

    db.init_db()
    client = TestClient(app)
    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    entries = [q for q in gold["questions"] if args.split in ("all", q["split"])]

    def _reported(final: dict) -> list[str]:
        rep = final.get("sufficiency") or {}
        return list(rep.get("missing") or []) + list(final.get("partial_missing") or [])

    def _talks_about(reported: list[str], sub: dict) -> bool:
        blob = " ".join(reported).lower()
        return (any(_matches(r, sub["text"]) for r in reported)
                or any(k.lower() in blob for k in sub.get("keywords") or []))

    rows: list[dict] = []
    for q in entries:
        t0 = time.time()
        final, _conv, trace = eval_gold.qa_round(client, q["papers"][0], q["question"], tag="sufficiency")
        mode = final.get("mode") or ""
        want = q["expect"]["verdict"]
        # 空回答 = 什么都没答（不能因为没带 sufficiency 字段就按 sufficient 记）
        unanswered = mode in ("refusal", "none") or not (final.get("answer") or "").strip()
        got = "insufficient" if unanswered else \
            (final.get("sufficiency") or {}).get("verdict") or "sufficient"
        reported = _reported(final)
        declared = parse_unanswered(final.get("answer") or "")
        missing_subs = [s for s in q["expect"]["subs"] if not s["answerable"]]
        refused = got == "insufficient" and mode in ("refusal", "none")
        # 整体拒答 = 全部子问题都没答；否则看结构化缺失清单是否点到了该子问题
        hit = sum(1 for s in missing_subs if refused or _talks_about(reported, s))
        hit_declared = sum(1 for s in missing_subs if refused or _talks_about(reported + declared, s))
        rows.append({"id": q["id"], "split": q["split"], "question": q["question"], "want": want,
                     "got": got, "correct": want == got, "mode": mode,
                     "n_missing": len(missing_subs), "n_missing_hit": hit,
                     "n_missing_hit_incl_declared": hit_declared,
                     "reported_missing": reported, "declared_missing": declared,
                     "sufficiency": final.get("sufficiency"),
                     "guardrails": final.get("guardrails") or [],
                     "answer_head": (final.get("answer") or "")[:300],
                     "elapsed_s": round(time.time() - t0, 1), "llm_calls": trace.get("llm_calls")})
        print(f"  [{q['split']:7}] {q['id']:24} 期望 {want:11} → 实得 {got:11} "
              f"{'✓' if want == got else '✗'} · 缺失面 {hit}/{len(missing_subs)} · "
              f"{rows[-1]['elapsed_s']}s", flush=True)

    all_score = _score(rows)
    miss_decl = (sum(r["n_missing_hit_incl_declared"] for r in rows)
                 / max(1, sum(r["n_missing"] for r in rows)))
    # 基础设施故障（LLM 不可用 / 调用失败 → 抽取式兜底）不是评测结果：整轮作废，退出码 3
    infra = [r["id"] for r in rows
             if any(g in ("llm_call_failed", "llm_unavailable_fallback", "tool_failure_degraded")
                    for g in r["guardrails"])]
    invalid = bool(infra)
    report = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "goldset": gold.get("version"),
              "thinking_effort": args.effort or "deep(bool默认)", "split": args.split,
              "invalid_run": invalid, "infra_failure_rows": infra,
              "evidence_level": ("设计标签：每个子问题的可答性对回 goldset_core 的单跳题"
                                 "（kind=answer / abstain_in_corpus，qsearch 已验）；goldset_core 条目为 "
                                 "agent(model-prelabel)、人工复核栏为空——本集继承该证据等级"),
              "overall": all_score,
              "missing_recall_incl_answer_declared": round(miss_decl, 3),
              "tune": _score([r for r in rows if r["split"] == "tune"]),
              "holdout": _score([r for r in rows if r["split"] == "holdout"]),
              "lines": {"verdict_accuracy": ACC_LINE, "missing_recall": RECALL_LINE,
                        "false_insufficient": FALSE_LINE},
              "all_pass": bool(all_score["acc_pass"] and all_score["missing_recall_pass"]
                               and all_score["false_pass"]) and not invalid,
              "rows": rows}
    dest = out / "eval_sufficiency.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    o = all_score
    print(f"\n充分性 {o['n']} 题（{args.split}）：verdict 准确率 {o['verdict_accuracy']}"
          f"（线 {ACC_LINE}：{o['acc_pass']}） · 缺失子问题召回 {o['missing_recall']}"
          f"（线 {RECALL_LINE}：{o['missing_recall_pass']}） · 假不充分 {o['false_insufficient_rate']}"
          f"（线 {FALSE_LINE}：{o['false_pass']}） · 混淆 {o['confusion']} · 单题 p50 {o['elapsed_p50_s']}s")
    for split in ("tune", "holdout"):
        s = report[split]
        if s["n"]:
            print(f"  {split:7} n={s['n']} acc={s['verdict_accuracy']} recall={s['missing_recall']} "
                  f"false={s['false_insufficient_rate']} {s['confusion']}")
    print(f"已写出 {dest}")
    if invalid:
        print(f"整轮作废（invalid_run）：{len(infra)} 题命中 LLM 不可用 / 调用失败护栏 —— {infra}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
