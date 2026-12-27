"""检索层边界分支补测（R7 拆分前 G4：indexing.py 覆盖率 ≥80%）。

覆盖离线可测的分支：rerank 失败/边界（长度不符/全空 text/HTTP 错误/坏 index）、
embed_image 降级链、_figure_vec 三档模式、kind/table 保位检索、hybrid 主分支。
网络一律 monkeypatch httpx（密闭口径）。
"""
from __future__ import annotations

import httpx
import pytest

from app import db
from app.config import settings
from app.rag import indexing


@pytest.fixture()
def indexed_paper(tmp_path, monkeypatch):
    """入库一篇带 figure/table/formula 块的论文（chunks 手工写入，不跑解析）。"""
    paper_id = "p_rtedge"
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,arxiv_id,file_path,file_hash,page_count,"
                  "docir_path,created_at,doc_type) VALUES(?,?,?,?,?,?,?,?,?)",
                  (paper_id, "RT Edge", "2401.00042", str(tmp_path / "x.pdf"),
                   f"hash_{paper_id}", 1, str(tmp_path / "d.json"), 1.0, "paper"))
        rows = [
            ("c_t1", "text 512 dims encoder", 0, "1", "paragraph", 0, "[]"),
            ("c_f1", "[Figure 1] architecture overview", 0, "2", "figure", 0, "[]"),
            ("c_tab", "| model | BLEU |", 0, "3", "table", 0, "[]"),
            ("c_q1", "E=mc^2 energy", 0, "4", "formula", 1, "[]"),
        ]
        for cid, text, page, bbox, kind, has_f, pages in rows:
            c.execute("INSERT INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,"
                      "section_path,block_ids,kind,pages_json,has_formula)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, paper_id, 0, text, text, page, bbox, "", f'["{cid}"]',
                       kind, pages, has_f))
            c.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (cid, paper_id, text))
    yield paper_id
    with db.tx() as c:
        c.execute("DELETE FROM chunks WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM papers WHERE id=?", (paper_id,))


def _hit(hid, text="body"):
    return {"chunk_id": hid, "paper_id": "p_rtedge", "page": 1, "text": text, "score": 1.0}


# ---------- rerank 分支 ----------

def test_rerank_empty_hits_returns_list(indexed_paper):
    assert indexing.rerank_hits("q", []) == []


def test_rerank_no_key_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "rerank_api_key", "")
    assert indexing.rerank_hits("q", [_hit("a")]) is None


def test_rerank_documents_length_mismatch_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "rerank_api_key", "stub")
    assert indexing.rerank_hits("q", [_hit("a"), _hit("b")], documents=["only-one"]) is None


def test_rerank_all_text_missing_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "rerank_api_key", "stub")
    hits = [{"chunk_id": "a", "text": "  "}, {"chunk_id": "b"}]
    assert indexing.rerank_hits("q", hits) is None


def test_rerank_http_error_returns_none_and_records(monkeypatch):
    monkeypatch.setattr(settings, "rerank_api_key", "stub")

    class _Resp:
        def raise_for_status(self):
            raise RuntimeError("boom-500")

        def json(self):
            return {}

    monkeypatch.setattr(indexing.httpx, "post", lambda *a, **kw: _Resp())
    assert indexing.rerank_hits("q", [_hit("a", "real text")]) is None
    assert "boom-500" in indexing.rerank._RERANK_LAST_ERROR


def test_rerank_success_resets_error_and_sorts(monkeypatch):
    monkeypatch.setattr(settings, "rerank_api_key", "stub")
    indexing.rerank._RERANK_LAST_ERROR = "stale"

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"results": [{"index": 1, "relevance_score": 0.9},
                                {"index": 0, "relevance_score": 0.5}]}

    monkeypatch.setattr(indexing.httpx, "post", lambda *a, **kw: _Resp())
    out = indexing.rerank_hits("q", [_hit("a", "alpha"), _hit("b", "beta")])
    assert [h["chunk_id"] for h in out] == ["b", "a"]
    assert indexing.rerank._RERANK_LAST_ERROR == ""


# ---------- embed_image / _figure_vec ----------

