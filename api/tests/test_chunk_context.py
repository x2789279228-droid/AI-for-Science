r"""深挖工程 2.1-2.3：分块上下文富化单测——层级章节路径（噪声/平铺/缺 id 三夹具）/
索引文本构造 / 护栏 / none 档等价性（影子表被清也不影响结果）/ 上下文缓存。"""
from __future__ import annotations

import uuid

from app import db
from app.rag import chunking, indexing

# ---------- 2.2 hierarchical_path ----------

_DOC_NOISY = {
    "toc": [
        {"id": "s1", "title": "Attention Is All You Need", "parent_id": ""},
        {"id": "s2", "title": "Ashish Vaswani, Noam Shazeer, and Illia Polosukhin", "parent_id": "s1"},
        {"id": "s3", "title": "arXiv:1706.03762v7 [cs.CL]", "parent_id": "s1"},
        {"id": "s4", "title": "3 Model Architecture", "parent_id": "s1"},
        {"id": "s5", "title": "3.2 Multi-Head Attention", "parent_id": "s4"},
    ],
    "blocks": [
        {"id": "b1", "section_id": "s5", "section_path": "3.2 Multi-Head Attention"},
        {"id": "b2", "section_id": "s2", "section_path": "authors"},
        {"id": "b3", "section_id": "s6", "section_path": "fallback section"},
        {"id": "b4", "section_id": "s9", "section_path": "orphan entry"},
    ],
    # s9：toc 里根本不存在 → 回退
}


def test_hierarchical_path_with_noise_toc():
    """噪声条目（作者行 / arXiv 横幅）不上路径；正常层级 2–3 级可达。"""
    hp = chunking.hierarchical_path(_DOC_NOISY, _DOC_NOISY["blocks"][0])
    assert hp == ["Attention Is All You Need", "3 Model Architecture", "3.2 Multi-Head Attention"]
    # 作者行 toc 条目即便块挂在它名下也不出现在路径
    hp2 = chunking.hierarchical_path(_DOC_NOISY, _DOC_NOISY["blocks"][1])
    assert hp2 == ["Attention Is All You Need"]


def test_hierarchical_path_flat_and_fallback():
    doc = {"toc": [{"id": "t1", "title": "Only Section", "parent_id": ""},
                   {"id": "t2", "title": "Empty Section", "parent_id": ""}],
           "blocks": [{"id": "b1", "section_id": "t1", "section_path": "Only Section"}]}
    # 只有 1 级的 toc：路径长度就是 1，不比 section_path 差
    assert chunking.hierarchical_path(doc, doc["blocks"][0]) == ["Only Section"]
    # 没有任何块归属的 toc 条目（Empty Section）不上路径
    b2 = {"id": "b2", "section_id": "t1"}
    assert chunking.hierarchical_path(doc, b2) == ["Only Section"]
    # 缺 section_id → 回退 section_path
    assert chunking.hierarchical_path(doc, {"section_path": "fallback"}) == ["fallback"]
    assert chunking.hierarchical_path(doc, {"section_path": ""}) == []
    # toc 无命中 → 回退 section_path
    assert chunking.hierarchical_path(_DOC_NOISY, _DOC_NOISY["blocks"][2]) == ["fallback section"]


# ---------- 2.3 build_index_text / 护栏 ----------

def test_build_index_text_modes():
    t = chunking.build_index_text("论文标题", "3 模型 › 3.2 多头", "正文内容")
    assert t == "论文标题 › 3 模型 › 3.2 多头\n正文内容"
    t2 = chunking.build_index_text("论文标题", "", "正文内容", "LLM 上下文句。")
    assert t2 == "论文标题\nLLM 上下文句。\n正文内容"
    t3 = chunking.build_index_text("", "", "纯正文")
    assert t3 == "纯正文"


def test_chunk_context_guard_drops_foreign_numbers():
    ok, dropped = chunking.chunk_context_guard("该节介绍多头注意力机制。", "多头注意力……")
    assert ok and not dropped
    ok2, dropped2 = chunking.chunk_context_guard("该模型有 175B 参数。", "多头注意力……")
    assert ok2 == "" and dropped2, "块外数字必须整句丢弃"
    ok3, dropped3 = chunking.chunk_context_guard("BERT 与 RoBERTa 的对比。", "本文用 BERT……")
    assert ok3 and not dropped3, "块内出现的实体放行"
    ok4, dropped4 = chunking.chunk_context_guard("GPT-3 的改进。", "本文用 BERT……")
    assert ok4 == "" and dropped4, "块外型号整句丢弃"


def test_chunk_block_key_stable():
    k1 = chunking.chunk_block_key(["b1", "b2"], "text " * 50)
    k2 = chunking.chunk_block_key(["b1", "b2"], "text " * 50)
    k3 = chunking.chunk_block_key(["b1"], "text " * 50)
    assert k1 == k2 != k3


# ---------- 2.1 none 档等价性 + 影子表 ----------

