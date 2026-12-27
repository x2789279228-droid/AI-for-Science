"""洞察 / 论断抽取补齐（A2b 任务 1）：citations / ideas / claims.extract。

只补基线未覆盖的分支：
- citations：_first_surname / _ref_row_fields / _ref_context / _lookup_ay / _scan_citation_refs /
  classify_citations（缓存命中、请求路径延迟、LLM 意图解析、prompt/落库失败、target 匹配）/
  reference_quality / _schedule_drain / _drain_loop / schedule_startup_drain。
  线程与定时器统一打桩（同步假 Thread/Timer），绝不留活线程。
- ideas：_idea_tokens 单字 CJK、_dedup_ideas 空词元、future_checks 进度 / 源失败切换 /
  LLM 判定异常规则兜底、_ext_year、_rule_overlap。
- claims.extract：canonical_number / extract_numbers / text_similarity 纯函数边界。

密闭：tmp_path 隔离库；LLM 全打桩；用到的 settings（semantic_judge）显式钉住。
"""
from __future__ import annotations

import contextlib
import json
import threading
import types
from typing import ClassVar

import pytest

from app import cache, db
from app.agents.insights import citations, common, ideas
from app.config import settings
from app.llm import client as llm
from app.rag.claims.extract import canonical_number, extract_numbers, text_similarity


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    """citations 全局状态隔离 + settings 字段显式钉住（默认 semantic_judge=False）。"""
    monkeypatch.setattr(settings, "semantic_judge", False)
    monkeypatch.setattr(citations, "_cite_cls_cache", None)
    monkeypatch.setattr(citations, "_drain_keys", set())
    monkeypatch.setattr(citations, "_last_pending", {})
    monkeypatch.setattr(llm, "available", lambda force=False: False)
    yield
    citations.REQUEST_PATH.set(False)
    citations._DRAINING.set(False)


@pytest.fixture()
def tail_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "insights_tail.db"))
    import app.db._runtime as rt
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


def _seed_paper(pid: str, *, title: str = "", arxiv_id: str = "") -> None:
    with db.tx() as c:
        c.execute(
            "INSERT OR REPLACE INTO papers(id,title,arxiv_id,file_path,file_hash,"
            "created_at,status) VALUES(?,?,?,?,?,?,?)",
            (pid, title or pid, arxiv_id, f"{pid}.pdf", f"h_{pid}", 1.0, "active"))


def _seed_ref(paper_id: str, idx: int, *, raw: str = "", title: str = "",
              arxiv_id: str = "", authors: str = "", year: int = 0) -> None:
    with db.tx() as c:
        c.execute(
            'INSERT OR REPLACE INTO "references"(id,paper_id,idx,raw,title,arxiv_id,'
            "authors,year) VALUES(?,?,?,?,?,?,?,?)",
            (f"r_{paper_id}_{idx}", paper_id, idx, raw, title, arxiv_id, authors, year))


# =====================================================================
# claims.extract：数值归一 / 抽取 / 相似度边界
# =====================================================================

def test_canonical_number_boundaries_and_equivalences():
    assert canonical_number("") == ""
    assert canonical_number(None) == ""
    assert canonical_number("abc") == "abc", "不可解析时原样返回"
    assert canonical_number("1.2.3") == "1.2.3"
    assert canonical_number("-0") == "0" and canonical_number("-0.0") == "0"
    assert canonical_number("1,000") == "1000"
    assert canonical_number("0.50") == "0.5"
    assert canonical_number("88.55%") == "0.8855"
    assert canonical_number("1k") == "1000"
    assert canonical_number("1.5m") == "1500000"
    assert canonical_number("2B") == "2000000000"
    assert canonical_number("1.5G") == "1500000000"
    assert canonical_number("110M") == "110000000"
    assert canonical_number(" 5.0 ") == "5"


def test_extract_numbers_sorts_dedups_and_normalizes():
    assert extract_numbers("") == []
    assert extract_numbers(None) == []
    assert extract_numbers("No numbers here.") == []
    out = extract_numbers("ＡＢＣ 1,000 与 88.55% 与 5.0 与 110 与 1,000")
    assert out == sorted(["1000", "0.8855", "5", "110"])
    assert out == ["0.8855", "1000", "110", "5"]
    assert extract_numbers("BLEU 得分为 5.0。") == ["5"], "小数尾零归一后等价"


