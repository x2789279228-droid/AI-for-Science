import json, os, sys
from pathlib import Path
SNAP = r"D:\传智杯\_kgraph_probe\real"
os.environ["SCHOLAR_DATA_DIR"] = SNAP
sys.path.insert(0, r"D:\传智杯\scholar-agent\api")
from app import db
db.init_db()
pid = "p_5e84333e8e1d"
d = json.loads((Path(SNAP) / "docir" / f"{pid}.json").read_text(encoding="utf-8"))
print("docir keys:", list(d.keys()))
print("meta keys:", list((d.get("meta") or {}).keys())[:20])
f = (d.get("figures") or [None])[0]
print("figure sample:", {k: (str(v)[:90]) for k, v in (f or {}).items()})
b = (d.get("blocks") or [{}])[0]
print("block keys:", list(b.keys()))
tb = next((x for x in d.get("blocks") or [] if x.get("type") == "table"), None)
print("table block sample:", {k: (str(v)[:120]) for k, v in (tb or {}).items()})
print("file_path:", db.query("SELECT file_path FROM papers WHERE id=?", (pid,))[0]["file_path"])
for r in db.query("SELECT id, kind, page, bbox_json, block_ids, substr(text,1,80) t FROM chunks WHERE paper_id=? AND kind='table' LIMIT 2", (pid,)):
    print("table chunk:", dict(r))
for r in db.query("SELECT id, kind, page, bbox_json, block_ids, figure_id, substr(text,1,80) t FROM chunks WHERE paper_id=? AND kind='figure' LIMIT 2", (pid,)):
    print("figure chunk:", dict(r))