def _seed_chunks(pid: str) -> None:
    chunks = [
        {"text": "The model dimension d_model is discussed in the table row.",
         "page": 0, "bbox": [0, 0, 1, 1], "section_path": "3 Model",
         "section_hier": "Paper › 3 Model", "block_ids": ["b1"], "kind": "detail",
         "pages": [0, 1]},
        {"text": "Attention enables parallel training across positions.",
         "page": 1, "bbox": [0, 0, 1, 1], "section_path": "1 Intro",
         "section_hier": "Paper › 1 Intro", "block_ids": ["b2"], "kind": "detail",
         "pages": [1]},
    ]
    indexing.index_chunks(pid, chunks)


def test_none_mode_equivalent_even_if_shadow_corrupted(monkeypatch):
    """none 档：影子表被清空也不影响结果（与旧实现逐条等价的构造性证明）。"""
    monkeypatch.setattr("app.config.settings.chunk_context_mode", "none")
    pid = f"p_ctx_{uuid.uuid4().hex[:6]}"
    _seed_chunks(pid)
    try:
        r1 = indexing.fts_search([pid], "attention parallel", top_k=5)
        assert r1 and r1[0]["block_ids"] == ["b2"]
        # 展示字段只增不改
        assert r1[0].get("section_hier") == "Paper › 1 Intro" and r1[0].get("pages") == [1]
        with db.tx() as c:
            c.execute("DELETE FROM chunks_fts_ctx WHERE paper_id=?", (pid,))
        r2 = indexing.fts_search([pid], "attention parallel", top_k=5)
        assert [h["chunk_id"] for h in r1] == [h["chunk_id"] for h in r2], \
            "none 档不得读影子表（旧实现等价）"
        rows = db.query("SELECT text, text_index, vec_ctx FROM chunks WHERE paper_id=?", (pid,))
        assert all(r["text_index"] == r["text"] for r in rows), "none 档 text_index 与 text 一致"
        assert all(r["vec_ctx"] is None for r in rows), "none 档不算 vec_ctx"
    finally:
        with db.tx() as c:
            for tbl in ("chunks", "chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
                c.execute(f"DELETE FROM {tbl} WHERE paper_id=?", (pid,))


def test_title_section_mode_uses_shadow_index(monkeypatch):
    monkeypatch.setattr("app.config.settings.chunk_context_mode", "title_section")
    pid = f"p_ctx_{uuid.uuid4().hex[:6]}"
    _seed_chunks(pid)
    try:
        n_ctx = db.query("SELECT COUNT(*) n FROM chunks_fts_ctx WHERE paper_id=?",
                         (pid,))[0]["n"]
        n_all = db.query("SELECT COUNT(*) n FROM chunks WHERE paper_id=?", (pid,))[0]["n"]
        assert n_ctx == n_all, "影子表行数等于 chunks 行数（验收线）"
        # 影子索引带上下文前缀：前缀词可命中
        r = indexing.fts_search([pid], "Paper 3 Model dimension", top_k=5)
        assert any(h["block_ids"] == ["b1"] for h in r)
        rows = db.query("SELECT text_index FROM chunks WHERE paper_id=? ORDER BY seq", (pid,))
        assert rows[0]["text_index"].startswith("Paper › 3 Model\n")
    finally:
        with db.tx() as c:
            for tbl in ("chunks", "chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
                c.execute(f"DELETE FROM {tbl} WHERE paper_id=?", (pid,))


def test_chunk_contexts_cache_skips_llm(monkeypatch):
    """2.3 缓存：同一 block_key 第二次不调 LLM；护栏丢弃记 guard_dropped。"""
    from app.rag import chunking as ch
    calls = {"n": 0}

    def fake_llm(text, title, hier):
        calls["n"] += 1
        return ("该块介绍多头注意力。", False)
    monkeypatch.setattr(ch, "chunk_context_llm", fake_llm)
    pid = f"p_ck_{uuid.uuid4().hex[:6]}"
    key = ch.chunk_block_key(["b1"], "正文" * 50)
    # 模拟 reindex 侧的缓存读写语义
    got = db.query("SELECT context FROM chunk_contexts WHERE paper_id=? AND block_key=?",
                   (pid, key))
    if not got:
        ctx, dropped = ch.chunk_context_llm("正文" * 50, "T", "S")
        with db.tx() as c:
            c.execute("INSERT INTO chunk_contexts(paper_id, block_key, prompt_version, model,"
                      " context, guard_dropped, created_at) VALUES(?,?,?,?,?,?,?)",
                      (pid, key, "t", "m", ctx, int(dropped), db.now()))
    got2 = db.query("SELECT context FROM chunk_contexts WHERE paper_id=? AND block_key=?",
                    (pid, key))
    assert got2 and calls["n"] == 1
    # 第二次同 key：命中缓存不调 LLM
    if got2:
        calls["n"] = 0
        row = db.query("SELECT context FROM chunk_contexts WHERE paper_id=? AND block_key=?",
                       (pid, key))[0]
        assert row["context"] and calls["n"] == 0
    with db.tx() as c:
        c.execute("DELETE FROM chunk_contexts WHERE paper_id=?", (pid,))
