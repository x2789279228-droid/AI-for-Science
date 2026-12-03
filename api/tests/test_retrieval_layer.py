"""检索层小改（docs/检索层小改-方案.md）测试：向量矩阵缓存 / rerank 可选参数 /
默认关闭的三开关 / RRF 通道权重。缓存测试重点：与旧实现逐项一致、二次调用不查库、
bump 后失效、维度不符跳过（旧实现混维度 np.stack 抛异常）。"""
from __future__ import annotations

import struct

import numpy as np

from app import cache, db
from app.rag import indexing


def _insert_chunk(paper_id: str, cid: str, text: str, vec: list[float], kind: str = "detail") -> None:
    with db.tx() as c:
        c.execute("INSERT INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,"
                  "section_path,block_ids,kind,vec) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (cid, paper_id, 0, text, "", 0, "[]", "s", "[]", kind,
                   struct.pack(f"<{len(vec)}f", *vec)))


# ---------------- 向量矩阵缓存（§三.2） ----------------

def test_dense_matrix_cache_no_db_on_second_call_and_bump(monkeypatch):
    """二次调用不再查库；bump 数据版本后失效重查；结果两次一致。"""
    _insert_chunk("p_c1", "c_a", "alpha", [1.0, 0.1, 0.0, 0.0])
    _insert_chunk("p_c1", "c_b", "beta", [0.2, 1.0, 0.0, 0.0])
    monkeypatch.setattr(indexing, "_query_vector", lambda q: [1.0, 0.0, 0.0, 0.0])
    calls: list[str] = []
    real = db.query

    def counting(sql, params=()):
        calls.append(sql)
        return real(sql, params)

    monkeypatch.setattr(db, "query", counting)
    hits1 = indexing.dense_search(["p_c1"], "q", top_k=5)
    n_after_first = len(calls)
    hits2 = indexing.dense_search(["p_c1"], "q", top_k=5)
    assert len(calls) == n_after_first, "二次调用不应再查库"
    assert [(h["chunk_id"], h["score"]) for h in hits1] == [(h["chunk_id"], h["score"]) for h in hits2]

    cache.bump_revision()   # 数据版本 bump → rev_key 变化 → 矩阵缓存失效
    indexing.dense_search(["p_c1"], "q", top_k=5)
    assert len(calls) == n_after_first + 1, "bump 后必须重新查库"

    indexing.index_chunks("p_c1", [])   # 重索引（空块=清空）→ 内部 bump → 再失效
    assert indexing.dense_search(["p_c1"], "q", top_k=5) == []


def test_dense_dim_mismatch_skip_and_mixed_dims(monkeypatch):
    """维度与查询不符的论文跳过并返回空（不炸）；混维度脏行逐行跳过；
    旧实现跨论文混维度 np.stack 直接抛异常。"""
    _insert_chunk("p_d3", "c_3", "three", [1.0, 0.0, 0.0])            # 3 维（换过模型的脏数据）
    _insert_chunk("p_d4", "c_4", "four", [1.0, 0.0, 0.0, 0.0])       # 4 维
    monkeypatch.setattr(indexing, "_query_vector", lambda q: [1.0, 0.0, 0.0, 0.0])
    hits = indexing.dense_search(["p_d3", "p_d4"], "q", top_k=5)
    assert [h["chunk_id"] for h in hits] == ["c_4"], "3 维论文应跳过，4 维正常出"
    assert indexing.dense_search(["p_d3"], "q", top_k=5) == []

    _insert_chunk("p_mix", "c_m4", "mix4", [1.0, 0.0, 0.0, 0.0])
    _insert_chunk("p_mix", "c_m3", "mix3", [0.5, 0.5, 0.5])           # 同篇混维度脏行
    hits = indexing.dense_search(["p_mix"], "q", top_k=5)
    assert [h["chunk_id"] for h in hits] == ["c_m4"]


