# 在「LLM 二档补全（20/20 篇 done）」的实体图上重跑图通道对照——复用 eval_channels_ab 的
# 配置 / 运行 / 配对 / 判定 / 报告函数，只跑 base + 图通道各配置（视觉通道与图无关，不重跑）。
import json
import sys
import time
from pathlib import Path

API = Path(r"D:\传智杯\scholar-agent\api")
sys.path.insert(0, str(API))
sys.path.insert(0, str(API / "scripts"))
import eval_gold as eg  # noqa: E402
import eval_channels_ab as ab  # noqa: E402

OUT = Path(r"D:\传智杯\_kgraph_probe\out\channels_full_llm")
OUT.mkdir(parents=True, exist_ok=True)
iso = eg._setup_isolation(OUT, src=Path(r"D:\传智杯\_kgraph_probe\stack\data"))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.rag import indexing, kg  # noqa: E402

db.init_db()
gp = API / "scripts" / "goldset_core.json"
entries = ab._prepare_entries(eg.load_goldset(gp))
st = kg.store.stats()
print("[kg] entities", st["entities"], "edges", st["edges"], "communities", st["communities"],
      "by_source", st["by_source"], "llm_status", st["llm_status"], flush=True)

want = {"base", "kg_only", "kg@0.3", "kg@0.6", "kg@1.0", "kg_noexpand@0.6", "kg_nocomm@0.6"}
cfgs = [c for c in ab.configs() if c["name"] in want]
ab.run_config(cfgs[0], entries, indexing, settings)      # 预热
results, t0 = {}, time.time()
for cfg in cfgs:
    t1 = time.time()
    results[cfg["name"]] = ab.run_config(cfg, entries, indexing, settings)
    print(f"[{cfg['name']}] {round(time.time() - t1, 1)}s · {ab.agg(results[cfg['name']])}", flush=True)

base = results["base"]
report = {"goldset": str(gp), "n_questions": len(entries), "isolated": str(iso), "tag": "full_llm",
          "embedding_model": settings.embedding_model,
          "kg": {k: st[k] for k in ("entities", "edges", "communities", "by_source", "llm_status")},
          "visual": {}, "elapsed_s": round(time.time() - t0, 1),
          "time": time.strftime("%Y-%m-%d %H:%M:%S"), "configs": {}}
for name, per_q in results.items():
    entry = {"stats": ab.agg(per_q), "by_category": ab.by_category(per_q), "per_question": per_q}
    if name != "base":
        entry["paired"] = ab.compare(per_q, base)
        entry["decision"] = ab.decide(entry["stats"], ab.agg(base), entry["paired"], trap=None)
    report["configs"][name] = entry
(OUT / "channels_full_llm.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
md = ab._md(report).replace("# 四通道检索 A/B 报告", "# 四通道检索 A/B 报告（LLM 二档补全后 · 仅图通道）", 1)
(OUT / "channels_full_llm.md").write_text(md, encoding="utf-8")
print("\n" + md)