def test_text_similarity_empty_identical_and_disjoint():
    assert text_similarity("", "") == 0.0
    assert text_similarity("abc", "") == 0.0
    assert text_similarity("", "abc") == 0.0
    assert text_similarity("abc", "abc") == 1.0
    assert text_similarity("abc", "xyz") == 0.0
    assert text_similarity("abcd", "abce") == pytest.approx(0.75)
    assert text_similarity("abcd", "abce") == text_similarity("abce", "abcd")


# =====================================================================
# citations：纯函数解析
# =====================================================================

def test_first_surname_empty_and_et_al_boundaries():
    assert citations._first_surname("", "") == ""
    assert citations._first_surname("et al.", "") == ""
    assert citations._first_surname("[KEY] et al.", "") == ""
    assert citations._first_surname("Alan Akbik, Duncan Blythe", "") == "akbik"
    assert citations._first_surname("Devlin, Jacob", "") == "devlin"
    assert citations._first_surname("", "[CITE] Smith and Jones 2019") == "smith"


def test_ref_row_fields_unpacks_json_and_bad_year_fallbacks():
    raw1 = "Some 2019 paper"
    assert citations._ref_row_fields(
        {"raw": raw1, "authors": "Doe", "year": "not-int"}) == (raw1, "Doe", 2019)
    assert citations._ref_row_fields(
        {"raw": "{not json", "authors": "", "year": 0}) == ("{not json", "", 0)
    blob = json.dumps({"raw": "Devlin et al., 2019", "authors": "Devlin, Jacob",
                       "year": "2019"})
    assert citations._ref_row_fields(
        {"raw": blob, "authors": "", "year": 0}) == (
            "Devlin et al., 2019", "Devlin, Jacob", 2019)
    blob_bad_year = json.dumps({"raw": "no year", "authors": "X Y", "year": "bad"})
    assert citations._ref_row_fields(
        {"raw": blob_bad_year, "authors": "", "year": 2021}) == ("no year", "X Y", 2021)
    # 非 dict JSON → 不解包，year 回退 raw 里的年份
    assert citations._ref_row_fields(
        {"raw": "[1,2] 2018", "authors": "", "year": 0}) == ("[1,2] 2018", "", 2018)


def test_ref_context_skips_nonpositive_idx_and_lookup_ay_boundaries():
    rows = [
        {"idx": 0, "raw": "[ZERO] foo", "authors": "Zero", "year": 2020},
        {"idx": -1, "raw": "[NEG] foo", "authors": "Neg", "year": 2020},
        {"idx": 2, "raw": "[DGM06] Brown et al. 2020", "authors": "Brown, Tom",
         "year": 2020},
        {"idx": 1, "raw": "Peters et al. 2018a", "authors": "Peters, Matthew",
         "year": 2018},
        {"idx": 3, "raw": "Peters et al. 2018b", "authors": "Peters, Matthew",
         "year": 2018},
    ]
    ctx = citations._ref_context(rows)
    assert 0 not in ctx["by_idx"] and -1 not in ctx["by_idx"]
    assert ctx["by_idx"][1]["raw"] == "Peters et al. 2018a"
    assert ctx["keys"] == {"DGM06": 2}
    assert ctx["ay"][("peters", 2018)] == 1
    assert ctx["ay_suffix"][("peters", 2018, "b")] == 3
    assert citations._lookup_ay("Peters", 2018, "", ctx) == 1
    assert citations._lookup_ay("Peters", 2018, "b", ctx) == 3
    assert citations._lookup_ay("Peters", 2018, "z", ctx) == 1, "非法后缀回退基础 ay"
    assert citations._lookup_ay("", 2018, "", ctx) is None
    assert citations._lookup_ay("Peters", 0, "", ctx) is None
    assert citations._lookup_ay("Unknown", 2018, "", ctx) is None
    assert citations._resolve_ay_chunk("e.g., Peters et al., 2018b", ctx) == 3
    assert citations._resolve_ay_chunk("see also Brown and Smith, 2020", ctx) == 2
    assert citations._resolve_ay_chunk("Unknown et al., 2019", ctx) is None
    assert citations._resolve_ay_chunk("not a citation", ctx) is None


