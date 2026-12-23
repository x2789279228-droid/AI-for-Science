"""四通道检索 · 段 1「引擎拆分」（docs/四通道检索与GraphRAG-改造清单.md）：
文本引擎 / 视觉引擎配置分离、向量引擎账本（embed_ledger）、换引擎后的按篇重嵌。

硬约束：视觉引擎三项留空时，所有调用路径与拆分前逐字节一致（旧的单引擎配置）。"""
from __future__ import annotations

import struct
import types

from app import cache, db
from app.config import settings
from app.rag import indexing
from app.rag.indexing import embeddings as emb
from app.rag.indexing import media

_PID = "p_engine_split"


def _clean(monkeypatch) -> None:
    for k in ("vision_embedding_base_url", "vision_embedding_api_key", "vision_embedding_model"):
        monkeypatch.setattr(settings, k, "")
    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k-text")
    monkeypatch.setattr(settings, "embedding_base_url", "https://text.example/v1")
    monkeypatch.setattr(settings, "embedding_model", "text-model")
    monkeypatch.setattr(media, "_engines_mismatch_warned", False)


def _text_resp(batch):
    return types.SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {
        "data": [{"index": i, "embedding": [float(len(t)), 1.0]} for i, t in enumerate(batch)]})


def _img_resp(vec):
    return types.SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                                 json=lambda: {"data": {"embedding": vec}})


def _insert_chunk(paper_id: str, cid: str, vec: list[float]) -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,"
                  "section_path,block_ids,kind,vec,text_index,text_index_llm) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (cid, paper_id, 0, cid, "", 0, "[]", "s", "[]", "detail",
                   struct.pack(f"<{len(vec)}f", *vec), cid + " idx", cid + " llm"))


def _wipe(paper_ids: list[str]) -> None:
    with db.tx() as c:
        for pid in paper_ids:
            for tbl in ("chunks", "chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm", "embed_ledger"):
                c.execute(f"DELETE FROM {tbl} WHERE paper_id=?", (pid,))
            c.execute("DELETE FROM papers WHERE id=?", (pid,))


# ---------------- 引擎配置 ----------------

def test_vision_engine_falls_back_to_text_engine(monkeypatch):
    """三项留空 → 视觉引擎 = 文本引擎（旧单引擎配置，行为不变）。"""
    _clean(monkeypatch)
    assert indexing.embedding_engine("vision") == indexing.embedding_engine("text") == (
        "https://text.example/v1", "k-text", "text-model")
    assert indexing.engines_differ() is False
    assert indexing.vision_available() is True


def test_vision_engine_split_routes_image_and_text_calls(monkeypatch):
    """拆分后：图像向量走视觉引擎，文本向量仍走文本引擎。"""
    _clean(monkeypatch)
    monkeypatch.setattr(settings, "vision_embedding_base_url", "https://vision.example/v1/")
    monkeypatch.setattr(settings, "vision_embedding_api_key", "k-vis")
    monkeypatch.setattr(settings, "vision_embedding_model", "vision-model")
    assert indexing.embedding_engine("vision") == ("https://vision.example/v1", "k-vis", "vision-model")
    assert indexing.embedding_engine("text") == ("https://text.example/v1", "k-text", "text-model")
    assert indexing.engines_differ() is True
    calls: list[tuple[str, str, str]] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers.get("Authorization"), json.get("model")))
        if url.endswith("/embeddings/multimodal"):
            return _img_resp([0.1, 0.2])
        return _text_resp(json["input"])

    monkeypatch.setattr(emb.httpx, "post", fake_post)
    monkeypatch.setattr(emb.time, "sleep", lambda *_: None)
    assert indexing.embed_image(b"PNG") == [0.1, 0.2]
    assert calls[-1] == ("https://vision.example/v1/embeddings/multimodal", "Bearer k-vis", "vision-model")
    out = indexing._embed_texts(["a"])
    assert out == [[1.0, 1.0]]
    assert calls[-1] == ("https://text.example/v1/embeddings", "Bearer k-text", "text-model")


