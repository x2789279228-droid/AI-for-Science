# 引擎侧运行器：进程级 env 覆盖文本引擎 → 只跑 base 配置 → 存 per_question。
# 用法：python run_side.py ark|qwen
#   ark  = 方舟 doubao-embedding-vision（.env 的视觉引擎三项）
#   qwen = 硅基流动 Qwen/Qwen3-Embedding-8B（.env 注释里的 pk- key）
import io
import json
import os
import re
import sys
import time
from pathlib import Path

side = sys.argv[1]
ROOT = Path(__file__).resolve().parent
API = Path(r"D:\传智杯\scholar-agent\api")
env = {}
for line in io.open(r"D:\传智杯\scholar-agent\.env", encoding="utf-8"):
    # 注释行：硅基流动三项（上一轮 BGE 试验残留）；生效行：VISION 三项（方舟）
    m = re.match(r"^# ?EMBEDDING_(BASE_URL|API_KEY|MODEL)=(.*)$", line.strip())
    if m:
        env[f"EMBEDDING_{m.group(1)}"] = m.group(2).strip()
    m = re.match(r"^(VISION_EMBEDDING_(?:BASE_URL|API_KEY|MODEL))=(.*)$", line.strip())
    if m:
        env[m.group(1)] = m.group(2).strip()
if side == "ark":
    src = {k: v for k, v in env.items() if k.startswith("VISION_")}
    for k in ("BASE_URL", "API_KEY", "MODEL"):
        os.environ[f"EMBEDDING_{k}"] = src[f"VISION_EMBEDDING_{k}"]
    data = ROOT / "ark" / "_isolated"
else:
    # .env 注释块存的是 BGE-M3 试验的残留；本试验的候选是 Qwen3-Embedding-8B，模型名显式覆盖
    os.environ["EMBEDDING_BASE_URL"] = env["EMBEDDING_BASE_URL"]
    os.environ["EMBEDDING_API_KEY"] = env["EMBEDDING_API_KEY"]
    os.environ["EMBEDDING_MODEL"] = "Qwen/Qwen3-Embedding-8B"
    data = ROOT / "qwen" / "_isolated"
os.environ["SCHOLAR_DATA_DIR"] = str(data)
sys.path.insert(0, str(API))
sys.path.insert(0, str(API / "scripts"))
for s in (sys.stdout, sys.stderr):
    if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="utf-8", errors="replace")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.rag import indexing  # noqa: E402
import eval_channels_ab as ab  # noqa: E402
import eval_gold as eg  # noqa: E402

db.init_db()
entries = ab._prepare_entries(eg.load_goldset(API / "scripts" / "goldset_core.json"))
print(f"[{side}] engine={settings.embedding_model} base={settings.embedding_base_url} "
      f"questions={len(entries)}", flush=True)
ab.run_config(ab.configs()[0], entries, indexing, settings)      # 预热：块矩阵 / 查询向量缓存
t0 = time.time()
per_q = ab.run_config(ab.configs()[0], entries, indexing, settings)   # base
print(f"[{side}] base {ab.agg(per_q)} · {time.time() - t0:.1f}s", flush=True)
(ROOT / f"base_{side}.json").write_text(json.dumps(
    {"side": side, "engine": settings.embedding_model, "per_question": per_q},
    ensure_ascii=False, indent=2), encoding="utf-8")