def test_scan_citation_refs_key_fallback_empty_chunks_and_narrative():
    ctx = {"by_idx": {}, "keys": {"KEY": 5, "RWC+19": 7},
           "ay": {("devlin", 2019): 1}, "ay_suffix": {("peters", 2018, "a"): 2}}
    refs = citations._scan_citation_refs(
        "[KEY] [key] [RWC+19] [12, 14] [unknown]", ctx)
    assert refs == [5, 5, 7, 12, 14], "键名大小写回退 + 分组数字"
    assert citations._scan_citation_refs("(Devlin et al., 2019; ; )", ctx) == [1]
    assert citations._scan_citation_refs("Devlin et al. (2019) proposed it.", ctx) == [1]
    assert citations._scan_citation_refs("(Peters et al., 2018a)", ctx) == [2]


# =====================================================================
# citations：classify_citations / reference_quality
# =====================================================================

def test_classify_citations_cache_hit_returns_cached_without_graph(monkeypatch):
    monkeypatch.setattr(citations, "_citation_graph",
                        lambda pids: (_ for _ in ()).throw(AssertionError("不得重建图")))
    key = ("p_cache",)
    cached = {"edges": [], "cached": True}
    citations._cite_cache().set(cache.rev_key("cite_cls", key), cached)
    assert citations.classify_citations(["p_cache"]) is cached


def test_classify_citations_end_to_end_targets_mentions_and_persists(tail_db, monkeypatch):
    _seed_paper("p_src", title="Source Paper")
    _seed_paper("p_target", title="Target arXiv Paper", arxiv_id="1706.03762")
    _seed_paper("p_bert", title="BERT: Pre-training")
    _seed_ref("p_src", 1, raw="[VAS17] Vaswani et al. 2017",
              title="Attention Is All You Need. arXiv:1706.03762",
              authors="Vaswani, Ashish", year=2017)
    _seed_ref("p_src", 2, raw="Devlin et al. 2019", title="BERT: Pre-training",
              authors="Devlin, Jacob", year=2019)
    _seed_ref("p_src", 3, raw="Vaswani preprint", title="Vaswani preprint",
              arxiv_id="1706.03762", authors="Vaswani, Ashish", year=2017)
    docir = {"blocks": [
        {"type": "figure", "text": "Figure [1] caption", "section_path": "2 Method"},
        {"type": "paragraph", "text": "。。We use the Transformer [1].",
         "section_path": "3 Method"},
        {"type": "heading", "text": "Devlin et al. (2019) proposed BERT.",
         "section_path": "1 Introduction"},
        {"type": "paragraph", "text": "Related methods build on prior work [3].",
         "section_path": "1 Introduction"},
    ]}
    monkeypatch.setattr(common, "_load_docir", lambda pid: docir if pid == "p_src" else {})
    graph = {"nodes": [], "edges": [
        {"source": "p_src", "target": "p_target"},
        {"source": "p_src", "target": "p_bert"}]}
    res = citations.classify_citations(["p_src"], graph=graph)
    assert res["mention_count"] >= 2
    enriched = res["enriched"]
    assert enriched["p_src|1"]["target"] == "p_target"
    assert enriched["p_src|2"]["target"] == "p_bert", "标题匹配回库内论文"
    assert enriched["p_src|3"]["target"] == "p_target", "reference.arxiv_id 直接命中"
    assert res["edge_weights"]["p_src|p_target"] == 1.4
    assert res["edge_weights"]["p_src|p_bert"] == 0.4
    assert res["class_stat"]["substantive"] >= 1 and res["class_stat"]["background"] >= 2
    edges = {f"{e['source']}|{e['target']}": e for e in res["edges"]}
    assert edges["p_src|p_target"]["weight"] == 1.4
    assert edges["p_src|p_target"]["examples"], "实质性引用给出悬停示例"
    assert res["guardrails"] == []

    rows = {r["idx"]: dict(r) for r in db.query(
        "SELECT idx, prompt_version, intent FROM citation_intents WHERE paper_id=?",
        ("p_src",))}
    assert rows[1]["intent"] == "uses" and rows[1]["prompt_version"] == "rule"
    assert rows[2]["intent"] == "background" and rows[2]["prompt_version"] == "rule"
    # 二次调用命中缓存（结果 object 同值）
    assert citations.classify_citations(["p_src"], graph=graph) == res