def test_figure_vec_image_mode_requires_same_engine(monkeypatch, tmp_path):
    """image/fused 档在两个引擎不同源时退回文本向量（两个向量空间不可相加）。"""
    _clean(monkeypatch)
    ch = {"kind": "figure", "image_path": str(tmp_path / "x.png")}
    (tmp_path / "x.png").write_bytes(b"PNG")
    monkeypatch.setattr(settings, "figure_vector_mode", "image")
    monkeypatch.setattr(indexing, "embed_image", lambda b: [0.5, 0.5])
    assert indexing._figure_vec(ch, [1.0]) == [0.5, 0.5]        # 同源（视觉回退文本引擎）：旧行为
    monkeypatch.setattr(settings, "vision_embedding_model", "vision-model")
    called: list[int] = []
    monkeypatch.setattr(indexing, "embed_image", lambda b: called.append(1) or [0.5, 0.5])
    assert indexing._figure_vec(ch, [1.0]) == [1.0]             # 不同源：不调图像引擎
    assert called == []
    monkeypatch.setattr(settings, "figure_vector_mode", "fused")
    assert indexing._figure_vec(ch, [1.0]) == [1.0]
    monkeypatch.setattr(settings, "figure_vector_mode", "desc")
    assert indexing._figure_vec(ch, [1.0]) == [1.0]             # desc 档本来就不碰图像引擎


# ---------------- 向量引擎账本 ----------------

def test_record_ledger_gates_dense_on_engine_change(monkeypatch):
    """账本型号 ≠ 当前引擎 → dense 整篇缺席；重嵌（账本更新）后恢复；无账本行按维度兼容。"""
    _clean(monkeypatch)
    _wipe([_PID])
    try:
        _insert_chunk(_PID, "c_ledger_1", [1.0, 0.0, 0.0, 0.0])
        _insert_chunk("p_engine_nolegacy", "c_nolegacy_1", [0.0, 1.0, 0.0, 0.0])
        assert indexing.record_ledger(_PID, cols=("vec",))["vec"] == ("text-model", 4, 1)
        assert indexing.ledger_model(_PID, "vec") == "text-model"
        monkeypatch.setattr(indexing, "_query_vector", lambda q: [1.0, 0.0, 0.0, 0.0])
        cache.bump_revision()
        assert [h["chunk_id"] for h in indexing.dense_search([_PID], "q")] == ["c_ledger_1"]
        monkeypatch.setattr(settings, "embedding_model", "other-model")
        cache.bump_revision()
        assert indexing.dense_search([_PID], "q") == [], "旧引擎产出的向量不得被新引擎的查询命中"
        assert indexing.dense_search(["p_engine_nolegacy"], "q"), "无账本行的旧论文按维度兼容"
        indexing.record_ledger(_PID, cols=("vec",))            # 重嵌后账本 = 当前引擎
        assert indexing.ledger_model(_PID, "vec") == "other-model"
        assert indexing.dense_search([_PID], "q")
    finally:
        _wipe([_PID, "p_engine_nolegacy"])


def test_engine_status_reports_stale_papers(monkeypatch):
    _clean(monkeypatch)
    _wipe([_PID])
    try:
        with db.tx() as c:
            c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at) VALUES(?,?,?,?,?)",
                      (_PID, "engine status", "x.pdf", "h-engine", 1.0))
        _insert_chunk(_PID, "c_status_1", [1.0, 0.0])
        indexing.record_ledger(_PID, cols=("vec", "paper_vec"), model="old-model")
        monkeypatch.setattr(settings, "embedding_model", "new-model")
        st = indexing.engine_status()
        assert _PID in st["stale_papers"] and st["stale"] >= 1 and st["model"] == "new-model"
    finally:
        _wipe([_PID])


# ---------------- 换引擎后的按篇重嵌（scripts/backfill_embeddings.py --reembed） ----------------

def test_reembed_picks_stale_papers_and_rewrites_vectors(monkeypatch):
    import scripts.backfill_embeddings as bf

    _clean(monkeypatch)
    _wipe([_PID])
    try:
        with db.tx() as c:
            c.execute("INSERT INTO papers(id,title,abstract,file_path,file_hash,created_at) "
                      "VALUES(?,?,?,?,?,?)", (_PID, "reembed paper", "abs", "x.pdf", "h-reembed", 1.0))
        _insert_chunk(_PID, "c_re_1", [1.0, 0.0])
        indexing.record_ledger(_PID, model="old-model")
        assert indexing.ledger_model(_PID, "vec") == "old-model"
        assert _PID in bf.stale_papers()                       # 账本型号 ≠ 当前引擎 → 待重嵌
        assert bf.stale_papers("p_other_explicit") == []       # --paper 指定不存在的论文 → 空
        calls: list[list[str]] = []

        def fake_embed(texts):
            calls.append(list(texts))
            return [[0.5, 0.25, 0.125] for _ in texts]         # 新引擎：3 维（与旧的 2 维不同源）

        monkeypatch.setattr(bf, "_embed_texts", fake_embed)   # 脚本按名导入：打桩要打在脚本模块上
        assert bf.reembed_paper(dry=True, paper_id=_PID) == (0, 3, 0)   # 只计数：1 块 × 3 列（dry 不发请求）
        assert calls == []
        done, fail, pv = bf.reembed_paper(dry=False, paper_id=_PID)
        assert (done, fail, pv) == (3, 0, 1)
        assert indexing.ledger_model(_PID, "vec") == "text-model"    # 账本写成当前引擎
        assert indexing.ledger_model(_PID, "paper_vec") == "text-model"
        row = db.query("SELECT LENGTH(vec) n FROM chunks WHERE id='c_re_1'")[0]["n"]
        assert row == 12                                              # 3 维 float32
        assert _PID not in bf.stale_papers()                          # 重嵌后不再待办
    finally:
        _wipe([_PID])