def test_embed_image_guards(monkeypatch):
    # 护栏用例：钉掉本机 .env 的视觉引擎凭据，并把 httpx.post 换成 transport 桩（不出网）
    monkeypatch.setattr(settings, "vision_embedding_base_url", "")
    monkeypatch.setattr(settings, "vision_embedding_api_key", "")
    monkeypatch.setattr(settings, "vision_embedding_model", "")
    calls: list[str] = []

    def _stub_post(url, *args, **kwargs):
        calls.append(str(url))
        raise httpx.ConnectError("stubbed transport: embed_image guard test")

    monkeypatch.setattr(indexing.httpx, "post", _stub_post)
    monkeypatch.setattr(settings, "embedding_api_key", "")
    assert indexing.embed_image(b"png") is None
    monkeypatch.setattr(settings, "embedding_api_key", "stub")
    assert indexing.embed_image(b"") is None
    assert calls == [], "护栏路径不得发起任何嵌入请求"


def test_embed_image_success(monkeypatch):
    monkeypatch.setattr(settings, "embedding_api_key", "stub")

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": {"embedding": [0.1, 0.2]}}

    captured = {}
    monkeypatch.setattr(indexing.httpx, "post", lambda url, **kw: captured.update(url=url) or _Resp())
    vec = indexing.embed_image(b"PNG")
    assert vec == [0.1, 0.2]
    assert "embeddings/multimodal" in captured["url"]


def test_figure_vec_modes(monkeypatch, tmp_path):
    ch = {"kind": "figure", "image_path": str(tmp_path / "x.png")}
    # 钉死文本 / 视觉引擎同源：视觉引擎三项置空 → 逐项回退文本引擎，不受本机 .env 影响
    monkeypatch.setattr(settings, "embedding_base_url", "https://emb.example")
    monkeypatch.setattr(settings, "embedding_model", "text-m")
    monkeypatch.setattr(settings, "vision_embedding_base_url", "")
    monkeypatch.setattr(settings, "vision_embedding_api_key", "")
    monkeypatch.setattr(settings, "vision_embedding_model", "")
    assert indexing.engines_differ() is False
    monkeypatch.setattr(settings, "figure_vector_mode", "none")
    assert indexing._figure_vec(ch, [1.0]) == [1.0]
    monkeypatch.setattr(settings, "figure_vector_mode", "image")
    (tmp_path / "x.png").write_bytes(b"PNG")
    monkeypatch.setattr(indexing, "embed_image", lambda b: None)   # 图向量失败 → 回退文本
    assert indexing._figure_vec(ch, [1.0]) == [1.0]
    monkeypatch.setattr(indexing, "embed_image", lambda b: [0.5, 0.5])
    assert indexing._figure_vec(ch, [1.0]) == [0.5, 0.5]
    monkeypatch.setattr(settings, "figure_vector_mode", "fused")
    assert len(indexing._figure_vec({**ch, "kind": "paragraph"}, [1.0, 0.0])) == 2  # 非 figure 直通


# ---------- kind/table 保位检索 ----------

def test_kind_only_search_figure_and_formula(indexed_paper):
    hits = indexing._kind_only_search([indexed_paper], "Figure 1 architecture", kind="figure")
    assert hits and hits[0]["chunk_id"] == "c_f1"
    hits = indexing._kind_only_search([indexed_paper], "energy", kind="formula",
                                      has_formula=True)
    assert hits and hits[0]["chunk_id"] == "c_q1"


def test_table_only_search(indexed_paper):
    """S1-4：按查询词面命中打分——「BLEU」命中的是 c_tab，不再是页序盲取。"""
    hits = indexing._table_only_search([indexed_paper], q="BLEU 分数")
    assert hits and hits[0]["chunk_id"] == "c_tab"


def test_table_only_search_no_lexical_match_injects_nothing(indexed_paper):
    """S1-4：查询词与任何表块零命中 / 无查询词 → 不注入（诚实缺位，不凑数）。"""
    assert indexing._table_only_search([indexed_paper], q="量子波动") == []
    assert indexing._table_only_search([indexed_paper]) == []


# ---------- hybrid 主分支（dense 关闭 → BM25 单通道降级） ----------

def test_hybrid_search_bm25_only_fallback(indexed_paper, monkeypatch):
    monkeypatch.setattr(indexing, "_query_vector", lambda q: None)
    out = indexing.hybrid_search([indexed_paper], "encoder dims", top_k=5)
    assert out["hits"] and out["hits"][0]["paper_id"] == indexed_paper