def test_dense_result_matches_legacy_impl(monkeypatch):
    """与旧全量实现（一次查库→整体 stack→argsort）逐项一致。"""
    for pid, cid, vec in [("p_l1", "c_1a", [0.9, 0.1, 0.0, 0.0]),
                          ("p_l1", "c_1b", [0.0, 1.0, 0.0, 0.0]),
                          ("p_l2", "c_2a", [0.5, 0.5, 0.0, 0.0]),
                          ("p_l2", "c_2b", [0.1, 0.8, 0.1, 0.0])]:
        _insert_chunk(pid, cid, cid, vec)
    monkeypatch.setattr(indexing, "_query_vector", lambda q: [1.0, 0.0, 0.0, 0.0])
    qv = np.asarray([1.0, 0.0, 0.0, 0.0], dtype="float32")
    qv /= (np.linalg.norm(qv) + 1e-9)

    # 旧实现（dense_search 矩阵缓存改造前）内联复刻
    rows = db.query("SELECT id AS chunk_id,paper_id,text,page,bbox_json,section_path,"
                    "block_ids,kind,vec FROM chunks WHERE paper_id IN ('p_l1','p_l2')"
                    " AND vec IS NOT NULL")
    mat = np.stack([np.frombuffer(r["vec"], dtype="<f4") for r in rows]).astype("float32")
    mat /= (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
    sims = mat @ qv
    legacy = [(rows[i]["chunk_id"], round(float(sims[i]), 4))
              for i in np.argsort(-sims)[:5]]

    new = indexing.dense_search(["p_l1", "p_l2"], "q", top_k=5)
    assert [(h["chunk_id"], h["score"]) for h in new] == legacy


# ---------------- rerank 可选参数（§三.1） ----------------

class _FakeResp:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"results": [{"index": 0, "relevance_score": 0.9},
                            {"index": 1, "relevance_score": 0.8}]}


def test_rerank_hits_model_documents_override(monkeypatch):
    """model / documents 显式覆盖请求体；缺省请求体与旧版逐字节一致。"""
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(url=url, payload=json)
        return _FakeResp()

    monkeypatch.setattr(indexing.httpx, "post", fake_post)
    monkeypatch.setattr(indexing.settings, "rerank_api_key", "test-key")
    hits = [{"chunk_id": "a", "text": "甲" * 1300}, {"chunk_id": "b", "text": "乙"}]

    out = indexing.rerank_hits("q", hits, top_k=2, model="m-x", documents=["D1", "D2"])
    assert captured["payload"]["model"] == "m-x"
    assert captured["payload"]["documents"] == ["D1", "D2"]
    assert out[0]["rerank"] == 0.9

    indexing.rerank_hits("q", hits, top_k=2)   # 缺省
    assert captured["payload"]["model"] == indexing.settings.rerank_model
    assert captured["payload"]["documents"] == ["甲" * 1200, "乙"], "缺省截断 1200、无前缀"


# ---------------- 三个默认关闭的开关（§三.3） ----------------

def test_rerank_doc_context_and_chars_switch(monkeypatch):
    hit = {"chunk_id": "c", "paper_id": "p_t", "section_path": "3 Method", "text": "x" * 2000}
    # 显式参数（A/B 扫描口径）：截断 600 +「论文标题 › 章节路径」前缀
    docs = indexing.build_rerank_docs([hit], chars=600, with_context=True,
                                      title_of={"p_t": "Attention"})
    assert docs[0] == "Attention › 3 Method\n" + "x" * 600
    # 缺省 = 旧版逐字节一致
    assert indexing.build_rerank_docs([hit]) == ["x" * 1200]
    # settings 开关驱动（生产口径）：标题走 papers 表
    with db.tx() as c:
        c.execute("INSERT INTO papers (id,title,file_path,file_hash,created_at)"
                  " VALUES ('p_t','Attention','t.pdf','h_t',0)")
    monkeypatch.setattr(indexing.settings, "rerank_doc_context", True)
    monkeypatch.setattr(indexing.settings, "rerank_doc_chars", 10)
    assert indexing.build_rerank_docs([hit]) == ["Attention › 3 Method\n" + "x" * 10]
    # 无 section_path 的块（如去重对打分）：开关不改变其输入
    assert indexing.build_rerank_docs([{"text": "d"}]) == ["d"]