def test_classify_citations_prompt_unavailable_falls_back_to_rule(tail_db, monkeypatch):
    _seed_paper("p_src")
    _seed_ref("p_src", 1, raw="[1] ref", title="Ref", year=2020)
    docir = {"blocks": [{"type": "paragraph", "text": "We use it [1].",
                         "section_path": "3 Method"}]}
    monkeypatch.setattr(common, "_load_docir", lambda pid: docir)
    monkeypatch.setattr(settings, "semantic_judge", True)
    monkeypatch.setattr(citations, "_resolve",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("prompt missing")))
    res = citations.classify_citations(["p_src"], graph={"edges": []})
    assert "cite_llm_prompt_unavailable" in res["guardrails"]
    assert res["mention_count"] == 1
    assert res["intent_stat"]["uses"] == 1


def test_classify_citations_request_path_defers_to_drain_without_llm(
        tail_db, monkeypatch):
    _seed_paper("p_src")
    _seed_ref("p_src", 1, raw="[1] ref", title="Ref", year=2020)
    docir = {"blocks": [{"type": "paragraph", "text": "We use it [1].",
                         "section_path": "3 Method"}]}
    monkeypatch.setattr(common, "_load_docir", lambda pid: docir)
    monkeypatch.setattr(settings, "semantic_judge", True)
    monkeypatch.setattr(citations, "_resolve", lambda *a, **k: ("SYS", "pv1"))
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "chat_json_validated",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("请求路径不得同步调 LLM")))
    scheduled: list = []
    monkeypatch.setattr(citations, "_schedule_drain", lambda pids: scheduled.append(pids))
    token = citations.REQUEST_PATH.set(True)
    try:
        res = citations.classify_citations(["p_src"], graph={"edges": []})
    finally:
        citations.REQUEST_PATH.reset(token)
    assert "cite_llm_deferred" in res["guardrails"]
    assert scheduled == [["p_src"]]
    assert res["intent_stat"]["uses"] == 1


def test_classify_citations_llm_intent_parsing_and_invalid_idx(tail_db, monkeypatch):
    _seed_paper("p_src")
    _seed_ref("p_src", 1, raw="[1] ref", title="Ref", year=2020)
    _seed_ref("p_src", 2, raw="[2] ref", title="Ref2", year=2021)
    docir = {"blocks": [{"type": "paragraph", "text": "We compare [1, 2].",
                         "section_path": "3 Method"}]}
    monkeypatch.setattr(common, "_load_docir", lambda pid: docir)
    monkeypatch.setattr(settings, "semantic_judge", True)
    monkeypatch.setattr(citations, "_resolve", lambda *a, **k: ("SYS", "pv1"))
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    prompts: list[list[dict]] = []

    def fake_llm(msgs, schema, **kw):
        prompts.append(msgs)
        return {"intents": [
            {"idx": "bad", "intent": "uses"},
            {"idx": 0, "intent": "compares"},
            {"idx": 1, "intent": "bogus"},
            {"idx": 1, "intent": "critiques"},
        ]}

    monkeypatch.setattr(llm, "chat_json_validated", fake_llm)
    res = citations.classify_citations(["p_src"], graph={"edges": []})
    assert prompts and "<mentions>" in prompts[0][1]["content"]
    assert res["intent_stat"]["compares"] == 1
    assert res["intent_stat"]["critiques"] == 1
    rows = {r["idx"]: dict(r) for r in db.query(
        "SELECT idx, prompt_version, intent FROM citation_intents WHERE paper_id=?",
        ("p_src",))}
    assert rows[1]["intent"] == "compares" and rows[1]["prompt_version"] == "pv1"
    assert rows[2]["intent"] == "critiques" and rows[2]["prompt_version"] == "pv1"


def test_classify_citations_store_failure_guardrail(tail_db, monkeypatch):
    _seed_paper("p_src")
    _seed_ref("p_src", 1, raw="[1] ref", title="Ref", year=2020)
    docir = {"blocks": [{"type": "paragraph", "text": "We use it [1].",
                         "section_path": "3 Method"}]}
    monkeypatch.setattr(common, "_load_docir", lambda pid: docir)

    @contextlib.contextmanager
    def boom_tx():
        raise RuntimeError("db write fail")
        yield  # pragma: no cover

    monkeypatch.setattr(citations, "db",
                        types.SimpleNamespace(query=db.query, now=db.now, tx=boom_tx))
    res = citations.classify_citations(["p_src"], graph={"edges": []})
    assert "cite_intent_store_failed" in res["guardrails"]
    assert res["mention_count"] == 1
    assert res["intent_stat"]["uses"] == 1


