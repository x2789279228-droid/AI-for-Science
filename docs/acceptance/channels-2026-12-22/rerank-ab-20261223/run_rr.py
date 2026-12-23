# 重排器消费同一份池：rerank_hits(documents=池文本) → 前 8 名次 → rr_{axis}_{rr}.json
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, "D:/传智杯/_rr_trial")
from env_util import load_env, set_axis, set_reranker  # noqa: E402

env = load_env()
set_axis(env, sys.argv[1])
if len(sys.argv) > 2:
    set_reranker(env, sys.argv[2])                # 必须在导入 app.config 之前（Settings 导入即实例化）
os.environ["SCHOLAR_DATA_DIR"] = f"D:/传智杯/_rr_trial/{sys.argv[1]}/_isolated"
sys.path.insert(0, "D:/传智杯/scholar-agent/api")
sys.path.insert(0, "D:/传智杯/scholar-agent/api/scripts")
for s in (sys.stdout, sys.stderr):
    if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="utf-8", errors="replace")

from app.config import settings  # noqa: E402
from app.rag import indexing  # noqa: E402
import eval_channels_ab as ab  # noqa: E402
import eval_gold as eg  # noqa: E402

axis, rr = sys.argv[1], sys.argv[2]
pool = json.loads(Path(f"D:/传智杯/_rr_trial/pool_{axis}.json").read_text(encoding="utf-8"))
entries = {e["id"]: e for e in ab._prepare_entries(
    eg.load_goldset(Path("D:/传智杯/scholar-agent/api/scripts/goldset_core.json")))}
print(f"[rr:{axis}/{rr}] rerank={settings.rerank_base_url} model={settings.rerank_model}", flush=True)
out, lats, degraded = {}, [], 0
for qid, rec in pool.items():
    evidence = entries[qid]["evidence"]
    hits = [{"chunk_id": h["chunk_id"], "paper_id": h["paper_id"], "page": h["page"],
             "section_path": h["section_path"], "text": h["text"]} for h in rec["pool"]]
    docs = indexing.build_rerank_docs(hits)          # 1200 字符截断、无前缀 —— 与生产一致
    t0 = time.perf_counter()
    res = None
    for attempt in range(3):                          # 与 eval_rerank_ab 同款退避（2s/6s）
        res = indexing.rerank_hits(rec["question"], hits, top_k=8, documents=docs)
        if res is not None:
            break
        if attempt < 2:
            time.sleep((2.0, 6.0)[attempt])
    ms = round((time.perf_counter() - t0) * 1000, 1)
    lats.append(ms)
    if res is None:
        degraded += 1
    final = (res or hits)[:8]
    rank = 0
    for i, h in enumerate(final, 1):
        if eg.hit_by_block_or_quote(evidence, h):
            rank = i
            break
    out[qid] = {"final_rank": rank, "ms": ms, "degraded": res is None}
p = Path(f"D:/传智杯/_rr_trial/rr_{axis}_{rr}.json")
p.write_text(json.dumps({"axis": axis, "reranker": rr, "model": settings.rerank_model,
                         "degraded": degraded, "per_question": out}, ensure_ascii=False), encoding="utf-8")
lat = sorted(lats)
p50, p95 = lat[len(lat) // 2], lat[max(0, int(len(lat) * 0.95) - 1)]
print(f"[rr:{axis}/{rr}] done - degraded={degraded} p50={p50}ms p95={p95}ms -> {p}", flush=True)
