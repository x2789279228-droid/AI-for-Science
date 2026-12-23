"""探针 (e)：视觉向量的成本与区分度。只读快照；图像向量走方舟多模态端点（小样本）。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

SNAP = sys.argv[1] if len(sys.argv) > 1 else r"D:\传智杯\_kgraph_probe\real"
MAX_IMG = int(sys.argv[2]) if len(sys.argv) > 2 else 120
os.environ["SCHOLAR_DATA_DIR"] = SNAP
for k in ("LLM_API_KEY", "DEEPSEEK_API_KEY", "MINIMAX_API_KEY"):
    os.environ[k] = ""
API = r"D:\传智杯\scholar-agent\api"
sys.path.insert(0, API)
sys.path.insert(0, API + r"\scripts")

import numpy as np  # noqa: E402
from app import db  # noqa: E402
from app.config import settings  # noqa: E402
import eval_gold  # noqa: E402
from app.rag import indexing  # noqa: E402
from app.rag.indexing.embeddings import _unpack  # noqa: E402

OUT = Path(r"D:\传智杯\_kgraph_probe\out")
db.init_db()
print("engine:", settings.embedding_model, settings.embedding_base_url)

papers = {r["id"]: dict(r) for r in db.query("SELECT id,title,file_path,page_count FROM papers WHERE status='active'")}
chunks = [dict(r) for r in db.query(
    "SELECT id,paper_id,seq,kind,page,bbox_json,block_ids,figure_id,vec,text,section_path FROM chunks")]
by_id = {c["id"]: c for c in chunks}
for c in chunks:
    c["blocks"] = set(json.loads(c["block_ids"] or "[]"))

# ---------- 图像来源解析 ----------
docir_cache: dict[str, dict] = {}


def docir(pid: str) -> dict:
    if pid not in docir_cache:
        p = Path(SNAP) / "docir" / f"{pid}.json"
        docir_cache[pid] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return docir_cache[pid]


def figure_image(c: dict) -> bytes | None:
    d = docir(c["paper_id"])
    for f in d.get("figures") or []:
        if f.get("id") == c.get("figure_id") and f.get("image_path"):
            try:
                return Path(f["image_path"]).read_bytes()
            except OSError:
                return None
    return None


def crop_pdf(c: dict, dpi: int = 150) -> bytes | None:
    """按块级归一 bbox 从 PDF 裁区域图（表块 / 公式块）。"""
    import fitz
    fp = papers[c["paper_id"]]["file_path"]
    if not fp or not Path(fp).exists() or not c.get("bbox_json"):
        return None
    bb = json.loads(c["bbox_json"] or "[]")
    if not (isinstance(bb, list) and len(bb) == 4):
        return None
    try:
        with fitz.open(fp) as doc:
            page = doc[c["page"]]
            r = page.rect
            clip = fitz.Rect(bb[0] * r.width, bb[1] * r.height, bb[2] * r.width, bb[3] * r.height)
            if clip.width < 8 or clip.height < 8 or clip.is_empty:
                return None
            return page.get_pixmap(clip=clip, dpi=dpi).tobytes("png")
    except Exception as e:  # noqa: BLE001
        print("   crop fail", c["id"], type(e).__name__, e)
        return None


# ---------- (1) 规模 ----------
fig_ok = fig_bad = tbl_ok = tbl_bad = 0
for c in chunks:
    if c["kind"] == "figure":
        if c.get("figure_id") and any(f.get("id") == c["figure_id"] and f.get("image_path")
                                      for f in docir(c["paper_id"]).get("figures") or []):
            fig_ok += 1
        else:
            fig_bad += 1
    elif c["kind"] == "table":
        bb = json.loads(c["bbox_json"] or "[]")
        if len(bb) == 4:
            tbl_ok += 1
        else:
            tbl_bad += 1
print(f"\n== (e1) 规模 == figure chunks with image_ref={fig_ok} without={fig_bad} | "
      f"table chunks with bbox={tbl_ok} without={tbl_bad}")

# ---------- 嵌入封装（计时 + 429 退避）----------
LAT: list[float] = []
FAIL = 0


def embed_png(png: bytes) -> list[float] | None:
    global FAIL
    for attempt in range(3):
        t0 = time.perf_counter()
        v = indexing.embed_image(png)
        LAT.append((time.perf_counter() - t0) * 1000)
        if v:
            return v
        time.sleep(3.0 * (attempt + 1))
    FAIL += 1
    return None


def cos(a, b) -> float:
    x, y = np.asarray(a, dtype="float32"), np.asarray(b, dtype="float32")
    return float(x @ y / ((np.linalg.norm(x) * np.linalg.norm(y)) + 1e-9))


def pct(p: float) -> float:
    s = sorted(LAT)
    return round(s[min(len(s) - 1, int(p * len(s)))], 0) if s else 0.0


# ---------- (2) 金标题 → 视觉候选 ----------
entries = eval_gold.load_goldset(Path(API) / "scripts" / "goldset_core.json")
img_vec: dict[str, list[float]] = {}
calls = 0


def ensure_vec(c: dict) -> list[float] | None:
    """图块取图片向量；表块取裁剪向量。预算 MAX_IMG 次调用。"""
    global calls
    if c["id"] in img_vec:
        return img_vec[c["id"]]
    if calls >= MAX_IMG:
        return None
    png = figure_image(c) if c["kind"] == "figure" else crop_pdf(c)
    if not png:
        img_vec[c["id"]] = None
        return None
    calls += 1
    v = embed_png(png)
    img_vec[c["id"]] = v
    return v


rows = []
for e in entries:
    if e["category"] not in ("figure", "figure_trap", "table"):
        continue
    pids = eval_gold.resolve_goldset_papers(e.get("papers") or [])
    ev_blocks = {b for ev in e.get("evidence") or [] for b in (ev.get("block_ids") or [])}
    kind = "figure" if e["category"] in ("figure", "figure_trap") else "table"
    quotes = [(ev.get("quote") or "").strip().lower() for ev in e.get("evidence") or []]
    gold_cids = {c["id"] for c in chunks if c["paper_id"] in pids and (
        (c["blocks"] & ev_blocks) or any(q and q in c["text"].lower() for q in quotes))}
    if not gold_cids:
        print("  (skip: no gold chunk)", e["id"])
        continue
    cands = [c for c in chunks if c["paper_id"] in pids and c["kind"] == kind]
    # 候选多时（UDL 245 张图）只取金标所在章节 + 随机 30 张，控制调用量
    if len(cands) > 40:
        import random
        gold_sec = {c["section_path"] for c in cands if c["id"] in gold_cids}
        near = [c for c in cands if c["section_path"] in gold_sec]
        rest = [c for c in cands if c not in near]
        random.Random(7).shuffle(rest)
        cands = near + rest[:30]
    qv = indexing._query_vector(e["question"])
    if not qv:
        print("no query vec", e["id"])
        continue
    ranked_img, ranked_txt, ranked_fuse = [], [], []
    for c in cands:
        tv = list(_unpack(c["vec"])) if c.get("vec") else None
        s_txt = cos(qv, tv) if tv is not None else -1.0
        iv = ensure_vec(c)
        s_img = cos(qv, iv) if iv else None
        s_fuse = (s_img + s_txt) / 2 if s_img is not None else s_txt
        ranked_txt.append((s_txt, c["id"]))
        ranked_img.append((s_img if s_img is not None else -1.0, c["id"]))
        ranked_fuse.append((s_fuse, c["id"]))
    def rk(lst):
        lst = sorted(lst, key=lambda x: -x[0])
        return next((i + 1 for i, x in enumerate(lst) if x[1] in gold_cids), None)
    r_txt, r_img, r_fuse = rk(ranked_txt), rk(ranked_img), rk(ranked_fuse)
    rows.append({"id": e["id"], "category": e["category"], "n_cands": len(cands), "n_img": sum(
        1 for c in cands if img_vec.get(c["id"])), "rank_text": r_txt, "rank_img": r_img, "rank_fuse": r_fuse})
    print(f"  {e['id']:18} [{e['category']:11}] cands={len(cands):>3} img={rows[-1]['n_img']:>3} | "
          f"rank text={r_txt} img={r_img} fuse={r_fuse} | {e['question'][:44]}")

print(f"\n== (e2) 成本 == calls={calls} fail={FAIL} latency ms p50={pct(0.5)} p95={pct(0.95)} "
      f"mean={round(sum(LAT) / len(LAT), 0) if LAT else 0}")
for key in ("rank_text", "rank_img", "rank_fuse"):
    top1 = sum(1 for r in rows if r[key] == 1)
    top3 = sum(1 for r in rows if r[key] and r[key] <= 3)
    print(f"  {key}: top1={top1}/{len(rows)} top3={top3}/{len(rows)} "
          f"miss(None)={sum(1 for r in rows if r[key] is None)}")
json.dump({"rows": rows, "calls": calls, "fail": FAIL, "latency_p50": pct(0.5), "latency_p95": pct(0.95),
           "scale": {"figure_with_image": fig_ok, "figure_without": fig_bad, "table_with_bbox": tbl_ok,
                     "table_without": tbl_bad}},
          (OUT / "visual_probe.json").open("w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("written:", OUT / "visual_probe.json")
