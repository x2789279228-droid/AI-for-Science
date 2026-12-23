"""图检索通道（通道 3）：块级 kg_search、篇级图先验、融合开关。
- kg_search：查询链接到的实体 → 范围内的真实块（每条命中都提及至少一个相关实体）；种子块标 seed；
  一跳扩展只在没有种子块时提供间接命中（expand=False 时为空）；没图 / 链接不到 → 空
- kg_paper_prior / rank_papers_with_prior：关系权重、kind 过滤、只收候选集内论文
- hybrid_search：开关关 = 旧返回逐字节一致；开 = 图通道进同一次 RRF（权重生效）、channels / 计数如实
- probe_doc_scope：篇级先验让「没被直接命中但相关」的论文进范围（开关关时不变）
"""
from __future__ import annotations

import pytest

from app import cache, db
from app.config import settings
from app.rag import indexing
from app.rag.cjk import cjk_bigram
from app.services import chat as chat_svc
from tests import fixtures_kg as fx

P1, P2, P3 = fx.PIDS


@pytest.fixture()
def built(monkeypatch):
    fx.wipe_corpus()
    pids = fx.seed_corpus()
    from app.rag import kg
    load = kg.build._load_corpus
    monkeypatch.setattr(kg.build, "_load_corpus", lambda: fx.only_papers(load(), pids))
    kg.build_all(use_llm=False, now=1000.0)
    yield
    fx.wipe_corpus()


