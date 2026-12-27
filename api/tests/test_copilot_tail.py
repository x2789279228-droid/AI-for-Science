"""Copilot 写作收尾补测（A4-b 任务3）：白名单去重键/空键跳过、补引重试各降级分支、
writing_framework 空白名单/进度/LLM 不可用/未引用超 20 条提示、writing_plan LLM 解析与
回退、批量改写进度/异常/行数不匹配、_check_section 空论断/quote 映射/空引文未验证、
draft_verified_sections 空白名单/证据不足/LLM 不可用分支（含 on_section 回调）。
LLM 与检索全部在边界打桩，不出网。"""
from __future__ import annotations

import threading

import pytest

from app import db
from app.agents import copilot as cp


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """密闭：任何真实 socket 连接立即失败（LLM/检索均打桩）。"""
    import socket

    def _blocked(*args, **kwargs):
        raise AssertionError("测试禁止真实出网")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


@pytest.fixture()
def fresh_db(monkeypatch, tmp_path):
    """独立 tmp_path SQLite；结束时关闭测试线程连接。"""
    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "a4b_copilot.db"))
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


HITS = [
    {"text": "BERT base has 110M parameters.", "page": 3, "section_path": "Model",
     "chunk_id": "c1", "paper_id": "p_bert"},
    {"text": "The model was trained on 8 NVIDIA P100 GPUs.", "page": 6,
     "section_path": "Training", "chunk_id": "c2", "paper_id": "p_attn"},
    {"text": "Pre-training uses masked language model.", "page": 4,
     "section_path": "Pretraining", "chunk_id": "c3", "paper_id": "p_bert"},
]
WL = [{"ref_id": 1, "title": "Fake Ref 1", "year": 2024},
      {"ref_id": 2, "title": "Fake Ref 2", "year": 2023}]


def _seed_paper(pid: str = "p1", title: str = "Paper One", *,
                refs: int = 0, status: str = "active") -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,created_at,"
                  "status,doc_type,arxiv_id) VALUES(?,?,?,?,?,?,?,?)",
                  (pid, title, "", f"h_{pid}", 0.0, status, "paper", ""))
        for i in range(refs):
            c.execute('INSERT OR REPLACE INTO "references"(id,paper_id,idx,title,arxiv_id,'
                      "doi,authors,year,venue,title_norm) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (f"{pid}_r{i}", pid, i, f"Reference {pid} {i}", "",
                       "", "A Author", 2020 + i % 5, "Venue",
                       f"reference {pid} {i}"))


# ---------- _entry_key / _try_add / build_reference_whitelist ----------

def test_entry_key_prefers_doi_then_arxiv_then_title_norm():
    """去重键优先级：doi 小写 → arxiv_id → title_norm；空标题归一成 't:'。"""
    assert cp._entry_key({"doi": "10.ABC/X", "arxiv_id": "1706.03762",
                          "title": "Whatever"}) == "doi:10.abc/x"
    assert cp._entry_key({"arxiv_id": "2401.00001",
                          "title": "No DOI"}) == "arxiv:2401.00001"
    assert cp._entry_key({"title": "Attention Is All You Need!"}) == \
        "t:attention is all you need"
    assert cp._entry_key({"title": "！！"}) == "t:"


def test_build_reference_whitelist_skips_duplicate_and_empty_keys(fresh_db):
    """_try_add：重复键/空键（t:）返回 False 不入白名单；合法引用与库内论文兜底仍入选。"""
    _seed_paper("p1", "Paper One")
    rows = [
        ("r1", 1, "A Paper", "", "10.1/X"),
        ("r2", 2, "B Paper", "", "10.1/x"),          # DOI 重复（大小写归一后同键）
        ("r3", 3, "！！！", "", ""),                  # title_norm 为空 → 键 t: → 跳过
        ("r4", 4, "C Paper", "2401.00001", ""),       # arxiv 键
        ("r5", 5, "C Paper", "2401.00001", ""),       # arxiv 重复
    ]
    with db.tx() as c:
        for rid, idx, title, ax, doi in rows:
            c.execute('INSERT OR REPLACE INTO "references"(id,paper_id,idx,title,arxiv_id,'
                      "doi,authors,year,venue,title_norm) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (rid, "p1", idx, title, ax, doi, "A Author", 2024, "V",
                       title.lower()))
    wl = cp.build_reference_whitelist(["p1"])
    titles = [e["title"] for e in wl]
    assert titles == ["A Paper", "C Paper", "Paper One"], "重复与空键被跳过，库内论文兜底入选"
    assert [e["ref_id"] for e in wl] == [1, 2, 3]


# ---------- _retry_citation_boost ----------

