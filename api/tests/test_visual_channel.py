"""视觉通道（通道 4）：media_vecs 索引 + visual_search + 融合开关。
- crop_image：按归一化 bbox 裁 PDF 页（真实 PDF 夹具）；页码越界 / 框退化 → None
- index_visual：只收 visual_scope 内的块（figure / table / formula），按裁图签名 + 引擎型号跳过未变的；
  视觉引擎不可用 / 范围为空 → 不建（reason 如实）；换引擎后旧行不参与检索
- visual_search：视觉引擎编码查询（kind="vision"）× 视觉矩阵；只用同模型的行；缺席如实返回空
- hybrid_search：开关关 = 旧返回逐字节一致；开 = visual 进同一次 RRF
- 删除级联：media_vecs 随论文清
"""
from __future__ import annotations

import pytest

from app import cache, db
from app.config import DATA_DIR, settings
from app.library import cleanup
from app.rag import indexing
from app.rag.cjk import cjk_bigram
from tests.fixtures_pdf import make_paper_pdf

P_VIS = "kgp_vis"
FIG, TAB, FORM, PLAIN = (f"{P_VIS}_fig", f"{P_VIS}_tab", f"{P_VIS}_form", f"{P_VIS}_plain")


@pytest.fixture()
def vis_corpus(monkeypatch):
    """一篇带图 / 表 / 公式块的论文 + 数据目录内的真实 PDF（裁图来源）；视觉引擎全打桩。
    范围设为三种模态（生产默认 figure,table：公式块视觉探针里表现最弱，默认不建）。"""
    _wipe()
    monkeypatch.setattr(settings, "visual_scope", "figure,table,formula")
    (DATA_DIR / "uploads").mkdir(parents=True, exist_ok=True)
    make_paper_pdf(DATA_DIR / "uploads" / f"{P_VIS}.pdf", "Visual Fixture Paper", ["fact one"], [])
    with db.tx() as c:
        c.execute(
            "INSERT OR REPLACE INTO papers(id,title,arxiv_id,file_path,file_hash,page_count,docir_path,"
            "version,supersedes,created_at,meta_json,doc_type,status,abstract,pub_year)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (P_VIS, "Visual Fixture Paper", "", str(DATA_DIR / "uploads" / f"{P_VIS}.pdf"), f"h_{P_VIS}", 1,
             "", "", "", 1730000000.0, "{}", "paper", "active", "abstract", 2020))
        for cid, kind, page, bbox, fid, hf in ((FIG, "figure", 0, "[0.1,0.1,0.9,0.4]", "f1", 0),
                                               (TAB, "table", 0, "[0.1,0.5,0.9,0.7]", "", 0),
                                               (FORM, "detail", 0, "[0.1,0.75,0.9,0.85]", "", 1),
                                               (PLAIN, "detail", 0, "[]", "", 0)):
            c.execute("INSERT OR REPLACE INTO chunks(id,paper_id,seq,text,page,bbox_json,section_path,kind,"
                      "figure_id,has_formula) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (cid, P_VIS, 0, f"[{kind}] {cid} layer normalization", page, bbox, "2 Method", kind, fid, hf))
            c.execute("INSERT OR REPLACE INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (cid, P_VIS, cjk_bigram(f"{kind} layer normalization {cid}")))
    monkeypatch.setattr(indexing, "vision_available", lambda: True)
    monkeypatch.setattr(indexing, "embedding_engine",
                        lambda kind="text": ("http://vision.test", "k", "vision-m" if kind == "vision" else "text-m"))
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(indexing, "embed_image", lambda png: calls.append(("img", len(png))) or
                        [float(len(png) % 7), 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    seen: dict = {}

    def embed_texts(texts, kind="text"):
        seen["kind"] = kind
        return [[0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] for _ in texts]

    monkeypatch.setattr(indexing, "_embed_texts", embed_texts)
    yield {"calls": calls, "seen": seen}
    _wipe()


def _wipe() -> None:
    with db.tx() as c:
        c.execute("DELETE FROM chunks WHERE paper_id=?", (P_VIS,))
        c.execute("DELETE FROM chunks_fts WHERE paper_id=?", (P_VIS,))
        c.execute("DELETE FROM media_vecs WHERE paper_id=?", (P_VIS,))
        c.execute("DELETE FROM papers WHERE id=?", (P_VIS,))
    for p in (DATA_DIR / "uploads" / f"{P_VIS}.pdf",):
        p.unlink(missing_ok=True)


def test_crop_image_from_real_pdf(vis_corpus):
    pdf = DATA_DIR / "uploads" / f"{P_VIS}.pdf"
    png = indexing.visual.crop_image(pdf, 0, [0.1, 0.1, 0.9, 0.4])
    assert png and png[:8] == b"\x89PNG\r\n\x1a\n"
    assert indexing.visual.crop_image(pdf, 5, [0.1, 0.1, 0.9, 0.9]) is None, "页码越界"
    assert indexing.visual.crop_image(pdf, 0, [0.5, 0.5, 0.5001, 0.5001]) is None, "框退化"
    assert indexing.visual.crop_image(pdf, 0, [0.1, 0.1]) is None, "bbox 不足 4 个数"


def test_index_visual_respects_scope_and_signature_cache(vis_corpus, monkeypatch):
    res = indexing.index_visual(P_VIS)
    assert (res["indexed"], res["skipped"], res["failed"]) == (3, 0, 0), "图 / 表 / 公式各一；普通正文块不建"
    rows = {r["chunk_id"]: dict(r) for r in db.query("SELECT * FROM media_vecs WHERE paper_id=?", (P_VIS,))}
    assert set(rows) == {FIG, TAB, FORM}
    assert rows[FIG]["modality"] == "figure" and rows[TAB]["modality"] == "table" and rows[FORM]["modality"] == "formula"
    assert all(r["model"] == "vision-m" and len(r["img_sig"]) == 16 and r["vec"] for r in rows.values())
    n_calls = len(vis_corpus["calls"])
    assert n_calls == 3 and all(size > 200 for _t, size in vis_corpus["calls"])

    again = indexing.index_visual(P_VIS)
    assert (again["indexed"], again["skipped"]) == (0, 3) and len(vis_corpus["calls"]) == n_calls, "签名没变不重算"
    forced = indexing.index_visual(P_VIS, force=True)
    assert (forced["indexed"], forced["skipped"]) == (3, 0)

    # 范围收到只剩图：表 / 公式块出索引（stale 清理）
    monkeypatch.setattr(settings, "visual_scope", "figure")
    res = indexing.index_visual(P_VIS)
    assert (res["indexed"], res["skipped"], res["stale_removed"]) == (0, 1, 2)
    assert {r["chunk_id"] for r in db.query("SELECT chunk_id FROM media_vecs WHERE paper_id=?", (P_VIS,))} == {FIG}
    monkeypatch.setattr(settings, "visual_scope", "bogus")
    assert indexing.index_visual(P_VIS)["reason"] == "visual_scope_empty"
    monkeypatch.setattr(settings, "visual_scope", "figure,table,formula")
    monkeypatch.setattr(indexing, "vision_available", lambda: False)
    assert indexing.index_visual(P_VIS)["reason"] == "vision_engine_unavailable"


def test_visual_search_uses_vision_engine_and_same_model_rows(vis_corpus):
    indexing.index_visual(P_VIS)
    hits = indexing.visual_search([P_VIS], "layer normalization diagram", top_k=10)
    assert vis_corpus["seen"]["kind"] == "vision", "查询文本由视觉引擎编码（与图像向量同空间）"
    assert {h["chunk_id"] for h in hits} == {FIG, TAB, FORM}
    assert all(h["visual"]["modality"] in ("figure", "table", "formula") and h["paper_id"] == P_VIS for h in hits)
    assert [h["score"] for h in hits] == sorted((h["score"] for h in hits), reverse=True)
    assert len(indexing.visual_search([P_VIS], "x", top_k=2)) == 2
    # 换视觉引擎：旧行（旧模型）不参与检索，直到重建
    with db.tx() as c:
        c.execute("UPDATE media_vecs SET model='old-vision'")
    cache.bump_revision()
    assert indexing.visual_search([P_VIS], "layer normalization") == []
    assert indexing.index_visual(P_VIS)["indexed"] == 3, "按签名跳过不适用于换了模型的行"
    assert len(indexing.visual_search([P_VIS], "layer normalization")) == 3
    assert indexing.visual_search([P_VIS, "no_such_paper"], "layer normalization")
    assert indexing.visual_search([], "q") == [] and indexing.visual_search([P_VIS], "  ") == []
    st = indexing.visual_status()
    assert st["model"] == "vision-m" and st["current"] == 3 and st["scope"] == ["figure", "formula", "table"]


def test_visual_search_unavailable_or_without_vectors(vis_corpus, monkeypatch):
    assert indexing.visual_search([P_VIS], "layer normalization") == [], "还没建视觉向量 → 缺席"
    monkeypatch.setattr(indexing, "vision_available", lambda: False)
    assert indexing.visual_search([P_VIS], "layer normalization") == []


def test_hybrid_search_with_visual_switch(vis_corpus, monkeypatch):
    indexing.index_visual(P_VIS)
    q = "layer normalization diagram"
    monkeypatch.setattr(settings, "visual_channel_enabled", False)
    base = indexing.hybrid_search([P_VIS], q, top_k=8)
    assert set(base) == {"hits", "channels", "bm25_count", "dense_count"} and base["channels"] == ["bm25"]
    monkeypatch.setattr(settings, "visual_channel_enabled", True)
    res = indexing.hybrid_search([P_VIS], q, top_k=8)
    assert res["channels"] == ["bm25", "visual"] and res["visual_count"] == 3
    manual = indexing.rrf_fuse(("bm25", indexing.fts_search([P_VIS], q, 8)),
                               ("visual", indexing.visual_search([P_VIS], q, 8)), top_k=8,
                               channel_weights={"visual": settings.visual_channel_weight})
    assert [(h["chunk_id"], h["rrf"]) for h in res["hits"]] == [(h["chunk_id"], h["rrf"]) for h in manual]
    assert any("visual" in [s["channel"] for s in h["sources"]] for h in res["hits"])


def test_backfill_and_delete_cascade_and_schedule_guard(vis_corpus, monkeypatch):
    prog: list[str] = []
    res = indexing.backfill_visual([P_VIS, "ghost_paper"], progress=prog.append)
    assert res["indexed"] == 3 and res["papers"] == 2 and prog and prog[-1].startswith("视觉向量 2/2")
    assert cleanup.delete_paper(P_VIS)["deleted"] == P_VIS
    assert db.query("SELECT COUNT(*) n FROM media_vecs WHERE paper_id=?", (P_VIS,))[0]["n"] == 0
    # 后台回填：同一时刻只跑一个
    monkeypatch.setattr(indexing.visual, "backfill_visual", lambda *a, **k: {"papers": 0})
    monkeypatch.setattr(indexing.visual, "_backfill_running", {"flag": True})
    assert indexing.schedule_backfill() is False
    monkeypatch.setattr(indexing.visual, "_backfill_running", {"flag": False})
    assert indexing.schedule_backfill() is True