def _seed_fts() -> None:
    """夹具块补 FTS 影子行（bm25 通道的数据源；实体图本身不依赖它）。"""
    with db.tx() as c:
        for pid in fx.PIDS:
            for seq, (section, text) in enumerate(fx.BODY[pid]):
                c.execute("INSERT OR REPLACE INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                          (f"{pid}_c{seq}", pid, cjk_bigram(text)))


def _mentions_any(hit: dict, names: list[str]) -> bool:
    row = db.query("SELECT text FROM chunks WHERE id=?", (hit["chunk_id"],))[0]
    return any(n.lower() in (row["text"] or "").lower() for n in names)


def test_kg_search_returns_real_chunks_that_mention_linked_entities(built):
    q = "How does layer normalization interact with warmup in the Pre-LN Transformer?"
    hits = indexing.kg_search([P1], q, top_k=5)
    assert hits and all(h["paper_id"] == P1 for h in hits), "范围：只在给定论文内取块"
    assert all(h["kg"]["seed"] for h in hits)
    names = {n for h in hits for n in h["kg"]["entities"]}
    assert {"layer normalization", "learning rate warmup", "Pre-LN Transformer"} <= names
    for h in hits:
        assert _mentions_any(h, h["kg"]["entities"]), "每条命中都是提及相关实体的真实块"
        assert {"chunk_id", "paper_id", "text", "page", "section_path", "score"} <= set(h)
    scores = [h["score"] for h in hits]
    assert scores == sorted(scores, reverse=True)
    assert len(hits) <= 5


def test_kg_search_is_empty_without_graph_scope_or_linkable_query(built):
    assert indexing.kg_search([P1], "qqq zzz nothing linkable here", top_k=5) == []
    assert indexing.kg_search([], "layer normalization", top_k=5) == []
    assert indexing.kg_search([P1], "   ", top_k=5) == []
    assert indexing.kg_search([P1, P1], "dropout", top_k=5), "重复论文 id 去重后仍可检索"
    fx.wipe_kg_tables()
    cache.bump_revision()
    assert indexing.kg_search([P1], "layer normalization", top_k=5) == [], "没有图 → 通道如实缺席"


def test_kg_search_expansion_only_supplies_indirect_hits(built):
    q = "RoBERTa on the GLUE benchmark"
    assert indexing.kg_search([P1, P3], q, expand=False) == [], "这两篇没有种子实体的提及"
    hits = indexing.kg_search([P1, P3], q, top_k=10)
    assert hits and not any(h["kg"]["seed"] for h in hits), "扩展命中如实标 seed=False"
    assert all(h["paper_id"] in (P1, P3) for h in hits)
    assert indexing.kg_search([P2], q, top_k=10)[0]["kg"]["seed"], "有种子的论文里种子块在前"


def test_kg_search_top_k_and_determinism(built):
    q = "layer normalization warmup dropout BERT Transformer"
    full = indexing.kg_search([P1], q, top_k=50)
    top2 = indexing.kg_search([P1], q, top_k=2)
    assert len(full) >= 2 and [h["chunk_id"] for h in top2] == [h["chunk_id"] for h in full[:2]]
    assert [h["chunk_id"] for h in indexing.kg_search([P1], q, top_k=50)] == [h["chunk_id"] for h in full]


def test_kg_paper_prior_weights_kinds_and_candidate_set():
    with db.tx() as c:
        for src, dst, kind, w in (("pa", "pb", "cites", 1.0), ("pb", "pc", "cocites", 10.0),
                                  ("pc", "pa", "shares_entities", 0.8), ("pa", "pd", "same_community", 1.0),
                                  ("pa", "pout", "cites", 1.0)):
            c.execute("INSERT OR REPLACE INTO graph_adj(src,dst,kind,weight,evidence_json) VALUES(?,?,?,?,?)",
                      (src, dst, kind, w, "{}"))
    counts = {"pa": 3, "pb": 2, "pc": 2, "pd": 1, "pe": 2}
    cands = ["pa", "pb", "pc", "pd", "pe"]
    prior = indexing.kg_paper_prior(counts, cands)
    assert "pout" not in prior and "pe" not in prior, "只收候选集内、且与种子相邻的论文"
    # pa：pb(cites) 2×1.0 + pc(shares) 2×0.6×0.8 + pd(same_comm) 1×0.3 = 3.26；pb：pa 3×1.0 + pc 2×0.5×1.0 = 4.0
    assert prior["pa"] == pytest.approx(3.26) and prior["pb"] == pytest.approx(4.0)
    assert prior["pc"] == pytest.approx(3 * 0.6 * 0.8 + 2 * 0.5 * 1.0) and prior["pd"] == pytest.approx(0.9)
    # 分数 = 命中数 + 0.5 × 先验：pa 4.63 / pb 4.0 / pc 3.22 / pe 2.0 / pd 1.45
    assert indexing.rank_papers_with_prior(counts, cands, keep=3) == ["pa", "pb", "pc"]
    # 只看引用：pa 3+1.0=4.0 / pb 2+1.5=3.5 / pc 2 / pe 2 / pd 1 → pc 与 pe 同分按 id
    assert indexing.rank_papers_with_prior(counts, cands, keep=5, kinds=("cites",)) == [
        "pa", "pb", "pc", "pe", "pd"]
    # 只看同社区：pa 3+0.15 / pb 2 / pc 2 / pe 2 / pd 1+0.15 → 三个 2 分的同分按 id
    assert indexing.rank_papers_with_prior(counts, cands, keep=5, kinds=("same_community",)) == [
        "pa", "pb", "pc", "pe", "pd"]
    assert indexing.kg_paper_prior({}, cands) == {} and indexing.kg_paper_prior(counts, []) == {}


def test_hybrid_search_switches_off_is_byte_identical_and_on_fuses_kg(built, monkeypatch):
    _seed_fts()
    monkeypatch.setattr(settings, "kg_search_enabled", False)
    monkeypatch.setattr(settings, "visual_channel_enabled", False)
    q = "layer normalization warmup in the Pre-LN Transformer"
    base = indexing.hybrid_search([P1], q, top_k=8)
    assert set(base) == {"hits", "channels", "bm25_count", "dense_count"} and base["channels"] == ["bm25"]

    monkeypatch.setattr(settings, "kg_search_enabled", True)
    off_query = indexing.hybrid_search([P1], "qqq zzz", top_k=8)   # bm25 / 图通道都无命中
    assert off_query["hits"] == [] and off_query["channels"] == ["bm25"]
    assert off_query["kg_count"] == 0, "开关打开的通道带计数（哪怕缺席）"

    monkeypatch.setattr(settings, "kg_channel_weight", 0.5)
    res = indexing.hybrid_search([P1], q, top_k=8)
    assert res["channels"] == ["bm25", "kg"] and res["kg_count"] > 0
    manual = indexing.rrf_fuse(("bm25", indexing.fts_search([P1], q, 8)),
                               ("kg", indexing.kg_search([P1], q, 8)), top_k=8,
                               channel_weights={"kg": 0.5})
    assert [(h["chunk_id"], h["rrf"]) for h in res["hits"]] == [(h["chunk_id"], h["rrf"]) for h in manual]
    assert any("kg" in [s["channel"] for s in h.get("sources", [])] for h in res["hits"])


def test_hybrid_search_with_visual_channel_names_it(built, monkeypatch):
    _seed_fts()
    monkeypatch.setattr(settings, "visual_channel_enabled", True)
    monkeypatch.setattr(indexing, "visual_search", lambda pids, q, top_k=20: [
        {"chunk_id": f"{P1}_c1", "paper_id": P1, "text": "t", "page": 1, "score": 0.9}])
    res = indexing.hybrid_search([P1], "layer normalization", top_k=8)
    assert res["channels"] == ["bm25", "visual"] and res["visual_count"] == 1
    assert set(res) == {"hits", "channels", "bm25_count", "dense_count", "visual_count"}


def test_probe_doc_scope_uses_graph_prior_only_when_enabled(monkeypatch):
    pids = ["pa", "pb", "pc", "pd"]
    hits = [{"paper_id": "pa"}] * 2 + [{"paper_id": "pb"}] * 2 + [{"paper_id": "pc"}] * 2
    monkeypatch.setattr(indexing, "hybrid_search", lambda pids, q, top_k=24: {"hits": hits})
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO graph_adj(src,dst,kind,weight,evidence_json) VALUES(?,?,?,?,?)",
                  ("pb", "pc", "cites", 1.0, "{}"))
    monkeypatch.setattr(settings, "kg_paper_prior_enabled", False)
    assert chat_svc.probe_doc_scope(pids, "q", keep=2) == ["pa", "pb"], "开关关：只按命中数（同分保序）"
    monkeypatch.setattr(settings, "kg_paper_prior_enabled", True)
    monkeypatch.setattr(settings, "kg_edge_kinds", "entity,cites")
    # pb / pc 互引：2 + 0.5×(2×1.0) = 3.0 > 无关的 pa 2.0 → 相关的两篇排到前面
    assert chat_svc.probe_doc_scope(pids, "q", keep=2) == ["pb", "pc"]
    monkeypatch.setattr(settings, "kg_edge_kinds", "entity")
    assert chat_svc.probe_doc_scope(pids, "q", keep=2) == ["pa", "pb"], "没有任何文献关系 kind → 与开关关一致"
    monkeypatch.setattr(settings, "kg_edge_kinds", "entity,cocites")
    assert chat_svc.probe_doc_scope(pids, "q", keep=2) == ["pa", "pb"], "关系种类不在范围内 → 不加分"
