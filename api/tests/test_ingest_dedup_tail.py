"""入库去重与版本收尾：dedup / fingerprint / version_diff / versions 的边界补测。

LLM / 重排 / 嵌入全部打桩；需要数据库的用例各自用 tmp_path 下的临时库
（monkeypatch db.DB_PATH + 重置线程局部连接），不碰 data/。
"""
from __future__ import annotations

import struct
import threading

import pytest

from app import db
from app.config import settings
from app.library import dedup, versions
from app.rag import fingerprint as fp
from app.rag import version_diff as vd


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """独立临时库：init_db() 建全 schema；收尾恢复原线程连接。"""
    target = tmp_path / "ingest.db"
    monkeypatch.setattr(db, "DB_PATH", target)
    import app.db._runtime as rt
    old_local = rt._local
    rt._local = threading.local()
    db.init_db()
    yield target
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()
    rt._local = old_local


# ---------- fingerprint：纯函数数学性质 ----------

def test_shingle_hashes_empty_short_dedup_and_cap():
    """_shingle_hashes：空串空数组；≤k 短串单个哈希；重复 shingle 去重；cap 取最小 k 个。"""
    import numpy as np

    assert fp._shingle_hashes("").size == 0
    short = fp._shingle_hashes("abc")
    assert short.size == 1 and int(short[0]) == fp._hash64(b"abc")
    assert np.array_equal(short, fp._shingle_hashes("  ABC  ")), "归一化后同一 shingle"
    assert fp._shingle_hashes("aaaaaa").size == 1, "重复 shingle 去重后只剩一个"
    text = "The quick brown fox jumps over the lazy dog " * 5
    arr = fp._shingle_hashes(text, cap=7)
    assert arr.size == 7 and np.all(np.diff(arr) >= 0), "cap 截断后升序且确定性"
    assert np.array_equal(arr, fp._shingle_hashes(text, cap=7))


def test_minhash_sig_empty_and_jaccard_endpoints():
    """minhash_sig：空文本空 blob；相同文本 Jaccard=1；构造签名端点 0/1；缺签名=0。"""
    assert fp.minhash_sig("") == b""
    sig = fp.minhash_sig("The quick brown fox jumps over the lazy dog.")
    assert len(sig) == fp.PERMS * 4
    arr = fp.unpack_sig(sig)
    assert arr is not None and arr.shape == (fp.PERMS,)
    assert float(arr.min()) >= 0.0 and float(arr.max()) <= 1.0
    assert fp.minhash_jaccard(sig, sig) == 1.0
    assert 0.0 <= fp.minhash_jaccard(
        sig, fp.minhash_sig("another completely different text")) <= 1.0
    assert fp.minhash_jaccard(None, sig) == 0.0
    assert fp.minhash_jaccard(sig, b"") == 0.0
    a = struct.pack("<2f", 0.1, 0.2)
    b = struct.pack("<2f", 0.3, 0.4)
    assert fp.minhash_jaccard(a, a) == 1.0
    assert fp.minhash_jaccard(a, b) == 0.0
    assert fp.minhash_jaccard(a, b) == fp.minhash_jaccard(b, a)


def test_unpack_sig_none_and_corrupt_blob():
    """unpack_sig：None/空返回 None；非 4 字节对齐的脏 blob 吞异常返回 None。"""
    assert fp.unpack_sig(None) is None
    assert fp.unpack_sig(b"") is None
    assert fp.unpack_sig(b"\x00\x01\x02") is None, "长度非 float32 整数倍 → 按无指纹处理"
    good = struct.pack("<2f", 1.25, -2.5)
    got = fp.unpack_sig(good)
    assert got is not None and got.tolist() == pytest.approx([1.25, -2.5])


def test_containment_and_title_token_jaccard_properties():
    """containment / title_token_jaccard：空输入 0、自反 1、值域 [0,1]、对称、子集 containment=1。"""
    assert fp.containment_from_sets(set(), {"a"}) == 0.0
    assert fp.containment_from_sets({"a"}, set()) == 0.0
    assert fp.containment_from_sets({"a", "b"}, {"a"}) == 1.0
    assert fp.containment_from_sets({"a"}, {"b"}) == 0.0
    assert fp.containment_from_sets({"a", "b"}, {"b", "c"}) == 0.5
    s = {"a", "b", "c"}
    assert fp.containment_from_sets(s, s) == 1.0

    assert fp.title_token_jaccard("", "deep learning") == 0.0
    assert fp.title_token_jaccard("deep learning", "") == 0.0
    assert fp.title_token_jaccard("Attention Is All You Need", "attention is all you need") == 1.0
    v = fp.title_token_jaccard("deep learning", "deep learning models")
    assert v == pytest.approx(2 / 3)
    assert v == fp.title_token_jaccard("deep learning models", "deep learning")
    assert 0.0 <= v <= 1.0
    assert fp.title_token_jaccard("注意力机制", "注意力机制") == 1.0


def test_title_sim_empty_identical_and_branch_rules():
    """title_sim：空侧 0；相同标题 1；双低取 min（惩罚单尺虚高）；对称且值域 [0,1]。"""
    assert fp.title_sim("", "x") == 0.0 and fp.title_sim("x", "") == 0.0
    assert fp.title_sim("Attention", "Attention") == 1.0
    assert fp.title_sim("deep learning", "quantum chemistry") == 0.0
    assert fp.title_sim("Sd1 Method", "Sd3 Method") <= 1.0
    a, b = "Neural Machine Translation", "Neural Machine Translation with Attention"
    assert fp.title_sim(a, b) == fp.title_sim(b, a)
    assert 0.0 <= fp.title_sim(a, b) <= 1.0


def test_author_jaccard_formats_initials_cjk_and_empty():
    """author_jaccard：逗号姓名/首字母缩写/CJK 姓前名后/空名单 各分支。"""
    assert fp.author_jaccard([], []) == 0.0
    assert fp.author_jaccard("not-a-list", ["Alice Smith"]) == 0.0
    a = [{"name": "Ashish Vaswani"}, {"name": "Noam Shazeer"}]
    b = ["Vaswani, Ashish", "Noam Shazeer"]
    assert fp.author_jaccard(a, b) == 1.0, "逗号格式与 dict 姓名互通"
    assert fp.author_jaccard(["Z. Li"], ["Zhang Li"]) == 1.0, "首字母缩写兼容"
    assert fp.author_jaccard(["Z. Li"], ["Zhang Wang"]) == 0.0
    assert fp.author_jaccard(["张 三"], ["张 三"]) == 1.0, "CJK 姓前名后"
    assert fp.author_jaccard(["张 三"], ["李 四"]) == 0.0
    assert fp.author_jaccard([{"name": ""}, "Alice Smith"], ["Alice Smith"]) == 1.0


def test_char_ngram_cosine_short_empty_and_range():
    """char_ngram_cosine：空文本 0；短于 n 的文本走单桶（相同=1）；对称且值域 [0,1]。"""
    assert fp.char_ngram_cosine("", "") == 0.0
    assert fp.char_ngram_cosine("a", "a") == 1.0, "短文本单桶向量余弦=1"
    short_v = fp.char_ngram_cosine("ab", "cd")
    assert 0.0 <= short_v <= 1.0
    assert fp.char_ngram_cosine("hello world", "hello world") == pytest.approx(1.0)
    x = fp.char_ngram_cosine("graph neural networks", "graph attention networks")
    assert 0.0 <= x <= 1.0
    assert x == fp.char_ngram_cosine("graph attention networks", "graph neural networks")


