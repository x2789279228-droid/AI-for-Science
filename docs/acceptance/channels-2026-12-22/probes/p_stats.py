"""探针 0-1：库内盘点（论文清单 / 块类型 / 图块图片 / 向量维度 / 参考文献量）。只读。"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path

SNAP = sys.argv[1] if len(sys.argv) > 1 else r"D:\传智杯\_kgraph_probe\real"
os.environ["SCHOLAR_DATA_DIR"] = SNAP
for k in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "MINIMAX_API_KEY"):
    os.environ[k] = ""
sys.path.insert(0, r"D:\传智杯\scholar-agent\api")

from app import db  # noqa: E402

db.init_db()

print("== papers ==")
papers = db.query("SELECT id,title,doc_type,page_count,arxiv_id,pub_year,length(paper_vec) pv FROM papers "
                  "WHERE status='active' ORDER BY created_at")
for p in papers:
    print(f"{p['id']} | {p['title'][:70]} | {p['doc_type']} | {p['page_count']}p | {p['arxiv_id']} | "
          f"{p['pub_year']} | paper_vec={p['pv']}")

print("\n== chunk kinds ==")
for r in db.query("SELECT kind, COUNT(*) n, SUM(has_formula) f, SUM(vec IS NOT NULL) v, "
                  "SUM(vec IS NOT NULL AND length(vec)=4096) v1024, SUM(vec IS NOT NULL AND length(vec)=8192) v2048 "
                  "FROM chunks GROUP BY kind ORDER BY n DESC"):
    print(dict(r))

print("\n== per-paper media ==")
docir_dir = Path(SCHOLAR_DATA_DIR := SNAP) / "docir"
for p in papers:
    pid = p["id"]
    k = {r["kind"]: r["n"] for r in db.query(
        "SELECT kind, COUNT(*) n FROM chunks WHERE paper_id=? GROUP BY kind", (pid,))}
    fig_rows = db.query("SELECT figure_id FROM chunks WHERE paper_id=? AND kind='figure' AND figure_id!=''",
                        (pid,))
    nf = nimg = 0
    dp = Path(SNAP) / "docir" / f"{pid}.json"   # 库里存的是原库绝对路径；快照内按约定目录取
    if dp.exists():
        d = json.loads(dp.read_text(encoding="utf-8"))
        figs = d.get("figures") or []
        nf = len(figs)
        nimg = sum(1 for f in figs if f.get("image_path") and Path(f["image_path"]).exists())
    refs = db.query('SELECT COUNT(*) n FROM "references" WHERE paper_id=?', (pid,))[0]["n"]
    print(f"{pid} | kinds={k} | figure_ids={len(fig_rows)} docir_figures={nf} images_exist={nimg} | refs={refs}")

print("\n== totals ==")
print("chunks", db.query("SELECT COUNT(*) n FROM chunks")[0]["n"])
print("references", db.query('SELECT COUNT(*) n FROM "references"')[0]["n"])
print("sections", db.query("SELECT COUNT(DISTINCT section_path) n FROM chunks")[0]["n"])
print("figure_descs", db.query("SELECT COUNT(*) n FROM figure_descs")[0]["n"])
print("formula_reads", db.query("SELECT COUNT(*) n FROM formula_reads")[0]["n"])
print("terminology", db.query("SELECT COUNT(*) n FROM terminology")[0]["n"])
print("memory_events", db.query("SELECT COUNT(*) n FROM memory_events")[0]["n"])
secs = Counter(r["section_path"] for r in db.query(
    "SELECT section_path FROM chunks WHERE section_path != ''"))
print("top sections:", secs.most_common(25))
