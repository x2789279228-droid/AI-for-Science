"""探针 (c)(d)：检索基线（通道全关）+ 多篇题论文选择基线。只读快照；查询向量走当前嵌入端点。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

SNAP = sys.argv[1] if len(sys.argv) > 1 else r"D:\传智杯\_kgraph_probe\real"
os.environ["SCHOLAR_DATA_DIR"] = SNAP
for k in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "MINIMAX_API_KEY"):
    os.environ[k] = ""
API = r"D:\传智杯\scholar-agent\api"
sys.path.insert(0, API)
sys.path.insert(0, API + r"\scripts")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
import eval_gold  # noqa: E402

OUT = Path(r"D:\传智杯\_kgraph_probe\out")
db.init_db()
print("engine:", settings.embedding_backend, settings.embedding_base_url, settings.embedding_model,
      "dense_enabled=", settings.dense_enabled, "chunk_context_mode=", settings.chunk_context_mode)

entries = eval_gold.load_goldset(Path(API) / "scripts" / "goldset_core.json")
t0 = time.time()
core = eval_gold.core_retrieval_metrics(entries)
dt = time.time() - t0
print(f"\n== (d) baseline == {dt:.1f}s")
print("overall:", core["overall"])
for c, s in core["per_category"].items():
    print(f"  {c:18} {s}")

print("\n== (c) 论文选择基线（probe_doc_scope, keep=3）==")
from app.services.chat import probe_doc_scope  # noqa: E402

all_ids = [r["id"] for r in db.query("SELECT id FROM papers WHERE status='active' ORDER BY created_at")]
rows = []
for e in entries:
    pids = eval_gold.resolve_goldset_papers(e.get("papers") or [])
    if len(pids) < 2 or not (e.get("evidence") or []):
        continue
    got = probe_doc_scope(all_ids, e["question"], top_k=24, keep=3)
    sel = list(all_ids) if got is None else got      # None = 不收窄（全库）
    hit = [p for p in pids if p in sel]
    rows.append({"id": e["id"], "category": e["category"], "n_gold": len(pids), "n_sel": len(sel),
                 "n_hit": len(hit), "narrowed": got is not None, "q": e["question"]})
    print(f"  {e['id']:18} [{e['category']:9}] gold={len(pids)} sel={len(sel)} hit={len(hit)} "
          f"{'narrowed' if got else 'full'} | {e['question'][:50]}")
if rows:
    print("multi-paper questions:", len(rows),
          "| all-gold-covered:", sum(r["n_hit"] == r["n_gold"] for r in rows),
          "| mean recall:", round(sum(r["n_hit"] / r["n_gold"] for r in rows) / len(rows), 3),
          "| narrowed:", sum(r["narrowed"] for r in rows))
json.dump({"engine": {"model": settings.embedding_model, "base": settings.embedding_base_url},
           "core": core, "paper_sel": rows},
          (OUT / "retr_probe.json").open("w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("written:", OUT / "retr_probe.json")
