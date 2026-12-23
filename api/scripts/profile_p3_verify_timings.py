"""修复二轮#6（性能优化修复二轮.txt）：P3 校验链 timings 分桶聚合 + P8 rerank 生产命中率。

二轮审查指出：P3（L2/L4 并行）没有 final 间隔/重抽触发率/分项数字；P8（rerank_mode）
没有 post-change 指标与 rerank_skipped 生产命中率。两者都无需新跑 LLM——verify 分阶段
计时卡与 fuse 融合卡已随 qa_round 存档进 eval 报告（修复二轮已扩展 qa_round 捕获），
本脚本对一份或多份 eval_gold.json 聚合：

  - verify_timings：l2_local / l2_llm / l3 / l4 / claims / anchors 各桶 p50/p95/max；
    verify 总时长 p50（l2_local+l3+l4，l2_llm 与 l4 同窗并行不叠加）；重抽触发率
    （l2_llm>0 的轮次占比 = 残差重抽发生频率）；L4 覆盖率（l4>0 占比）。
  - rerank 生产命中率：reranked / rerank_skipped 按原因分布、rerank_ms p50——
    即「auto 档在真实题目分布下跳过 vs 精排」的构成。

用法：cd api && .venv/Scripts/python.exe scripts/profile_p3_verify_timings.py \
        --label deep=../docs/acceptance/perf-20261223_full/eval_gold.json \
        [--label auto=...] [--out ../docs/acceptance/perf-20261223/p3_p8_timings.json]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

BUCKETS = ("l2_local", "l2_llm", "l3", "l4", "claims", "anchors")


def _verify_cards_from_ledger(report: dict, db_path) -> list[dict]:
    """per_question 缺 verify_timings 时的兜底：从隔离库 trace_event_rows 回读。

    verify 分阶段计时卡经 _emit 只进 SSE trace 事件（TeeQueue 同步入账），不在
    final.trace 里——qa_round 捕不到，但账本每轮都在（thread_id={conv}:{turn}）。"""
    import sqlite3
    if not db_path or not Path(db_path).exists():
        return []
    convs = [t.get("conversation_id") for t in (report.get("per_question") or [])
             if isinstance(t, dict) and t.get("conversation_id")]
    if not convs:
        return []
    out: list[dict] = []
    con = sqlite3.connect(f"file:{Path(db_path)}?mode=ro", uri=True)
    try:
        qm = ",".join("?" * len(convs))
        rows = con.execute(
            f"SELECT r.data_json FROM trace_event_rows r "
            f"JOIN trace_events e ON e.thread_id=r.thread_id "
            f"WHERE e.conversation_id IN ({qm}) AND r.kind='trace'", tuple(convs))
        for (dj,) in rows:
            try:
                d = json.loads(dj)
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("node") == "verify" and d.get("payload"):
                out.append(d["payload"])
    finally:
        con.close()
    return out


def _pct(xs: list[int], q: float) -> int:
    if not xs:
        return 0
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, int(len(s) * q) - 1 if q < 1 else len(s) - 1))]


def _agg(report: dict, db_path=None) -> dict:
    traces = [t for t in (report.get("per_question") or []) if isinstance(t, dict)]
    vt_rows = [t["verify_timings"] for t in traces if t.get("verify_timings")]
    rr_rows = [t["rerank"] for t in traces if t.get("rerank")]
    ledger_source = "per_question"
    if not vt_rows:   # 兜底：隔离库账本回读（verify 卡只走 SSE trace 事件）
        vt_rows = _verify_cards_from_ledger(report, db_path)
        ledger_source = "trace_event_rows（隔离库回读）"
    out: dict = {"questions": len(traces), "with_verify_card": len(vt_rows),
                 "verify_card_source": ledger_source,
                 "with_rerank_card": len(rr_rows)}
    for b in BUCKETS:
        xs = [int(r.get(b) or 0) for r in vt_rows]
        if xs:
            out[b] = {"n": len(xs), "p50_ms": _pct(xs, 0.5), "p95_ms": _pct(xs, 0.95),
                      "max_ms": max(xs), "mean_ms": round(statistics.mean(xs))}
    if vt_rows:
        total = [int(r.get("l2_local") or 0) + int(r.get("l3") or 0) + int(r.get("l4") or 0)
                 for r in vt_rows]
        out["verify_total"] = {"p50_ms": _pct(total, 0.5), "p95_ms": _pct(total, 0.95),
                               "note": "l2_local+l3+l4；l2_llm 与 l4 同窗并行不叠加"}
        resid = [r for r in vt_rows if int(r.get("l2_llm") or 0) > 0]
        out["residual_reextract_rate"] = round(len(resid) / len(vt_rows), 3)
        out["l4_judge_coverage"] = round(
            sum(1 for r in vt_rows if int(r.get("l4") or 0) > 0) / len(vt_rows), 3)
    if rr_rows:
        skipped = [r for r in rr_rows if r.get("rerank_skipped")]
        reranked = [r for r in rr_rows if r.get("reranked")]
        reasons: dict[str, int] = {}
        for r in skipped:
            reasons[str(r.get("rerank_skipped"))] = reasons.get(str(r.get("rerank_skipped")), 0) + 1
        out["rerank"] = {"reranked_rate": round(len(reranked) / len(rr_rows), 3),
                         "skipped_rate": round(len(skipped) / len(rr_rows), 3),
                         "skip_reasons": reasons,
                         "rerank_ms_p50": _pct([int(r.get("rerank_ms") or 0)
                                                for r in reranked], 0.5) if reranked else None}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", action="append", default=[],
                    help="name=path/to/eval_gold.json，可多次（对比多轮）")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2]
                                        / "docs" / "acceptance" / "perf-20261223"
                                        / "p3_p8_timings.json"))
    args = ap.parse_args()
    if not args.label:
        print("用法：--label deep=<eval_gold.json> [--label auto=...]")
        return 2
    result: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "reports": {}}
    for spec in args.label:
        name, _, path = spec.partition("=")
        p = Path(path)
        if not p.exists():
            result["reports"][name or path] = {"error": f"文件不存在: {p}"}
            continue
        rep = json.loads(p.read_text(encoding="utf-8"))
        iso_db = p.parent / "_isolated" / "scholar.db"
        agg = _agg(rep, iso_db)
        agg["thinking_effort"] = rep.get("thinking_effort")
        agg["time"] = rep.get("time")
        result["reports"][name or str(p)] = agg
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, agg in result["reports"].items():
        print(f"\n== {name}（thinking_effort={agg.get('thinking_effort')}，"
              f"n={agg.get('questions')}，verify卡 {agg.get('with_verify_card')}）==")
        for b in BUCKETS:
            if b in agg:
                print(f"  {b:>8}: p50 {agg[b]['p50_ms']:>5}ms  p95 {agg[b]['p95_ms']:>5}ms  "
                      f"max {agg[b]['max_ms']:>5}ms")
        if "verify_total" in agg:
            print(f"  verify 总时长 p50 {agg['verify_total']['p50_ms']}ms / "
                  f"p95 {agg['verify_total']['p95_ms']}ms；重抽触发率 "
                  f"{agg['residual_reextract_rate']}；L4 覆盖率 {agg['l4_judge_coverage']}")
        if "rerank" in agg:
            r = agg["rerank"]
            print(f"  rerank：精排率 {r['reranked_rate']} / 跳过率 {r['skipped_rate']} "
                  f"{r['skip_reasons']}；rerank_ms p50 {r['rerank_ms_p50']}ms")
    print(f"\n已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