def test_reference_quality_skips_foreign_and_malformed_and_computes_coverage(
        monkeypatch):
    monkeypatch.setattr(citations, "classify_citations", lambda pids: {
        "enriched": {
            "other|1": {"target": "x", "mentions": [
                {"w": 1.0, "cls": "substantive", "intent": "uses", "sentence": "s"}]},
            "pQ|2": {"target": "p_t", "mentions": []},
            "pQ|1": {"target": "p_t", "mentions": [
                {"w": 0.4, "cls": "background", "intent": "background", "sentence": "s1"},
                {"w": 1.0, "cls": "substantive", "intent": "uses", "sentence": "s2"}]},
            "pQ|3": {"target": None, "mentions": [
                {"w": 0.1, "cls": "perfunctory", "intent": "perfunctory",
                 "sentence": "s3"}]},
        },
        "class_stat": {"substantive": 1, "background": 1, "perfunctory": 1},
        "mention_count": 4, "guardrails": ["g"]})
    ref_rows = [{"idx": "bad"}, {"idx": "1"}, {"idx": 2}, {"idx": 3}]
    monkeypatch.setattr(citations, "db", types.SimpleNamespace(
        query=lambda sql, params=(): ref_rows))
    out = citations.reference_quality("pQ")
    assert set(out["qualities"]) == {1, 3}, "他篇 / 无提及条目不进 qualities"
    q1 = out["qualities"][1]
    assert q1 == {"cls": "substantive", "intent": "uses", "weight": 1.4,
                  "mention_count": 2, "examples": ["s2", "s1"],
                  "target_in_library": True}
    assert out["qualities"][3] == {
        "cls": "perfunctory", "intent": "perfunctory", "weight": 0.1,
        "mention_count": 1, "examples": ["s3"], "target_in_library": False}
    assert out["covered_refs"] == 2 and out["total_refs"] == 4
    assert out["coverage"] == 0.5
    assert out["guardrails"] == ["g"] and out["mention_count"] == 4
    assert out["class_stat"]["substantive"] == 1


# =====================================================================
# citations：后台补判线程与启动定时器（全部打桩，无存活线程/定时器）
# =====================================================================

class _FakeThread:
    created: ClassVar[list[_FakeThread]] = []

    def __init__(self, *, target, args, daemon, name):
        self.target = target
        self.args = args
        self.daemon = daemon
        self.name = name
        self.started = False
        _FakeThread.created.append(self)

    def start(self):
        self.started = True


class _FakeTimer:
    created: ClassVar[list[_FakeTimer]] = []

    def __init__(self, delay, fn):
        self.delay = delay
        self.fn = fn
        self.daemon = False
        self.started = False
        _FakeTimer.created.append(self)

    def start(self):
        self.started = True


def test_schedule_drain_dedups_by_sorted_paper_key(monkeypatch):
    _FakeThread.created.clear()
    monkeypatch.setattr(citations, "threading", types.SimpleNamespace(Thread=_FakeThread))
    citations._schedule_drain(["pB", "pA"])
    key = ("pA", "pB")
    assert key in citations._drain_keys
    assert len(_FakeThread.created) == 1
    th = _FakeThread.created[0]
    assert th.target is citations._drain_loop
    assert th.args == (["pB", "pA"], key)
    assert th.daemon is True and th.name == "cite-intent-drain" and th.started is True
    citations._schedule_drain(["pA", "pB"])
    assert len(_FakeThread.created) == 1, "同一论文集合已有线程 → 不再起"