def test_vec_cosine_and_family_id_edges():
    """vec_cosine：相同=1、正交=0、零向量/维度不等/None=0；family_id 三档口径。"""
    v1 = struct.pack("<2f", 1.0, 0.0)
    v2 = struct.pack("<2f", 0.0, 1.0)
    v3 = struct.pack("<3f", 1.0, 0.0, 0.0)
    zero = struct.pack("<2f", 0.0, 0.0)
    assert fp.vec_cosine(v1, v1) == pytest.approx(1.0)
    assert fp.vec_cosine(v1, v2) == 0.0
    assert fp.vec_cosine(v1, zero) == 0.0, "零范数分母为 0 → 0"
    assert fp.vec_cosine(v1, v3) == 0.0, "维度不一致 → 0"
    assert fp.vec_cosine(None, v1) == 0.0
    assert fp.vec_cosine(v1, v2) == fp.vec_cosine(v2, v1)

    assert fp.family_id("1706.03762", "whatever") == "1706.03762", "arXiv 基 id 优先"
    assert fp.family_id(" 2401.12345 ", "t") == "2401.12345"
    assert fp.family_id("custom-key", "t") == "custom-key", "非标准字符串原样返回"
    long_title = "Graph Neural Networks"
    fam = fp.family_id("", long_title)
    assert fam.startswith("t_") and len(fam) == 14 and fam == fp.family_id("", long_title.lower())
    assert fp.family_id("", "abc") == "", "标题归一过短无族键"


# ---------- dedup：辅助函数与被兜底分支 ----------

def _row(**kw) -> dict:
    base = {"id": "p_a", "title": "", "abstract": "", "arxiv_id": "", "family_id": "",
            "doi": "", "paper_vec": None, "content_sig": None, "authors_json": "[]",
            "pub_year": 0, "version": "", "created_at": 0.0}
    base.update(kw)
    return base


def test_authors_of_handles_invalid_and_non_list_json():
    """_authors_of：合法列表返回；非列表 JSON 与非法 JSON 均降级空列表。"""
    assert dedup._authors_of({"authors_json": '[{"name": "A"}]'}) == [{"name": "A"}]
    assert dedup._authors_of({"authors_json": "{}"}) == []
    assert dedup._authors_of({"authors_json": "[1, 2"}) == []
    assert dedup._authors_of({"authors_json": None}) == []


def test_rerank_pair_available_empty_hits_clamps_and_invalid(monkeypatch):
    """_rerank_pair：无 rerank 能力→None；空标题/摘要→None；无 hit→None；值夹到 [0,1]；坏值→None。"""
    row = _row(title="Graph Method", abstract="We study graphs.")
    monkeypatch.setattr(dedup.indexing, "rerank_available", lambda: False)
    assert dedup._rerank_pair(row, row) is None

    monkeypatch.setattr(dedup.indexing, "rerank_available", lambda: True)
    calls: list[tuple] = []

    def hits(q, docs, top_k=1):
        calls.append((q, docs, top_k))
        return [{"rerank": 0.8}]

    monkeypatch.setattr(dedup.indexing, "rerank_hits", hits)
    assert dedup._rerank_pair(row, row) == 0.8
    assert calls == [("Graph Method\nWe study graphs.",
                      [{"text": "Graph Method\nWe study graphs."}], 1)]

    calls.clear()
    assert dedup._rerank_pair(_row(title=""), row) is None, "空标题不得调重排"
    assert dedup._rerank_pair(row, _row(abstract="")) is None, "空摘要不得调重排"
    assert calls == []

    monkeypatch.setattr(dedup.indexing, "rerank_hits", lambda *a, **k: [])
    assert dedup._rerank_pair(row, row) is None, "无 hit → None"

    for payload, want in [({"rerank": 2.5}, 1.0), ({"rerank": -0.2}, 0.0),
                          ({"rerank": "bad"}, None), ({}, None), (None, None)]:
        monkeypatch.setattr(dedup.indexing, "rerank_hits",
                            lambda *a, _p=payload, **k: [_p])
        assert dedup._rerank_pair(row, row) == want


def test_llm_judge_pair_unavailable_formats_both_rows_and_returns_validated(monkeypatch):
    """_llm_judge_pair：端点不可用→None；可用时拼标题/摘要/作者/年份/DOI/arXiv 并校验输出。"""
    from app.llm import client as llm_client

    a = _row(title="标题甲", abstract="摘要 A",
             authors_json='[{"name": "Alice Smith"}, "Bob Jones"]',
             pub_year=2020, doi="10.1/x", arxiv_id="2401.00001")
    b = _row(title="", abstract="", authors_json="[]", pub_year=None, doi="", arxiv_id="")
    monkeypatch.setattr(llm_client, "available", lambda: False)
    assert dedup._llm_judge_pair(a, b) is None

    monkeypatch.setattr(llm_client, "available", lambda: True)
    captured: dict = {}

    def fake_chat(messages, schema, **kw):
        captured.update(messages=messages, schema=schema, kw=kw)
        return {"same_family": True, "confidence": 0.9, "reason": "same"}

    monkeypatch.setattr(llm_client, "chat_json_validated", fake_chat)
    out = dedup._llm_judge_pair(a, b)
    assert out == {"same_family": True, "confidence": 0.9, "reason": "same"}
    user_msg = captured["messages"][1]["content"]
    assert "标题：标题甲" in user_msg and "摘要：摘要 A" in user_msg
    assert "作者：Alice Smith, Bob Jones" in user_msg
    assert "年份：2020" in user_msg and "DOI：10.1/x" in user_msg
    assert "arXiv：2401.00001" in user_msg
    assert "标题：未知" in user_msg and "摘要：未知" in user_msg and "作者：未知" in user_msg
    assert "年份：未知" in user_msg and "DOI：未知" in user_msg and "arXiv：未知" in user_msg
    assert captured["kw"] == {"module": "dedup_judge", "prompt_version": "dedup-judge-v1",
                              "max_tokens": 256}
    assert captured["schema"].__name__ == "DedupVerdict"


