# 池快照：每轴跑一次 hybrid_search(top_k=20)，候选（id/文本/名次）与金标名次存档；
# 之后的重排器全部消费同一份池 —— 同题同候选，配对才成立。
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, "D:/传智杯/_rr_trial")
from env_util import load_env, set_axis, set_reranker  # noqa: E402

env = load_env()
set_axis(env, sys.argv[1])
os.environ["SCHOLAR_DATA_DIR"] = f"D:/传智杯/_rr_trial/{sys.argv[1]}/_isolated"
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
entries = ab._prepare_entries(eg.load_goldset(Path("D:/传智杯/scholar-agent/api/scripts/goldset_core.json")))
print(f"[pool:{sys.argv[1]}] engine={settings.embedding_model} questions={len(entries)}", flush=True)
out = {}
for e in entries:
    res = indexing.hybrid_search(e["pids"], e["question"], top_k=20)
    hits = res.get("hits", [])
    pool, rank, rank_strict = [], 0, 0
    for i, h in enumerate(hits[:20], 1):
        pool.append({"rank": i, "chunk_id": h.get("chunk_id"), "paper_id": h.get("paper_id"),
                     "page": h.get("page"), "section_path": h.get("section_path"),
                     "text": h.get("text") or ""})
        if not rank and eg.hit_by_block_or_quote(e["evidence"], h):
            rank = i
        if not rank_strict and eg.hit_by_block_or_quote(e["evidence"], h, strict=True):
            rank_strict = i
    out[e["id"]] = {"question": e["question"], "category": e.get("category", ""),
                    "pool": pool, "pool_rank": rank, "pool_rank_strict": rank_strict}
p = Path(f"D:/传智杯/_rr_trial/pool_{sys.argv[1]}.json")
p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
n8 = sum(1 for r in out.values() if r["pool_rank"] and r["pool_rank"] <= 8)
n5 = sum(1 for r in out.values() if r["pool_rank"] and r["pool_rank"] <= 5)
print(f"[pool:{sys.argv[1]}] done - recall@8={n8}/{len(out)}={n8/len(out):.3f} "
      f"recall@5={n5/len(out):.3f} -> {p}", flush=True)