def test_drain_loop_rounds_waits_and_stops(monkeypatch):
    key = ("p1",)
    monkeypatch.setattr(citations, "_citation_graph", lambda pids: {"graph_marker": 1})
    monkeypatch.setattr(citations, "llm", types.SimpleNamespace(available=lambda: True))
    bumps: list[int] = []
    monkeypatch.setattr(citations, "cache",
                        types.SimpleNamespace(bump_revision=lambda: bumps.append(1)))
    slept: list[float] = []
    monkeypatch.setattr(citations, "time",
                        types.SimpleNamespace(sleep=lambda s: slept.append(s)))
    calls: list[tuple] = []
    pending_seq = iter([2, 1, 0])

    def fake_classify(pids, graph=None):
        assert citations._DRAINING.get() is True, "补判线程内标记为 True"
        calls.append((pids, graph))
        citations._last_pending[key] = next(pending_seq)

    monkeypatch.setattr(citations, "classify_citations", fake_classify)
    citations._drain_keys.add(key)
    citations._drain_loop(["p1"], key)
    assert calls == [(["p1"], {"graph_marker": 1})] * 3
    assert bumps == [1, 1, 1]
    assert slept == [2.0, 2.0]
    assert key not in citations._drain_keys
    assert citations._DRAINING.get() is False

    # 待判数不降（pending >= prev）→ 一轮后停，不再 sleep
    calls.clear()
    bumps.clear()
    slept.clear()
    stall = iter([3, 3])
    monkeypatch.setattr(citations, "classify_citations",
                        lambda pids, graph=None: (calls.append((pids, graph)),
                                                  citations._last_pending.__setitem__(
                                                      key, next(stall))))
    citations._drain_keys.add(key)
    citations._drain_loop(["p1"], key)
    assert len(calls) == 2 and slept == [2.0]
    assert key not in citations._drain_keys

    # LLM 不可用 → 不进循环
    calls.clear()
    monkeypatch.setattr(citations, "llm", types.SimpleNamespace(available=lambda: False))
    citations._drain_keys.add(key)
    citations._drain_loop(["p1"], key)
    assert calls == [] and key not in citations._drain_keys


def test_drain_loop_exception_logs_and_cleans_up(monkeypatch):
    key = ("p1",)
    monkeypatch.setattr(citations, "_citation_graph",
                        lambda pids: (_ for _ in ()).throw(RuntimeError("graph down")))
    monkeypatch.setattr(citations, "llm", types.SimpleNamespace(available=lambda: True))
    citations._drain_keys.add(key)
    citations._drain_loop(["p1"], key)   # 不得上抛
    assert key not in citations._drain_keys
    assert citations._DRAINING.get() is False


def test_schedule_startup_drain_schedules_ids_and_handles_errors(monkeypatch):
    _FakeTimer.created.clear()
    monkeypatch.setattr(citations, "threading", types.SimpleNamespace(Timer=_FakeTimer))
    scheduled: list = []
    monkeypatch.setattr(citations, "_schedule_drain", lambda ids: scheduled.append(ids))
    monkeypatch.setattr(citations, "llm", types.SimpleNamespace(available=lambda: True))
    monkeypatch.setattr(citations, "db", types.SimpleNamespace(
        query=lambda sql: [{"id": "p1"}, {"id": "p2"}]))
    citations.schedule_startup_drain(15.0)
    assert len(_FakeTimer.created) == 1
    timer = _FakeTimer.created[0]
    assert timer.delay == 15.0 and timer.daemon is True and timer.started is True
    timer.fn()   # 手动触发 _run（无真实后台定时器）
    assert scheduled == [["p1", "p2"]]

    # LLM 不可用 → 不查库、不调度
    scheduled.clear()
    monkeypatch.setattr(citations, "llm", types.SimpleNamespace(available=lambda: False))
    calls: list[str] = []
    monkeypatch.setattr(citations, "db", types.SimpleNamespace(
        query=lambda sql: calls.append(sql) or []))
    citations.schedule_startup_drain(0.0)
    _FakeTimer.created[-1].fn()
    assert calls == [] and scheduled == []

    # 启动期读取失败只记日志，不外抛
    monkeypatch.setattr(citations, "llm", types.SimpleNamespace(available=lambda: True))
    monkeypatch.setattr(citations, "db", types.SimpleNamespace(
        query=lambda sql: (_ for _ in ()).throw(RuntimeError("db locked"))))
    citations.schedule_startup_drain(0.0)
    _FakeTimer.created[-1].fn()
    assert scheduled == []


# =====================================================================
# ideas：词元 / 去重 / future_checks 外部证据链
# =====================================================================

def test_idea_sig_whitespace_punctuation_and_truncation():
    assert ideas._idea_sig("  Sparse   Attention!  ") == "sparse attention"
    assert ideas._idea_sig("") == ""
    assert len(ideas._idea_sig("a" * 300)) == 120


def test_idea_tokens_single_cjk_char_and_english_tokens():
    assert ideas._idea_tokens("好") == {"好"}
    toks = ideas._idea_tokens("模型 好 ABC ab a")
    assert "模型" in toks and "好" in toks and "abc" in toks
    assert "ab" not in toks and "a" not in toks
    assert ideas._idea_tokens("") == set()


