"""视觉通道（通道 4）：图 / 表 / 公式块的图像向量索引（media_vecs）+ 查询。

索引对象 = chunks 里 visual_scope 指定类型的块：figure 优先用解析期裁图（DocIR figures[].image_path），
table / formula（以及裁图缺失的 figure）按块的归一化 bbox 从 PDF 页裁图（PyMuPDF）。向量走视觉引擎的
多模态端点（media.embed_image）；查询文本同样由视觉引擎编码——同一个向量空间才可比，与通道 2 的
文本向量无关，所以落在独立表 media_vecs，并按 model 列区分（换视觉引擎后旧行不参与检索）。

只读数据目录内的文件：库被整份拷到别处（沙箱 / 评测快照）时，行里的绝对路径指回原库——那种路径
不用，改为在数据目录内重新定位裁图，找不到就从同目录的 PDF 裁。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

from ... import cache, db
from ...config import DATA_DIR, settings
from ...log import logger
from .. import indexing as _pkg
from .embeddings import _pack, _unpack
from .indexer import _row_to_hit

_hit_cols = ("c.id AS chunk_id", "c.paper_id", "c.text", "c.page", "c.bbox_json", "c.section_path",
             "c.block_ids", "c.kind", "c.section_hier", "c.pages_json", "c.has_formula", "c.figure_id")

MODALITIES = ("figure", "table", "formula")
CROP_DPI = 144
CALL_INTERVAL_S = 0.15        # 多模态端点单图约 0.7s；留间隔避开连发限流
_QUERY_VEC_MAX = 128

_query_vec_lock = threading.Lock()
_query_vec_cache: OrderedDict[str, list[float]] = OrderedDict()

_visual_block_cache = cache.TTLCache(maxsize=64, ttl=120)
_backfill_lock = threading.Lock()
_backfill_running = {"flag": False}
_dim_warned: set[tuple[str, int]] = set()


# ---------- 范围与图像 ----------

def scope_modalities() -> set[str]:
    """visual_scope（"figure,table"）→ 参与索引的模态；非法值忽略。"""
    return {s.strip() for s in (settings.visual_scope or "").split(",") if s.strip() in MODALITIES}


def _modality_of(kind: str, has_formula: bool, scope: set[str]) -> str | None:
    if kind in ("figure", "table") and kind in scope:
        return kind
    if kind not in ("figure", "table") and has_formula and "formula" in scope:
        return "formula"
    return None


def _inside_data(p: Path) -> bool:
    try:
        p.resolve().relative_to(DATA_DIR.resolve())
        return True
    except (ValueError, OSError):
        return False


def _paper_pdf(paper_id: str) -> Path | None:
    """论文 PDF：行里的路径在数据目录内才用，否则看数据目录 uploads 下的同 id 文件。"""
    rows = db.query("SELECT file_path FROM papers WHERE id=?", (paper_id,))
    raw = rows[0]["file_path"] if rows and rows[0]["file_path"] else ""
    if raw:
        p = Path(raw)
        if _inside_data(p) and p.is_file():
            return p
    alt = DATA_DIR / "uploads" / f"{paper_id}.pdf"
    return alt if alt.is_file() else None


def _relocate_image(image_path: str, paper_id: str) -> Path | None:
    """解析期裁图：路径在数据目录内直接用；否则按文件名在该论文的裁图 / 解析输出目录里找。"""
    raw = image_path or ""
    if not raw:
        return None
    p = Path(raw)
    if _inside_data(p) and p.is_file():
        return p
    roots = [DATA_DIR / "figures", *DATA_DIR.glob(f"parsing/{paper_id}_*")]
    for root in roots:
        try:
            for cand in root.rglob(p.name) if root.is_dir() else ():
                if cand.is_file():
                    return cand
        except OSError:
            continue
    return None


def crop_image(pdf: Path, page_no: int, bbox) -> bytes | None:
    """按归一化 bbox（x0,y0,x1,y1 ∈ 0..1）裁 PDF 页 → PNG。页码越界 / 框退化 → None。"""
    try:
        import pymupdf
        with pymupdf.open(pdf) as doc:
            if page_no < 0 or page_no >= len(doc):
                return None
            page = doc[page_no]
            r = page.rect
            x0, y0, x1, y1 = (float(v) for v in bbox[:4])
            clip = pymupdf.Rect(x0 * r.width, y0 * r.height, x1 * r.width, y1 * r.height)
            if clip.width < 2 or clip.height < 2:
                return None
            return page.get_pixmap(clip=clip, dpi=CROP_DPI).tobytes("png")
    except Exception as e:  # noqa: BLE001 —— 裁图失败只让该块缺席
        logger.warning(f"视觉通道裁图失败 page={page_no}: {type(e).__name__}: {e}", module="visual")
        return None


def _image_for(row, docir: dict | None, pdf: Path | None, paper_id: str, modality: str) -> bytes | None:
    """块 → PNG：figure 先用解析期裁图；其余（含裁图缺失的 figure）按块的 page（0 基）+ 归一化 bbox 裁页。"""
    if modality == "figure":
        fid = row["figure_id"] or ""
        entry = next((f for f in (docir or {}).get("figures") or [] if f.get("id") == fid), None) \
            if fid else None
        img = _relocate_image((entry or {}).get("image_path", ""), paper_id)
        if img is not None:
            try:
                return img.read_bytes()
            except OSError:
                pass
    bbox = json.loads(row["bbox_json"] or "[]")
    if pdf is None or len(bbox) < 4 or row["page"] is None:
        return None
    return crop_image(pdf, int(row["page"]), bbox)


# ---------- 索引 ----------

def _vision_model() -> str:
    eng = _pkg.embedding_engine("vision")
    return eng[2] if eng else ""


def index_visual(paper_id: str, force: bool = False) -> dict:
    """给一篇论文的图 / 表 / 公式块建视觉向量（img_sig + model 没变则跳过）。视觉通道关闭或
    视觉引擎不可用 → 不建（reason 如实）。"""
    scope = scope_modalities()
    out = {"paper_id": paper_id, "indexed": 0, "skipped": 0, "failed": 0}
    if not scope or not _pkg.vision_available():
        out["reason"] = "visual_scope_empty" if not scope else "vision_engine_unavailable"
        return out
    model = _vision_model()
    from ...docir import load_docir  # 延迟导入：避免包初始化期互相依赖
    docir = load_docir(paper_id, source="dir_then_db", on_corrupt="none")
    pdf = _paper_pdf(paper_id)
    if docir is None and pdf is None:
        out["reason"] = "no_source_files"
        return out
    kinds = sorted(scope)
    kph = ",".join("?" * len(kinds))
    rows = db.query(
        f"SELECT id, kind, page, bbox_json, figure_id, has_formula FROM chunks WHERE paper_id=? "
        f"AND (kind IN ({kph}) OR has_formula=1) ORDER BY seq", (paper_id, *kinds))
    existing = {r["chunk_id"]: (r["model"], r["img_sig"], r["vec"] is not None) for r in db.query(
        "SELECT chunk_id, model, img_sig, vec FROM media_vecs WHERE paper_id=?", (paper_id,))}
    now = time.time()
    writes: list[tuple] = []
    keep: set[str] = set()
    for r in rows:
        modality = _modality_of(r["kind"] or "", bool(r["has_formula"]), scope)
        if not modality:
            continue
        keep.add(r["id"])
        png = _image_for(r, docir, pdf, paper_id, modality)
        if png is None:
            out["failed"] += 1
            continue
        sig = hashlib.sha1(png).hexdigest()[:16]
        if not force and existing.get(r["id"]) == (model, sig, True):
            out["skipped"] += 1
            continue
        vec = _pkg.embed_image(png)
        if not vec:
            out["failed"] += 1
            logger.warning(f"视觉向量失败 chunk={r['id']} modality={modality}", module="visual")
            continue
        writes.append((r["id"], paper_id, modality, model, _pack(vec), sig, now))
        out["indexed"] += 1
        time.sleep(CALL_INTERVAL_S)
    with db.tx() as c:
        c.executemany(
            "INSERT INTO media_vecs(chunk_id,paper_id,modality,model,vec,img_sig,created_at) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(chunk_id) DO UPDATE SET modality=excluded.modality,"
            "model=excluded.model, vec=excluded.vec, img_sig=excluded.img_sig, created_at=excluded.created_at",
            writes)
        stale = [cid for cid in existing if cid not in keep]
        c.executemany("DELETE FROM media_vecs WHERE chunk_id=?", [(cid,) for cid in stale])
    if writes or existing:
        _visual_block_cache.clear()
        cache.bump_revision()
    out["stale_removed"] = len([cid for cid in existing if cid not in keep])
    return out


def backfill_visual(paper_ids: list[str] | None = None, force: bool = False, progress=None) -> dict:
    """按篇建视觉向量（缺省 = 全部活跃论文；只处理范围内有块的论文）。可中断续跑：签名没变的跳过。"""
    if paper_ids is None:
        paper_ids = [r["id"] for r in db.query(
            "SELECT id FROM papers WHERE status='active' ORDER BY created_at")]
    total = {"papers": 0, "indexed": 0, "skipped": 0, "failed": 0, "stale_removed": 0}
    for i, pid in enumerate(paper_ids, 1):
        res = index_visual(pid, force=force)
        total["papers"] += 1
        for k in ("indexed", "skipped", "failed", "stale_removed"):
            total[k] += res.get(k, 0)
        if progress and (res["indexed"] or res["failed"] or i == len(paper_ids)):
            progress(f"视觉向量 {i}/{len(paper_ids)}：新增 {res['indexed']} 跳过 {res['skipped']} "
                     f"失败 {res['failed']}")
    logger.info(f"视觉向量回填完成：{total}", module="visual")
    return total


def schedule_backfill(paper_ids: list[str] | None = None, delay: float = 0.0,
                      force: bool = False) -> bool:
    """后台回填（同一时刻只跑一个；已有在跑 → False，那一轮按签名续跑时自会覆盖）。"""
    with _backfill_lock:
        if _backfill_running["flag"]:
            return False
        _backfill_running["flag"] = True

    def _run() -> None:
        try:
            backfill_visual(paper_ids, force=force)
        except Exception as e:  # noqa: BLE001 —— 后台任务失败只记日志；视觉通道按缺席降级
            logger.warning(f"视觉向量后台回填失败: {type(e).__name__}: {e}", module="visual")
        finally:
            with _backfill_lock:
                _backfill_running["flag"] = False

    t = threading.Timer(delay, _run) if delay > 0 else threading.Thread(target=_run)
    t.daemon = True
    t.start()
    return True


# ---------- 检索 ----------

def _query_vector(q: str) -> list[float] | None:
    """视觉查询向量（视觉引擎编码文本；与 dense 的查询向量缓存分开——模型可能不同）。"""
    key = f"{_vision_model()}::{q}"
    with _query_vec_lock:
        hit = _query_vec_cache.get(key)
        if hit is not None:
            _query_vec_cache.move_to_end(key)
            return hit
    vecs = _pkg._embed_texts([q], kind="vision")
    qv = vecs[0] if vecs else None
    if qv:
        with _query_vec_lock:
            _query_vec_cache[key] = qv
            _query_vec_cache.move_to_end(key)
            if len(_query_vec_cache) > _QUERY_VEC_MAX:
                _query_vec_cache.popitem(last=False)
    return qv


def _paper_visual_block(paper_id: str) -> tuple[list[dict], np.ndarray] | None:
    """单篇的（去向量行, 归一化矩阵），带缓存；只用当前视觉引擎产出的行。"""
    model = _vision_model()
    kinds = sorted(scope_modalities())
    key = cache.rev_key("visual_block", model, tuple(kinds), paper_id)
    hit = _visual_block_cache.get(key)
    if hit is not None:
        return hit[0]
    rows = db.query(
        f"SELECT {', '.join(_hit_cols)}, v.modality, v.vec FROM media_vecs v JOIN chunks c ON c.id=v.chunk_id "
        f"WHERE v.paper_id=? AND v.model=? AND v.vec IS NOT NULL", (paper_id, model))
    if not rows:
        return None
    dim = len(_unpack(rows[0]["vec"]))
    keep: list[dict] = []
    vecs: list[np.ndarray] = []
    for r in rows:
        v = _unpack(r["vec"])
        if len(v) != dim:
            continue
        vecs.append(v)
        row = dict(zip(r.keys(), r))
        row.pop("vec", None)
        keep.append(row)
    if not keep:
        return None
    mat = np.stack(vecs).astype("float32")
    mat /= (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
    _visual_block_cache.set(key, (keep, mat))
    return keep, mat


def visual_search(paper_ids: list[str], q: str, top_k: int = 20) -> list[dict]:
    """视觉检索：视觉查询向量 × 各篇视觉矩阵。视觉引擎不可用 / 该篇无视觉向量 → 缺席。"""
    paper_ids = list(dict.fromkeys(paper_ids or []))
    if not paper_ids or not (q or "").strip() or not _pkg.vision_available():
        return []
    # 先取各篇矩阵再编码查询：范围内没有视觉向量时不为空通道调嵌入接口（A/B 实测每次约 600ms）
    blocks = [(pid, blk) for pid in paper_ids if (blk := _paper_visual_block(pid)) is not None]
    if not blocks:
        return []
    qv_raw = _query_vector(q)
    if qv_raw is None:
        return []
    qv = np.asarray(qv_raw, dtype="float32")
    qv /= (np.linalg.norm(qv) + 1e-9)
    scored: list[tuple[float, dict]] = []
    for pid, (rows, mat) in blocks:
        if mat.shape[1] != len(qv):
            if (pid, mat.shape[1]) not in _dim_warned:
                _dim_warned.add((pid, mat.shape[1]))
                logger.warning(f"visual 跳过维度不符论文 {pid}: mat {mat.shape[1]} != query {len(qv)}",
                               module="visual")
            continue
        sims = mat @ qv
        scored.extend((float(sims[i]), rows[i]) for i in range(len(rows)))
    scored.sort(key=lambda t: (-t[0], t[1]["chunk_id"]))
    hits: list[dict] = []
    for s, r in scored[:top_k]:
        hit = _row_to_hit(r, score=s)
        hit["visual"] = {"modality": r["modality"], "sim": round(s, 4)}
        hits.append(hit)
    return hits


def visual_status() -> dict:
    """视觉索引现状（/health 诊断用）：按模态计数 + 当前视觉引擎覆盖。"""
    model = _vision_model()
    rows = db.query("SELECT modality, model, COUNT(*) n, COUNT(DISTINCT paper_id) p FROM media_vecs "
                    "GROUP BY modality, model")
    return {"model": model, "available": _pkg.vision_available(), "scope": sorted(scope_modalities()),
            "rows": [dict(r) for r in rows],
            "current": sum(r["n"] for r in rows if r["model"] == model)}
