"""重排 A/B 评测（方案 §三 第 1 步）：把重排变成可度量的环节。

现有评测的确定性指标只调 hybrid_search（重排不执行）——换重排模型在现有门禁上
零变化。本工具把「hybrid top-20 候选 → 逐配置重排 → 排序质量」放到同一把尺子下：

- 题池：goldset_47q.json 的 questions 字段 + eval_gold 内置 15 题（import 复用，
  按题面去重）；金标匹配复用 eval_gold._strict_hit。
- 候选：每题 hybrid_search top-20；逐配置重排取 top-10。
- 配置矩阵：模型 × {章节前缀 开/关} × {截断 600/1200}，外加不重排对照。
  模型列表按实际供应商探测（--models 可覆盖；智谱 → rerank/rerank-pro，
  SiliconFlow → bge/Qwen3 系列）——方案 §六：型号列表必须对照实际端点。
- 指标：Recall@5 / 严格命中@5（及 @10 参照）/ MRR@5 / nDCG@10 + 每次调用
  p50/p95 延迟、失败数、超时数（失败原因从 indexing._RERANK_LAST_ERROR 归类）。
- 融合侧扫描（只扫参数、不加开关）：RRF k × dense 通道权重；summary_rrf_weight
  开关候选一并扫描（kind=summary 概览块融合后降权——方案 §三.3）。
- 决策：按方案 §三.4 预先写死的规则给出建议（并列保留现模型），连同报告归档
  docs/acceptance/<轮次>/rerank_ab.json。

用法：cd api && ./.venv/Scripts/python scripts/eval_rerank_ab.py \
        --out ../docs/acceptance/<轮次>/rerank_ab.json
可选：--limit N（题池前 N 题冒烟）/ --models a,b / --skip-fusion-sweep / --skip-rerank
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import eval_gold

# ---------- 题池 ----------

def load_pool() -> list[dict]:
    """goldset questions（accepted）+ eval_gold 内置 15 题；按题面精确去重。"""
    raw = json.loads((Path(__file__).parent / "goldset_47q.json").read_text(encoding="utf-8"))
    pool: list[dict] = []
    for q, golds in raw.get("questions", []):
        pool.append({"q": q, "golds": tuple(golds), "src": "goldset_47q"})
    for q, golds in eval_gold._EN_FACTS:
        pool.append({"q": q, "golds": tuple(golds), "src": "eval_gold_en"})
    for q, gold in eval_gold._ZH_FACTS:
        pool.append({"q": q, "golds": (gold,), "src": "eval_gold_zh"})
    seen: set[str] = set()
    out: list[dict] = []
    dropped = 0
    for item in pool:
        if item["q"] in seen:
            dropped += 1
            continue
        seen.add(item["q"])
        out.append(item)
    out.append({"_pool_meta": {"goldset_accepted": len(raw.get("questions", [])),
                               "goldset_rejected": len(raw.get("rejected", [])),
                               "eval_gold_builtin": 15, "duplicates_dropped": dropped,
                               "pool_size": len(out)}})
    return out


# ---------- 指标（与 eval_gold.retrieval_metrics 同口径） ----------

def _wide_hit(golds: tuple[str, ...], text: str) -> bool:
    t = (text or "").lower()
    return any(g.lower() in t for g in golds)


def score_ranking(golds: tuple[str, ...], hits: list[dict]) -> dict:
    """对一段排序（前 10）算 Recall@5 / 严格@5·@10 / MRR@5 / nDCG@10。"""
    top5, top10 = hits[:5], hits[:10]
    hit5 = any(_wide_hit(golds, h.get("text") or "") for h in top5)
    strict5 = any(eval_gold._strict_hit(golds, h.get("text") or "") for h in top5)
    strict10 = any(eval_gold._strict_hit(golds, h.get("text") or "") for h in top10)
    rank5 = next((i + 1 for i, h in enumerate(top5) if _wide_hit(golds, h.get("text") or "")), 0)
    rels = [1.0 if _wide_hit(golds, h.get("text") or "") else 0.0 for h in top10]
    ideal = sorted(rels, reverse=True)
    dcg = sum(rel / (i + 1 if i else 1) ** 0.5 for i, rel in enumerate(rels))
    idcg = sum(rel / (i + 1 if i else 1) ** 0.5 for i, rel in enumerate(ideal)) or 1.0
    return {"hit5": hit5, "strict5": strict5, "strict10": strict10,
            "rr5": 1.0 / rank5 if rank5 else 0.0, "ndcg10": dcg / idcg}


def _agg(rows: list[dict]) -> dict:
    n = len(rows) or 1
    return {"recall_at5": round(sum(r["hit5"] for r in rows) / n, 3),
            "strict_at5": round(sum(r["strict5"] for r in rows) / n, 3),
            "strict_at10": round(sum(r["strict10"] for r in rows) / n, 3),
            "mrr_at5": round(sum(r["rr5"] for r in rows) / n, 3),
            "ndcg_at10": round(sum(r["ndcg10"] for r in rows) / n, 3)}


def _pct(sorted_ms: list[float], p: float) -> float:
    if not sorted_ms:
        return 0.0
    k = (len(sorted_ms) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(sorted_ms) - 1)
    return round(sorted_ms[lo] + (sorted_ms[hi] - sorted_ms[lo]) * (k - lo), 1)


# ---------- 重排配置矩阵 ----------

def _default_models(base_url: str, current: str) -> list[str]:
    """按实际端点给候选型号（方案 §六：必须对照供应商支持情况）。"""
    if "siliconflow" in base_url:
        extras = ["Qwen/Qwen3-Reranker-0.6B", "Qwen/Qwen3-Reranker-4B"]
    elif "bigmodel" in base_url:
        extras = ["rerank-pro"]
    else:
        extras = []
    return [current] + [m for m in extras if m != current]


def _classify_failure() -> str:
    from app.rag import indexing
    err = indexing._RERANK_LAST_ERROR or ""
    return "timeout" if re.search(r"Timeout|timed out", err, re.IGNORECASE) else "error"


def run_rerank_sweep(pool: list[dict], paper_id: str, models: list[str],
                     title_of: dict[str, str]) -> tuple[list[dict], dict[str, list[dict]], dict[str, str]]:
    """逐配置重排 + 不重排对照；返回配置结果列表、每题候选缓存、型号探测结果。"""
    from app.rag import indexing

    hits_by_q: dict[str, list[dict]] = {}
    for item in pool:
        q = item["q"]
        res = indexing.hybrid_search([paper_id], q, top_k=20)
        hits_by_q[q] = res.get("hits", [])
        print(f"  [候选] {len(hits_by_q[q]):>2} 块  {q[:56]}")

    # 型号探测：1 次小调用，不支持的型号如实记入报告后跳过
    usable: list[str] = []
    probe: dict[str, str] = {}
    for m in models:
        out = indexing.rerank_hits("probe", [{"text": "a b c"}, {"text": "d e f"}],
                                   top_k=1, model=m)
        if out is not None:
            usable.append(m)
            probe[m] = "ok"
        else:
            probe[m] = indexing._RERANK_LAST_ERROR or "unavailable"
        print(f"  [探测] {m}: {probe[m][:80]}")

    configs: list[dict] = []
    # 不重排对照：hybrid 融合序直接截断
    rows = []
    for item in pool:
        rows.append(score_ranking(item["golds"], hits_by_q[item["q"]][:10]))
    configs.append({"id": "no_rerank", "model": None, "doc_context": None,
                    "doc_chars": None, "metrics": _agg(rows), "per_question": rows,
                    "latency_ms": {"calls": 0, "failures": 0, "timeouts": 0,
                                   "p50": 0.0, "p95": 0.0, "mean": 0.0}})

    for m in usable:
        for ctx in (False, True):
            for chars in (600, 1200):
                ms: list[float] = []
                fails = timeouts = 0
                rows = []
                for item in pool:
                    q, cand = item["q"], hits_by_q[item["q"]]
                    docs = indexing.build_rerank_docs(cand, chars=chars, with_context=ctx,
                                                      title_of=title_of)
                    t0 = time.perf_counter()
                    out = indexing.rerank_hits(q, cand, top_k=10, model=m, documents=docs)
                    dt = (time.perf_counter() - t0) * 1000
                    if out is None:
                        ms.append(dt)
                        fails += 1
                        timeouts += _classify_failure() == "timeout"
                        rows.append(score_ranking(item["golds"], cand[:10]))  # 降级=融合序
                        continue
                    ms.append(dt)
                    rows.append(score_ranking(item["golds"], out))
                s = sorted(ms)
                configs.append({
                    "id": f"rerank::{m}::ctx={'on' if ctx else 'off'}::chars={chars}",
                    "model": m, "doc_context": ctx, "doc_chars": chars,
                    "metrics": _agg(rows), "per_question": rows,
                    "latency_ms": {"calls": len(ms), "failures": fails, "timeouts": timeouts,
                                   "p50": _pct(s, 0.5), "p95": _pct(s, 0.95),
                                   "mean": round(sum(s) / len(s), 1) if s else 0.0},
                })
                c = configs[-1]
                print(f"  [配置] {c['id']}: mrr@5={c['metrics']['mrr_at5']} "
                      f"r@5={c['metrics']['recall_at5']} strict@5={c['metrics']['strict_at5']} "
                      f"p95={c['latency_ms']['p95']}ms fail={fails}")
    return configs, hits_by_q, probe


# ---------- 融合侧扫描（RRF k / dense 权重 / summary 降权） ----------

def run_fusion_sweep(pool: list[dict], paper_id: str) -> list[dict]:
    from app.rag import indexing

    grid = ([{"rrf_k": k, "dense_weight": w, "summary_weight": 1.0}
             for k in (20, 60, 120) for w in (0.5, 1.0, 2.0)]
            + [{"rrf_k": 60, "dense_weight": 1.0, "summary_weight": sw}
               for sw in (0.0, 0.25, 0.5)])
    out: list[dict] = []
    for g in grid:
        rows = []
        for item in pool:
            res = indexing.hybrid_search([paper_id], item["q"], top_k=10, rrf_k=g["rrf_k"],
                                         dense_weight=g["dense_weight"],
                                         summary_weight=g["summary_weight"])
            rows.append(score_ranking(item["golds"], res.get("hits", [])))
        rec = {"id": (f"fusion::k={g['rrf_k']}::dw={g['dense_weight']}"
                      f"::sw={g['summary_weight']}"), **g, "metrics": _agg(rows)}
        out.append(rec)
        print(f"  [融合] {rec['id']}: mrr@5={rec['metrics']['mrr_at5']} "
              f"r@5={rec['metrics']['recall_at5']}")
    return out


# ---------- 决策（方案 §三.4 规则预先写死） ----------

def decide(configs: list[dict]) -> dict:
    """采纳条件：Recall@5 与严格命中不低于基线、MRR@5 绝对提升 ≥0.03、
    p95 延迟 ≤ 基线 1.5 倍、零超时；并列保留基线（现模型）。"""
    base = next((c for c in configs if c["id"] == "no_rerank"), None)
    cur = next((c for c in configs if c["model"] and c["doc_context"] is False
                and c["doc_chars"] == 1200), None)
    if cur is None or base is None:
        return {"adopted": None, "reason": "基线配置缺失"}
    bm, bp = cur["metrics"], cur["latency_ms"]
    rows = []
    adopted, reason = cur["id"], "现模型默认参数即基线（无更优候选）"
    for c in configs:
        if c["id"] in ("no_rerank", cur["id"]) or not c["model"]:
            continue
        m, lat = c["metrics"], c["latency_ms"]
        meets = {
            "recall_at5>=base": m["recall_at5"] >= bm["recall_at5"],
            "strict_at5>=base": m["strict_at5"] >= bm["strict_at5"],
            "mrr_gain>=0.03": round(m["mrr_at5"] - bm["mrr_at5"], 3) >= 0.03,
            "p95<=1.5x": lat["p95"] <= bp["p95"] * 1.5,
            "zero_timeout": lat["timeouts"] == 0,
        }
        rows.append({"id": c["id"], "meets": meets, "all": all(meets.values()),
                     "mrr_delta": round(m["mrr_at5"] - bm["mrr_at5"], 3),
                     "ndcg_delta": round(m["ndcg_at10"] - bm["ndcg_at10"], 3)})
        if (all(meets.values()) and m["mrr_at5"] > bm["mrr_at5"]
                and (adopted == cur["id"]
                     or m["mrr_at5"] > next(x["metrics"]["mrr_at5"]
                                            for x in configs if x["id"] == adopted))):
            # 并列（MRR 相同）保留基线；否则取 MRR 最高者
            adopted, reason = c["id"], "满足全部采纳条件（方案 §三.4）"
    return {"baseline": cur["id"], "no_rerank_control": base["id"],
            "adopted": adopted, "reason": reason, "candidates": rows}


def decide_switches(configs: list[dict], fusion: list[dict], current_model: str) -> dict:
    """开关候选生效判定（默认全部保持关闭，除非同模型内严格更优）：
    rerank_doc_context / rerank_doc_chars——同模型下 MRR@5 提升且 r@5、strict@5 不降；
    summary_rrf_weight——融合侧 MRR@5 提升且 r@5、strict@5 不降（对照 k=60/dw=1.0/sw=1.0）。"""
    cur_model_cfgs = [c for c in configs if c["model"] == current_model]
    base = next((c for c in cur_model_cfgs if c["doc_context"] is False
                 and c["doc_chars"] == 1200), None)
    out: dict[str, dict] = {}
    if base:
        bm = base["metrics"]

        def _better(m: dict) -> bool:
            return (m["mrr_at5"] > bm["mrr_at5"]
                    and m["recall_at5"] >= bm["recall_at5"]
                    and m["strict_at5"] >= bm["strict_at5"])

        best_ctx = [c for c in cur_model_cfgs if c["doc_context"] and _better(c["metrics"])]
        out["rerank_doc_context"] = {
            "enable": bool(best_ctx),
            "evidence": max((c["metrics"]["mrr_at5"] for c in best_ctx), default=bm["mrr_at5"]),
            "baseline_mrr": bm["mrr_at5"]}
        best_chars = [c for c in cur_model_cfgs if c["doc_chars"] == 600 and _better(c["metrics"])]
        out["rerank_doc_chars"] = {
            "enable": bool(best_chars), "proposed_value": 600,
            "evidence": max((c["metrics"]["mrr_at5"] for c in best_chars), default=bm["mrr_at5"]),
            "baseline_mrr": bm["mrr_at5"]}
    fb = next((g for g in fusion if g["rrf_k"] == 60 and g["dense_weight"] == 1.0
               and g["summary_weight"] == 1.0), None)
    if fb:
        fm = fb["metrics"]
        cands = [g for g in fusion if g["summary_weight"] < 1.0
                 and g["rrf_k"] == 60 and g["dense_weight"] == 1.0
                 and g["metrics"]["mrr_at5"] > fm["mrr_at5"]
                 and g["metrics"]["recall_at5"] >= fm["recall_at5"]
                 and g["metrics"]["strict_at5"] >= fm["strict_at5"]]
        best_sw = min((g["summary_weight"] for g in cands), default=None)
        out["summary_rrf_weight"] = {
            "enable": bool(cands), "proposed_value": best_sw,
            "baseline_mrr": fm["mrr_at5"],
            "evidence": max((g["metrics"]["mrr_at5"] for g in cands), default=fm["mrr_at5"])}
    out["_rule"] = ("同模型/同融合基线下 MRR@5 严格提升且 Recall@5、严格@5 不降才打开；"
                    "否则保持默认（方案 §三.3「A/B 证明有效才打开」）")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="重排 A/B 评测（hybrid top-20 候选逐配置重排）")
    ap.add_argument("--out", default="", help="报告 JSON 路径（docs/acceptance/<轮次>/rerank_ab.json）")
    ap.add_argument("--paper", default="")
    ap.add_argument("--models", default="", help="逗号分隔候选型号（默认按端点探测）")
    ap.add_argument("--limit", type=int, default=0, help="题池前 N 题（冒烟用）")
    ap.add_argument("--skip-fusion-sweep", action="store_true")
    ap.add_argument("--skip-rerank", action="store_true", help="只跑融合侧扫描")
    args = ap.parse_args()

    from app import db
    from app.config import settings

    db.init_db()
    paper_id = args.paper or eval_gold.pick_paper()
    pool_all = load_pool()
    meta = pool_all.pop()["_pool_meta"]
    pool = pool_all[:args.limit] if args.limit else pool_all
    print(f"题池 {len(pool)} 题（{meta}）")

    title_of = {r["id"]: (r["title"] or "") for r in db.query("SELECT id, title FROM papers")}

    report: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "paper_id": paper_id,
                    "pool_meta": meta, "pool_used": len(pool),
                    "rerank_base_url": settings.rerank_base_url,
                    "rerank_model_current": settings.rerank_model,
                    "embedding_model": settings.embedding_model}

    configs: list[dict] = []
    if not args.skip_rerank:
        models = ([m.strip() for m in args.models.split(",") if m.strip()]
                  or _default_models(settings.rerank_base_url, settings.rerank_model))
        print(f"重排候选型号：{models}")
        configs, _, probe = run_rerank_sweep(pool, paper_id, models, title_of)
        report["rerank_configs"] = configs
        report["model_probe"] = probe   # 型号可用性对照实际供应商（方案 §六）
        report["decision"] = decide(configs)

    fusion: list[dict] = []
    if not args.skip_fusion_sweep:
        print("融合侧扫描（RRF k / dense 权重 / summary 降权）…")
        fusion = run_fusion_sweep(pool, paper_id)
        report["fusion_sweep"] = fusion

    if configs:
        report["switch_verdicts"] = decide_switches(
            configs, fusion, settings.rerank_model)

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写出：{out}")
    if report.get("decision"):
        d = report["decision"]
        print(f"\n== 重排决策 ==\n  基线 {d['baseline']}\n  采纳 {d['adopted']}（{d['reason']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