def test_summary_rrf_weight_demotes_overview_blocks(monkeypatch):
    """kind=summary 概览块融合后降权沉底（稳定排序，非概览块相对序不变）；
    默认 weight=1.0 零行为变化。"""
    def fake_fts(paper_ids, q, top_k=20):
        return [{"chunk_id": f"c{i}", "paper_id": "p", "text": f"t{i}", "page": 0,
                 "bbox": [], "section_path": "s", "block_ids": [],
                 "score": 0.5 - i * 0.01, "kind": k}
                for i, k in enumerate(["summary", "table", "summary", "detail"])]

    monkeypatch.setattr(indexing, "fts_search", fake_fts)
    res = indexing.hybrid_search(["p"], "q", top_k=4)
    assert [h["chunk_id"] for h in res["hits"]] == ["c0", "c1", "c2", "c3"], "默认零行为变化"

    res = indexing.hybrid_search(["p"], "q", top_k=4, summary_weight=0.0)
    assert [h["chunk_id"] for h in res["hits"]] == ["c1", "c3", "c0", "c2"]

    monkeypatch.setattr(indexing.settings, "summary_rrf_weight", 0.0)
    res = indexing.hybrid_search(["p"], "q", top_k=4)
    assert [h["chunk_id"] for h in res["hits"]] == ["c1", "c3", "c0", "c2"], "settings 驱动同效"


# ---------------- RRF 通道权重 / 融合扫描参数（§三.3 附） ----------------

def test_rrf_fuse_channel_weights_default_unchanged():
    a = [{"chunk_id": "c1", "paper_id": "p", "text": "x", "score": 1.0}]
    b = [{"chunk_id": "c3", "paper_id": "p", "text": "z", "score": 0.9}]
    # 缺省：两路各 rank0 → 1/61 同分 → 稳定序（bm25 先）；rff 值与手算一致
    fused = indexing.rrf_fuse(("bm25", a), ("dense", b), top_k=3)
    assert [h["chunk_id"] for h in fused] == ["c1", "c3"]
    assert fused[0]["rrf"] == round(1 / 61, 6)
    # dense 通道降权 0.0 → c3 沉底；加倍 2.0 → c3 反超
    fused = indexing.rrf_fuse(("bm25", a), ("dense", b), top_k=3,
                              channel_weights={"dense": 0.0})
    assert [h["chunk_id"] for h in fused] == ["c1", "c3"] and fused[1]["rrf"] == 0.0
    fused = indexing.rrf_fuse(("bm25", a), ("dense", b), top_k=3,
                              channel_weights={"dense": 2.0})
    assert [h["chunk_id"] for h in fused] == ["c3", "c1"]


def test_hybrid_search_sweep_params(monkeypatch):
    """rrf_k / dense_weight 透传到融合（评测扫描用；缺省=旧版行为）。"""
    monkeypatch.setattr(indexing.settings, "embedding_backend", "api")
    monkeypatch.setattr(indexing.settings, "embedding_api_key", "k")
    monkeypatch.setattr(indexing, "fts_search", lambda pids, q, top_k=20:
                        [{"chunk_id": "b1", "paper_id": "p", "text": "x", "score": 1.0}])
    monkeypatch.setattr(indexing, "dense_search", lambda pids, q, top_k=20:
                        [{"chunk_id": "d1", "paper_id": "p", "text": "y", "score": 0.9}])
    res = indexing.hybrid_search(["p"], "q", top_k=2)
    assert res["channels"] == ["bm25", "dense"]
    assert [h["chunk_id"] for h in res["hits"]] == ["b1", "d1"], "缺省同分稳定序"
    res = indexing.hybrid_search(["p"], "q", top_k=2, dense_weight=2.0)
    assert [h["chunk_id"] for h in res["hits"]] == ["d1", "b1"], "dense 加权反超"


# ---------------- 评审 G1：dense_search 重复 paper_ids 去重 ----------------

def test_dense_search_dedups_paper_ids(monkeypatch):
    """评审 G1：重复论文 id 不产生重复命中——结果与单 id 调用完全相同。"""
    for cid, vec in [("c_x1", [1.0, 0.0, 0.0, 0.0]), ("c_x2", [0.0, 1.0, 0.0, 0.0])]:
        _insert_chunk("p_dup", cid, cid, vec)
    monkeypatch.setattr(indexing, "_query_vector", lambda q: [1.0, 0.0, 0.0, 0.0])
    single = indexing.dense_search(["p_dup"], "q", top_k=10)
    dup = indexing.dense_search(["p_dup", "p_dup", "p_dup"], "q", top_k=10)
    assert [h["chunk_id"] for h in dup] == ["c_x1", "c_x2"], "每块只出现一次"
    assert [(h["chunk_id"], h["score"]) for h in dup] \
        == [(h["chunk_id"], h["score"]) for h in single], "与单 id 调用逐项相同"


