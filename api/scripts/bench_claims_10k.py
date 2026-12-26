#!/usr/bin/env python
"""V2 修复四轮：1 万条 claim 的关系判定压测（纯规则档，0 次 LLM）。

候选对策略（先说明，再压测）：
- 全两两比对 N² = n(n-1)/2 ≈ 5000 万对，纯 Python 规则（每对几十微秒）也要小时级，
  **不可行**；
- 采用与 memory/conflict._share_subject 同口径的「同主体粗筛」：归一文本共享任一
  4-gram（CJK/拉丁统一）即入候选。实现为 4-gram 倒排索引（gram → claim 序号表），
  桶内两两组合去重后即候选对；
- 高频 gram（桶 > cap=120，如「准确率为」「翻译任务」这类指标/句式 gram）无区分度，
  整桶跳过——IDF 思想：既控组合成本，也避免「人人共享」的 gram 制造海量 none 对。
  cap 的代价如实报告：被跳过的桶与因此漏掉的组内对不再进候选（宁可漏，不误报的
  同款口径；真实落库路径 _relate_new_claim 只比同论文池 ≤50 条，不存在此问题）。

1 万条 claim 的构造方式（**全合成，非真实数据**）：固定种子（seed=20261226）可复现。
以「组」为单位生成——每组固定（主体 × 数据集 × 指标 × 句型），组内 2–4 条变体：
同模板换值（contradicts 候选）、微改述/语序换（replicates 候选）、区间对（supports
候选）、范围扩展对（extends 候选）、跨主体干扰对（none）。模板与词表取自
goldset_relations.json / goldset_conflicts.json 同款论断句式（Attention is All You
Need / BERT / ResNet / LightGCN / Whisper 等域），数值由随机数发生器合成——
**没有任何一条来自真实论文或真实回答**。

报告：粗筛后候选对数、规则判定总耗时、单对 p50/p95、峰值内存（tracemalloc 单独
第二遍测，避免拖慢计时）、规则档命中分布。

用法：cd api && python scripts/bench_claims_10k.py [--n 10000] [--out 路径.json]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
GRAM_CAP = 120          # 高频 gram 桶上限（见模块 docstring 的 IDF 说明）
SEED = 20261226

# ---- 合成论断词表（句式取自金标同款域；数值全部随机合成）----
_SUBJECTS = ["BERT-base", "BERT-large", "Transformer big", "Transformer base", "ResNet-50",
             "ViT-B/16", "ALBERT-base", "LightGCN", "SASRec", "Whisper small", "T5-base",
             "GPT-2", "ConvS2S", "GNMT + RL", "DistilBERT", "MobileNetV2"]
_DATASETS = ["ImageNet", "GLUE", "WMT 2014 英德翻译任务", "WMT 2014 英译法翻译任务",
             "Amazon-Book", "MovieLens-1M", "LibriSpeech test-clean", "CIFAR-10",
             "WikiText-103", "SQuAD 验证集"]
# (指标名, 值域下界, 值域上界, 小数位, 是否百分数)
_METRICS = [("top-1 准确率", 65, 85, 1, True), ("平均分", 75, 90, 1, False),
            ("BLEU 分数", 20, 42, 1, False), ("Recall@20", 0.03, 0.09, 3, False),
            ("NDCG@10", 0.15, 0.35, 3, False), ("WER", 2, 12, 1, True),
            ("困惑度", 15, 60, 1, False), ("EM", 70, 85, 1, False)]
_TPL_ZH = ["{s} 在 {d} 上的 {m} 为 {v}", "{s} 在 {d} 上取得 {v} 的 {m}",
           "{s} 的 {d} {m}达到 {v}", "在 {d} 上，{s} 的 {m}是 {v}"]
_TPL_EN = ["{s} achieves {v} {m} on {d}", "{s} reaches a {m} of {v} on {d}"]


def _value(rng: random.Random, mi: int) -> str:
    _name, lo, hi, nd, pct = _METRICS[mi]
    v = round(rng.uniform(lo, hi), nd)
    return f"{v}%" if pct else str(v)


def _fmt(rng: random.Random, tpl: str, s: str, d: str, m: str, v: str) -> str:
    del rng   # 保留签名便于以后按句型微调措辞
    return tpl.format(s=s, d=d, m=m, v=v)


def build_claims(n: int) -> list[str]:
    """按「组」生成 n 条合成论断（同组 = 同主体同数据集同指标，2–4 条变体）。

    组内变体的关系真值由构造保证（值不同→contradicts 候选、改述→replicates、
    区间→supports、扩展→extends、跨组→none），但压测只报告规则命中分布，
    不另算 P/R（P/R 见 eval_relations.py 的金标口径）。"""
    rng = random.Random(SEED)
    texts: list[str] = []
    seen: set[str] = set()
    while len(texts) < n:
        s = rng.choice(_SUBJECTS)
        d = rng.choice(_DATASETS)
        mi = rng.randrange(len(_METRICS))
        m = _METRICS[mi][0]
        base_tpl = rng.choice(_TPL_ZH + _TPL_EN)
        v0 = _value(rng, mi)
        t0 = _fmt(rng, base_tpl, s, d, m, v0)
        group = [t0]
        seen.add(t0.lower())
        for variant in range(rng.randrange(1, 4)):   # 组内 1–3 条变体
            kind = rng.random()
            if kind < 0.30:      # 同模板换值 → contradicts 候选
                tpl, v = base_tpl, _value(rng, mi)
            elif kind < 0.50:    # 微改述同值 → replicates 候选
                tpl = rng.choice([t for t in _TPL_ZH + _TPL_EN if t != base_tpl])
                v = v0
            elif kind < 0.65:    # 区间对 → supports 候选（点值 + 含它的区间）
                tpl = rng.choice(_TPL_ZH[:2])
                lo = round(rng.uniform(_METRICS[mi][1], float(v0.rstrip("%")) - 1), 1)
                hi = round(float(v0.rstrip("%")) + rng.uniform(1, 4), 1)
                v = f"{lo}% 到 {hi}% 之间" if _METRICS[mi][4] else f"{lo} 到 {hi} 之间"
            elif kind < 0.85:    # 范围扩展 → extends 候选（多数据集 + 也）
                d2 = rng.choice([x for x in _DATASETS if x != d])
                tpl = rng.choice(_TPL_ZH[:2])
                v = v0
            else:                # 跨主体干扰 → none
                s2 = rng.choice([x for x in _SUBJECTS if x != s])
                s, tpl, v = s2, base_tpl, _value(rng, mi)
            # 扩展对把数据集写成「{d} 与 {d2}」；其余变体沿用组定义
            text = _fmt(rng, tpl, s, d, m, v)
            if kind >= 0.65 and kind < 0.85:
                text = text.replace(d, f"{d} 与 {d2}", 1).replace("为", "也为", 1) \
                    if "为" in text else text.replace("达到", "也达到", 1)
            key = text.lower()
            if key not in seen:
                seen.add(key)
                group.append(text)
        texts.extend(group[:max(0, n - len(texts))])
    return texts[:n]


def coarse_candidates(norms: list[str]) -> tuple[set[tuple[int, int]], dict]:
    """同主体粗筛：4-gram 倒排索引 + 高频桶跳过（口径见模块 docstring）。"""
    index: dict[str, list[int]] = {}
    for i, norm in enumerate(norms):
        grams = {norm[j:j + 4] for j in range(max(1, len(norm) - 3))}
        for g in grams:
            index.setdefault(g, []).append(i)
    big = {g for g, ids in index.items() if len(ids) > GRAM_CAP}
    pairs: set[tuple[int, int]] = set()
    for g, ids in index.items():
        if g in big:
            continue
        for a in range(len(ids)):
            ia = ids[a]
            for b in range(a + 1, len(ids)):
                ib = ids[b]
                pairs.add((ia, ib) if ia < ib else (ib, ia))
    stats = {"grams_total": len(index), "grams_skipped_high_freq": len(big),
             "gram_cap": GRAM_CAP}
    return pairs, stats


def _judge(pairs: set[tuple[int, int]], texts: list[str]) -> tuple[Counter, list[int]]:
    """逐候选对跑 rule_relation；返回（关系分布, 每对耗时 ns 列表）。"""
    from app.rag.claims.relations import rule_relation
    dist: Counter = Counter()
    lat: list[int] = []
    for ia, ib in pairs:
        ta, tb = texts[ia], texts[ib]
        t0 = time.perf_counter_ns()
        rel = rule_relation(ta, tb)
        lat.append(time.perf_counter_ns() - t0)
        dist[rel["relation"] if rel else "none"] += 1
    return dist, lat


def _percentile(sorted_vals: list[int], q: float) -> float:
    return sorted_vals[min(len(sorted_vals) - 1, int(q * len(sorted_vals)))]


def main() -> int:
    ap = argparse.ArgumentParser(description="1 万 claim 关系判定压测（规则档，0 次 LLM）")
    ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    t0 = time.perf_counter()
    texts = build_claims(args.n)
    from app.rag.claims.extract import normalize_claim_text
    norms = [normalize_claim_text(t) for t in texts]
    build_s = time.perf_counter() - t0

    # ---- 计时遍：粗筛 + 规则判定（perf_counter，无 tracemalloc 干扰）----
    t1 = time.perf_counter()
    pairs, gram_stats = coarse_candidates(norms)
    coarse_s = time.perf_counter() - t1
    t2 = time.perf_counter()
    dist, lat_ns = _judge(pairs, texts)
    judge_s = time.perf_counter() - t2

    # ---- 内存遍：同样流程重跑一遍开 tracemalloc（只测峰值，不用于计时）----
    tracemalloc.start()
    pairs2, _ = coarse_candidates(norms)
    _judge(pairs2, texts)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    lat_sorted = sorted(lat_ns)
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "n_claims": len(texts),
        "construction": {
            "synthetic": True,
            "seed": SEED,
            "note": "全合成：按（主体×数据集×指标×句型）分组生成 2–4 条组内变体；"
                    "句式取金标同款论断域，数值由 random.Random(20261226) 合成，"
                    "无任何真实论文/真实回答数据",
            "unique_norm_texts": len(set(norms)),
            "build_seconds": round(build_s, 3),
        },
        "candidate_strategy": {
            "all_pairs_n2": len(texts) * (len(texts) - 1) // 2,
            "method": "同主体粗筛（memory/conflict._share_subject 同口径：共享任一 4-gram）；"
                      "4-gram 倒排索引，桶 >120 的高频 gram 整桶跳过（IDF）",
            **gram_stats,
            "candidate_pairs": len(pairs),
            "coarse_seconds": round(coarse_s, 3),
        },
        "rule_judging": {
            "total_seconds": round(judge_s, 3),
            "pairs_per_second": round(len(pairs) / judge_s) if judge_s else None,
            "latency_us": {
                "p50": round(_percentile(lat_sorted, 0.50) / 1000, 1),
                "p95": round(_percentile(lat_sorted, 0.95) / 1000, 1),
                "mean": round(sum(lat_ns) / len(lat_ns) / 1000, 1) if lat_ns else None,
            },
        },
        "peak_memory_mb": round(peak / (1024 * 1024), 1),
        "relation_distribution": dict(dist),
        "hit_rate": round(sum(v for k, v in dist.items() if k != "none") / max(1, len(pairs)), 3),
        "reading": "N² 不可行 → 同主体 4-gram 粗筛控候选；高频 gram 桶跳过会漏掉部分组内对"
                   "（hits 里 contradicts/replicates 计数因此低于构造真值，如实报告）；"
                   "峰值内存是「粗筛索引 + 规则判定」二遍法（tracemalloc 单独测，不影响计时遍）。",
    }
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写 {out}")
    print(f"{len(texts)} 条合成 claim（种子 {SEED}）· N²={report['candidate_strategy']['all_pairs_n2']:,}"
          f" → 粗筛候选 {len(pairs):,} 对（gram 桶 {gram_stats['grams_total']}，"
          f"跳过高频 {gram_stats['grams_skipped_high_freq']}），粗筛 {coarse_s:.2f}s")
    print(f"规则判定 {judge_s:.2f}s（{report['rule_judging']['pairs_per_second']:,} 对/s · "
          f"p50 {report['rule_judging']['latency_us']['p50']}µs · "
          f"p95 {report['rule_judging']['latency_us']['p95']}µs）· 峰值内存 {report['peak_memory_mb']}MB")
    print(f"命中分布 {dict(dist)} · 命中率 {report['hit_rate']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
