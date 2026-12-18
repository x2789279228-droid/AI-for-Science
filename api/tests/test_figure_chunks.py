r"""深挖工程 3.1-3.5：图块/公式进检索单测——图块三种情况（有图注/无图注/注找不上块）、
短边过滤与上限、has_formula 与读法只进索引、图/公式加成与保位、图像向量解析。"""
from __future__ import annotations

import uuid

from app import db
from app.rag import chunking, indexing

_DOC = {
    "blocks": [
        {"id": "b1", "type": "paragraph", "text": "Figure 1: The Transformer - model architecture.",
         "page": 2, "bbox": [0, 0, 1, 1], "section_path": "3 Model", "section_id": "s3",
         "latex": "None"},
        {"id": "b2", "type": "paragraph", "text": "The scaled dot-product is written below.",
         "page": 3, "bbox": [0, 0, 1, 1], "section_path": "3 Model", "section_id": "s3",
         "latex": "\frac{QK^T}{\\sqrt{d_k}}"},
    ],
    "tables": [],
    "toc": [{"id": "s3", "title": "3 Model", "parent_id": ""}],
    "figures": [
        {"id": "f1", "page": 2, "bbox": [0.1, 0.1, 0.9, 0.5],
         "caption": "Figure 1: The Transformer - model architecture.", "image_path": ""},
        {"id": "f2", "page": 3, "bbox": [0.1, 0.1, 0.9, 0.5], "caption": "", "image_path": ""},
        {"id": "f3", "page": 4, "bbox": [0.1, 0.1, 0.9, 0.5],
         "caption": "Figure 99: orphan caption not in any block.", "image_path": ""},
    ],
}


def test_figure_chunks_three_cases():
    """有图注（锚到块）/ 无图注 / 图注找不到块（block_ids 留空）。"""
    chunks = chunking.chunk_docir(_DOC, figure_descs={"f1": "[架构图] 编码器-解码器结构。"})
    figs = {c["figure_id"]: c for c in chunks if c["kind"] == "figure"}
    assert set(figs) == {"f1", "f2", "f3"}
    # 有图注 + 描述：锚点 = 图注块；描述行在展示文本里
    assert figs["f1"]["block_ids"] == ["b1"]
    assert "图说明（模型生成）：[架构图]" in figs["f1"]["text"]
    assert figs["f1"]["text"].startswith("[图 1 · p2")
    # 无图注：（无图注）标注、无锚点
    assert figs["f2"]["block_ids"] == [] and "（无图注）" in figs["f2"]["text"]
    # 图注找不到块：留空不乱锚
    assert figs["f3"]["block_ids"] == []
    assert figs["f1"]["figure_id"] == "f1"


def test_formula_marked_and_read_in_index_only():
    """3.4：含公式块标 has_formula；读法行只进 index_extra（展示文本不变）。"""
    chunks = chunking.chunk_docir(_DOC, formula_reads={"b2": "缩放点积注意力除以根号 d_k"})
    hit = next(c for c in chunks if "b2" in c["block_ids"] and c["kind"] == "detail")
    assert hit["has_formula"] is True
    assert "读法: 缩放点积注意力除以根号 d_k" in hit.get("index_extra", "")
    assert "读法" not in hit["text"], "读法不进展示文本"
    t = chunking.build_index_text("P", "S", hit["text"], extra=hit.get("index_extra", ""))
    assert "读法: 缩放点积注意力" in t and hit["text"] in t


def test_figure_cap_and_short_edge(tmp_path):
    """3.1：每篇上限 150；短边 <200px 的图不索引（尺寸可读时）。"""
    doc = {"blocks": [], "tables": [], "toc": [],
           "figures": [{"id": f"f{i}", "page": i, "bbox": [0, 0, 1, 1], "caption": "",
                        "image_path": ""} for i in range(200)]}
    chunks = chunking.chunk_docir(doc)
    assert sum(1 for c in chunks if c["kind"] == "figure") == chunking.FIGURE_CAP
    # 短边过滤：造一张 100x100 的 PNG
    try:
        from PIL import Image
    except ImportError:
        return
    small = tmp_path / "s.png"
    Image.new("RGB", (100, 100)).save(small)
    doc2 = {"blocks": [], "tables": [], "toc": [],
            "figures": [{"id": "fx", "page": 0, "bbox": [0, 0, 1, 1], "caption": "",
                         "image_path": str(small)}]}
    assert not [c for c in chunking.chunk_docir(doc2) if c["kind"] == "figure"]


