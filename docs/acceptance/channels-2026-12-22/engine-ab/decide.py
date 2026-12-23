# 引擎 A/B 判定（预注册线，见 docs/四通道检索与GraphRAG-改造清单.md）：
# BGE 的 recall@5 与 strict@5 ≥ 方舟基线 −0.01，MRR@5 ≥ 基线 −0.02 → 采纳；否则先把数据给用户定。
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
API = Path(r"D:\传智杯\scholar-agent\api")
sys.path.insert(0, str(API))
sys.path.insert(0, str(API / "scripts"))
import eval_channels_ab as ab  # noqa: E402

a = json.loads(Path(r"D:\传智杯\_bge_engine\ab_a\channels_ark.json").read_text(encoding="utf-8"))
b = json.loads(Path(r"D:\传智杯\_bge_engine\ab_b\channels_bge.json").read_text(encoding="utf-8"))
pa, pb = a["configs"]["base"]["per_question"], b["configs"]["base"]["per_question"]
sa, sb = ab.agg(pa), ab.agg(pb)
paired = ab.compare(pb, pa)
print("A 方舟 doubao-embedding-vision :", {k: sa[k] for k in ("recall_at5", "strict_recall_at5", "mrr_at5", "p50_ms", "p95_ms")})
print("B 硅基流动 Pro/BAAI/bge-m3     :", {k: sb[k] for k in ("recall_at5", "strict_recall_at5", "mrr_at5", "p50_ms", "p95_ms")})
print("paired (B vs A)               :", paired)
d_rec = round(sb["recall_at5"] - sa["recall_at5"], 4)
d_str = round(sb["strict_recall_at5"] - sa["strict_recall_at5"], 4)
d_mrr = round(sb["mrr_at5"] - sa["mrr_at5"], 4)
checks = {"recall_ge_base-0.01": d_rec >= -0.01 - 1e-9, "strict_ge_base-0.01": d_str >= -0.01 - 1e-9,
          "mrr_ge_base-0.02": d_mrr >= -0.02 - 1e-9}
print("delta B-A: recall", d_rec, "| strict", d_str, "| MRR", d_mrr)
print("checks:", checks, "| ADOPT" if all(checks.values()) else "| NOT ADOPTED")
print("--- by category (A → B recall@5 / MRR@5):")
for cat in sorted(set(a["configs"]["base"]["by_category"]) | set(b["configs"]["base"]["by_category"])):
    ca, cb = a["configs"]["base"]["by_category"].get(cat, {}), b["configs"]["base"]["by_category"].get(cat, {})
    print(f"  {cat:14s} n={ca.get('n', '?'):>3}  recall {ca.get('recall_at5')} → {cb.get('recall_at5')}   mrr {ca.get('mrr_at5')} → {cb.get('mrr_at5')}")
wins = [q for q in pb if q in pa and pb[q]["rank"] and (not pa[q]["rank"] or pb[q]["rank"] < pa[q]["rank"])]
loss = [q for q in pa if q in pb and pa[q]["rank"] and (not pb[q]["rank"] or pa[q]["rank"] < pb[q]["rank"])]
print("wins:", [(q, pa[q]["rank"], pb[q]["rank"]) for q in wins])
print("losses:", [(q, pa[q]["rank"], pb[q]["rank"]) for q in loss])
Path(r"D:\传智杯\_bge_engine\engine_ab.json").write_text(json.dumps(
    {"ark": sa, "bge": sb, "paired": paired, "delta": {"recall": d_rec, "strict": d_str, "mrr": d_mrr},
     "checks": checks, "adopt": all(checks.values()),
     "by_category_ark": a["configs"]["base"]["by_category"], "by_category_bge": b["configs"]["base"]["by_category"],
     "wins": wins, "losses": loss}, ensure_ascii=False, indent=2), encoding="utf-8")