def test_retry_citation_boost_no_targets_returns_empty_without_llm(monkeypatch):
    """没有可补引的目标节（无 Intro/Related Work 或均为待补/LLM 不可用占位）→ 直接 []。"""
    monkeypatch.setattr(cp.llm, "chat",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应呼 LLM")))
    drafted = [
        {"title": "Method", "content": "Method text", "cited_refs": []},
        {"title": "Introduction", "content": "待补：证据不足", "cited_refs": []},
        {"title": "Related Work", "content": "（LLM 不可用，正文待生成；证据已就绪）",
         "cited_refs": []},
    ]
    assert cp._retry_citation_boost("idea", WL, drafted, "[R1] Fake Ref 1") == []


def test_retry_citation_boost_llm_exception_and_empty_text_guardrails(monkeypatch):
    """补引 LLM 抛异常 → refs_boost_failed；返回空白文本 → refs_boost_empty。"""
    drafted = [{"title": "Introduction", "content": "Intro text", "cited_refs": []}]
    monkeypatch.setattr(cp.llm, "chat",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("llm down")))
    assert cp._retry_citation_boost("idea", WL, drafted, "[R1] Fake Ref 1") == \
        ["refs_boost_failed"]
    monkeypatch.setattr(cp.llm, "chat", lambda *a, **k: {"text": "   "})
    assert cp._retry_citation_boost("idea", WL, drafted, "[R1] Fake Ref 1") == \
        ["refs_boost_empty"]
    assert drafted[0]["content"] == "Intro text", "失败/空结果不得改正文"


def test_retry_citation_boost_parses_formatted_lines_and_sanitizes(monkeypatch):
    """按 'Section: 补充句' 解析回填；编造 [R99]/[E9] 经后验剔除并记 guardrails。"""
    drafted = [
        {"title": "Introduction", "content": "Intro text.", "cited_refs": []},
        {"title": "Related Work", "content": "RW text.", "cited_refs": [2]},
    ]
    reply = ("Introduction: Added intro citation [R1] and fake [R99].\n"
             "Related Work: Added related citation [R2] plus [E9].")
    monkeypatch.setattr(cp.llm, "chat", lambda *a, **k: {"text": reply})
    g = cp._retry_citation_boost("idea", WL, drafted, "[R1] Fake Ref 1\n[R2] Fake Ref 2")
    intro, rw = drafted
    assert "Added intro citation [R1]" in intro["content"]
    assert "R99" not in intro["content"] and "白名单外" in intro["content"]
    assert intro["cited_refs"] == [1]
    assert "Added related citation [R2]" in rw["content"]
    assert "E9" not in rw["content"] and "超出证据包" in rw["content"]
    assert rw["cited_refs"] == [2], "已有引用保留且新增去重"
    assert "invalid_ref_R99_removed" in g and "invalid_evidence_E9_removed" in g


# ---------- writing_framework ----------

def test_writing_framework_empty_whitelist_returns_error(fresh_db, monkeypatch):
    """选文无任何真实参考文献（库空）→ 返回 whitelist_empty 错误，不调用检索/LLM。"""
    monkeypatch.setattr(cp, "hybrid_search",
                        lambda *a, **k: pytest.fail("白名单为空不应检索"))
    monkeypatch.setattr(cp.llm, "available",
                        lambda: pytest.fail("白名单为空不应询问 LLM"))
    out = cp.writing_framework("idea", ["p_missing"])
    assert out == {"error": "whitelist_empty:选中论文无可用的真实参考文献（先完成解析）"}


def test_writing_framework_progress_llm_off_and_unused_overflow_note(
        fresh_db, monkeypatch):
    """progress 每节回调；LLM 不可用产出占位并继续；未引用 >20 条时导出 MD 带省略提示。"""
    _seed_paper("p_rich", "Rich Paper", refs=12)
    _seed_paper("p_rich2", "Rich Paper Two", refs=12)
    monkeypatch.setattr(cp, "hybrid_search",
                        lambda paper_ids, q, top_k=5: {"hits": HITS})
    monkeypatch.setattr(cp.llm, "available", lambda: False)
    progress_calls = []
    out = cp.writing_framework("idea", ["p_rich", "p_rich2"], sections=["Method"],
                               progress=progress_calls.append)
    assert progress_calls == ["Method"], "每节开写前必须回传 progress"
    method = out["sections"][0]
    assert method["content"] == "（LLM 不可用，正文待生成；证据已就绪）"
    assert method["evidence_count"] == 3 and method["cited_refs"] == []
    unused_n = out["references"]["unused_count"]
    assert unused_n == 26, "24 条 references + 2 篇库内论文兜底 = 26 条未引用"
    assert f"（另有 {unused_n - 20} 条未引用白名单条目未展示）" in out["content_md"]
    assert "refs_underused:0" in out["guardrails"]


# ---------- writing_plan ----------

