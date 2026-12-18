"""分级索引本体回归（S2）：目录层锚定 / cap 语义 / 图块上限随页数 / 定向刷新。

官方 3.2「长上下文分级加载」索引侧：正文前段同步建、全书目录层（toc）随同步段
入索引、图块上限随页数放大；图描述/公式读法生成后只定向刷新受影响块行（不再
全量重建——每篇 6 趟嵌入 pass 的双倍成本实证见 docs/acceptance/tiered-index-s0/）。
"""
from __future__ import annotations

from app import db
from app.config import settings
from app.rag import indexing
from app.rag.chunking import FIGURE_CAP, build_index_chunks, toc_layer_chunks

BBOX = [0.1, 0.1, 0.9, 0.2]


def _docir(blocks: list[dict], toc: list[dict], figures: list[dict] | None = None,
           pages: int = 541) -> dict:
    return {"meta": {"title": "Book", "page_count": pages}, "blocks": blocks,
            "tables": [], "figures": figures or [], "toc": toc}


def _blk(bid: str, text: str, page: int, sp: str, type_: str = "paragraph") -> dict:
    return {"id": bid, "type": type_, "text": text, "page": page,
            "section_path": sp, "bbox": BBOX}


# ---------- 目录层 ----------

def test_toc_layer_anchors_heading_and_body_block():
    """cap 外 toc 条目锚定标题块 + 其后首个正文块（页/bbox/块 id 齐全，可跳转可溯源）。"""
    blocks = [
        _blk("h9", "18\nDiffusion models", 299, "Diffusion models", "heading"),
        _blk("b9", "diffusion body text here. " * 8, 299, "Diffusion models"),
        _blk("b10", "more diffusion text. " * 8, 300, "Diffusion models"),
    ]
    toc = [{"level": 1, "title": "Diffusion models", "page": 300}]
    out = toc_layer_chunks(_docir(blocks, toc), covered_max_page=120)
    assert len(out) == 1
    c = out[0]
    assert c["kind"] == "toc" and c["page"] == 300
    assert "Diffusion models" in c["text"]
    assert c["block_ids"][:1] == ["h9"], "必须锚定标题块"
    assert "b9" in c["block_ids"], "标题块后的首个正文块入锚"
    assert c["bbox"] == BBOX


def test_toc_layer_only_entries_beyond_cover():
    blocks = [_blk("b1", "early body. " * 8, 5, "Early")]
    toc = [{"level": 1, "title": "Early", "page": 5},
           {"level": 1, "title": "Late", "page": 400}]
    out = toc_layer_chunks(_docir(blocks, toc), covered_max_page=120)
    assert [c["title"] if "title" in c else c["section_path"] for c in out] == ["Late"]


# ---------- build_index_chunks（cap 语义） ----------

def test_build_index_chunks_cap_none_is_full():
    blocks = [_blk("b1", "body text here. " * 8, 500, "Ch")]
    toc = [{"level": 1, "title": "Ch", "page": 500}]
    chunks = build_index_chunks(_docir(blocks, toc), cap=None)
    assert not [c for c in chunks if c["kind"] == "toc"], "不截断时不产目录层（正文已全量）"


def test_build_index_chunks_cap_produces_body_and_toc():
    blocks = [
        _blk("b1", "early chapter body. " * 8, 10, "Early"),
        _blk("b2", "late chapter body. " * 8, 400, "Late"),
    ]
    toc = [{"level": 1, "title": "Early", "page": 10},
           {"level": 1, "title": "Late", "page": 400}]
    chunks = build_index_chunks(_docir(blocks, toc, pages=500), cap=120)
    body = [c for c in chunks if c["kind"] != "toc"]
    assert body and all(c["page"] < 120 for c in body)
    tocs = [c for c in chunks if c["kind"] == "toc"]
    assert [c["page"] for c in tocs] == [400]


# ---------- 图块上限随页数放大 ----------

def test_figure_cap_scales_with_page_count():
    """541 页 → 名额 = 150×⌈541/120⌉ = 750 ≥ 200 张全部入索引；20 页小书仍 150。"""
    figs = [{"id": f"f{i}", "page": i % 500, "bbox": BBOX, "caption": f"Fig {i} plot"} for i in range(200)]
    blocks = [_blk("b1", "body. " * 8, 0, "Ch")]
    big = build_index_chunks(_docir(blocks, [], figures=figs, pages=541), cap=None)
    assert sum(1 for c in big if c["kind"] == "figure") == 200
    small = build_index_chunks(_docir(blocks, [], figures=figs, pages=20), cap=None)
    assert sum(1 for c in small if c["kind"] == "figure") == FIGURE_CAP


# ---------- 定向刷新（refresh_media_chunks） ----------

