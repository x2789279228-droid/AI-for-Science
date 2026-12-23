# 赢家输入开关补扫：variants = base | prefix | c600 | prefix_c600（ark 轴）
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, "D:/传智杯/_rr_trial")
from env_util import load_env, set_axis, set_reranker  # noqa: E402

axis, rr, variant = sys.argv[1], sys.argv[2], sys.argv[3]
env = load_env()
set_axis(env, axis)
set_reranker(env, rr)
os.environ["SCHOLAR_DATA_DIR"] = f"D:/传智杯/_rr_trial/{axis}/_isolated"
sys.path.insert(0, "D:/传智杯/scholar-agent/api")
sys.path.insert(0, "D:/传智杯/scholar-agent/api/scripts")
for s in (sys.stdout, sys.stderr):
    if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="utf-8", errors="replace")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.rag import indexing  # noqa: E402
import eval_channels_ab as ab  # noqa: E402
import eval_gold as eg  # noqa: E402

db.init_db()
pool = json.loads(Path(f"D:/传智杯/_rr_trial/pool_{axis}.json").read_text(encoding="utf-8"))
entries = {e["id"]: e for e in ab._prepare_entries(
    eg.load_goldset(Path("D:/传智杯/scholar-agent/api/scripts/goldset_core.json")))}
titles = indexing._paper_titles(sorted({h["paper_id"] for rec in pool.values() for h in rec["pool"]}))
print(f"[var:{axis}/{rr}/{variant}] model={settings.rerank_model}", flush=True)
chars, with_ctx = (600 if "c600" in variant else 1200), ("prefix" in variant)
out, lats, degraded = {}, [], 0
for qid, rec in pool.items():
    evidence = entries[qid]["evidence"]
    hits = [{"chunk_id": h["chunk_id"], "paper_id": h["paper_id"], "page": h["page"],
             "section_path": h["section_path"], "text": h["text"]} for h in rec["pool"]]
    docs = indexing.build_rerank_docs(hits, chars=chars, with_context=with_ctx, title_of=titles)
    t0 = time.perf_counter()
    res = None
    for attempt in range(3):
        res = indexing.rerank_hits(rec["question"], hits, top_k=8, documents=docs)
        if res is not None:
            break
        if attempt < 2:
            time.sleep((2.0, 6.0)[attempt])
    lats.append(round((time.perf_counter() - t0) * 1000, 1))
    if res is None:
        degraded += 1
    final = (res or hits)[:8]
    rank = 0
    for i, h in enumerate(final, 1):
        if eg.hit_by_block_or_quote(evidence, h):
            rank = i
            break
    out[qid] = {"final_rank": rank, "degraded": res is None}
lat = sorted(lats)
p = Path(f"D:/传智杯/_rr_trial/rrv_{axis}_{rr}_{variant}.json")
p.write_text(json.dumps({"variant": variant, "degraded": degraded, "per_question": out},
                        ensure_ascii=False), encoding="utf-8")
print(f"[var:{axis}/{rr}/{variant}] done - degraded={degraded} p50={lat[len(lat)//2]}ms -> {p}", flush=True)