def test_writing_plan_llm_parses_perspectives_and_filters_questions(monkeypatch):
    """LLM 计划：空视角过滤取前 3；章节问题按给定章节映射（空问题/未知章节忽略）。"""
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    seen = {}

    def fake_json(msgs, cls, **kw):
        seen["kw"] = kw
        return {"perspectives": ["观点1", "", "观点2", "观点3", "观点4"],
                "sections": [
                    {"title": "Introduction", "questions": ["q1", "q2"]},
                    {"title": "Method", "questions": []},
                    {"title": "Conclusion", "questions": ["q3"]},
                    {"title": "Bogus", "questions": ["ignored"]},
                ]}

    monkeypatch.setattr(cp.llm, "chat_json_validated", fake_json)
    queries = []

    def fake_search(paper_ids, q, top_k=3):
        queries.append((paper_ids, q, top_k))
        return {"hits": [{"chunk_id": f"c-{q}", "text": "ev", "page": 0,
                          "paper_id": "p1"}]}

    monkeypatch.setattr(cp, "hybrid_search", fake_search)
    out = cp.writing_plan("idea", ["p1"],
                          sections=["Introduction", "Method", "Conclusion"])
    assert out["perspectives"] == ["观点1", "观点2", "观点3"]
    secs = out["sections"]
    assert [s["title"] for s in secs] == ["Introduction", "Method", "Conclusion"]
    assert [s["questions"] for s in secs] == [["q1", "q2"], [], ["q3"]]
    assert [s["evidence_count"] for s in secs] == [2, 1, 1], "空问题节回退 idea+title 查询"
    assert "Method" in " ".join(q for _, q, _ in queries)
    assert out["guardrails"] == []
    assert seen["kw"]["module"] == "copilot_plan"


def test_writing_plan_llm_empty_questions_falls_back_to_rule(monkeypatch):
    """LLM 返回但无任何可用问题 → 计划清空并回退规则计划（plan_rule_fallback）。"""
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    monkeypatch.setattr(cp.llm, "chat_json_validated",
                        lambda *a, **k: {"perspectives": ["视角"],
                                         "sections": [{"title": "Other",
                                                       "questions": ["q"]}]})
    monkeypatch.setattr(cp, "hybrid_search", lambda *a, **k: {"hits": []})
    out = cp.writing_plan("idea", ["p1"], sections=["Introduction"])
    assert out["perspectives"] == ["视角"]
    assert out["sections"][0]["title"] == "Introduction"
    assert out["sections"][0]["questions"] == ["idea Introduction"]
    assert "plan_rule_fallback" in out["guardrails"]


def test_writing_plan_llm_exception_records_failed_and_falls_back(monkeypatch):
    """LLM 计划调用抛异常 → plan_llm_failed + 规则回退，不向上抛。"""
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    monkeypatch.setattr(cp.llm, "chat_json_validated",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("plan down")))
    monkeypatch.setattr(cp, "hybrid_search", lambda *a, **k: {"hits": []})
    out = cp.writing_plan("idea", ["p1"], sections=["Method"])
    assert "plan_llm_failed" in out["guardrails"]
    assert "plan_rule_fallback" in out["guardrails"]
    assert out["sections"][0]["questions"] == ["idea Method"]
    assert out["perspectives"] == []


# ---------- _check_section ----------

def test_check_section_skips_blank_claim_parses_quotes_and_flags_empty_quote(monkeypatch):
    """空 text 论断跳过；quotes 键经数字提取写入 support.quote（无数字/空值忽略）；
    无引文的 claim 标 quote_status=unverified 并计 quote_unverified。"""
    eid_map = {
        1: {"text": "quote one evidence", "page": 0, "section_path": "Model",
            "chunk_id": "c1"},
        2: {"text": "second evidence", "page": 1, "section_path": "Method",
            "chunk_id": "c2"},
    }
    data = {"claims": [
        {"text": "   ", "evidence_ids": [1], "quotes": {"E1": "ignored"},
         "support": "yes"},
        {"text": "First claim sentence", "evidence_ids": [1],
         "quotes": {"E1": "quote one evidence", "badkey": "no digits",
                    "E2": "   "},
         "support": "yes"},
        {"text": "Second claim sentence", "evidence_ids": [2], "quotes": {},
         "quote": "", "support": "yes"},
    ]}
    monkeypatch.setattr(cp.llm, "chat_json_validated", lambda *a, **k: data)
    claims, guardrails = cp._check_section(
        "First claim sentence [E1]. Second claim sentence [E2].", "ctx", eid_map,
        idea="idea", section_title="Method")
    assert len(claims) == 2, "空白论断被跳过"
    first, second = claims
    assert first["status"] == "supported"
    assert first["support"][0]["quote"] == "quote one evidence"
    assert first.get("quote_status") != "unverified"
    assert second["status"] == "supported"
    assert second["support"][0]["quote"] == ""
    assert second["quote_status"] == "unverified", "空引文走 unverified 分支"
    assert "quote_unverified:1" in guardrails