def test_score_pair_vector_rerank_year_and_disable_and_empty_avail(monkeypatch):
    """_score_pair：向量/重排/年份分量入 breakdown；relax 预算扣减；全禁用→(0,{})。"""
    import math

    text = "Graph neural networks for molecular property prediction."
    sig = fp.minhash_sig(text)
    vec = struct.pack("<2f", 1.0, 0.0)
    common = {"title": "Graph Neural Networks", "abstract": text,
              "authors_json": '[{"name": "Alice Smith"}]', "paper_vec": vec,
              "content_sig": sig, "pub_year": 2020}
    new = _row(id="p_new", **common)
    old = _row(id="p_old", **common)
    monkeypatch.setattr(dedup.indexing, "rerank_available", lambda: True)
    monkeypatch.setattr(dedup.indexing, "rerank_hits", lambda *a, **k: [{"rerank": 0.9}])
    budget = [1]
    score, breakdown = dedup._score_pair(new, old, rerank_budget=budget)
    for key in ("vector", "title", "author", "minhash", "containment", "ngram",
                "rerank", "year"):
        assert key in breakdown, f"缺分量 {key}"
    assert breakdown["vector"] == 1.0 and breakdown["title"] == 1.0
    assert breakdown["rerank"] == 0.9 and budget == [0], "使用一次 rerank 必须扣预算"
    assert breakdown["year"] == 1.0
    assert score == pytest.approx(1.04 / 1.05, abs=1e-4)
    assert 0.0 <= score <= 1.0

    # 年份差 3 年 → exp(-1)
    yr = _row(id="p_yr", **{**common, "pub_year": 2023})
    _s, bd = dedup._score_pair(new, yr, disable={"rerank", "vector"})
    assert "rerank" not in bd and "vector" not in bd
    assert bd["year"] == pytest.approx(math.exp(-1.0), abs=1e-4)

    # 全分量禁用：快筛通过（same_family）但无可用分量 → (0.0, {})
    fam_a = _row(family_id="fam1", title="A", abstract="")
    fam_b = _row(family_id="fam1", title="B", abstract="")
    all_off = {"vector", "title", "author", "minhash", "containment", "ngram", "rerank", "year"}
    assert dedup._score_pair(fam_a, fam_b, disable=all_off) == (0.0, {})

    # 无任何相似证据（快筛不过）→ (0.0, {})
    unrelated = _row(title="完全不同主题", abstract="", arxiv_id="", family_id="", doi="")
    other = _row(title="Another unrelated topic", abstract="", arxiv_id="", family_id="", doi="")
    assert dedup._score_pair(unrelated, other) == (0.0, {})


def test_score_pair_same_arxiv_floors_score_at_090():
    """确定性同源（arXiv 基 id 相同）分数抬到底线 0.90，且 breakdown 标 same_arxiv_id。"""
    a = _row(arxiv_id="2401.00001v1", title="Alpha Beta Gamma")
    b = _row(arxiv_id="2401.00001v3", title="Delta Epsilon Zeta")
    score, breakdown = dedup._score_pair(a, b)
    assert score == 0.9, "同 arXiv 基 id 必须抬到 0.90 底线"
    assert breakdown.get("same_arxiv_id") is True and breakdown.get("same_family") is False
    assert breakdown.get("same_doi") is False


# ---------- dedup：扫描兜底、决策护栏、灰区复核入口 ----------

def _insert_paper(pid: str, **kw) -> None:
    row = {"title": "Paper", "abstract": "", "arxiv_id": "", "family_id": "", "doi": "",
           "version": "", "authors_json": "[]", "pub_year": 0, "content_sig": None,
           "paper_vec": None, "doc_type": "paper", "status": "active", "created_at": 1.0}
    row.update(kw)
    with db.tx() as c:
        c.execute(
            "INSERT INTO papers(id,title,file_path,file_hash,created_at,abstract,arxiv_id,"
            "family_id,doi,version,authors_json,pub_year,content_sig,paper_vec,doc_type,"
            "status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, row["title"], f"x/{pid}.pdf", f"h_{pid}", row["created_at"], row["abstract"],
             row["arxiv_id"], row["family_id"], row["doi"], row["version"],
             row["authors_json"], row["pub_year"], row["content_sig"], row["paper_vec"],
             row["doc_type"], row["status"]))


def test_dedup_scan_returns_none_for_missing_or_untitled_paper(fresh_db, monkeypatch):
    """dedup_scan：论文不存在或无标题直接返回 None（不查候选）。"""
    monkeypatch.setattr(settings, "dedup_threshold", 0.85)
    monkeypatch.setattr(settings, "dedup_gray_zone", 0.1)
    monkeypatch.setattr(settings, "dedup_rerank_max", 0)
    assert dedup.dedup_scan("p_no_such") is None
    _insert_paper("p_untitled", title="")
    assert dedup.dedup_scan("p_untitled") is None


def test_dedup_scan_non_same_root_prefers_newer_version_then_falls_back(fresh_db, monkeypatch):
    """候选非确定性同源（无 family/arxiv/doi）：优先库里 version 不旧于新篇的候选；无则全池。"""
    monkeypatch.setattr(settings, "dedup_threshold", 0.85)
    monkeypatch.setattr(settings, "dedup_gray_zone", 0.1)
    monkeypatch.setattr(settings, "dedup_rerank_max", 0)
    title = "Graph Networks For Molecule Property Prediction"
    # 新上传 v1：库中 v1 与无版本号两候选都有资格（_ver_int >= 1）→ newer 非空
    _insert_paper("p_mod_old_v1", title=title, version="v1")
    _insert_paper("p_mod_old_none", title=title, version="")
    _insert_paper("p_mod_new_v1", title=title, version="v1")
    res = dedup.dedup_scan("p_mod_new_v1")
    assert res is not None and res["duplicate_of"] == "p_mod_old_v1"
    assert res["score"] >= 0.85

    # 新上传 v2：库中最高版本 v1 < 2 → newer 为空 → 退回全候选池（仍选分数最高/版本最新）
    _insert_paper("p_mod_new_v2", title=title, version="v2")
    res2 = dedup.dedup_scan("p_mod_new_v2")
    assert res2 is not None and res2["duplicate_of"] in ("p_mod_old_v1", "p_mod_new_v1")
    # 库中版本更高的候选被优先（v1 >= 2? 没有；这里改用新篇 v0 验证 newer 生效）
    _insert_paper("p_mod_new_v0", title=title, version="")
    res3 = dedup.dedup_scan("p_mod_new_v0")
    assert res3 is not None
    assert res3["duplicate_of"] in ("p_mod_old_v1", "p_mod_new_v1", "p_mod_new_v2")


def test_apply_dedup_decision_rejects_unknown_decision_and_missing_paper(fresh_db):
    """apply_dedup_decision：非法决策 ValueError；论文缺失 LookupError；同 id 拒绝。"""
    with pytest.raises(ValueError, match="unknown decision"):
        dedup.apply_dedup_decision("p_a", "p_b", "bogus")
    with pytest.raises(ValueError, match="same paper"):
        dedup.apply_dedup_decision("p_a", "p_a", "coexist")
    with pytest.raises(LookupError, match="paper not found"):
        dedup.apply_dedup_decision("p_missing_a", "p_missing_b", "coexist")


def test_refine_with_judge_early_returns(fresh_db, monkeypatch):
    """_refine_with_judge：开关关/空结果原样返回；灰区近失但论文行缺失→返回原结果不调 LLM。"""
    monkeypatch.setattr(settings, "dedup_llm_judge", False)
    monkeypatch.setattr(settings, "dedup_threshold", 0.85)
    monkeypatch.setattr(settings, "dedup_gray_zone", 0.1)
    res = {"passed": True, "score": 0.9, "breakdown": {}}
    assert dedup._refine_with_judge("p_x", res) is res
    monkeypatch.setattr(settings, "dedup_llm_judge", True)
    assert dedup._refine_with_judge("p_x", None) is None

    gray = {"passed": False, "score": 0.80, "breakdown": {}, "duplicate_of": "p_missing_b"}
    called: list[int] = []
    from app import jobs
    monkeypatch.setattr(jobs, "_llm_judge_pair",
                        lambda a, b: called.append(1) or {"same_family": True})
    out = dedup._refine_with_judge("p_missing_a", gray)
    assert out is gray and called == [], "论文行缺失时不得调用 LLM 复核"
    strong = {"passed": True, "score": 0.95, "breakdown": {"minhash": 0.8},
              "duplicate_of": "p_missing_b"}
    assert dedup._refine_with_judge("p_missing_a", strong) is strong, "非灰区且正文指纹不弱→无需复核"