def test_refresh_media_chunks_updates_only_changed(monkeypatch, tmp_path):
    """desc 注入使图块文本变化 → 只刷新该行（文本+三列向量+FTS）；无变化再跑 → 0。"""
    from app.config import settings
    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")

    def fake_embed(texts):
        out = [[float(len(t)) % 97, 1.0] for t in texts]
        return out

    monkeypatch.setattr(indexing, "_embed_texts", fake_embed)

    paper_id = "p_tier_refresh"
    docir = {
        "meta": {"title": "Refresh", "page_count": 10},
        "blocks": [_blk("b1", "body text. " * 8, 0, "Ch")],
        "tables": [],
        "figures": [{"id": "f1", "page": 0, "bbox": BBOX, "caption": "Fig 1 curve"}],
        "toc": [],
    }
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,arxiv_id,file_path,file_hash,"
                  "page_count,docir_path,created_at,doc_type) VALUES(?,?,?,?,?,?,?,?,?)",
                  (paper_id, "Refresh", "", str(tmp_path / "x.pdf"), f"h_{paper_id}",
                   10, str(tmp_path / "d.json"), 1.0, "paper"))
        old_text = "[图 f1 · p0 · §Ch] Fig 1 curve"   # 无 desc 的旧文本
        c.execute("INSERT INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,"
                  "section_path,block_ids,kind,pages_json,has_formula,figure_id,text_index,"
                  "text_index_llm) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  ("c_fig_old", paper_id, 0, old_text, old_text, 0, "[]", "Ch", "[]",
                   "figure", "[0]", 0, "f1", old_text, old_text))
        for tbl in ("chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
            c.execute(f"INSERT INTO {tbl}(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      ("c_fig_old", paper_id, old_text))
        c.execute("INSERT INTO figure_descs(figure_key,paper_id,figure_id,descr,created_at)"
                  " VALUES(?,?,?,?,1)", (f"key_{paper_id}_f1", paper_id, "f1",
                                         "A descending curve over epochs."))
    try:
        n = indexing.refresh_media_chunks(paper_id, docir)
        assert n == 1, "desc 注入后文本有变 → 刷新 1 块"
        row = db.query("SELECT text, text_index, vec IS NOT NULL AS v FROM chunks WHERE id='c_fig_old'")[0]
        assert "A descending curve" in row["text"]
        assert row["v"] == 1, "重嵌后向量存在"
        fts = db.query("SELECT text_cjk FROM chunks_fts WHERE chunk_id='c_fig_old'")[0]
        assert "descending" in fts["text_cjk"].lower()
        assert indexing.refresh_media_chunks(paper_id, docir) == 0, "无变化 → 0"
    finally:
        with db.tx() as c:
            for tbl in ("chunks", "chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm",
                        "figure_descs"):
                c.execute(f"DELETE FROM {tbl} WHERE paper_id=?", (paper_id,))
            c.execute("DELETE FROM papers WHERE id=?", (paper_id,))


# ---------- index_chunks_range（页窗追加） ----------

def _seed_sync_chunks(paper_id: str, tmp_path) -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,arxiv_id,file_path,file_hash,"
                  "page_count,docir_path,created_at,doc_type) VALUES(?,?,?,?,?,?,?,?,?)",
                  (paper_id, "TailDoc", "", str(tmp_path / "x.pdf"), f"h_{paper_id}",
                   200, str(tmp_path / "d.json"), 1.0, "paper"))
        for i, (cid, page) in enumerate((("c_s1", 10), ("c_s2", 20))):
            t = f"sync chunk at p{page}"
            c.execute("INSERT INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,"
                      "section_path,block_ids,kind,pages_json,has_formula) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, paper_id, i, t, t, page, "[]", "Ch", "[]", "detail", f"[{page}]", 0))
            for tbl in ("chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
                c.execute(f"INSERT INTO {tbl}(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                          (cid, paper_id, t))


def _drop_paper(paper_id: str) -> None:
    with db.tx() as c:
        for tbl in ("chunks", "chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm", "papers"):
            c.execute(f"DELETE FROM {tbl} WHERE {'id' if tbl == 'papers' else 'paper_id'}=?",
                      (paper_id,))


def test_index_chunks_range_replaces_only_window(monkeypatch, tmp_path):
    """页窗删旧插新：同步段（p10/p20）不动；窗口 [100,200) 内旧行被替换；seq 续排。"""
    from app.rag.chunking import chunk_docir

    paper_id = "p_tier_range"
    _seed_sync_chunks(paper_id, tmp_path)
    monkeypatch.setattr(settings, "embedding_backend", "off")
    docir = {
        "meta": {"title": "TailDoc", "page_count": 200},
        "blocks": [
            _blk("b_stale", "stale tail text one. " * 8, 150, "Late"),
            _blk("b_new", "fresh tail body text. " * 8, 160, "Late"),
            _blk("b_new2", "more fresh tail text. " * 8, 170, "Late"),
        ],
        "tables": [], "figures": [], "toc": [],
    }
    try:
        # 预置窗口内的旧块（p150 旧文本，验证被页窗替换）
        with db.tx() as c:
            t = "old stale row"
            c.execute("INSERT INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,"
                      "section_path,block_ids,kind,pages_json,has_formula) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      ("c_stale", paper_id, 9, t, t, 150, "[]", "Late", "[]", "detail", "[150]", 0))
            for tbl in ("chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
                c.execute(f"INSERT INTO {tbl}(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                          ("c_stale", paper_id, t))
        window = {**docir,
                  "blocks": [b for b in docir["blocks"] if 100 <= b["page"] < 200],
                  "tables": [], "figures": []}
        chunks = chunk_docir(window)
        assert chunks, "窗口内应有块"
        n = indexing.index_chunks_range(paper_id, chunks, page_lo=100, page_hi=200)
        assert n == len(chunks)
        rows = db.query("SELECT id, seq, page FROM chunks WHERE paper_id=? ORDER BY page",
                        (paper_id,))
        pages = [r["page"] for r in rows]
        assert pages[0] == 10 and pages[1] == 20, "同步段两块必须原样保留"
        assert all(100 <= p < 200 for p in pages[2:]), "窗口外不得新增行"
        assert "c_stale" not in {r["id"] for r in rows}, "窗口内旧行必须被替换"
        assert rows[2]["seq"] == 10, "seq 接同步段最大值（1）续排"
        for tbl in ("chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
            cnt = db.query(f"SELECT COUNT(*) c FROM {tbl} WHERE paper_id=?", (paper_id,))[0]["c"]
            assert cnt == len(rows), f"{tbl} 影子行数必须与块表一致（验收线）"
    finally:
        _drop_paper(paper_id)


def test_run_index_tail_fills_body_beyond_sync(monkeypatch, tmp_path):
    """作业流：后段块入库、同步段不动、非长文档直接 done。"""
    import json as _json

    from app.config import DOCIR_DIR as _real_docir_dir
    from app.library import pipeline

    paper_id = "p_tier_tailjob"
    _seed_sync_chunks(paper_id, tmp_path)
    monkeypatch.setattr(settings, "embedding_backend", "off")
    docir = {
        "meta": {"title": "TailDoc", "page_count": 200, "long_doc": True},
        "blocks": [_blk(f"b{i}", f"tail body number {i}. " * 8, 100 + i * 10, "Late")
                   for i in range(9)],
        "tables": [], "figures": [], "toc": [],
    }
    tail_docir_path = tmp_path / "docir" / f"{paper_id}.json"
    tail_docir_path.parent.mkdir(parents=True, exist_ok=True)
    tail_docir_path.write_text(_json.dumps(docir, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(pipeline, "DOCIR_DIR", tail_docir_path.parent)
    try:
        pipeline._run_index_tail("job_tail_x", paper_id, 100, 200)
        rows = db.query("SELECT page FROM chunks WHERE paper_id=? ORDER BY page", (paper_id,))
        pages = [r["page"] for r in rows]
        assert pages[0] == 10 and pages[1] == 20, "同步段不动"
        assert all(p >= 100 for p in pages[2:]) and len(pages) > 2, "后段块已入库"
    finally:
        _drop_paper(paper_id)
    assert _real_docir_dir.exists()   # DOCIR_DIR 恢复由 monkeypatch 兜底


def test_submit_index_tail_cancels_queued_predecessor(monkeypatch):
    """门面幂等：提交前清掉同篇 queued 旧窗口；池仅接收新作业。"""
    from app import jobs

    paper_id = "p_tier_facade"
    with db.tx() as c:
        c.execute("INSERT INTO jobs(id,kind,paper_id,status,progress,message,created_at,"
                  "updated_at) VALUES('j_old','index_tail',?,'queued',0,'',1,1)", (paper_id,))
    captured: list[tuple] = []

    class _StubPool:
        def submit(self, fn, *args):
            captured.append((fn, args))

    monkeypatch.setattr(jobs, "_live_tail_pool", lambda: _StubPool())
    try:
        jid = jobs.submit_index_tail(paper_id, 120, 541)
        old = db.get_job("j_old")
        new = db.get_job(jid)
        assert old["status"] == "cancelled", "queued 旧作业必须被清掉"
        assert new["status"] == "queued" and new["kind"] == "index_tail"
        assert captured and captured[0][1][:3] == (jid, paper_id, 120)
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM jobs WHERE paper_id=?", (paper_id,))
