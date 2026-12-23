# 汇总：双轴 × 4 重排器 vs 同轴智谱基线 + 不重排对照；预注册线见 docs/四通道检索与GraphRAG-改造清单.md
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
R = Path(r"D:\传智杯\_rr_trial")
AXES = ("ark", "bge")
RRS = ("zhipu", "bge", "probge", "qwen8")

def metrics(per_q, k=8):
    n = len(per_q)
    rec = lambda k: sum(1 for r in per_q.values() if r and r["final_rank"] and r["final_rank"] <= k) / n
    rec5 = sum(1 for r in per_q.values() if r["final_rank"] and r["final_rank"] <= 5) / n
    rec1 = sum(1 for r in per_q.values() if r["final_rank"] == 1) / n
    mrr = sum(1.0 / r["final_rank"] for r in per_q.values() if r["final_rank"] and r["final_rank"] <= k) / n
    return {"recall@8": round(rec(k), 4), "recall@5": round(rec5, 4), "recall@1": round(rec1, 4),
            "mrr@8": round(mrr, 4)}

def paired(a, b):
    ids = sorted(set(a) & set(b))
    sys.path.insert(0, r"D:\传智杯\scholar-agent\api\scripts")
    from eval_rerank_ab import paired_stats
    rr_a = [1.0 / a[i]["final_rank"] if a[i]["final_rank"] else 0.0 for i in ids]
    rr_b = [1.0 / b[i]["final_rank"] if b[i]["final_rank"] else 0.0 for i in ids]
    return paired_stats(rr_b, rr_a)

def json_rr(axis, rr):
    return json.loads((R / f"rr_{axis}_{rr}.json").read_text(encoding="utf-8"))["per_question"]

def lats(d):
    v = sorted(r["ms"] for r in d["per_question"].values())
    return v[len(v) // 2], v[max(0, int(len(v) * 0.95) - 1)]

summary = {"axes": {}}
for axis in AXES:
    pool = json.loads((R / f"pool_{axis}.json").read_text(encoding="utf-8"))
    ctrl = {qid: {"final_rank": rec["pool_rank"]} for qid, rec in pool.items()}
    n = len(pool)
    rows = {}
    for rr in RRS:
        d = json.loads((R / f"rr_{axis}_{rr}.json").read_text(encoding="utf-8"))
        p50, p95 = lats(d)
        rows[rr] = {"metrics": metrics(d["per_question"]), "degraded": d["degraded"],
                    "p50_ms": p50, "p95_ms": p95}
    # 不重排对照
    ctrl_m = metrics(ctrl)
    base = rows["zhipu"]["metrics"]
    print(f"\n===== {axis} 轴（n={n}，不重排对照 recall@8={ctrl_m['recall@8']} MRR@8={ctrl_m['mrr@8']}） =====")
    print(f"{'重排器':<10}{'recall@8':>9}{'recall@5':>9}{'recall@1':>9}{'MRR@8':>8}{'p50':>7}{'p95':>7}{'降级':>5}  vs基线 / vs不重排")
    for rr in RRS:
        m = rows[rr]["metrics"]
        pv_base = paired(json_rr(axis, "zhipu"), json_rr(axis, rr)) if rr != "zhipu" else None
        pv_ctrl = paired(ctrl, json_rr(axis, rr))
        note = []
        if rr != "zhipu":
            d8 = round(m["recall@8"] - base["recall@8"], 4)
            dm8 = round(m["mrr@8"] - base["mrr@8"], 4)
            checks = {"rec8_ge+0.03": d8 >= 0.03 - 1e-9, "rec8_not_lower": m["recall@8"] >= base["recall@8"] - 1e-9,
                      "mrr8_ge+0.03": dm8 >= 0.03 - 1e-9,
                      "p_lt_0.05": pv_base["sign_test_p"] is not None and pv_base["sign_test_p"] < 0.05,
                      "p95_le_1.5x": rows[rr]["p95_ms"] <= rows["zhipu"]["p95_ms"] * 1.5}
            adopt = all(checks.values())
            note = [f"Δrec8={d8:+.3f} Δmrr8={dm8:+.3f} p={pv_base['sign_test_p']}",
                    "ADOPT" if adopt else "不采纳（" + "，".join(k for k, ok in checks.items() if not ok) + "）"]
        else:
            note = ["基线"]
        note.append(f"vs不重排 Δrec8={round(m['recall@8'] - ctrl_m['recall@8'], 4):+.3f} "
                    f"p={pv_ctrl['sign_test_p']}")
        print(f"{rr:<10}{m['recall@8']:>9}{m['recall@5']:>9}{m['recall@1']:>9}{m['mrr@8']:>8}"
              f"{rows[rr]['p50_ms']:>7}{rows[rr]['p95_ms']:>7}{rows[rr]['degraded']:>5}  {'; '.join(note)}")
    summary["axes"][axis] = {"control_no_rerank": ctrl_m, "rows": rows,
                             "n": n, "pool_file": str(R / f"pool_{axis}.json")}

(R / "rerank_matrix_summary.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print("\nrerank_matrix_summary.json written")