# ---------- version_diff：对齐 / 段落 diff / 摘要降级 ----------

def test_fuzzy_pairs_skips_already_used_target():
    """_fuzzy_pairs：同一目标只配一次（第二个候选跳过 continue）；相似度≥0.72 才配对。"""
    pairs = vd._fuzzy_pairs(["training data", "training data"], ["training data"])
    assert pairs == [(0, 0, 1.0)]
    assert vd._fuzzy_pairs(["aaaaaaaa", "bbbbbbbb"], ["zzzzzzzz", "yyyyyyyy"]) == []


def test_align_sections_delete_insert_and_replace_leftovers():
    """align_sections：equal/delete/insert 与 replace（模糊配对 + 剩余 removed/added）。"""
    b_page = [{"title": "Introduction", "page": 0}, {"title": "Method", "page": 3}]
    t_page = [{"title": "Introduction", "page": 0}]
    out = vd.align_sections(b_page, t_page)
    assert [(x["status"], x["title"]) for x in out] == [("aligned", "Introduction"),
                                                        ("removed", "Method")]
    assert out[1]["base_page"] == 3 and out[1]["target_page"] is None

    out_ins = vd.align_sections([{"title": "Intro", "page": 0}],
                                [{"title": "Intro", "page": 0}, {"title": "Results", "page": 4}])
    assert [(x["status"], x["title"], x["base_title"]) for x in out_ins] == [
        ("aligned", "Intro", "Intro"), ("added", "Results", "")]
    assert out_ins[1]["base_page"] is None and out_ins[1]["target_page"] == 4

    out_fuzzy = vd.align_sections(
        [{"title": "1 Introduction", "page": 0}, {"title": "2 Training", "page": 2}],
        [{"title": "1 Introduction", "page": 0}, {"title": "2 Training (Revised)", "page": 3}])
    assert [x["status"] for x in out_fuzzy] == ["aligned", "aligned"]
    assert out_fuzzy[1]["base_title"] == "2 Training"
    assert out_fuzzy[1]["target_page"] == 3

    out_rep = vd.align_sections([{"title": "Alpha One", "page": 0},
                                 {"title": "Beta Two", "page": 1}],
                                [{"title": "Gamma Three", "page": 5}])
    assert [x["status"] for x in out_rep] == ["removed", "removed", "added"]
    assert out_rep[-1]["title"] == "Gamma Three" and out_rep[-1]["target_page"] == 5


def test_para_diff_references_counter_replace_delete_numbers_and_char_hl():
    """para_diff：References 只计数；replace 附字符高亮与数值增减；delete 逐段 removed。"""
    base_ref = {"blocks": [{"id": "b1", "type": "paragraph", "page": 1,
                            "section_path": "References", "text": "[1] A"},
                           {"id": "b2", "type": "paragraph", "page": 1,
                            "section_path": "References", "text": "[2] B"},
                           {"id": "b3", "type": "paragraph", "page": 1,
                            "section_path": "References", "text": "[3] C"}]}
    target_ref = {"blocks": [{"id": "b4", "type": "paragraph", "page": 1,
                              "section_path": "References", "text": "[1] A"},
                             {"id": "b5", "type": "paragraph", "page": 1,
                              "section_path": "References", "text": "[2] B"}]}
    entry = vd.para_diff(base_ref, target_ref,
                         {"status": "aligned", "title": "References",
                          "base_title": "References", "base_page": 1, "target_page": 1})
    assert entry["is_references"] is True and entry["changed"] == 1
    assert entry["paras"] == [{"op": "refs_changed", "base": "3 条", "target": "2 条"}]
    entry_same = vd.para_diff(target_ref, target_ref,
                              {"status": "aligned", "title": "References",
                               "base_title": "References", "base_page": 1, "target_page": 1})
    assert entry_same["changed"] == 0 and entry_same["paras"] == []

    base_doc = {"blocks": [
        {"id": "b1", "type": "paragraph", "page": 2, "section_path": "Method",
         "text": "Accuracy is 80% on the test set."},
        {"id": "b2", "type": "paragraph", "page": 2, "section_path": "Method",
         "text": "Old result 42% is removed."},
    ]}
    target_doc = {"blocks": [
        {"id": "b3", "type": "paragraph", "page": 2, "section_path": "Method",
         "text": "Accuracy is 92% on the test set."},
    ]}
    rep = vd.para_diff(base_doc, target_doc,
                       {"status": "aligned", "title": "Method", "base_title": "Method",
                        "base_page": 2, "target_page": 2})
    ops = [p["op"] for p in rep["paras"]]
    assert "replaced" in ops and "removed" in ops
    replaced = next(p for p in rep["paras"] if p["op"] == "replaced")
    assert replaced["hl"], "replaced 段落必须附字符级高亮区间"
    assert any(x["tag"] != "equal" for x in replaced["hl"])
    assert any(n["direction"] == "added" and n["value"] == "92%" for n in rep["numbers"])
    assert any(n["direction"] == "removed" and n["value"] == "80%" for n in rep["numbers"])
    removed = next(p for p in rep["paras"] if p["op"] == "removed"
                   or p["base"].startswith("Old result"))
    assert removed["hl"] == [] and "42%" in removed["base"]

    del_doc = {"blocks": [{"id": "b1", "type": "paragraph", "page": 2,
                           "section_path": "Method", "text": "Keep this sentence."},
                          {"id": "b2", "type": "paragraph", "page": 2,
                           "section_path": "Method", "text": "Drop 7% now."}]}
    target_same = {"blocks": [{"id": "b1", "type": "paragraph", "page": 2,
                               "section_path": "Method", "text": "Keep this sentence."}]}
    deleted = vd.para_diff(del_doc, target_same,
                           {"status": "aligned", "title": "Method", "base_title": "Method",
                            "base_page": 2, "target_page": 2})
    assert [p["op"] for p in deleted["paras"]] == ["removed"]
    assert deleted["paras"][0]["hl"] == []
    assert any(n["direction"] == "removed" and n["value"] == "7%"
               for n in deleted["numbers"])
    assert vd._char_hl("", "x") == [] and vd._char_hl("x", "") == []