def test_figure_boost_and_rescue():
    """3.5：图提示词 → 图块 ×2.0；无图块命中时保位注入。"""
    pid = f"p_fig_{uuid.uuid4().hex[:6]}"
    chunks = [
        {"text": "大量正文正文正文正文正文正文正文正文正文正文正文。",
         "page": 0, "bbox": [0, 0, 1, 1], "section_path": "s", "section_hier": "s",
         "block_ids": ["b1"], "kind": "detail"},
        {"text": "[图 1 · p1 · §s] 架构图示意", "page": 1, "bbox": [0, 0, 1, 1],
         "section_path": "s", "section_hier": "s", "block_ids": [], "kind": "figure",
         "figure_id": "f1"},
    ]
    indexing.index_chunks(pid, chunks)
    try:
        r = indexing.hybrid_search([pid], "这张架构图的示意", top_k=5)
        kinds = [(h.get("kind"), h.get("figure_boosted") or h.get("figure_rescued"))
                 for h in r["hits"]]
        assert any(k == "figure" for k, _ in kinds), f"图块必须在结果内: {kinds}"
        # 非图提示词：不加成
        r2 = indexing.hybrid_search([pid], "正文内容", top_k=5)
        assert all(not h.get("figure_boosted") for h in r2["hits"])
    finally:
        with db.tx() as c:
            for tbl in ("chunks", "chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
                c.execute(f"DELETE FROM {tbl} WHERE paper_id=?", (pid,))


def test_embed_image_parses_single_object(monkeypatch):
    """3.3：多模态响应 data 为单对象（data.embedding）与列表形都要能解析。"""
    class _R:
        def raise_for_status(self):
            pass
        def json(self):
            return {"data": {"embedding": [0.1, 0.2, 0.3]}}
    monkeypatch.setattr(indexing.httpx, "post", lambda *a, **k: _R())
    monkeypatch.setattr(indexing.settings, "embedding_api_key", "k")
    assert indexing.embed_image(b"\x89PNG\r\n\x1a\nxxxx") == [0.1, 0.2, 0.3]

    class _R2(_R):
        def json(self):
            return {"data": [{"embedding": [0.4, 0.5]}]}
    monkeypatch.setattr(indexing.httpx, "post", lambda *a, **k: _R2())
    assert indexing.embed_image(b"\x89PNG\r\n\x1a\nxxxx") == [0.4, 0.5]


def test_figure_readout_note_injected():
    """3.1(3)：图证据在场时注入模型读数防洗白约束；纯正文证据不注入。"""
    from app.rag import answering
    hit_f = {"kind": "figure", "text": "[图 1 · p1 · §s] 图示\n图说明（模型生成）：……",
             "page": 0, "bbox": [], "section_path": "s", "block_ids": [], "chunk_id": "c1"}
    hit_d = {"kind": "detail", "text": "正文", "page": 0, "bbox": [],
             "section_path": "s", "block_ids": ["b1"], "chunk_id": "c2"}
    msgs = answering.build_qa_messages("图里数值是多少？", [hit_f, hit_d])
    assert any("figure_readout_note" in (m.get("content") or "") for m in msgs)
    msgs2 = answering.build_qa_messages("正文讲了什么？", [hit_d])
    assert not any("figure_readout_note" in (m.get("content") or "") for m in msgs2)


def test_figure_descs_idempotent_rerun(monkeypatch):
    """3.2：二次回填走「已有缓存」分支——sqlite3.Row 无 .get 的重跑崩溃回归。"""
    from app import db as _db
    from app.rag import media_desc as md
    pid = f"p_fd_{uuid.uuid4().hex[:6]}"
    with _db.tx() as c:
        c.execute("INSERT INTO figure_descs(figure_key,paper_id,figure_id,model,"
                  "prompt_version,descr,has_readout,created_at) VALUES(?,?,?,?,?,?,?,?)",
                  ("k1", pid, "f1", "", "v", "[示意图] 已有描述", 0, _db.now()))
    docir = {"figures": [{"id": "f1", "image_path": "", "caption": ""}],
             "blocks": []}
    # 无裁图走 nocrop；有裁图且已有缓存 → skip（不调 LLM、不崩）
    a, s, n = md.ensure_figure_descs(pid, docir)
    assert (a, s, n) == (0, 0, 1)
    with _db.tx() as c:
        c.execute("DELETE FROM figure_descs WHERE paper_id=?", (pid,))


def test_small_captioned_figure_is_indexed(tmp_path):
    """3.1 过滤语义：短边 <200px 的带图注小线图要索引（UDL 金标形态），无图注小图才滤。"""
    try:
        from PIL import Image
    except ImportError:
        return
    small = tmp_path / "s.png"
    Image.new("RGB", (120, 120)).save(small)
    doc = {"blocks": [], "tables": [], "toc": "",
           "figures": [
               {"id": "fc", "page": 0, "bbox": [0, 0, 1, 1],
                "caption": "Figure 1.2 Regression and classification problems.",
                "image_path": str(small)},
               {"id": "fx", "page": 1, "bbox": [0, 0, 1, 1], "caption": "",
                "image_path": str(small)},
           ]}
    doc["toc"] = []
    chs = chunking.chunk_docir(doc)
    figs = {c["figure_id"] for c in chs if c["kind"] == "figure"}
    assert "fc" in figs, "带图注小线图必须索引"
    assert "fx" not in figs, "无图注小图标仍过滤"
