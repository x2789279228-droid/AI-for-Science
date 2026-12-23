#!/usr/bin/env python
"""四通道检索 A/B（预注册协议——本脚本只按规则出结论，不许事后解读）。

预注册判定线（跑前写定，见 docs/四通道检索与GraphRAG-改造清单.md §评测协议）：
  MRR@5 或 recall@5 绝对提升 ≥ 0.03，且 recall@5 与 strict@5 不降，且配对符号检验 p < 0.05，
  且 p95 延迟 ≤ 基线 1.5 倍；开了视觉通道的配置另加 figure_trap 保持全命中。
  过线 → 报告标 adopt（可改默认开）；不过线 → 「已实现、默认关」，如实入册。

矩阵（同进程、同一份查询向量：嵌入接口有运行间抖动——86 题里约 20 题排序漂移、MRR ±0.01，
跨进程比较会被噪声淹没，所以每个问题的查询向量只向嵌入接口取一次，各配置共用）：
  base               bm25 + dense（现行为）
  kg_only            图通道单独排序（诊断：不进融合时自身排到哪）
  kg@w               + 图通道，w ∈ {0.3, 0.6, 1.0}
  kg_noexpand@0.6    图通道消融：关一跳扩展
  kg_nocomm@0.6      图通道消融：关社区摘要锚点加成
  visual@w           + 视觉通道（隔离库里没有视觉向量时该配置如实缺席）
  both@w             + 图 + 视觉（同权重）
引擎 A/B：两份隔离副本各跑一遍（--tag），再 --compare a.json b.json 按题配对。

用法：
  cd api && uv run python scripts/eval_channels_ab.py --out ../docs/acceptance/channels-<日期> [--data-dir <快照目录>]
  cd api && uv run python scripts/eval_channels_ab.py --compare a.json b.json
隔离运行：把 --data-dir（缺省 data-real）的库与文档复制到 <out>/_isolated/ 再跑，不写原库。
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import eval_gold as eg

MIN_GAIN = 0.03
P_MAX = 0.05
LATENCY_MAX_RATIO = 1.5
WEIGHTS = (0.3, 0.6, 1.0)
TOP_K = 10


def _rr(rank: int) -> float:
    return 1.0 / rank if rank and rank <= 5 else 0.0


# ---------- 配置矩阵 ----------

def configs() -> list[dict]:
    out = [{"name": "base", "kg": False, "visual": False}]
    out.append({"name": "kg_only", "kg": "only"})
    for w in WEIGHTS:
        out.append({"name": f"kg@{w}", "kg": True, "visual": False, "kg_w": w})
    out.append({"name": "kg_noexpand@0.6", "kg": True, "visual": False, "kg_w": 0.6, "expand": False})
    out.append({"name": "kg_nocomm@0.6", "kg": True, "visual": False, "kg_w": 0.6, "communities": False})
    for w in WEIGHTS:
        out.append({"name": f"visual@{w}", "kg": False, "visual": True, "visual_w": w})
        out.append({"name": f"both@{w}", "kg": True, "visual": True, "kg_w": w, "visual_w": w})
    return out


def _prepare_entries(entries: list[dict]) -> list[dict]:
    """题库行：papers / evidence 可能是 JSON 字符串（金标文件的存法），统一成列表并解析论文 id。"""
    out = []
    for e in entries:
        ev = e.get("evidence") or []
        if isinstance(ev, str):
            ev = json.loads(ev)
        papers = e.get("papers") or []
        if isinstance(papers, str):
            papers = json.loads(papers)
        pids = eg.resolve_goldset_papers(papers)
        if not ev or not pids:
            continue
        out.append({**e, "evidence": ev, "pids": pids})
    return out


def run_config(cfg: dict, entries: list[dict], indexing, settings) -> dict[str, dict]:
    """跑一个配置 → {题 id: {rank, rank_strict, ms, channels}}。"""
    real_kg = indexing.kg_search
    if cfg.get("kg") is True and ("expand" in cfg or "communities" in cfg):
        ex, cm = cfg.get("expand", True), cfg.get("communities", True)
        indexing.kg_search = lambda pids, q, top_k=20, _r=real_kg: _r(pids, q, top_k, expand=ex, communities=cm)
    settings.kg_search_enabled = cfg.get("kg") is True
    settings.kg_channel_weight = cfg.get("kg_w", 0.5)
    settings.visual_channel_enabled = bool(cfg.get("visual"))
    settings.visual_channel_weight = cfg.get("visual_w", 0.5)
    out: dict[str, dict] = {}
    try:
        for e in entries:
            t0 = time.perf_counter()
            if cfg.get("kg") == "only":
                hits = real_kg(e["pids"], e["question"], TOP_K)
                channels = ["kg_only"]
            else:
                res = indexing.hybrid_search(e["pids"], e["question"], top_k=TOP_K)
                hits, channels = res.get("hits", []), res.get("channels", [])
            ms = (time.perf_counter() - t0) * 1000
            rank = rank_s = 0
            for i, h in enumerate(hits, 1):
                if not rank and eg.hit_by_block_or_quote(e["evidence"], h):
                    rank = i
                if not rank_s and eg.hit_by_block_or_quote(e["evidence"], h, strict=True):
                    rank_s = i
            out[e["id"]] = {"hit5": bool(rank and rank <= 5), "strict5": bool(rank_s and rank_s <= 5),
                            "rank": rank if rank <= 5 else 0, "rank_strict": rank_s if rank_s <= 5 else 0,
                            "first_hit_rank": rank, "ms": round(ms, 1), "channels": channels,
                            "category": e.get("category", "")}
    finally:
        indexing.kg_search = real_kg
    return out


def agg(per_q: dict[str, dict]) -> dict:
    recs = list(per_q.values())
    st = eg.retrieval_stats(recs)
    ms = sorted(r["ms"] for r in recs)
    st["p50_ms"] = round(statistics.median(ms), 1) if ms else 0.0
    st["p95_ms"] = round(ms[min(len(ms) - 1, int(len(ms) * 0.95))], 1) if ms else 0.0
    return st


def by_category(per_q: dict[str, dict]) -> dict:
    cats: dict[str, list] = {}
    for r in per_q.values():
        cats.setdefault(r["category"], []).append(r)
    return {c: eg.retrieval_stats(rs) for c, rs in sorted(cats.items())}


def compare(cand: dict[str, dict], base: dict[str, dict]) -> dict:
    from eval_rerank_ab import paired_stats
    ids = sorted(set(cand) & set(base))
    paired = paired_stats([_rr(cand[i]["rank"] or cand[i]["first_hit_rank"]) for i in ids],
                          [_rr(base[i]["rank"] or base[i]["first_hit_rank"]) for i in ids])
    wins = [i for i in ids if (cand[i]["rank"] or cand[i]["first_hit_rank"] or 99)
            < (base[i]["rank"] or base[i]["first_hit_rank"] or 99)]
    losses = [i for i in ids if (cand[i]["rank"] or cand[i]["first_hit_rank"] or 99)
              > (base[i]["rank"] or base[i]["first_hit_rank"] or 99)]
    return {**paired, "better_questions": wins, "worse_questions": losses}


def decide(cand: dict, base: dict, paired: dict, *, trap: tuple[float, float] | None) -> dict:
    """预注册采纳判定（不许事后改）。trap = (候选 figure_trap 召回, 基线 figure_trap 召回)。"""
    mrr_gain = round(cand["mrr_at5"] - base["mrr_at5"], 4)
    rec_gain = round(cand["recall_at5"] - base["recall_at5"], 4)
    p95_ratio = round(cand["p95_ms"] / base["p95_ms"], 3) if base.get("p95_ms") else None
    checks = {
        "gain_ge_0.03": max(mrr_gain, rec_gain) >= MIN_GAIN - 1e-9,
        "recall_not_lower": cand["recall_at5"] >= base["recall_at5"] - 1e-9,
        "strict_not_lower": cand["strict_recall_at5"] >= base["strict_recall_at5"] - 1e-9,
        "sign_test_p_lt_0.05": paired["sign_test_p"] is not None and paired["sign_test_p"] < P_MAX,
        "p95_latency_le_1.5x": p95_ratio is not None and p95_ratio <= LATENCY_MAX_RATIO,
    }
    if trap is not None:
        checks["figure_trap_kept"] = trap[0] >= trap[1] - 1e-9 and trap[0] >= 1.0 - 1e-9
    return {"adopt": all(checks.values()), "checks": checks, "mrr_gain": mrr_gain,
            "recall_gain": rec_gain, "p95_latency_ratio": p95_ratio}


def _trap_recall(per_q: dict[str, dict]) -> float:
    recs = [r for r in per_q.values() if r["category"] == "figure_trap"]
    return eg.retrieval_stats(recs)["recall_at5"] if recs else 1.0


def _md(report: dict) -> str:
    lines = ["# 四通道检索 A/B 报告", "",
             f"- 题库：{report['n_questions']} 题可评（{report['goldset']}）",
             f"- 隔离库：`{report['isolated']}`",
             f"- 实体图：{report['kg']}", f"- 视觉索引：{report['visual']}", "",
             "| 配置 | recall@5 | strict@5 | MRR@5 | ΔMRR | 胜/负 | p | p95 ms | 判定 |", "|---|---|---|---|---|---|---|---|---|"]
    for name, r in report["configs"].items():
        s, d = r["stats"], r.get("decision") or {}
        verdict = "—" if not d else ("**adopt**" if d["adopt"] else "不采纳（" + "，".join(
            k for k, ok in d["checks"].items() if not ok) + "）")
        lines.append(f"| {name} | {s['recall_at5']} | {s['strict_recall_at5']} | {s['mrr_at5']} | "
                     f"{d.get('mrr_gain', '')} | {r.get('paired', {}).get('wins', '')}/"
                     f"{r.get('paired', {}).get('losses', '')} | {r.get('paired', {}).get('sign_test_p', '')} | "
                     f"{s['p95_ms']} | {verdict} |")
    lines += ["", "## 结论", ""]
    adopted = [n for n, r in report["configs"].items() if (r.get("decision") or {}).get("adopt")]
    lines.append("- 过线（可改默认开）：" + (", ".join(f"`{n}`" for n in adopted) if adopted else "无"))
    lines.append("- 未过线：已实现、默认关（开关见 .env.example 的 KG_* / VISUAL_*）。")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="四通道检索 A/B（规则预注册）")
    ap.add_argument("--out", default="")
    ap.add_argument("--goldset", default="scripts/goldset_core.json")
    ap.add_argument("--data-dir", default="", help="隔离复制的来源库目录（缺省 data-real）")
    ap.add_argument("--build-visual", action="store_true", help="先给隔离库回填视觉向量（多模态端点，按配额）")
    ap.add_argument("--tag", default="run", help="本次运行的标签（引擎 A/B 时两份副本各一个）")
    ap.add_argument("--compare", nargs=2, default=None, metavar=("A_JSON", "B_JSON"),
                    help="比较两次运行的逐题记录（引擎 A/B）：按题配对")
    args = ap.parse_args()

    if args.compare:
        a = json.loads(Path(args.compare[0]).read_text(encoding="utf-8"))["configs"]["base"]["per_question"]
        b = json.loads(Path(args.compare[1]).read_text(encoding="utf-8"))["configs"]["base"]["per_question"]
        res = {"a": agg(a), "b": agg(b), "paired": compare(b, a)}
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    out_dir = Path(args.out) if args.out else Path.cwd() / "channels_ab_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    src = Path(args.data_dir) if args.data_dir else None
    iso = eg._setup_isolation(out_dir, src=src)     # 必须先于 app 导入：config 首次导入读 env

    from app import db
    from app.config import settings
    from app.rag import indexing, kg

    db.init_db()
    gp = Path(args.goldset)
    if not gp.is_absolute() and not gp.exists():
        gp = Path(__file__).resolve().parent / Path(args.goldset).name
    entries = _prepare_entries(eg.load_goldset(gp))
    print(f"[isolate] SCHOLAR_DATA_DIR → {iso} · 可评 {len(entries)} 题")

    # 前置资产如实交代：实体图（缺则按规则档确定性构建）；视觉向量（缺则视觉配置缺席，或 --build-visual）
    if not kg.store.stats()["built"]:
        print("[kg] 隔离库没有实体图 → 规则档构建（零 LLM）")
        kg.build_all(use_llm=False)
    if args.build_visual:
        print("[visual] 回填视觉向量…")
        indexing.backfill_visual(progress=lambda m: print("  " + m, flush=True))
    kg_stats, vis_status = kg.store.stats(), indexing.visual_status()
    print(f"[kg] entities={kg_stats['entities']} edges={kg_stats['edges']} communities={kg_stats['communities']}")
    print(f"[visual] available={vis_status['available']} rows(current model)={vis_status['current']}")

    run_config(configs()[0], entries, indexing, settings)        # 预热：块矩阵 / 查询向量缓存
    results: dict[str, dict] = {}
    t0 = time.time()
    for cfg in configs():
        t1 = time.time()
        results[cfg["name"]] = run_config(cfg, entries, indexing, settings)
        print(f"[{cfg['name']}] {round(time.time() - t1, 1)}s · {agg(results[cfg['name']])}")
    base = results["base"]
    report: dict = {"goldset": str(gp), "n_questions": len(entries), "isolated": str(iso),
                    "tag": args.tag, "embedding_model": settings.embedding_model,
                    "kg": {k: kg_stats[k] for k in ("entities", "edges", "communities", "by_source")},
                    "visual": vis_status, "elapsed_s": round(time.time() - t0, 1),
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"), "configs": {}}
    for name, per_q in results.items():
        entry = {"stats": agg(per_q), "by_category": by_category(per_q), "per_question": per_q}
        if name != "base":
            entry["paired"] = compare(per_q, base)
            trap = (_trap_recall(per_q), _trap_recall(base)) if name.startswith(("visual", "both")) else None
            entry["decision"] = decide(entry["stats"], agg(base), entry["paired"], trap=trap)
        report["configs"][name] = entry
    (out_dir / f"channels_{args.tag}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md = _md(report)
    (out_dir / f"channels_{args.tag}.md").write_text(md, encoding="utf-8")
    print("\n" + md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