def test_summarize_llm_valid_validation_failure_and_none_fallback(monkeypatch):
    """summarize：合法 LLM 输出取非空要点 engine=llm；校验失败/无响应降级抽取式并告警。"""
    captured: list[dict] = []

    def fake_valid(messages, schema, **kw):
        captured.append({"messages": messages, "schema": schema, **kw})
        return {"bullets": [{"type": "内容", "text": "改了方法"}, {"type": "数值", "text": ""},
                            {"type": "结构", "text": "新增一节"}]}

    monkeypatch.setattr(vd.llm, "chat_json_validated", fake_valid)
    out = vd.summarize([{"status": "aligned", "title": "S", "changed": 1,
                         "paras": [{"base": "old", "target": "new"}]}],
                       [{"direction": "added", "value": "300K", "section": "S"}],
                       {"sections_changed": 1})
    assert out == {"bullets": [{"type": "内容", "text": "改了方法"},
                               {"type": "结构", "text": "新增一节"}], "engine": "llm"}
    prompt = captured[0]["messages"][0]["content"]
    assert "统计：" in prompt and "300K" in prompt and "S" in prompt
    assert captured[0]["module"] == "version_diff" and captured[0]["prompt_version"] == "diff-v1"

    monkeypatch.setattr(vd.llm, "chat_json_validated",
                        lambda *a, **k: {"bullets": "not-a-list"})
    bad = vd.summarize([], [], {"sections_changed": 0})
    assert bad["engine"] == "extractive", "校验失败必须走抽取式兜底"
    assert bad["bullets"] == [{"type": "结论", "text": "两版本结构高度一致，未检测到实质性修订差异"}]

    monkeypatch.setattr(vd.llm, "chat_json_validated", lambda *a, **k: {})
    none_res = vd.summarize([], [], {})
    assert none_res["engine"] == "extractive"


def test_extractive_summary_covers_all_bullet_kinds():
    """_extractive_summary：新增/移除/数值/内容修改四类要点齐全，≤5 条；全空给结论兜底。"""
    sections = [
        {"status": "added", "title": "New Section"},
        {"status": "removed", "title": "Old Section"},
        {"status": "aligned", "title": "Method", "changed": 3},
        {"status": "aligned", "title": "Results", "changed": 0},
    ]
    bullets = vd._extractive_summary(
        sections, [{"direction": "added", "value": "300K", "section": "Method"}], {})
    texts = [b["text"] for b in bullets]
    assert any("新增章节：New Section" in t for t in texts)
    assert any("移除章节：Old Section" in t for t in texts)
    assert any("数值变化：300K" in t for t in texts)
    assert any("1 个章节有内容修改（最多：Method，3 处变更）" in t for t in texts)
    assert 1 <= len(bullets) <= 5
    fallback = vd._extractive_summary([{"status": "aligned", "title": "A", "changed": 0}], [], {})
    assert fallback == [{"type": "结论", "text": "两版本结构高度一致，未检测到实质性修订差异"}]


# ---------- versions：_run_version_diff 全流程（临时库） ----------

def _vd_payload(engine: str = "llm") -> dict:
    return {"sections": [{"status": "aligned", "title": "S", "changed": 1}],
            "numbers": [{"direction": "added", "value": "1%", "section": "S"}],
            "summary": {"bullets": [{"type": "内容", "text": "改了"}], "engine": engine},
            "stats": {"sections_changed": 2, "paras_changed": 5, "numbers_changed": 1}}


def test_run_version_diff_success_saves_payload_and_reports_stats(fresh_db, monkeypatch):
    """_run_version_diff 成功：加载两版 DocIR → diff → version_diffs 落库 → done 消息含统计。"""
    import app.rag.version_diff as vd_mod

    monkeypatch.setattr(vd_mod, "load_docir_for", lambda pid: {"meta": {"id": pid}})
    monkeypatch.setattr(vd_mod, "compute_diff", lambda base, target: _vd_payload("extractive"))
    job = db.create_job("version_diff", paper_id="p_vd_t")
    versions._run_version_diff(job, "p_vd_base", "p_vd_t")

    row = db.get_job(job)
    assert row["status"] == "done" and row["progress"] == 1.0
    assert row["message"] == "差异：2 章节 / 5 段落 / 1 数值 · 摘要 extractive"
    saved = db.get_version_diff("p_vd_base", "p_vd_t")
    assert saved is not None
    assert saved["stats"] == {"sections_changed": 2, "paras_changed": 5, "numbers_changed": 1}
    assert saved["payload"]["summary"]["engine"] == "extractive"


def test_run_version_diff_missing_docir_marks_error(fresh_db, monkeypatch):
    """任一版 DocIR 缺失：job error 并点名缺失的 paper id；不调用 compute_diff。"""
    import app.rag.version_diff as vd_mod

    called: list[int] = []
    monkeypatch.setattr(vd_mod, "compute_diff", lambda *a: called.append(1) or {})
    monkeypatch.setattr(vd_mod, "load_docir_for",
                        lambda pid: None if pid == "p_missing_base" else {"meta": {}})
    job = db.create_job("version_diff", paper_id="p_vd_ok")
    versions._run_version_diff(job, "p_missing_base", "p_vd_ok")
    row = db.get_job(job)
    assert row["status"] == "error" and row["message"] == "DocIR 不存在：p_missing_base"

    monkeypatch.setattr(vd_mod, "load_docir_for",
                        lambda pid: None if pid == "p_missing_target" else {"meta": {}})
    job2 = db.create_job("version_diff", paper_id="p_missing_target")
    versions._run_version_diff(job2, "p_vd_base2", "p_missing_target")
    row2 = db.get_job(job2)
    assert row2["status"] == "error" and row2["message"] == "DocIR 不存在：p_missing_target"
    assert called == []


def test_run_version_diff_cancel_at_queued_align_and_summary_stages(fresh_db, monkeypatch):
    """取消：排队期、diff 对齐后、diff 摘要后三个边界各自落 cancelled 且不继续后续步骤。"""
    import app.rag.version_diff as vd_mod

    loaded: list[str] = []
    computed: list[int] = []
    monkeypatch.setattr(vd_mod, "load_docir_for",
                        lambda pid: loaded.append(pid) or {"meta": {}})
    monkeypatch.setattr(vd_mod, "compute_diff",
                        lambda base, target: computed.append(1) or _vd_payload())

    # 1) 排队期间已取消：不加载
    j1 = db.create_job("version_diff", paper_id="p_vc_1")
    db.update_job(j1, status="cancel_requested")
    versions._run_version_diff(j1, "p_vc_b1", "p_vc_1")
    assert db.get_job(j1)["status"] == "cancelled" and "排队" in db.get_job(j1)["message"]
    assert loaded == [] and computed == []

    # 2) 加载后、对齐前取消
    j2 = db.create_job("version_diff", paper_id="p_vc_2")

    def load_then_cancel(pid):
        if pid == "p_vc_b2":
            db.update_job(j2, status="cancel_requested")
        return {"meta": {}}

    monkeypatch.setattr(vd_mod, "load_docir_for", load_then_cancel)
    versions._run_version_diff(j2, "p_vc_b2", "p_vc_2")
    assert db.get_job(j2)["status"] == "cancelled"
    assert "diff 对齐" in db.get_job(j2)["message"]
    assert computed == []

    # 3) compute_diff 完成、摘要前取消：不落库
    j3 = db.create_job("version_diff", paper_id="p_vc_3")

    def compute_then_cancel(base, target):
        db.update_job(j3, status="cancel_requested")
        return _vd_payload()

    monkeypatch.setattr(vd_mod, "load_docir_for", lambda pid: {"meta": {}})
    monkeypatch.setattr(vd_mod, "compute_diff", compute_then_cancel)
    versions._run_version_diff(j3, "p_vc_b3", "p_vc_3")
    assert db.get_job(j3)["status"] == "cancelled"
    assert "diff 摘要" in db.get_job(j3)["message"]
    assert db.get_version_diff("p_vc_b3", "p_vc_3") is None, "取消不得写入 version_diffs"


