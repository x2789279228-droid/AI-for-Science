# 线上口径的引擎对照：hybrid_search(top_k=20) → rerank_hits(top_k=8)，与 fuse 节点同一深度。
# 用法：python rerank_ab.py ark|qwen —— ark 侧把文本引擎临时切回方舟，qwen 侧用硅基流动 Qwen3-Embedding-8B。
import io
import json
import os
import re
import sys
import time
from pathlib import Path

side = sys.argv[1]
ROOT = Path(r"D:\传智杯\_qwen3_trial")
API = Path(r"D:\传智杯\scholar-agent\api")
if side == "ark":
    vals = {}
    for line in io.open(r"D:\传智杯\scholar-agent\.env", encoding="utf-8"):
        m = re.match(r"^(VISION_EMBEDDING_(?:BASE_URL|API_KEY|MODEL))=(.*)$", line.strip())
        if m:
            vals[m.group(1)] = m.group(2).strip()
    for k in ("BASE_URL", "API_KEY", "MODEL"):
        os.environ[f"EMBEDDING_{k}"] = vals[f"VISION_EMBEDDING_{k}"]
    data = ROOT / "ark" / "_isolated"
else:
    # .env 生效行是方舟；候选侧从注释块取硅基流动三项，模型名显式覆盖为 Qwen3-Embedding-8B
    env = {}
    for line in io.open(r"D:\传智杯\scholar-agent\.env", encoding="utf-8"):
        m = re.match(r"^# ?EMBEDDING_(BASE_URL|API_KEY)=(.*)$", line.strip())
        if m:
            env[m.group(1)] = m.group(2).strip()
    os.environ["EMBEDDING_BASE_URL"] = env["BASE_URL"]
    os.environ["EMBEDDING_API_KEY"] = env["API_KEY"]
    os.environ["EMBEDDING_MODEL"] = "Qwen/Qwen3-Embedding-8B"
    data = ROOT / "qwen" / "_isolated"
os.environ["SCHOLAR_DATA_DIR"] = str(data)
sys.path.insert(0, str(API))
sys.path.insert(0, str(API / "scripts"))
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.rag import indexing  # noqa: E402
import eval_channels_ab as ab  # noqa: E402
import eval_gold as eg  # noqa: E402

db.init_db()
entries = ab._prepare_entries(eg.load_goldset(API / "scripts" / "goldset_core.json"))
print(f"[{side}] engine={settings.embedding_model} rerank={settings.rerank_model} available={indexing.rerank_available()} "
      f"questions={len(entries)}", flush=True)
out, degraded = {}, 0
t0 = time.time()
for e in entries:
    res = indexing.hybrid_search(e["pids"], e["question"], top_k=20)
    hits = res.get("hits", [])
    rr = indexing.rerank_hits(e["question"], hits, top_k=8)
    if rr is None:
        degraded += 1
    final = rr if rr else hits[:8]
    rec = {"category": e.get("category", ""), "channels": res.get("channels", []), "rerank_degraded": rr is None}
    for key, seq, k in (("pool_rank", hits, 20), ("final_rank", final, 8)):
        r = 0
        for i, h in enumerate(seq[:k], 1):
            if eg.hit_by_block_or_quote(e["evidence"], h):
                r = i
                break
        rec[key] = r
    out[e["id"]] = rec
print(f"[{side}] done in {time.time() - t0:.0f}s · rerank degraded={degraded}", flush=True)
(ROOT / f"rerank_{side}.json").write_text(json.dumps(
    {"side": side, "engine": settings.embedding_model, "rerank_model": settings.rerank_model,
     "degraded": degraded, "per_question": out}, ensure_ascii=False, indent=2), encoding="utf-8")