def test_dedup_ideas_skips_empty_tokens_and_merges_metadata():
    items = [
        {"idea_text": "12345", "source_paper": "p0"},
        {"idea_text": "sparse attention model", "source_paper": "p1"},
        {"idea_text": "sparse attention model design", "source_paper": "p2",
         "source_year": 2020},
        {"idea_text": "sparse attention model", "source_paper": "p3",
         "source_year": 2018},
    ]
    out = ideas._dedup_ideas(items)
    assert len(out) == 2, "空词元 idea 不与任何条目合并"
    empty, merged = out
    assert empty["source_paper"] == "p0" and empty["mention_papers"] == ["p0"]
    assert merged["source_paper"] == "p1"
    assert merged["mention_papers"] == ["p1", "p2", "p3"]
    assert merged["source_year"] == 2018, "合并取较早年份"


def test_ext_year_parsing_and_rule_overlap_boundaries():
    assert ideas._ext_year({"year": 2021}) == 2021
    assert ideas._ext_year({"year": "2021"}) == 2021
    assert ideas._ext_year({"year": "published 2020"}) == 2020
    assert ideas._ext_year({"year": "n.d."}) == 0
    assert ideas._ext_year({"year": None}) == 0
    assert ideas._ext_year({}) == 0

    assert ideas._rule_overlap("the and of", [{"title": "sparse attention"}]) == 0.0
    assert ideas._rule_overlap(
        "sparse attention",
        [{"title": "the of", "abstract": ""},
         {"title": "Sparse Attention", "abstract": ""}]) == 1.0
    assert ideas._rule_overlap("sparse attention", [{"title": "the of"}]) == 0.0
    assert ideas._rule_overlap("sparse attention", []) == 0.0


def test_future_checks_progress_provider_fallbacks_and_rule_verdict(monkeypatch):
    from app.rag import discovery

    seed_ideas = [
        {"idea_text": "sparse attention for long documents", "source_paper": "p1",
         "source_year": 2020, "anchor": {}},
        {"idea_text": "quantum baking recipes", "source_paper": "p2",
         "source_year": None, "anchor": {}},
    ]
    monkeypatch.setattr(ideas, "_extract_future_ideas",
                        lambda pids: [dict(x) for x in seed_ideas])
    queried: list[tuple[str, str]] = []

    def s2_fail(query, k):
        queried.append(("s2", query))
        raise RuntimeError("s2 down")

    monkeypatch.setattr(discovery, "_s2_provider", s2_fail)
    monkeypatch.setattr(discovery, "_openalex_provider", None)

    def arxiv_ok(query, k):
        queried.append(("arxiv", query))
        if "sparse" in query:
            return {"ok": True, "entries": [
                {"title": "", "year": 2021},
                {"title": "Sparse Attention for Long Documents", "year": 2021,
                 "abstract": "Sparse attention improves long document modeling.",
                 "citation_count": 12},
                {"title": "Sparse Attention for Long Documents", "year": 2022},
                {"title": "Older Paper", "year": 2019},
            ]}
        return {"ok": True, "entries": [
            {"title": "Yearless Work", "year": "n.d.", "abstract": ""}]}

    monkeypatch.setattr(discovery, "_arxiv_provider", arxiv_ok)
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "chat_json_validated",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("judge down")))
    progress: list[str] = []
    out = ideas.future_checks(["p1", "p2"], progress=progress.append)
    assert progress == ["extracted:2", "external:1/2", "external:2/2"]
    assert ("s2", "sparse attention for long documents") in queried
    assert ("arxiv", "quantum baking recipes") in queried

    first, second = out
    assert first["verdict"] == "partial" and first["confidence"] == 0.4
    assert first["verdict_source"] == "rule"
    assert "规则初判" in first["reason"]
    assert len(first["external"]) == 1
    ev = first["external"][0]
    assert ev["title"] == "Sparse Attention for Long Documents"
    assert ev["year"] == 2021 and ev["source"] == "arxiv"
    assert ev["verdict_source"] == "rule"
    assert "sparse attention" in first["idea_text"]

    assert second["verdict"] == "open_unverified" and second["external"] == []
    assert "未获取到外部进展证据" in second["reason"]
    assert second["verdict_source"] == ""