def test_run_version_diff_exception_marks_error(fresh_db, monkeypatch):
    """compute_diff 抛错：job error 如实标注异常类型与消息。"""
    import app.rag.version_diff as vd_mod

    monkeypatch.setattr(vd_mod, "load_docir_for", lambda pid: {"meta": {}})

    def boom(base, target):
        raise RuntimeError("diff boom")

    monkeypatch.setattr(vd_mod, "compute_diff", boom)
    job = db.create_job("version_diff", paper_id="p_ve_t")
    versions._run_version_diff(job, "p_ve_b", "p_ve_t")
    row = db.get_job(job)
    assert row["status"] == "error" and row["message"] == "RuntimeError: diff boom"


# ---------- dedup：blocking / 灰区近失 / 同根优先 / 决策与复核全路径 ----------

def test_blocking_hit_covers_all_signals():
    """_blocking_hit：arXiv 基 id / family / DOI（归一）/ LSH band / 标题 token / 向量 六路命中。"""
    sig = fp.minhash_sig("some shared content for band matching")
    vec = struct.pack("<2f", 1.0, 0.0)
    assert dedup._blocking_hit(_row(arxiv_id="2401.00001v1"),
                               _row(arxiv_id="2401.00001v7"), set(), set()) is True
    assert dedup._blocking_hit(_row(family_id="fam1"), _row(family_id="fam1"),
                               set(), set()) is True
    assert dedup._blocking_hit(_row(doi="https://doi.org/10.1000/XYZ"),
                               _row(doi="10.1000/xyz"), set(), set()) is True
    assert dedup._blocking_hit(_row(content_sig=sig), _row(content_sig=sig),
                               set(fp.lsh_bands(sig)), set()) is True
    assert dedup._blocking_hit(_row(title="unrelated words"),
                               _row(title="Graph Method"), set(),
                               fp.tokens("Graph Method")) is True
    assert dedup._blocking_hit(_row(paper_vec=vec), _row(paper_vec=vec),
                               set(), set()) is True
    assert dedup._blocking_hit(_row(id="a"), _row(id="b", title="zzz"),
                               set(), set()) is False


def test_dedup_scan_gray_miss_returns_candidate_without_alert(fresh_db, monkeypatch):
    """灰区近失（阈值下 dedup_gray_zone 内）：返回候选但 passed=False、不落预警。"""
    monkeypatch.setattr(settings, "dedup_threshold", 0.40)
    monkeypatch.setattr(settings, "dedup_gray_zone", 0.10)
    monkeypatch.setattr(settings, "dedup_rerank_max", 0)
    _insert_paper("p_gray_old", title="Graph Neural Network Models Extended",
                  abstract="", content_sig=fp.minhash_sig("completely different beta content"),
                  authors_json='[{"name": "Bob Jones"}]', pub_year=2020)
    _insert_paper("p_gray_new", title="Graph Neural Network Models",
                  abstract="", content_sig=fp.minhash_sig("alpha content one"),
                  authors_json='[{"name": "Alice Smith"}]', pub_year=2000)
    res = dedup.dedup_scan("p_gray_new")
    assert res is not None and res["duplicate_of"] == "p_gray_old"
    assert 0.30 <= res["score"] < 0.40, "分数落在阈值下方一个灰区带宽内"
    assert res["passed"] is False and res["alert_id"] is None
    assert not db.query("SELECT 1 FROM dedup_alerts WHERE new_paper_id='p_gray_new'")


def test_dedup_scan_no_candidate_returns_none_and_skips_decided_partner(fresh_db, monkeypatch):
    """无候选 → None；已人工决策终态的对不再参与自动查重（blocking 循环 continue）。"""
    monkeypatch.setattr(settings, "dedup_threshold", 0.85)
    monkeypatch.setattr(settings, "dedup_gray_zone", 0.1)
    monkeypatch.setattr(settings, "dedup_rerank_max", 0)
    _insert_paper("p_alone_new", title="Completely Unique Subject Matter Alpha")
    assert dedup.dedup_scan("p_alone_new") is None

    title = "Decided Pair Same Title Tokens"
    _insert_paper("p_decided_old", title=title)
    _insert_paper("p_decided_new", title=title)
    with db.tx() as c:
        c.execute("INSERT INTO dedup_alerts(id,new_paper_id,existing_paper_id,score,breakdown_json,"
                  "reason,status,created_at) VALUES(?,?,?,?,?,?,'coexist',1.0)",
                  ("da_decided_1", "p_decided_new", "p_decided_old", 0.95, "{}", "人工"))
    assert dedup.dedup_scan("p_decided_new") is None, "已决策终态的对跳过"


def test_dedup_scan_same_root_family_and_arxiv_selects_root_candidate(fresh_db, monkeypatch):
    """候选含同族 / 同 arXiv 根：_same_root 命中（family / arxiv 两路）并优先选正主。"""
    monkeypatch.setattr(settings, "dedup_threshold", 0.85)
    monkeypatch.setattr(settings, "dedup_gray_zone", 0.1)
    monkeypatch.setattr(settings, "dedup_rerank_max", 0)
    _insert_paper("p_root_new", title="Shared Root Title Family", family_id="fam_root")
    _insert_paper("p_root_old", title="Shared Root Title Family", family_id="fam_root")
    res = dedup.dedup_scan("p_root_new")
    assert res is not None and res["duplicate_of"] == "p_root_old"

    _insert_paper("p_arx_new", title="Arxiv Root Paper Alpha", arxiv_id="2401.55555v2")
    _insert_paper("p_arx_old", title="Different Title Words Here", arxiv_id="2401.55555v1")
    res2 = dedup.dedup_scan("p_arx_new")
    assert res2 is not None and res2["duplicate_of"] == "p_arx_old"
    assert res2["breakdown"].get("same_arxiv_id") is True


def test_refine_with_judge_promote_floor_keep_veto_branches(fresh_db, monkeypatch):
    """_refine_with_judge：LLM 判同族补警、判异族但确定性同源保留、无同源否决、端点降级。"""
    from app import jobs

    monkeypatch.setattr(settings, "dedup_llm_judge", True)
    monkeypatch.setattr(settings, "dedup_threshold", 0.85)
    monkeypatch.setattr(settings, "dedup_gray_zone", 0.10)
    _insert_paper("p_ref_new", title="Same Family Refine Paper")
    _insert_paper("p_ref_old", title="Same Family Refine Paper")

    def set_verdict(v):
        monkeypatch.setattr(jobs, "_llm_judge_pair", lambda a, b: v)

    gray = {"passed": False, "score": 0.80, "breakdown": {}, "duplicate_of": "p_ref_old"}
    set_verdict(None)
    assert dedup._refine_with_judge("p_ref_new", gray) is gray, "端点降级维持规则结论"

    set_verdict({"same_family": True, "confidence": 0.9, "reason": "same work"})
    promoted = dedup._refine_with_judge("p_ref_new", gray)
    assert promoted is not None and promoted["passed"] is True
    assert promoted["score"] == 0.85, "灰区同族 conf≥0.8 抬到阈值"
    assert promoted["breakdown"]["llm"] == 0.9
    assert "LLM 复核 conf 90%：同族——same work" in promoted["reason"]

    weak_floor = {"passed": True, "score": 0.90,
                  "breakdown": {"minhash": 0.2, "same_arxiv_id": True},
                  "duplicate_of": "p_ref_old"}
    set_verdict({"same_family": False, "confidence": 0.9, "reason": "looks different"})
    kept = dedup._refine_with_judge("p_ref_new", weak_floor)
    assert kept is not None and kept["score"] == 0.90, "确定性同源优先：保留预警附存疑意见"
    assert "不同论文——looks different" in kept["reason"]

    weak_no_floor = {"passed": True, "score": 0.90, "breakdown": {"minhash": 0.2},
                     "duplicate_of": "p_ref_old"}
    assert dedup._refine_with_judge("p_ref_new", weak_no_floor) is None, "无确定性同源的异族判→撤销"

    set_verdict({"same_family": True, "confidence": 0.6, "reason": "maybe"})
    weak_same = dedup._refine_with_judge("p_ref_new", weak_no_floor)
    assert weak_same is not None and weak_same["score"] == 0.90, "非灰区不抬分"
    assert weak_same["breakdown"]["llm"] == 0.6