# ---------- _rewrite_batch ----------

def _rewrite_fixture():
    text = ("The base model has 110M parameters [E1]. "
            "The moon is made of cheese [E1].")
    claims = [{"text": "The moon is made of cheese", "status": "unsupported",
               "support": [{"eid": "E1", "page": 0, "chunk_id": "c1",
                            "quote": "evidence"}]}]
    eid_map = {1: {"text": "The base model has 110M parameters.", "page": 0,
                   "section_path": "Method", "chunk_id": "c1"}}
    return text, claims, eid_map


def test_rewrite_batch_success_calls_progress_and_marks_supported(monkeypatch):
    """批量改写成功：progress 发「章节·改写」，改写句替换原句并通过本地复核。"""
    text, claims, eid_map = _rewrite_fixture()
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    monkeypatch.setattr(cp.llm, "chat",
                        lambda *a, **k: {"text": "The moon composition is not discussed [E1]."})
    progress = []
    new_text, out_claims, guardrails = cp._rewrite_batch(
        "idea", "Method", text, claims, WL, eid_map, progress=progress.append)
    assert progress == ["Method·改写"]
    assert "moon is made of cheese" not in new_text
    assert "not discussed [E1]" in new_text
    assert out_claims[0]["status"] == "supported"
    assert out_claims[0]["semantic_status"] == "unchecked"
    assert guardrails == []


def test_rewrite_batch_llm_exception_keeps_original_with_guardrail(monkeypatch):
    """批量改写 LLM 抛异常：原句保留、status 不变，记 rewrite_failed。"""
    text, claims, eid_map = _rewrite_fixture()
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    monkeypatch.setattr(cp.llm, "chat",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rewrite down")))
    new_text, out_claims, guardrails = cp._rewrite_batch(
        "idea", "Method", text, claims, WL, eid_map)
    assert new_text == text
    assert out_claims == claims and out_claims[0]["status"] == "unsupported"
    assert guardrails == ["rewrite_failed"]


def test_rewrite_batch_shape_mismatch_keeps_original_with_guardrail(monkeypatch):
    """改写输出行数与未支持句数不一致 → 不替换，记 rewrite_shape_mismatch。"""
    text, claims, eid_map = _rewrite_fixture()
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    monkeypatch.setattr(cp.llm, "chat",
                        lambda *a, **k: {"text": "Line one [E1].\nLine two [E1]."})
    new_text, out_claims, guardrails = cp._rewrite_batch(
        "idea", "Method", text, claims, WL, eid_map)
    assert new_text == text
    assert out_claims[0]["status"] == "unsupported"
    assert guardrails == ["rewrite_shape_mismatch"]


# ---------- draft_verified_sections ----------

def test_draft_verified_sections_empty_whitelist_returns_error():
    """白名单为空（无真实参考文献）→ 直接返回 whitelist_empty 错误。"""
    out = cp.draft_verified_sections("idea", ["p1"],
                                     [{"title": "Method", "evidence": []}],
                                     whitelist=[])
    assert out == {"error": "whitelist_empty:选中论文无可用的真实参考文献（先完成解析）"}


def test_draft_verified_sections_no_evidence_and_llm_off_notify_on_section(
        monkeypatch):
    """证据不足节 → no_evidence 占位并回调 on_section；证据充足但 LLM 不可用 →
    llm_off 占位并回调 on_section（两分支均 continue 不调 LLM）。"""
    monkeypatch.setattr(cp.llm, "available", lambda: False)
    calls_no_ev = []
    out1 = cp.draft_verified_sections(
        "idea", ["p1"], [{"title": "Introduction", "questions": ["q"], "evidence": []}],
        whitelist=WL, on_section=calls_no_ev.append)
    intro = out1["sections"][0]
    assert intro["status"] == "no_evidence"
    assert intro["content"].startswith("待补：证据不足")
    assert len(calls_no_ev) == 1
    part1 = calls_no_ev[0]
    assert part1["sections"][0]["status"] == "no_evidence"
    assert part1["claims_by_section"] == {} and part1["coverage"] == {}
    assert part1["guardrails"] == []

    calls_off = []
    out2 = cp.draft_verified_sections(
        "idea", ["p1"], [{"title": "Method", "questions": ["q"], "evidence": HITS}],
        whitelist=WL, on_section=calls_off.append)
    method = out2["sections"][0]
    assert method["status"] == "llm_off"
    assert "LLM 不可用" in method["content"]
    assert len(calls_off) == 1
    part2 = calls_off[0]
    assert part2["sections"][0]["status"] == "llm_off"
    assert part2["claims_by_section"] == {} and part2["coverage"] == {}
    assert part2["guardrails"] == []
    assert out2["sections"][-1]["title"] == "References"