# ---------------- 评审 G3：rerank_hits 边界处理 ----------------

class _FakeRespIdx:
    """按预设 index/score 返回的假 rerank 响应。"""
    def __init__(self, results):
        self._results = results
        self.status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"results": self._results}


def test_rerank_documents_length_mismatch_returns_none(monkeypatch):
    """评审 G3：documents 长度与 hits 不一致 → None + 日志（不静默错位）。"""
    warnings: list[str] = []
    monkeypatch.setattr(indexing.logger, "warning", lambda msg, **k: warnings.append(msg))
    monkeypatch.setattr(indexing.httpx, "post",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应发请求")))
    monkeypatch.setattr(indexing.settings, "rerank_api_key", "test-key")
    hits = [{"chunk_id": "a", "text": "x"}, {"chunk_id": "b", "text": "y"}]
    out = indexing.rerank_hits("q", hits, top_k=2, documents=["only-one"])
    assert out is None
    assert any("长度不符" in w for w in warnings)


def test_rerank_skips_hits_without_text(monkeypatch):
    """评审 G3：缺省路径缺失 text 的命中跳过（不发空文本）；返回索引映射回原 hits。"""
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(payload=json)
        return _FakeRespIdx([{"index": 0, "relevance_score": 0.7},
                             {"index": 1, "relevance_score": 0.6}])

    monkeypatch.setattr(indexing.httpx, "post", fake_post)
    monkeypatch.setattr(indexing.settings, "rerank_api_key", "test-key")
    hits = [{"chunk_id": "a", "text": ""}, {"chunk_id": "b", "text": "real"}]
    out = indexing.rerank_hits("q", hits, top_k=2)
    assert captured["payload"]["documents"] == ["real"], "空文本块不进重排输入"
    assert [h["chunk_id"] for h in out or []] == ["b"], "结果按索引映射回原命中"


def test_rerank_resets_last_error_on_success(monkeypatch):
    """评审 G3：失败置 _RERANK_LAST_ERROR；成功后复位（此前成功时一直挂着旧错误）。"""
    monkeypatch.setattr(indexing.settings, "rerank_api_key", "test-key")

    def fail_post(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(indexing.httpx, "post", fail_post)
    indexing.rerank_hits("q", [{"chunk_id": "a", "text": "x"}], top_k=1)
    assert indexing.rerank._RERANK_LAST_ERROR, "失败时记录错误"
    monkeypatch.setattr(indexing.httpx, "post", lambda *a, **k: _FakeRespIdx([]))
    indexing.rerank_hits("q", [{"chunk_id": "a", "text": "x"}], top_k=1)
    assert indexing.rerank._RERANK_LAST_ERROR == "", "成功后复位"


# ---------------- 评审 G4：等价性测试加严（截断/并列分/重复 id/混维度） ----------------

def test_dense_equivalence_ties_duplicates_mixed_dims(monkeypatch):
    """评审 G4：新实现与旧全量实现在四种压力形态下逐项比对顺序——
    ① 行数 > top_k（截断生效）②并列分数（稳定排序可复现）
    ③重复论文 id（G1 去重）④混合维度（脏行跳过）。"""
    vecs = [("p_g1", "c_g1a", [0.9, 0.1, 0.0, 0.0]),
            ("p_g1", "c_g1b", [0.9, 0.1, 0.0, 0.0]),   # 与 a 并列（同向量）
            ("p_g1", "c_g1c", [0.1, 0.9, 0.0, 0.0]),
            ("p_g2", "c_g2a", [0.5, 0.5, 0.0, 0.0]),
            ("p_g2", "c_g2b", [0.5, 0.5, 0.0, 0.0]),   # 跨论文并列
            ("p_g2", "c_g2c", [0.05, 0.95, 0.0, 0.0])]
    for pid, cid, vec in vecs:
        _insert_chunk(pid, cid, cid, vec)
    _insert_chunk("p_g3", "c_g3bad", "bad", [0.3, 0.3, 0.3])   # 3 维脏论文
    monkeypatch.setattr(indexing, "_query_vector", lambda q: [1.0, 0.0, 0.0, 0.0])
    qv = np.asarray([1.0, 0.0, 0.0, 0.0], dtype="float32")
    qv /= (np.linalg.norm(qv) + 1e-9)

    # 旧实现复刻（改造前：一次查全量 → stack → argsort；混维度论文在旧实现会炸，
    # 故旧复刻只取维度相符的行——这正是 G1/G4 修复口径的一部分）
    rows = [r for r in db.query("SELECT id AS chunk_id,paper_id,text,page,bbox_json,"
                                "section_path,block_ids,kind,vec FROM chunks "
                                "WHERE paper_id IN ('p_g1','p_g2','p_g3') AND vec IS NOT NULL")
            if len(r["vec"]) == 16]
    mat = np.stack([np.frombuffer(r["vec"], dtype="<f4") for r in rows]).astype("float32")
    mat /= (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
    sims = mat @ qv
    legacy = [(rows[i]["chunk_id"], round(float(sims[i]), 4))
              for i in np.argsort(-sims)[:4]]          # 行数 6 > top_k=4 → 截断

    new = indexing.dense_search(["p_g1", "p_g1", "p_g2"], "q", top_k=4)   # 重复 id
    assert [(h["chunk_id"], h["score"]) for h in new] == legacy, "四种形态下逐项一致"
    # 并列分数：同向量同分——顺序稳定（不随 hash 抖动）
    scores = [h["score"] for h in new]
    assert scores[0] == scores[1] and scores[2] == scores[3], "并列分数如预期成对"
    # 重复 id：与去重后调用完全一致
    assert [(h["chunk_id"], h["score"]) for h in new] \
        == [(h["chunk_id"], h["score"]) for h in indexing.dense_search(["p_g1", "p_g2"], "q", top_k=4)]


# ---------------- 复检中5：A/B 工具 5xx 退避重试 ----------------

def _load_ab_tool():
    import sys
    from pathlib import Path
    scripts_dir = Path(__file__).parent.parent / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import eval_rerank_ab as ab
    return ab


def test_ab_transient_matches_unbracketed_5xx():
    r"""复检中5：httpx 的状态码文案不带括号（Server error '500 ...' for url）——
    此前只匹配 \(5\d\d\) 导致 5xx 实际不重试。"""
    ab = _load_ab_tool()
    assert ab._TRANSIENT.search("HTTPStatusError: Server error '500 Internal Server Error' for url 'http://x/rerank'")
    assert ab._TRANSIENT.search("HTTPStatusError: Client error '429 Too Many Requests' for url 'http://x'")
    assert ab._TRANSIENT.search("ReadTimeout: timed out")
    # 三位数才命中：5000/1450 不误判；4xx 非 429 不可重试
    assert not ab._TRANSIENT.search("count=5000 items=1450")
    assert not ab._TRANSIENT.search("Client error '401 Unauthorized'")


def test_ab_retry_on_5xx_then_success(monkeypatch):
    """前两次 500 → 第三次成功：退避重试真实生效（sleep 已 monkeypatch）。"""
    ab = _load_ab_tool()
    import app.rag.indexing as idx
    monkeypatch.setattr(idx, "_RERANK_LAST_ERROR", "")   # 经 monkeypatch 设初值 → 用例结束自动还原
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] <= 2:
            idx.rerank._RERANK_LAST_ERROR = ("HTTPStatusError: Server error '500 "
                                      "Internal Server Error' for url 'http://x'")
            return None
        return [{"chunk_id": "a", "rerank": 0.9}]

    monkeypatch.setattr(idx, "rerank_hits", flaky)
    monkeypatch.setattr(ab.time, "sleep", lambda s: None)
    failed: list[dict] = []
    out = ab._rerank_with_retry("q", [{"chunk_id": "a", "text": "x"}], model="m",
                                documents=None, top_k=1, failed=failed)
    assert out is not None and calls["n"] == 3, "5xx 必须触发退避重试"
    assert failed == []


def test_ab_retry_exhausted_records_failure(monkeypatch):
    """持续 5xx → 重试耗尽后如实记入 failed 清单（从指标分母剔除的入口）。"""
    ab = _load_ab_tool()
    import app.rag.indexing as idx
    monkeypatch.setattr(idx, "_RERANK_LAST_ERROR", "")   # 经 monkeypatch 设初值 → 用例结束自动还原

    def always_fail(*a, **k):
        idx.rerank._RERANK_LAST_ERROR = "HTTPStatusError: Server error '503 Service Unavailable' for url 'x'"

    monkeypatch.setattr(idx, "rerank_hits", always_fail)
    monkeypatch.setattr(ab.time, "sleep", lambda s: None)
    failed: list[dict] = []
    out = ab._rerank_with_retry("q", [{"chunk_id": "a", "text": "x"}], model="m",
                                documents=None, top_k=1, failed=failed)
    assert out is None and len(failed) == 1 and "503" in failed[0]["error"]


def test_ab_stale_error_without_new_error_is_not_retried(monkeypatch):
    """残留的旧 5xx 文案 + 本次调用无错误信息（真实路径：未配置 key / 无候选时
    rerank_hits 返回 None 且不写错误）→ 不得误判为可重试：零 sleep、失败一次、
    归因为非瞬时。"""
    ab = _load_ab_tool()
    import app.rag.indexing as idx
    monkeypatch.setattr(idx, "_RERANK_LAST_ERROR",
                        "HTTPStatusError: Server error '500 Internal Server Error' for url 'x'")
    monkeypatch.setattr(idx, "rerank_hits", lambda *a, **k: None)
    sleeps: list[float] = []
    monkeypatch.setattr(ab.time, "sleep", lambda s: sleeps.append(s))
    failed: list[dict] = []
    out = ab._rerank_with_retry("q", [{"chunk_id": "a", "text": "x"}], model="m",
                                documents=None, top_k=1, failed=failed)
    assert out is None and sleeps == [] and len(failed) == 1
    assert "非瞬时" in failed[0]["error"]


def test_paired_stats_empty_sample_has_no_p_value():
    """空样本：p=None、标注无配对证据；全平样本：p=1.0（0 个不一致对时的正确值）。"""
    ab = _load_ab_tool()
    p = ab.paired_stats([], [])
    assert p["n"] == 0 and p["sign_test_p"] is None and p["significant"] is False
    assert "无配对证据" in p["note"]
    p2 = ab.paired_stats([1.0, 0.5], [1.0, 0.5])
    assert p2["sign_test_p"] == 1.0 and p2["ties"] == 2 and p2["significant"] is False


def _sw_cfg(cid: str, ctx: bool, chars: int, rr: list[float]) -> dict:
    return {"id": cid, "model": "m", "doc_context": ctx, "doc_chars": chars,
            "metrics": {"mrr_at5": round(sum(rr) / len(rr), 4), "recall_at5": 0.8,
                        "strict_at5": 0.8, "ndcg_at10": 0.7},
            "per_question": [{"q": f"q{i}", "rr5": v} for i, v in enumerate(rr)]}


def test_switch_needs_min_gain_and_significance():
    """开关生效 = 配对显著 且 MRR 绝对提升 ≥ min_gain（默认 0.03，与文档引用的
    有效性门槛同值；门槛此前只在重排型号的 decide() 里，开关判定未落代码）。"""
    ab = _load_ab_tool()
    base = _sw_cfg("m::off::1200", False, 1200, [0.5] * 8)
    sig_small = _sw_cfg("m::on::1200", True, 1200, [0.51] * 8)   # 显著（8 胜 0 负）但 +0.01
    sig_big = _sw_cfg("m::on::1200", True, 1200, [0.6] * 8)      # 显著且 +0.10
    v = ab.decide_switches([base, sig_small], [], "m")["rerank_doc_context"]
    assert v["enable"] is False and v["mrr_gain"] == 0.01
    assert "低于 0.03 有效性门槛" in v["note"]
    v2 = ab.decide_switches([base, sig_big], [], "m")["rerank_doc_context"]
    assert v2["enable"] is True and v2["min_gain"] == 0.03
    # 门槛可调：0.005 时 +0.01 也生效（门槛取值随判定如实写入）
    v3 = ab.decide_switches([base, sig_small], [], "m", min_gain=0.005)["rerank_doc_context"]
    assert v3["enable"] is True and v3["min_gain"] == 0.005