def test_reembed_picks_ledger_less_papers_when_dimension_differs(monkeypatch):
    """无账本行的旧论文（拆分前入库的库）：既有向量维度 ≠ 当前引擎 → 必须重嵌（dense 按维度整篇跳过）；
    维度相同 → 不自动选（同维不同模型无法判定，--paper 显式指定）。"""
    import scripts.backfill_embeddings as bf

    same = "p_legacy_samedim"
    _clean(monkeypatch)
    _wipe([_PID, same])
    try:
        with db.tx() as c:
            for pid, h in ((_PID, "h-legacy-other"), (same, "h-legacy-same")):
                c.execute("INSERT INTO papers(id,title,abstract,file_path,file_hash,created_at) "
                          "VALUES(?,?,?,?,?,?)", (pid, f"title {pid}", "abs", f"{pid}.pdf", h, 1.0))
        _insert_chunk(_PID, "c_legacy_1", [1.0, 0.0, 0.0, 0.0])        # 旧引擎：4 维
        _insert_chunk(same, "c_legacy_2", [1.0, 0.0])                 # 与当前引擎同为 2 维
        assert indexing.ledger_model(_PID, "vec") is None
        # 成员断言而非全量等值：全量跑时其他测试会在共享数据目录留下带向量论文，
        # 同样命中选篇规则（行为正确），断言只钉本测试插入的两篇
        got_none, got2, got3 = bf.stale_papers(), bf.stale_papers(dim=2), set(bf.stale_papers(dim=3))
        assert _PID not in got_none and same not in got_none          # 维度未知：无账本的旧论文不自动选
        assert _PID in got2 and same not in got2                      # 维度不符 → 待重嵌；相同 → 不选
        assert {_PID, same} <= got3
        assert bf.stale_papers(same, dim=2) == [same]                 # --paper 显式指定 regardless
    finally:
        _wipe([_PID, same])


def test_engine_dim_prefers_ledger_then_probes_once(monkeypatch):
    """当前引擎维度：账本有同型号记录直接取；没有时 probe=True 才嵌一条探针（1 次调用），
    不 probe 返回 None（健康 / 状态类路径不得打端点）。"""
    _clean(monkeypatch)
    _wipe([_PID])
    emb._ENGINE_DIM_PROBED.pop("text-model", None)
    try:
        with db.tx() as c:
            c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at) VALUES(?,?,?,?,?)",
                      (_PID, "engine dim", "x.pdf", "h-engine-dim", 1.0))
        _insert_chunk(_PID, "c_dim_1", [1.0, 0.0, 0.0])
        indexing.record_ledger(_PID, cols=("vec",), model="some-other-model")   # 账本里只有别的型号
        calls: list[list[str]] = []

        def fake_embed(texts, kind="text"):
            calls.append(list(texts))
            return [[0.1] * 5 for _ in texts]

        monkeypatch.setattr(emb, "_embed_texts", fake_embed)
        assert indexing.engine_dim() is None and calls == []
        assert indexing.engine_dim(probe=True) == 5 and calls == [["dimension probe"]]
        assert indexing.engine_dim(probe=True) == 5 and len(calls) == 1     # 同型号缓存，不再探针
        indexing.record_ledger(_PID, cols=("vec",))                         # 当前型号入账（3 维）
        assert indexing.engine_dim() == 3                                   # 账本优先于探针缓存
    finally:
        emb._ENGINE_DIM_PROBED.pop("text-model", None)
        _wipe([_PID])