def test_post_parse_dedup_runs_scan_under_lock_and_refines_outside(monkeypatch):
    """post_parse_dedup：锁内扫描 + rebuild_families；有结果时锁外走 _refine_with_judge。"""
    calls: list[tuple] = []
    monkeypatch.setattr(dedup, "dedup_scan", lambda pid: calls.append(("scan", pid)) or None)
    monkeypatch.setattr(dedup, "rebuild_families", lambda: calls.append(("rebuild",)))
    assert dedup.post_parse_dedup("p_x") is None
    assert calls == [("scan", "p_x"), ("rebuild",)]

    monkeypatch.setattr(dedup, "dedup_scan", lambda pid: {"score": 0.9})
    monkeypatch.setattr(dedup, "_refine_with_judge",
                        lambda pid, res: calls.append(("refine", pid, res)) or {"refined": 1})
    out = dedup.post_parse_dedup("p_y")
    assert out == {"refined": 1}
    assert ("refine", "p_y", {"score": 0.9}) in calls


def test_later_upload_compares_created_at_strictly():
    """later_upload：created_at 严格更晚才为 True；同刻/缺失为 False。"""
    assert dedup.later_upload({"created_at": 2.0}, {"created_at": 1.0}) is True
    assert dedup.later_upload({"created_at": 1.0}, {"created_at": 2.0}) is False
    assert dedup.later_upload({"created_at": 1.0}, {"created_at": 1.0}) is False
    assert dedup.later_upload({"created_at": None}, {"created_at": 1.0}) is False




def test_apply_dedup_decision_cover_keep_coexist_and_family_refusal(fresh_db):
    """三态决策：cover/keep 按上传时间定新旧并改状态与指针；coexist 双方 active；异族拒绝。"""
    title = "Decision Family Paper Title"
    _insert_paper("p_dec_a", title=title, family_id="fam_ab", created_at=1.0)
    _insert_paper("p_dec_b", title=title, family_id="fam_ab", created_at=2.0)
    _insert_paper("p_dec_c", title=title, family_id="", created_at=10.0)
    _insert_paper("p_dec_d", title=title, family_id="fam_cd", created_at=20.0)
    _insert_paper("p_dec_e", title=title, family_id="fam_ef", created_at=30.0)
    _insert_paper("p_dec_f", title=title, family_id="fam_ef", created_at=40.0)
    _insert_paper("p_other_x", title="Graph Methods", created_at=50.0)
    _insert_paper("p_other_y", title="Quantum Chemistry", created_at=60.0)
    with db.tx() as c:
        for i, (x, y) in enumerate([("p_dec_a", "p_dec_b"), ("p_dec_c", "p_dec_d"),
                                    ("p_dec_e", "p_dec_f")]):
            for j, (a, b) in enumerate([(x, y), (y, x)]):
                c.execute("INSERT INTO dedup_alerts(id,new_paper_id,existing_paper_id,score,"
                          "breakdown_json,reason,status,created_at) VALUES(?,?,?,?,?,?,'pending',1.0)",
                          (f"da_dec_{i}_{j}", a, b, 0.9, "{}", "待决"))

    r_cover = dedup.apply_dedup_decision("p_dec_a", "p_dec_b", "cover")
    assert r_cover["new"]["id"] == "p_dec_a" and r_cover["target"]["id"] == "p_dec_b"
    a = dict(db.query("SELECT * FROM papers WHERE id='p_dec_a'")[0])
    b = dict(db.query("SELECT * FROM papers WHERE id='p_dec_b'")[0])
    assert a["status"] == "archived" and a["superseded_by"] == "p_dec_b"
    assert b["status"] == "active" and b["supersedes"] == "p_dec_a"
    assert a["family_id"] == b["family_id"] == fp.family_id("", title),         "决策后 rebuild_families 按标题重算族键（两篇同族）"
    alerts = {r["status"] for r in db.query(
        "SELECT status FROM dedup_alerts WHERE new_paper_id IN ('p_dec_a','p_dec_b') "
        "OR existing_paper_id IN ('p_dec_a','p_dec_b')")}
    assert alerts == {"cover"}

    r_keep = dedup.apply_dedup_decision("p_dec_c", "p_dec_d", "keep")
    assert r_keep["decision"] == "keep"
    c_row = dict(db.query("SELECT * FROM papers WHERE id='p_dec_c'")[0])
    d_row = dict(db.query("SELECT * FROM papers WHERE id='p_dec_d'")[0])
    assert c_row["status"] == "active" and c_row["family_id"] == fp.family_id("", title)
    assert d_row["status"] == "archived" and d_row["superseded_by"] == "p_dec_c"

    r_co = dedup.apply_dedup_decision("p_dec_f", "p_dec_e", "coexist")
    assert r_co["decision"] == "coexist"
    e_row = dict(db.query("SELECT * FROM papers WHERE id='p_dec_e'")[0])
    f_row = dict(db.query("SELECT * FROM papers WHERE id='p_dec_f'")[0])
    assert e_row["status"] == f_row["status"] == "active"
    assert e_row["family_id"] == f_row["family_id"] == fp.family_id("", title)

    with pytest.raises(ValueError, match="not the same family"):
        dedup.apply_dedup_decision("p_other_x", "p_other_y", "coexist")


def test_lsh_bands_and_strip_boilerplate():
    """lsh_bands：缺签名/长度不足返回 []；有效签名得 32 个确定性 band key；boilerplate 滤除。"""
    assert fp.lsh_bands(None) == []
    assert fp.lsh_bands(struct.pack("<10f", *([0.1] * 10))) == [], "长度不足 32*4 → []"
    sig = fp.minhash_sig("shared body text for lsh bands")
    bands = fp.lsh_bands(sig)
    assert len(bands) == fp.LSH_BANDS == 32
    assert bands == fp.lsh_bands(sig), "确定性"
    assert set(fp.lsh_bands(fp.minhash_sig("completely other document text"))).isdisjoint(bands)

    blocks = ["Conference Header", "1", "arXiv:2401.00001v1", "Real finding one.",
              "Conference Header", "2", "Real finding two.", "Conference Header", "3",
              "References", "[1] Someone. 2020.", "[2] Other. 2021."]
    out = fp.strip_boilerplate(blocks)
    assert "Conference Header" not in out and "References" not in out and "[1]" not in out
    assert "Real finding one." in out and "Real finding two." in out and "3" not in out
    assert fp.strip_boilerplate("Line one\n\nLine two\n123\narxiv:2401.11111v2") == \
        "Line one Line two"
    assert fp.strip_boilerplate(["", "ab", "cd"]) == "ab cd", "空块丢弃、短块保留"


def test_versions_parse_version_from_name_and_ver_int():
    """_version_from_name / _ver_int：arXiv 后缀优先、vN 边界、空/无版本回落 0。"""
    assert versions._version_from_name("1706.03762v7.pdf") == "v7"
    assert versions._version_from_name("paper_v3.pdf") == "v3"
    assert versions._version_from_name("paper v2 final.pdf") == "v2"
    assert versions._version_from_name("nabla.pdf") == ""
    assert versions._version_from_name("") == ""
    assert versions._version_from_name(None) == ""
    assert versions._ver_int({"arxiv_id": "2401.12345v4", "version": "v2"}) == 4
    assert versions._ver_int({"arxiv_id": "", "version": "v9"}) == 9
    assert versions._ver_int({"arxiv_id": "", "version": ""}) == 0
    assert versions._ver_int({"arxiv_id": "2401.12345", "version": "v2"}) == 2


def test_version_diff_load_docir_for_delegates_to_docir_loader(monkeypatch):
    """version_diff.load_docir_for：经 app.docir.load_docir 按 db_then_dir 读。"""
    import app.docir as docir_mod
    import app.rag.version_diff as vd_mod

    calls: list[tuple] = []

    def fake_load(paper_id, *, source):
        calls.append((paper_id, source))
        return {"meta": {"paper_id": paper_id}}

    monkeypatch.setattr(docir_mod, "load_docir", fake_load)
    out = vd_mod.load_docir_for("p_load_1")
    assert out == {"meta": {"paper_id": "p_load_1"}}
    assert calls == [("p_load_1", "db_then_dir")]


def test_paras_for_section_page_fallback_and_para_diff_added_branch():
    """_paras_for_section 无 section_path 时退化为页码区间；para_diff 新增段落分支带数值增量。"""
    base_doc = {"blocks": [
        {"id": "b0", "type": "paragraph", "page": 0, "section_path": "", "text": "Cover text."},
        {"id": "b1", "type": "paragraph", "page": 1, "section_path": "", "text": "Page one body."},
        {"id": "h1", "type": "heading", "page": 1, "section_path": "", "text": "Heading skip"},
        {"id": "b3", "type": "paragraph", "page": 3, "section_path": "", "text": "Late page body."},
    ]}
    paras = vd._paras_for_section(base_doc, "No Matching Section", 0)
    assert paras == ["Cover text."], "只有 page 0 的正文（heading 与非空文本过滤）"
    assert vd._paras_for_section(base_doc, "No Matching", 3) == ["Late page body."]

    base_sec = {"blocks": [{"id": "b1", "type": "paragraph", "page": 1,
                            "section_path": "Method", "text": "Existing text."}]}
    target_sec = {"blocks": [
        {"id": "b1", "type": "paragraph", "page": 1, "section_path": "Method",
         "text": "Existing text."},
        {"id": "b2", "type": "paragraph", "page": 1, "section_path": "Method",
         "text": "Added result 12.5% better."},
    ]}
    entry = vd.para_diff(base_sec, target_sec,
                         {"status": "aligned", "title": "Method", "base_title": "Method",
                          "base_page": 1, "target_page": 1})
    assert [p["op"] for p in entry["paras"]] == ["added"]
    assert entry["paras"][0]["base"] == "" and entry["paras"][0]["hl"] == []
    assert entry["paras"][0]["target"] == "Added result 12.5% better."
    assert entry["changed"] == 1
    assert any(n["direction"] == "added" and n["value"] == "12.5%" for n in entry["numbers"])


def test_digest_covers_structural_and_changed_sections():
    """_digest（经 summarize 提示）包含统计、非 aligned 章节、改动示例与数值变化列表。"""
    captured: list[str] = []

    def fake_valid(messages, schema, **kw):
        captured.append(messages[0]["content"])

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(vd.llm, "chat_json_validated", fake_valid)
        sections = [
            {"status": "added", "title": "New Chapter", "changed": 0},
            {"status": "removed", "title": "Old Chapter", "changed": 0},
            {"status": "aligned", "title": "Method", "changed": 2,
             "paras": [{"base": "old text here", "target": "new text here"}]},
        ]
        numbers = [{"direction": "added", "value": "300K", "section": "Method"}]
        out = vd.summarize(sections, numbers, {"sections_changed": 1, "paras_changed": 2})
    finally:
        monkeypatch.undo()
    assert out["engine"] == "extractive"
    prompt = captured[0]
    assert "统计：" in prompt
    assert "章节[added]：New Chapter" in prompt
    assert "章节[removed]：Old Chapter" in prompt
    assert "章节[改]「Method」变化 2 处" in prompt and "old text here" in prompt
    assert "300K(added @Method)" in prompt


def test_compute_diff_builds_stats_slims_unchanged_sections(monkeypatch):
    """compute_diff：toc 对齐 → 段落 diff → 统计 → 摘要（抽取式）→ 未变章节只留元信息。"""
    monkeypatch.setattr(vd.llm, "chat_json_validated", lambda *a, **k: None)
    base_doc = {
        "toc": [{"title": "Intro", "page": 0}, {"title": "Method", "page": 1},
                {"title": "Old Part", "page": 4}],
        "blocks": [
            {"id": "b1", "type": "paragraph", "page": 0, "section_path": "Intro",
             "text": "Intro stays the same."},
            {"id": "b2", "type": "paragraph", "page": 1, "section_path": "Method",
             "text": "Accuracy is 70%."},
            {"id": "b3", "type": "paragraph", "page": 4, "section_path": "Old Part",
             "text": "Old paragraph 9%."},
        ],
    }
    target_doc = {
        "toc": [{"title": "Intro", "page": 0}, {"title": "Method", "page": 1},
                {"title": "New Part", "page": 5}],
        "blocks": [
            {"id": "b1", "type": "paragraph", "page": 0, "section_path": "Intro",
             "text": "Intro stays the same."},
            {"id": "b2", "type": "paragraph", "page": 1, "section_path": "Method",
             "text": "Accuracy is 90%."},
            {"id": "b3", "type": "paragraph", "page": 5, "section_path": "New Part",
             "text": "New paragraph 15%."},
        ],
    }
    out = vd.compute_diff(base_doc, target_doc)
    assert set(out) == {"sections", "numbers", "summary", "stats"}
    assert out["summary"]["engine"] == "extractive"
    st = out["stats"]
    assert st["sections_added"] == 1 and st["sections_removed"] == 1
    assert st["sections_changed"] == 1
    assert st["paras_changed"] >= 1 and st["numbers_changed"] >= 2
    by_title = {s["title"]: s for s in out["sections"]}
    assert by_title["Intro"]["detail_omitted"] is True, "无变化对齐章节只留元信息"
    assert by_title["Method"]["changed"] == 1 and by_title["Method"]["paras"]
    added = [n for n in out["numbers"] if n["direction"] == "added"]
    removed = [n for n in out["numbers"] if n["direction"] == "removed"]
    assert any(n["value"] == "90%" for n in added) and any(n["value"] == "70%" for n in removed)
