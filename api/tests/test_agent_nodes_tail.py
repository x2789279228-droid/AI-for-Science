"""Agent 节点补尾（A2）：verifier / insights.future / runner / responder 的缺口分支。

只补基线（全量套件）未覆盖或临界的分支，每个用例断言具体行为，LLM 全部打桩。
本文件所有用例用到的 settings 字段由 autouse fixture 显式钉住；写库用例走 tmp_path 隔离库。
"""
from __future__ import annotations

import json
import queue as queue_mod
import threading
import types

import pytest

from app import threads_store
from app.agents import runner
from app.agents.insights import future as insights_future
from app.agents.nodes import responder
from app.agents.nodes.responder import responder_node
from app.agents.nodes.verifier import _aspect_coverage, _aspect_judge, verifier_node
from app.config import settings
from app.llm import client as llm


@pytest.fixture(autouse=True)
def _pin_settings(monkeypatch):
    """本文件用到的 settings 字段显式钉住（不依赖本机 .env / 全局默认）。"""
    for name, val in {
        "verification_manifest": False,
        "claims_graph": False,
        "answer_conflict_detect": False,
        "memory_conflict_detect": False,
        "semantic_judge": False,
        "quote_local_align_v2": True,
        "aspect_judge": True,
        "llm_qa_thinking": True,
        "llm_temperature": 0.2,
    }.items():
        monkeypatch.setattr(settings, name, val)
    monkeypatch.setattr(llm, "available", lambda force=False: False)
    yield


@pytest.fixture()
def agent_db(tmp_path, monkeypatch):
    """tmp_path 隔离库（进程内其余测试/连接不受影响）。"""
    from app import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "agent_tail.db"))
    import app.db._runtime as rt
    from app import trace_store
    monkeypatch.setattr(rt, "_local", threading.local())
    monkeypatch.setattr(threads_store, "_inited", False, raising=False)
    monkeypatch.setattr(trace_store, "_inited", False, raising=False)
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


@pytest.fixture(autouse=True)
def _reset_run_contexts():
    """run_stream/resume_stream 会写 ContextVar（模式/归属/记忆轮次）——用例后复位，防跨用例泄漏。"""
    yield
    from app import db
    from app.agents import tools as agent_tools
    from app.memory import extract as mem_extract
    db.qa_doc_mode.set("")
    db.qa_run_tag.set("")
    mem_extract.question_ctx.set("")
    mem_extract.turn_ctx.set(("", 0, ""))
    agent_tools.set_doc_mode("paper")


def _plan(*aspects: str) -> dict:
    return {"mode": "multi",
            "steps": [{"paper_id": "p1", "aspect": a, "query": a, "step_id": f"s{i}"}
                      for i, a in enumerate(aspects, 1)]}


def _hit(*, chunk: str = "c1", aspect: str = "a", aspects: list[str] | None = None,
         text: str = "The model was trained on 8 GPUs.", paper: str = "p1",
         page: int = 0, section: str = "3 Model") -> dict:
    return {"text": text, "page": page, "section_path": section, "chunk_id": chunk,
            "paper_id": paper, "score": 1.0, "aspect": aspect,
            "aspects": aspects if aspects is not None else [aspect]}


# =====================================================================
# verifier：可答性 judge 与分级判定
# =====================================================================

# 场景：_aspect_coverage 有 judge verdicts 与仅有标签两种状态；预期：优先 answerable 键、否则并集 aspects/aspect，无 plan aspects 返回空对。
def test_aspect_coverage_prefers_judge_verdicts_and_unions_tags():
    state = {"plan": _plan("a", "b", "c"),
             "aspect_verdicts": {"answerable": {"a": ["E1"], "b": [], "": ["E2"]},
                                 "unanswerable": ["c"]}}
    aspects, missing = _aspect_coverage(state)
    assert aspects == ["a", "b", "c"] and missing == ["c"]
    # 无 verdicts → 证据块 aspects|aspect 并集（同块多面不丢面）
    tagged = {"plan": _plan("a", "b", "c"),
              "evidence": [_hit(aspects=["a", "b"], aspect="a"), _hit(aspect="c")]}
    aspects2, missing2 = _aspect_coverage(tagged)
    assert aspects2 == ["a", "b", "c"] and missing2 == []
    # 无 plan aspects → 空对
    assert _aspect_coverage({"plan": {"steps": [{"aspect": ""}]}}) == ([], [])


# 场景：规则判缺但 LLM judge 判定两面可答且带旧 verdicts；预期：重算写回新 verdicts 与 aspect_judge_applied，输出 pass 事件。
def test_verifier_node_applies_judge_clears_stale_verdicts_and_passes(monkeypatch):
    import queue as queue_mod

    monkeypatch.setattr(llm, "available", lambda force=False: True)
    chat_prompts: list[str] = []

    def fake_chat(msgs, **kw):
        chat_prompts.append(msgs[-1]["content"])
        return {"text": json.dumps({"answerable": {"a": ["E1"], "b": ["E1"]},
                                    "unanswerable": []})}

    monkeypatch.setattr(llm, "chat", fake_chat)
    q: queue_mod.Queue = queue_mod.Queue()
    config = {"configurable": {"queue": q}}
    state = {"question": "q", "agent": "reader", "plan": _plan("a", "b"),
             "evidence": [_hit(aspects=["a"], aspect="a")],
             # 上一轮旧 judge 结果（与新证据不符）：节点必须重算覆盖
             "aspect_verdicts": {"answerable": {"a": ["E1"]}, "unanswerable": ["b"]}}
    out = verifier_node(state, config)
    assert len(chat_prompts) == 1 and "检索面" in chat_prompts[0]
    assert out["aspect_verdicts"] == {"answerable": {"a": ["E1"], "b": ["E1"]},
                                      "unanswerable": []}
    assert out["guardrails"] == ["aspect_judge_applied"], "judge 把缺面补上 → 显式护栏"
    assert out["trace"][0]["payload"] == {"sufficient": True}
    assert "通过" in out["trace"][0]["summary"]
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert [k for k, _ in events] == ["trace", "verifier"]
    assert events[1][1] == {"verdict": "pass", "missing": [], "evidence_count": 1,
                            "action": "respond"}


# 场景：三面证据 judge 后仅一面可答；预期：verdict=partial、记录 guardrail/pending_failure/failures 并发 trace/verifier/failure 事件。
def test_verifier_node_partial_with_judge_guardrail_and_failure_events(monkeypatch):
    import queue as queue_mod

    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: {
        "text": json.dumps({"answerable": {"a": []}, "unanswerable": ["b", "c"]})})
    q: queue_mod.Queue = queue_mod.Queue()
    config = {"configurable": {"queue": q}}
    state = {"question": "q", "agent": "reader", "plan": _plan("a", "b", "c"),
             "evidence": [_hit(aspects=["a", "b"], aspect="a")]}
    out = verifier_node(state, config)
    assert out["aspect_verdicts"] == {"answerable": {"a": []},
                                      "unanswerable": ["b", "c"]}
    assert out["guardrails"] == ["aspect_judge_applied"]
    assert out["pending_failure"] == {"kind": "insufficient_evidence",
                                      "missing": ["b", "c"], "node": "verifier"}
    assert out["failures"][0]["node"] == "verifier"
    assert "partial:missing:b,c" in out["failures"][0]["detail"]
    card = out["trace"][0]
    assert card["payload"]["sufficient"] is False
    assert card["payload"]["verdict"] == "partial"
    assert card["payload"]["missing"] == ["b", "c"]
    assert "部分覆盖" in card["summary"] and "1/3" in card["summary"] and "缺 2 面" in card["summary"]
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert [k for k, _ in events] == ["trace", "verifier", "failure"]
    assert events[1][1]["verdict"] == "partial" and events[1][1]["action"] == "recover"
    assert events[2][1]["kind"] == "retrieval_miss"
    assert events[2][1]["missing"] == ["b", "c"]


# 场景：aspect_judge 关且无证据（及 graph agent 无 chunk 证据）；预期：不调 LLM、verdict=insufficient、verdicts 写回 None、graph 直接 pass。
def test_verifier_node_insufficient_without_judge_when_switch_off(monkeypatch):
    monkeypatch.setattr(settings, "aspect_judge", False)

    def no_chat(*a, **k):
        raise AssertionError("aspect_judge 关闭时不得调用 LLM judge")

    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "chat", no_chat)
    out = verifier_node({"question": "q", "plan": _plan("a", "b"), "evidence": []})
    assert out["aspect_verdicts"] is None, "恒写回（含 None）清掉上一轮残留 judge 结果"
    card = out["trace"][0]
    assert card["payload"]["sufficient"] is False
    assert card["payload"]["verdict"] == "insufficient"
    assert card["payload"]["missing"] == ["a", "b"]
    assert "不足" in card["summary"]
    assert out["pending_failure"]["missing"] == ["a", "b"]
    # Graph Agent 走元数据证据，不以 chunk 覆盖论充分
    out_g = verifier_node({"question": "q", "agent": "graph", "evidence": []})
    assert out_g["trace"][0]["payload"] == {"sufficient": True}


# 场景：LLM 不可用/无 plan 无边/chat 抛错/JSON 非法或面不一一对应；预期：_aspect_judge 均返回 None，合法输出规整空白并排序 unanswerable。
def test_aspect_judge_returns_none_on_unavailable_and_malformed_outputs(monkeypatch):
    base = {"question": "q", "plan": _plan("a", "b"), "evidence": [_hit()]}
    # LLM 不可用 → 不调用 chat
    monkeypatch.setattr(llm, "available", lambda force=False: False)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("不可用时不得调用 chat")))
    assert _aspect_judge(base) is None
    # 没有 plan aspects / 没有 evidence → 早退 None
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    assert _aspect_judge({"question": "q", "evidence": [_hit()]}) is None
    assert _aspect_judge({"question": "q", "plan": _plan("a")}) is None

    # chat 抛异常 → None
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("endpoint down")))
    assert _aspect_judge(base) is None
    # 非 JSON / 非 dict / 结构不符 / 面不一一对应 → None
    for payload in ("not json", "[1,2]",
                    json.dumps({"answerable": [], "unanswerable": []}),
                    json.dumps({"answerable": {}, "unanswerable": "a"}),
                    json.dumps({"answerable": {"a": []}, "unanswerable": []})):
        monkeypatch.setattr(llm, "chat", lambda msgs, _p=payload, **kw: {"text": _p})
        assert _aspect_judge(base) is None, payload
    # 面重叠也算不一一对应
    overlap = json.dumps({"answerable": {"a": ["E1"], "b": ["E1"]},
                          "unanswerable": ["b"]})
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: {"text": overlap})
    assert _aspect_judge(base) is None
    # 合法输出：字符串两端空白被规整后入键
    good = json.dumps({"answerable": {"a": ["E1"]}, "unanswerable": [" b "]})
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: {"text": good})
    out = _aspect_judge(base)
    assert out == {"answerable": {"a": ["E1"]}, "unanswerable": ["b"]}


# =====================================================================
# insights.future：尾章抽取 / Future Work 判定 / 社区综述边界
# =====================================================================

def _tail_docir_with_headings(*, n_after: int = 3, extra_heading: bool = True) -> dict:
    blocks = [
        {"type": "heading", "text": "4 Discussion"},
        {"type": "paragraph", "text": "Discussion paragraph."},
        {"type": "heading", "text": "5 Conclusion"},
    ]
    blocks += [{"type": "paragraph", "text": f"tail para {i}"} for i in range(n_after)]
    if extra_heading:
        blocks += [{"type": "heading", "text": "References"},
                   {"type": "paragraph", "text": "References body."}]
    return {"blocks": blocks}


# 场景：无 heading 旧解析、heading 尾章截 8 块、附录编号标题与 References 后标题；预期：尾章块正确提取、上限 8、异常标题排除。
def test_tail_blocks_heading_paths_and_fallbacks():
    assert insights_future._split_sentences("") == []
    assert insights_future._split_sentences("   ") == []
    assert insights_future._plain_block_text("multi-\nline   text") == "multiline text"
    assert insights_future._tail_blocks({}) == []
    assert insights_future._tail_blocks({"blocks": []}) == []

    # 无 heading（旧解析）：退到 section_path 尾章段落，最多 8 块
    no_head = {"blocks": [
        {"type": "paragraph", "text": "intro", "section_path": "1 Introduction"},
        *[{"type": "paragraph", "text": f"wrap {i}", "section_path": "5 Conclusion"}
          for i in range(10)]]}
    fallback = insights_future._tail_blocks(no_head)
    assert len(fallback) == 8 and all("Conclusion" in b["section_path"] for b in fallback)

    # heading 路径：取最后一个尾章标题后的连续段落，遇到下一个 heading 停止
    tail = insights_future._tail_blocks(_tail_docir_with_headings(n_after=2))
    assert [b["text"] for b in tail] == ["tail para 0", "tail para 1"]

    # 尾章段落超过 8 块 → 截到 8 块
    many = insights_future._tail_blocks(
        _tail_docir_with_headings(n_after=9, extra_heading=False))
    assert len(many) == 8 and many[-1]["text"] == "tail para 7"

    # 附录编号标题（A.5 Discussion and Analysis）不算尾章标题
    appendix = {"blocks": [
        {"type": "heading", "text": "A.5 Discussion and Analysis"},
        {"type": "paragraph", "text": "appendix body"}]}
    assert insights_future._tail_blocks(appendix) == []

    # References / Backmatter 之后的标题不再算尾章（边界之前没有尾章标题 → 空）
    after_back = {"blocks": [
        {"type": "heading", "text": "References"},
        {"type": "heading", "text": "6 Conclusion"},
        {"type": "paragraph", "text": "late conclusion."}]}
    assert insights_future._tail_blocks(after_back) == []


# 场景：短句/引用条目/arXiv 引文/纯数字/无关句/附录指路与中英 future 句；预期：噪声全 False、明确 future 中英句 True。
def test_is_actionable_future_sentence_rejects_noise_and_accepts_future_claims():
    assert insights_future._is_actionable_future_sentence("Too short.") is False
    assert insights_future._is_actionable_future_sentence(
        "[12] In future work we will explore sparse attention models.") is False
    assert insights_future._is_actionable_future_sentence(
        "See arXiv preprint arXiv:1706.03762 for details about future work.") is False
    assert insights_future._is_actionable_future_sentence(
        "1234567890 1234567890 1234567890 ----- future work") is False
    assert insights_future._is_actionable_future_sentence(
        "The model was trained on eight GPUs for several days.") is False
    assert insights_future._is_actionable_future_sentence(
        "For more formal analysis, please refer to the appendix for future work.") is False
    assert insights_future._is_actionable_future_sentence(
        "Our future work will study sparse attention for long documents.") is True
    assert insights_future._is_actionable_future_sentence(
        "未来工作将围绕稀疏注意力机制在长文档场景下的应用展开探索。") is True


# 场景：重复句+无候选论文，LLM 抛错/空/有效 ideas；预期：去重、锚点页码+bbox 正确、失败与空回退原句、有效时用概括。
def test_extract_future_ideas_dedup_anchors_and_llm_fallback(agent_db, monkeypatch):
    from app import db
    with db.tx() as c:
        c.executemany(
            "INSERT INTO papers(id,title,arxiv_id,file_path,file_hash,page_count,docir_path,"
            "version,supersedes,created_at,meta_json,doc_type,status,abstract,pub_year) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [("p_fail", "Fail Paper", "1706.03762v1", "f.pdf", "h1", 3, "", "", "", 1.0,
              "{}", "paper", "active", "", 2017),
             ("p_empty", "Empty Paper", "", "e.pdf", "h2", 1, "", "", "", 2.0,
              "{}", "paper", "active", "", None)])
    docir_map = {
        "p_fail": {"blocks": [
            {"type": "heading", "text": "5 Conclusion", "page": 0},
            {"type": "paragraph", "page": 2, "bbox": [1, 2, 3, 4],
             "text": "In future work we will explore sparse attention for long documents. "
                     "In future work we will explore sparse attention for long documents. "
                     "Short."},
        ]},
        "p_empty": {"blocks": [
            {"type": "heading", "text": "1 Introduction"},
            {"type": "paragraph", "text": "Nothing actionable here at all."}]},
    }
    monkeypatch.setattr(insights_future.common, "_load_docir", lambda pid: docir_map.get(pid, {}))
    monkeypatch.setattr(llm, "available", lambda force=False: False)

    ideas = insights_future._extract_future_ideas(["p_fail", "p_empty", "p_missing"])
    assert len(ideas) == 1, "重复 future 句去重；无候选论文跳过"
    idea = ideas[0]
    assert idea["idea_text"].startswith("In future work we will explore sparse attention")
    assert idea["source_paper"] == "p_fail" and idea["source_year"] == 2017
    assert idea["anchor"] == {"page": 3, "bbox": [1, 2, 3, 4],
                              "section_path": ""}
    assert insights_future._anchor_of(docir_map["p_fail"], "不存在的句子") == {
        "page": None, "bbox": [], "section_path": ""}

    # LLM 概括异常 → 告警后原句直用
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("extract down")))
    fallback = insights_future._extract_future_ideas(["p_fail"])
    assert [i["idea_text"] for i in fallback] == [idea["idea_text"]]

    # LLM 返回空 ideas → 仍回退原句；有 idea_text 时只用 LLM 概括
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: {"ideas": [
        {"idea_text": ""}, {}]})
    assert [i["idea_text"] for i in insights_future._extract_future_ideas(["p_fail"])] == [
        idea["idea_text"]]
    seen_user: list[str] = []

    def fake_json(msgs, schema, **kw):
        seen_user.append(msgs[1]["content"])
        return {"ideas": [{"idea_text": "LLM 概括的方向"},
                          {"idea_text": "第二个方向"}]}

    monkeypatch.setattr(llm, "chat_json_validated", fake_json)
    got = insights_future._extract_future_ideas(["p_fail"])
    assert [i["idea_text"] for i in got] == ["LLM 概括的方向", "第二个方向"]
    assert all(i["source_paper"] == "p_fail" and i["source_year"] == 2017 for i in got)
    assert got[0]["anchor"] == {"page": 3, "bbox": [1, 2, 3, 4], "section_path": ""}
    assert "<passages>" in seen_user[0]


# 场景：三条 idea 有/无后继，judge 正常/抛错/不可用；预期：状态/理由/证据与 cited_count 正确、失败保持 open 标原因、不可用不调判定。
def test_future_works_llm_judge_solved_partial_and_failure_fallback(monkeypatch):
    base_ideas = [
        {"idea_text": "idea zero", "source_paper": "src0", "source_year": 2020, "anchor": {}},
        {"idea_text": "idea one", "source_paper": "src1", "source_year": 2021, "anchor": {}},
        {"idea_text": "idea two", "source_paper": "src2", "source_year": 2022, "anchor": {}},
    ]
    monkeypatch.setattr(insights_future, "_extract_future_ideas", lambda pids: base_ideas)
    monkeypatch.setattr(insights_future, "_citation_graph", lambda pids: {"edges": [
        {"source": "f1", "target": "src0"}, {"source": "f2", "target": "src0"},
        {"source": "f1", "target": "src1"}]})
    monkeypatch.setattr(insights_future, "hybrid_search", lambda pids, q, top_k=3: {
        "hits": [{"paper_id": pids[0], "page": 2, "text": f"followup evidence for {q[:10]}"}]})
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    prompts: list[dict] = []

    def fake_judge(msgs, schema, **kw):
        prompts.append(kw)
        return {"verdicts": [{"id": 0, "verdict": "solved", "reason": "已被 f1 实现"},
                             {"id": 1, "verdict": "partial", "reason": "部分覆盖"},
                             {"id": 2, "verdict": "open", "reason": "未被引用"}]}

    monkeypatch.setattr(llm, "chat_json_validated", fake_judge)
    out = insights_future.future_works(["src0", "src1", "src2"])
    assert out["total"] == 3
    assert [(x["id"], x["status"], x["reason"]) for x in out["solved"]] == [
        (0, "solved", "已被 f1 实现"), (1, "partial", "部分覆盖")]
    assert [(x["id"], x["status"], x["reason"]) for x in out["open"]] == [
        (2, "open", "无库内后续论文引用该方向 → 缝隙仍在")]
    assert out["solved"][0]["evidence"] == [{
        "paper_id": "f1", "page": 3, "text": "followup evidence for idea zero"}]
    assert out["solved"][0]["cited_count"] == 2 and out["solved"][0]["successors"] == [
        "f1", "f2"]
    assert prompts[0]["module"] == "future_judge"

    # 判定异常 → 全部保持 open 且 reason 如实标注；按 cited_count 升序
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("judge down")))
    failed = insights_future.future_works(["src0", "src1", "src2"])
    assert failed["solved"] == []
    assert [x["id"] for x in failed["open"]] == [2, 1, 0]
    reasons = {x["id"]: x["reason"] for x in failed["open"]}
    assert reasons[0] == reasons[1] == "（判定不可用，保守标记 open）"
    assert reasons[2] == "无库内后续论文引用该方向 → 缝隙仍在"
    assert all(x["status"] == "open" for x in failed["open"])

    # LLM 不可用：不调用判定，「有后续」的 idea 也保守保持 open
    monkeypatch.setattr(llm, "available", lambda force=False: False)
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("LLM 不可用时不得调用判定")))
    no_llm = insights_future.future_works(["src0", "src1", "src2"])
    assert no_llm["solved"] == [] and {x["status"] for x in no_llm["open"]} == {"open"}
    assert no_llm["total"] == 3


# 场景：_tag_topic_bursts 传入空 items；预期：直接返回不加载语料（load_corpus 不调用）。
def test_tag_topic_bursts_empty_items_noop(monkeypatch):
    def boom(pids):
        raise AssertionError("空 items 不应加载语料")

    monkeypatch.setattr(insights_future.dynamics, "load_corpus", boom)
    assert insights_future._tag_topic_bursts([], ["p1"]) is None


# 场景：未知社区与综述 seal_artifact 抛错；预期：前者返回 error 对象不检索，后者 summary 照常返回且记 artifact_seal_failed。
def test_community_summary_unknown_community_and_seal_failure(agent_db, monkeypatch):
    raw = {"nodes": [{"id": "p1", "title": "Paper One"},
                     {"id": "p2", "title": "Paper Two"}],
           "edges": [{"source": "p1", "target": "p2"}], "external_count": 0}
    monkeypatch.setattr(insights_future, "_citation_graph", lambda pids: raw)
    from app.agents.insights import common as insights_common
    monkeypatch.setattr(insights_common, "_external_citation_counts", lambda ids: {})

    # 社区不存在 → 明确错误对象（不调用 LLM / 检索）
    monkeypatch.setattr(insights_future, "hybrid_search", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("社区不存在不得检索")))
    out = insights_future.community_summary(["p1", "p2"], 99)
    assert out == {"error": "community_99_not_found"}

    # 存在社区 → 综述生成；清单 seal 抛错只记 guardrail 不阻断交付
    monkeypatch.setattr(settings, "verification_manifest", True)
    hits = [{"paper_id": "p1", "chunk_id": "c1", "page": 0, "text": "The model uses attention.",
             "section_path": "", "bbox": []}]
    monkeypatch.setattr(insights_future, "hybrid_search", lambda pids, q, top_k=4: {
        "hits": hits})
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: {"text": "综述内容 [E1]。"})
    monkeypatch.setattr(llm, "_endpoint", lambda: ("", "", "stub-model"))
    monkeypatch.setattr(insights_future, "validate_citations", lambda a, m: (a, []))
    monkeypatch.setattr(insights_future, "llm_claims_safe", lambda a, h: ([], {}))
    monkeypatch.setattr(insights_future, "verify_claims", lambda c, m: (c, []))
    from app.verification import bus as verification_bus
    monkeypatch.setattr(verification_bus, "seal_artifact", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("disk full")))
    out = insights_future.community_summary(["p1", "p2"], 0)
    assert out["summary"] == "综述内容 [E1]。"
    assert out["guardrails"] == ["artifact_seal_failed"]
    assert out["claims"] == [] and isinstance(out["anchors"], dict)


# =====================================================================
# runner：_resume_doc_mode / 记忆抽取钩子 / 收尾记账失败 / resume 分支
# =====================================================================

class _InlineThread:
    """同步执行的 Thread 桩：把后台抽取跑在测试线程上（无残留线程）。"""

    def __init__(self, *, target, daemon, name):
        self.target = target

    def start(self):
        self.target()


class _FakeInvokeGraph:
    def __init__(self, *, result=None, exc: Exception | None = None):
        self.result = result
        self.exc = exc
        self.invokes: list = []

    def invoke(self, state, config):
        self.invokes.append((state, config))
        if self.exc is not None:
            raise self.exc
        return self.result


def _no_flush_saver() -> types.SimpleNamespace:
    return types.SimpleNamespace()


def _events_until_done(q: queue_mod.Queue) -> list[tuple[str, dict]]:
    events = []
    while True:
        kind, data = q.get(timeout=10)
        events.append((kind, data))
        if kind == "done":
            return events


def _seed_thread(conv: str, turn: int = 1, paper_ids: list[str] | None = None,
                 status: str = "failed") -> str:
    tid = threads_store.make_thread_id(conv, turn)
    threads_store.start_thread(tid, conv, turn, "续跑的问题", paper_ids or [], doc_mode="paper")
    if status != "running":
        threads_store.finish_thread(tid, status, error="RuntimeError: injected")
    return tid


# 场景：_resume_doc_mode 处理 general/paper 与非法/空 paper_ids_json；预期：正确推导并 set_doc_mode，坏 JSON/空列表回退 paper。
def test_resume_doc_mode_general_paper_and_malformed(agent_db, monkeypatch):
    from app import db
    with db.tx() as c:
        c.executemany(
            "INSERT INTO papers(id,title,file_path,file_hash,created_at,doc_type,status) "
            "VALUES(?,?,?,?,?,?,?)",
            [("p_gen", "General Doc", "g.pdf", "hg", 1.0, "general", "active"),
             ("p_paper", "Paper", "p.pdf", "hp", 1.0, "paper", "active")])
    modes: list[str] = []
    import app.agents.tools as tools_pkg
    monkeypatch.setattr(tools_pkg, "set_doc_mode", lambda mode: modes.append(mode))

    assert runner._resume_doc_mode(json.dumps(["p_gen"])) == "general"
    assert modes == ["general"]
    modes.clear()
    assert runner._resume_doc_mode(json.dumps(["p_paper"])) == "paper"
    assert modes == ["paper"]
    modes.clear()
    assert runner._resume_doc_mode("{not json") == "paper", "损坏的 JSON 静默回退 paper"
    assert modes == ["paper"]
    modes.clear()
    assert runner._resume_doc_mode("[]") == "paper"
    assert modes == ["paper"]
    modes.clear()
    assert runner._resume_doc_mode("") == "paper"
    assert modes == ["paper"]


# 场景：同步假 Thread 跑记忆抽取的关闭/正常/error/异常+log 失败路径；预期：e_refs/e_papers 传参正确、错误落 qa_logs、双层异常被吞。
def test_spawn_memory_extraction_thread_paths_are_bounded(agent_db, monkeypatch):
    from app import db
    monkeypatch.setattr(runner, "threading", types.SimpleNamespace(Thread=_InlineThread))
    calls: list[dict] = []
    monkeypatch.setattr(runner, "extract_turn", lambda q, a, **kw: calls.append(
        {"question": q, "answer": a, **kw}) or {})
    final = {"answer": "回答", "claims": [
        {"text": "t", "support": [{"eid": "E2", "page": 0}]}]}
    # use_memory=False：整条记忆链关闭（不抽取）
    runner._spawn_memory_extraction(final, "Q?", "tid", "conv", 1, use_memory=False)
    assert calls == []
    # 正常路径：e_refs 只含被引用的 E#，e_papers 带锚点年份
    runner._spawn_memory_extraction(final, "Q?", "tid", "conv", 2,
                                    use_memory=True)
    # 正常路径用真实 extract_turn 会打 LLM；改为直接断言上面 calls 中的参数
    # （extract_turn 被桩成记录器，返回 {} → 不写错误日志）
    assert len(calls) == 1
    call = calls[0]
    assert call["question"] == "Q?" and call["answer"] == "回答"
    assert call["conversation_id"] == "conv" and call["turn"] == 2
    assert call["thread_id"] == "tid" and call["e_refs"] == ["E2"]
    assert call["e_papers"] == []

    # 抽取器返回 error → 落 qa_logs 审计 guardrail（不抛）
    logged: list[dict] = []
    real_log = db.log_qa
    monkeypatch.setattr(runner.db, "log_qa",
                        lambda **kw: (logged.append(kw), real_log(**kw))[1])
    monkeypatch.setattr(runner, "extract_turn", lambda *a, **k: {"error": "model_down"})
    runner._spawn_memory_extraction(final, "Q?", "tid", "conv", 3, use_memory=True)
    assert logged and logged[0]["module"] == "memory"
    assert logged[0]["guardrail"] == "memory_extract_error:model_down"

    # 抽取器自身抛异常 + 审计日志也失败 → 钩子级兜底吞掉，不外抛
    monkeypatch.setattr(runner, "extract_turn",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    attempts: list[dict] = []

    def bad_log(**kw):
        attempts.append(kw)
        raise RuntimeError("db down")

    monkeypatch.setattr(runner.db, "log_qa", bad_log)
    runner._spawn_memory_extraction(final, "Q?", "tid", "conv", 4, use_memory=True)
    assert len(attempts) == 1 and attempts[0]["module"] == "memory"
    assert attempts[0]["guardrail"] == "memory_extract_error:RuntimeError"


# 场景：get_saver 抛错、正常 flush、无 flush 方法调用 _flush_checkpoints；预期：异常被吞、正常传 timeout、无方法安全跳过。
def test_flush_checkpoints_swallows_saver_errors(agent_db, monkeypatch):
    class BoomSaver:
        def flush(self, timeout: float = 5.0):
            raise RuntimeError("flush failed")

    monkeypatch.setattr(runner, "get_saver", lambda: BoomSaver())
    runner._flush_checkpoints()   # 不得抛
    flushed: list[float] = []
    monkeypatch.setattr(runner, "get_saver", lambda: types.SimpleNamespace(
        flush=lambda timeout=5.0: flushed.append(timeout)))
    runner._flush_checkpoints(timeout=1.5)
    assert flushed == [1.5]
    monkeypatch.setattr(runner, "get_saver", lambda: object())   # 无 flush 方法 → 跳过
    runner._flush_checkpoints()


# 场景：run_stream 准备段 start_thread 抛错且 finish_thread 也抛错；预期：仍输出 final(graph_error)+done 且线程信息/resumable 正确。
def test_run_stream_prep_failure_emits_final_and_done_even_if_finish_fails(
        agent_db, monkeypatch):
    def boom_start(*a, **k):
        raise RuntimeError("register failed")

    def boom_finish(*a, **k):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(threads_store, "start_thread", boom_start)
    monkeypatch.setattr(threads_store, "finish_thread", boom_finish)
    q: queue_mod.Queue = queue_mod.Queue()
    runner.run_stream("问题", [], q, thread_id="conv_prep:1", conversation_id="conv_prep",
                      turn=1, use_memory=False)
    events = _events_until_done(q)
    assert [k for k, _ in events] == ["final", "done"], "准备段故障也必须 final → done 收尾"
    final = events[0][1]
    assert final["guardrails"] == ["graph_error:RuntimeError"]
    assert final["answer"].startswith("[执行失败：RuntimeError: register failed]")
    assert final["thread_id"] == "conv_prep:1" and final["conversation_id"] == "conv_prep"
    assert final["resumable"] is True


# 场景：假图返回全部超集字段跑 run_stream 成功路径；预期：retrieval/final/done 顺序、超集透传、guardrail 去重排序、线程置 done。
def test_run_stream_success_path_emits_superset_final_fields(agent_db, monkeypatch):
    final = {
        "answer": "完整回答", "claims": [{"text": "c", "status": "supported"}],
        "mode": "generative", "guardrails": ["g1", "g1", "g2"], "trace": [
            {"node": "router", "title": "路由", "summary": "", "payload": {}}],
        "agent": "reader", "handoffs": [{"to": "reader", "note": "n"}],
        "anchors": {"E1": {"page": 1}}, "partial_missing": ["面B"],
        "compare_table": {"rows": []}, "graph_data": {"nodes": []},
        "outline": {"title": "t"}, "chart_spec": {"type": "bar"},
        "memory_anchors": {"M1": {}}, "time_window": {"expr": "since 2020"},
        "time_check": {"outside": []}, "artifact_id": "art_123",
        "conflicts": [{"a": 1}], "memory_conflicts": [{"m": 1}],
        "sufficiency": {"verdict": "sufficient"},
        "branch_stats": [{"channels": ["bm25"], "bm25": 3, "dense": 2}],
        "evidence": [{"text": "证据句子", "page": 1, "chunk_id": "c1", "paper_id": "p1"}],
    }
    graph = _FakeInvokeGraph(result=final)
    monkeypatch.setattr(runner, "get_graph", lambda: graph)
    monkeypatch.setattr(runner, "get_saver", _no_flush_saver)
    q: queue_mod.Queue = queue_mod.Queue()
    runner.run_stream("问题", ["p1"], q, thread_id="conv_ok:1",
                      conversation_id="conv_ok", turn=1, use_memory=False)
    events = _events_until_done(q)
    kinds = [k for k, _ in events]
    assert kinds == ["retrieval", "final", "done"]
    assert events[0][1]["channels"] == ["bm25"] and events[0][1]["bm25_count"] == 3
    assert events[0][1]["dense_count"] == 2
    ev = events[1][1]
    for key in ("partial_missing", "compare_table", "graph_data", "outline",
                "chart_spec", "memory_anchors", "time_window", "time_check",
                "artifact_id", "conflicts", "memory_conflicts", "sufficiency"):
        assert key in ev, f"final 超集字段缺失：{key}"
    assert ev["guardrails"] == ["g1", "g2"] and ev["agent"] == "reader"
    assert ev["thread_id"] == "conv_ok:1" and ev["conversation_id"] == "conv_ok"
    assert ev["handoffs"] == [{"to": "reader", "note": "n"}]
    assert events[2][1] == {"temperature": 0.2}
    assert graph.invokes and graph.invokes[0][0]["question"] == "问题"
    assert threads_store.get_thread("conv_ok:1")["status"] == "done"


# 场景：run_stream 图 invoke 抛错，及收尾 finish_thread 连 failed 都失败；预期：前者 graph_error final+done 且线程 failed，后者 bookkeeping_error final+done。
def test_run_stream_invoke_failure_and_bookkeeping_failure_paths(agent_db, monkeypatch):
    # ① graph.invoke 抛错 → graph_error final + done，线程落 failed
    graph = _FakeInvokeGraph(exc=ValueError("invoke boom"))
    monkeypatch.setattr(runner, "get_graph", lambda: graph)
    monkeypatch.setattr(runner, "get_saver", _no_flush_saver)
    q: queue_mod.Queue = queue_mod.Queue()
    runner.run_stream("问题", [], q, thread_id="conv_inv:1",
                      conversation_id="conv_inv", turn=1, use_memory=False)
    events = _events_until_done(q)
    assert [k for k, _ in events] == ["final", "done"]
    fin = events[0][1]
    assert fin["guardrails"] == ["graph_error:ValueError"]
    assert fin["answer"] == "[执行失败：ValueError: invoke boom]"
    assert fin["resumable"] is True
    row = threads_store.get_thread("conv_inv:1")
    assert row["status"] == "failed" and "invoke boom" in row["error"]

    # ② 收尾记账失败（finish_thread 连 failed 都写不进）→ 仍需 final + done
    ok_final = {"answer": "回答", "claims": [], "mode": "none", "guardrails": [],
                "trace": []}
    monkeypatch.setattr(runner, "get_graph", lambda: _FakeInvokeGraph(result=ok_final))
    monkeypatch.setattr(runner, "get_saver", _no_flush_saver)

    def boom_finish(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(runner.threads_store, "finish_thread", boom_finish)
    q2: queue_mod.Queue = queue_mod.Queue()
    runner.run_stream("问题", [], q2, thread_id="conv_bk:1",
                      conversation_id="conv_bk", turn=1, use_memory=False)
    events2 = _events_until_done(q2)
    assert [k for k, _ in events2] == ["final", "done"]
    fin2 = events2[0][1]
    assert fin2["answer"] == "回答"
    assert fin2["guardrails"] == ["bookkeeping_error:RuntimeError"]
    assert fin2["resumable"] is False


# 场景：resume_stream 超预算，及 get_graph 失败且账本读取失败；预期：前者 resume_exhausted 不构图，后者可恢复 True 输出 graph_error final+done。
def test_resume_stream_exhausted_and_get_graph_failure_paths(agent_db, monkeypatch):
    # ① 超出恢复预算 → early_exit：resume_exhausted，不构图
    conv = "conv_exhausted"
    tid = _seed_thread(conv)
    from app import db
    with db.tx() as c:
        c.execute("UPDATE chat_threads SET resume_attempts=? WHERE thread_id=?",
                  (threads_store.MAX_RESUME_ATTEMPTS, tid))
    monkeypatch.setattr(runner, "get_graph", lambda: (_ for _ in ()).throw(
        AssertionError("超出恢复预算不得构图")))
    q: queue_mod.Queue = queue_mod.Queue()
    runner.resume_stream(tid, q)
    events = _events_until_done(q)
    assert [k for k, _ in events] == ["final", "done"]
    fin = events[0][1]
    assert fin["guardrails"] == ["resume_exhausted"]
    assert "超出恢复预算" in fin["answer"] and fin["resumable"] is False
    assert fin["thread_id"] == tid and fin["conversation_id"] == conv

    # ② get_graph 失败且账本读取也失败 → 按可恢复处理，仍 final + done
    conv2 = "conv_graphfail"
    tid2 = _seed_thread(conv2)
    monkeypatch.setattr(runner, "get_graph", lambda: (_ for _ in ()).throw(
        RuntimeError("graph init failed")))
    real_get = threads_store.get_thread
    lookups = {"n": 0}

    def flaky_get(thread_id):
        lookups["n"] += 1
        if lookups["n"] == 1:
            return real_get(thread_id)
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(threads_store, "get_thread", flaky_get)
    q2: queue_mod.Queue = queue_mod.Queue()
    runner.resume_stream(tid2, q2)
    events2 = _events_until_done(q2)
    assert [k for k, _ in events2] == ["final", "done"]
    fin2 = events2[0][1]
    assert fin2["guardrails"] == ["graph_error:RuntimeError"]
    assert fin2["answer"] == "[执行失败：RuntimeError: graph init failed]"
    assert fin2["resumable"] is True, "账本读失败按可恢复处理"
    monkeypatch.setattr(threads_store, "get_thread", real_get)
    row = threads_store.get_thread(tid2)
    assert row["status"] == "failed" and "graph init failed" in row["error"]


# 场景：resume 后 invoke 抛错，及成功路径收尾 finish_thread 必抛；预期：前者先 flush([5.0]) 再 failed final+done，后者 bookkeeping_error final+done。
def test_resume_stream_invoke_failure_and_bookkeeping_failure_paths(agent_db, monkeypatch):
    # ① resume 后 graph.invoke 抛错 → flush → failed 落账 → final + done
    tid = _seed_thread("conv_resume_inv")
    flushed: list[float] = []
    monkeypatch.setattr(runner, "get_saver", lambda: types.SimpleNamespace(
        flush=lambda timeout=5.0: flushed.append(timeout)))
    monkeypatch.setattr(runner, "get_graph",
                        lambda: _FakeInvokeGraph(exc=RuntimeError("invoke boom")))
    q: queue_mod.Queue = queue_mod.Queue()
    runner.resume_stream(tid, q)
    events = _events_until_done(q)
    assert [k for k, _ in events] == ["final", "done"]
    fin = events[0][1]
    assert fin["guardrails"] == ["graph_error:RuntimeError"]
    assert fin["answer"] == "[执行失败：RuntimeError: invoke boom]"
    assert fin["resumable"] is True
    assert flushed == [5.0], "invoke 异常路径必须先 flush checkpoint（默认 timeout=5.0）"
    row = threads_store.get_thread(tid)
    assert row["status"] == "failed" and "invoke boom" in row["error"]

    # ② resume 收尾记账失败（finish_thread 必抛）→ final(bookkeeping_error) + done
    tid2 = _seed_thread("conv_resume_bk")
    monkeypatch.setattr(runner, "get_saver", _no_flush_saver)
    ok_final = {"answer": "续跑回答", "claims": [], "mode": "generative",
                "guardrails": ["g"], "trace": []}
    monkeypatch.setattr(runner, "get_graph", lambda: _FakeInvokeGraph(result=ok_final))

    def boom_finish(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(runner.threads_store, "finish_thread", boom_finish)
    q2: queue_mod.Queue = queue_mod.Queue()
    runner.resume_stream(tid2, q2)
    events2 = _events_until_done(q2)
    assert [k for k, _ in events2] == ["final", "done"]
    fin2 = events2[0][1]
    assert fin2["answer"] == "续跑回答"
    assert fin2["guardrails"] == ["g", "bookkeeping_error:RuntimeError"]
    assert fin2["resumable"] is False
    assert fin2["thread_id"] == tid2 and fin2["conversation_id"] == "conv_resume_bk"


# =====================================================================
# responder：各 Agent 分支 / 流式与停止 / 拒答 / 校验链 / 记忆与冲突
# =====================================================================

def _resp_hits(n: int = 1, *, aspects: list[str] | None = None) -> list[dict]:
    base = [
        {"text": "The model was trained on eight GPUs for five days.",
         "page": 0, "section_path": "3 Training", "chunk_id": "c1",
         "paper_id": "p1", "score": 1.0},
        {"text": "The base model reaches 27.3 BLEU on English-to-German.",
         "page": 1, "section_path": "4 Results", "chunk_id": "c2",
         "paper_id": "p1", "score": 0.9},
        {"text": "Dropout keeps regularization stable during training.",
         "page": 2, "section_path": "2 Method", "chunk_id": "c3",
         "paper_id": "p1", "score": 0.8},
    ]
    hits = [dict(h) for h in base[:n]]
    for h in hits:
        h["aspects"] = aspects if aspects is not None else ["a"]
    return hits


def _generative(monkeypatch, pieces: list[str]):
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter(pieces))
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: None)


def _state(**over) -> dict:
    st = {"question": "How many GPUs was the model trained on?",
          "paper_ids": ["p1"], "evidence": _resp_hits(), "doc_mode": "paper",
          "retries": 0, "use_memory": False, "recover_count": 0,
          "regen_count": 0, "language": "en"}
    st.update(over)
    return st


def _drain(q: queue_mod.Queue) -> list[tuple[str, dict]]:
    events = []
    while True:
        try:
            events.append(q.get_nowait())
        except queue_mod.Empty:
            return events


# 场景：_inject_compare_eids 注入 chunk→E# 与冲突计数，_compare_covered_papers 统计覆盖论文；预期：eid/冲突数正确、缺失 chunk 不注入、无效 eid 忽略。
def test_compare_helpers_inject_eids_and_covered_papers():
    table = {"rows": [
        {"cells": [{"chunk_id": "c2"}, {"chunk_id": "c1"}, {"chunk_id": "missing"}],
         "conflict": True},
        {"cells": [{"chunk_id": None}], "conflict": False},
    ]}
    hits = [{"chunk_id": "c1"}, {"chunk_id": "c2"}]
    injected, n_conf = responder._inject_compare_eids({"compare_table": table}, hits)
    assert injected is table and n_conf == 1
    cells = table["rows"][0]["cells"]
    assert cells[0]["eid"] == "E2" and cells[1]["eid"] == "E1"
    assert "eid" not in cells[2] and "eid" not in table["rows"][1]["cells"][0]
    covered = responder._compare_covered_papers(
        [{"support": [{"eid": "E1"}, {"eid": "E2"}, {"eid": "E9"}, {"eid": "EX"}]},
         {"support": []}],
        {1: {"paper_id": "p1"}, 2: {"paper_id": "p2"}})
    assert covered == {"p1", "p2"}
    assert responder._compare_covered_papers([], {}) == set()


# 场景：寒暄（普通/普通文档）、无证据、viz 无 spec、viz 有 spec+LLM 正常/抛错/不可用；预期：文案/模式/guardrail 正确且异常不阻断。
def test_responder_chitchat_no_evidence_and_viz_paths(monkeypatch):
    out = responder_node({"question": "你好", "intent": {"type": "chitchat"},
                          "use_memory": False})
    assert out["mode"] == "refusal" and out["answer"] == responder.REFUSAL_CHITCHAT
    assert out["trace"][0]["summary"] == "寒暄拒答（范围外）"
    out_g = responder_node({"question": "你好", "intent": {"type": "chitchat"},
                            "doc_mode": "general", "use_memory": False})
    assert out_g["answer"] == responder.REFUSAL_CHITCHAT_GENERAL

    # 无证据拒答（reader 路径）
    out_empty = responder_node({"question": "Q?", "evidence": [], "use_memory": False})
    assert out_empty["mode"] == "none" and out_empty["answer"] == responder.NO_EVIDENCE
    assert out_empty["trace"][0]["summary"] == "无证据 → 明确拒答"

    # viz：无 chart_spec → 拒绝
    out_nospec = responder_node({"question": "Q?", "agent": "viz", "evidence": [],
                                 "chart_spec": {}, "use_memory": False})
    assert out_nospec["mode"] == "none" and out_nospec["answer"] == responder.NO_EVIDENCE
    assert out_nospec["trace"][0]["summary"] == "无图表数据"

    spec = {"type": "bar", "data": [1, 2, 3],
            "provenance": {"paper_id": "p1", "page": 2, "table_id": "t1"},
            "x_label": "X", "y_label": "Y"}
    # viz + LLM 解读可用
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: {"text": "解读内容"})
    out_viz = responder_node({"question": "Q?", "agent": "viz", "evidence": [],
                              "chart_spec": spec, "use_memory": False})
    assert "已生成 **bar 图**（3 个数据点）" in out_viz["answer"]
    assert "数据来源 p1 第 2 页" in out_viz["answer"]
    assert "横轴「X」，纵轴「Y」" in out_viz["answer"]
    assert "简要解读：解读内容" in out_viz["answer"]
    assert out_viz["mode"] == "generative"
    assert out_viz["trace"][0]["payload"]["mode"] == "generative"

    # LLM 解读抛错 → 静默跳过，图表仍交付
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: (_ for _ in ()).throw(
        RuntimeError("insight down")))
    out_err = responder_node({"question": "Q?", "agent": "viz", "evidence": [],
                              "chart_spec": spec, "use_memory": False})
    assert "简要解读" not in out_err["answer"] and "已生成 **bar 图**" in out_err["answer"]
    assert out_err["mode"] == "generative"
    # LLM 不可用 → 不调 chat、mode=extractive
    monkeypatch.setattr(llm, "available", lambda force=False: False)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("不可用时不得调 chat")))
    out_no_llm = responder_node({"question": "Q?", "agent": "viz", "evidence": [],
                                 "chart_spec": spec, "use_memory": False})
    assert out_no_llm["mode"] == "extractive"
    assert "简要解读" not in out_no_llm["answer"]


# 场景：writer 证据 2 条不足与 3 条足够生成；预期：不足拒写带 guardrail，足够输出 outline、artifact 事件与写作完成摘要。
def test_responder_writer_guardrail_and_outline_generation(monkeypatch):
    # 证据池不足 3 条 → 拒写
    out_ref = responder_node(_state(agent="writer", evidence=_resp_hits(2)))
    assert out_ref["mode"] == "refusal"
    assert "writer_insufficient_evidence" in out_ref["guardrails"]
    assert "2/3" in out_ref["answer"] or "3" in out_ref["answer"]
    assert "Writer" in out_ref["trace"][0]["summary"]

    _generative(monkeypatch, ["写作正文 [E1]。"])
    q: queue_mod.Queue = queue_mod.Queue()
    config = {"configurable": {"queue": q}}
    plan = {"steps": [{"aspect": "背景", "query": "bg"},
                      {"aspect": "", "query": "细节"},
                      {"aspect": "结论", "query": "end"}]}
    out = responder_node(_state(agent="writer", evidence=_resp_hits(3), plan=plan),
                         config)
    assert out["mode"] == "generative"
    assert out["outline"] == {"title": "How many GPUs was the model trained on?"[:40],
                              "sections": ["背景", "细节", "结论"]}
    assert "写作完成" in out["trace"][0]["summary"]
    assert "大纲已下发" in out["trace"][0]["summary"]
    events = _drain(q)
    outline_events = [d for k, d in events if k == "artifact"]
    assert outline_events == [{"kind": "outline", "outline": out["outline"]}]


# 场景：graph agent 降级/无图数据与 LLM 可用生成式路径；预期：降级输出确定性指标/动态摘要，生成式输出图谱综述且 claims 为空。
def test_responder_graph_degraded_summary_and_generative_reply(monkeypatch):
    dyn = {
        "status": "ok", "caveats": [],
        "lineage": {"paths": [{"id": "P1", "papers": ["p1", "p2"],
                               "labels": ["Attention", "BERT"],
                               "years": [2017, 2018], "hops": 2}]},
        "evolution": {"events": []},
        "bursts": {"items": [{"term": "attention", "start": 2020, "end": 2021,
                              "weight": 1.0, "level": 1, "hits": 5,
                              "still_active": True}]},
    }
    gd = {"nodes": [{"id": "p1"}, {"id": "p2"}], "external_count": 5,
          "titles": {"p1": "Paper One"},
          "metrics": {"backend": "networkx", "edge_count": 3,
                      "nodes": [{"paper_id": "p1", "title": "Paper One",
                                 "pagerank": 0.4, "in_degree": 2, "out_degree": 1}]},
          "dynamics": dyn}
    out = responder_node({"question": "Q?", "agent": "graph", "graph_data": gd,
                          "degraded": True, "evidence": [], "use_memory": False})
    assert out["mode"] == "extractive"
    assert out["answer"].startswith("引用图谱摘要（指标 backend：networkx）：")
    assert "库内节点 2 篇 · 引用边 3 条 · 外部引用 5 条" in out["answer"]
    assert "1. Paper One — PageRank 0.4 · 被引 2 · 引出 1" in out["answer"]
    assert "【研究谱系】" in out["answer"]
    assert out["trace"][0]["summary"] == "图谱指标摘要 · backend networkx"

    # 无图谱数据 + 无动态分析 → backend none 兜底不报错
    out_none = responder_node({"question": "Q?", "agent": "graph", "graph_data": {},
                               "degraded": True, "evidence": [], "use_memory": False})
    assert "指标 backend：none" in out_none["answer"] and "库内节点 0 篇" in out_none["answer"]

    # graph 生成式路径（LLM 可用且未降级）
    _generative(monkeypatch, ["图谱综述 [E1]。"])
    out_gen = responder_node(_state(agent="graph", graph_data={"metrics": {
        "backend": "networkx", "edge_count": 1, "nodes": []}, "nodes": [], "titles": {}}))
    assert out_gen["mode"] == "generative"
    assert "[E1]" in out_gen["answer"]
    assert out_gen["trace"][0]["summary"] == "图谱综述 · 指标来自 references 元数据真实计算"
    assert out_gen["claims"] == []


# 场景：有 time_window 且 freshness_for 抛错并引用窗外证据；预期：不炸节点、产出 time_window/time_check 与 mismatch guardrail。
def test_responder_time_window_freshness_failure_and_time_check(monkeypatch):
    hits = [
        {"text": "The model was trained on eight GPUs for five days.", "page": 0,
         "section_path": "3 Training", "chunk_id": "c1", "paper_id": "p_out",
         "score": 1.0, "in_window": False, "year": 2022},
        {"text": "Dropout keeps regularization stable during training.", "page": 1,
         "section_path": "2 Method", "chunk_id": "c2", "paper_id": "p_in",
         "score": 0.8, "in_window": True, "year": 2021},
    ]
    monkeypatch.setattr(responder, "freshness_for",
                        lambda pids: (_ for _ in ()).throw(RuntimeError("freshness down")))
    monkeypatch.setattr(llm, "available", lambda force=False: False)
    state = _state(evidence=hits, plan={
        "steps": [{"aspect": "gpu", "query": "gpu", "paper_id": "p_out"}],
        "time_window": {"expr": "since 2020", "mode": "since",
                        "y_from": 2020, "y_to": None}})
    out = responder_node(state)
    assert out["mode"] == "extractive" and out["answer"]
    assert "time_window_mismatch:E1" in out["guardrails"]
    assert out["time_check"] == {"outside": ["E1"], "undated": []}
    assert out["time_window"]["papers"] == {"in": ["p_in"], "outside": ["p_out"],
                                            "undated": []}
    assert out["time_window"]["expr"] == "since 2020"


# 场景：degraded 与 llm 不可用路径中 refine_support_blocks 抛错，及 refusal 透传；预期：降级/兜底成功且范围拒答原样透传。
def test_responder_degraded_and_llm_unavailable_paths_survive_refine_failure(monkeypatch):
    monkeypatch.setattr(responder, "refine_support_blocks",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("refine down")))
    out_deg = responder_node(_state(degraded=True))
    assert out_deg["mode"] == "extractive" and out_deg["answer"]
    assert out_deg["trace"][0]["summary"].startswith("工具失败降级 → 抽取式")

    monkeypatch.setattr(llm, "available", lambda force=False: False)
    out_no = responder_node(_state())
    assert out_no["mode"] == "extractive" and out_no["answer"]
    assert "llm_unavailable_fallback" in out_no["guardrails"]
    assert out_no["trace"][0]["summary"].startswith("抽取式降级")

    # 范围校验拒绝的透传（prev_answer + 无 retry_prompt）
    out_pass = responder_node({"question": "Q?", "agent": "compare", "mode": "refusal",
                               "answer": "范围外请求，拒绝。", "use_memory": False})
    assert out_pass["mode"] == "refusal" and out_pass["answer"] == "范围外请求，拒绝。"
    assert "范围校验拒绝" in out_pass["trace"][0]["summary"]


# 场景：用户停止后流无产出；预期：输出停止占位答案与 delta、user_stopped/no_citation_found guardrail 且不进重生成。
def test_responder_stopped_without_answer_emits_fallback_delta(monkeypatch):
    from app.agents import cancel as cancel_mod
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([]))
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: None)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("用户已停止时不得走同步补全")))
    tid = "stop_empty_tid"
    cancel_mod.register(tid)
    cancel_mod.cancel(tid)
    q: queue_mod.Queue = queue_mod.Queue()
    try:
        out = responder_node(_state(), {"configurable": {"thread_id": tid, "queue": q}})
    finally:
        cancel_mod.pop(tid)
    assert out["answer"] == "（已手动停止生成，本次未产出内容。）"
    assert "user_stopped" in out["guardrails"]
    deltas = [d["text"] for k, d in _drain(q) if k == "delta"]
    assert deltas == ["（已手动停止生成，本次未产出内容。）"]
    assert "no_citation_found" in out["guardrails"]
    assert "pending_failure" not in out, "用户已停止的残句不得进重生成"


# 场景：stream_chat 无输出时走 llm.chat 同步补全；预期：采用同步答案并发 delta 事件，模式 generative。
def test_responder_nonstreamed_uses_chat_fallback_and_emits_delta(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([]))
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: {"text": "同步补全回答 [E1]。"})
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: None)
    q: queue_mod.Queue = queue_mod.Queue()
    out = responder_node(_state(), {"configurable": {"queue": q}})
    assert out["answer"] == "同步补全回答 [E1]。"
    assert out["mode"] == "generative"
    deltas = [d["text"] for k, d in _drain(q) if k == "delta"]
    assert deltas == ["同步补全回答 [E1]。"]


# 场景：空响应 recover_count=0 与预算已尽；预期：前者返回 pending_failure(llm_empty_response)+failure 事件，后者就地抽取式降级。
def test_responder_empty_answer_requests_recovery_then_degrades(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([]))
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: {"text": ""})
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: None)
    q: queue_mod.Queue = queue_mod.Queue()
    out = responder_node(_state(recover_count=0), {"configurable": {"queue": q}})
    assert out["pending_failure"] == {"kind": "tool_failure",
                                      "detail": "LLM 空响应/调用失败"}
    assert out["failures"] == [{"node": "responder", "kind": "tool_failure",
                                "detail": "llm_empty_response"}]
    assert out["guardrails"] == ["llm_call_failed"]
    assert out["retry_prompt"] == ""
    assert out["trace"][0]["payload"] == {"mode": "pending_degrade"}
    events = _drain(q)
    assert any(k == "failure" and d["kind"] == "tool_error" and
               d["detail"] == "llm_empty_response" for k, d in events), events

    # 恢复预算已尽 → 就地抽取式（不抛、仍给答案）
    out_deg = responder_node(_state(recover_count=responder.MAX_RECOVER))
    assert out_deg["mode"] == "extractive" and out_deg["answer"]
    assert "tool_failure_degraded" in out_deg["guardrails"]
    assert "恢复预算用尽 → 就地抽取式" in out_deg["trace"][0]["summary"]


# 场景：回答含「未找到依据」且有引用/仅拒答句/无引用拒答四类；预期：正确剔除矛盾句或保留拒答并附最近证据，guardrail/mode 正确。
def test_responder_refusal_marker_trim_keep_and_near_evidence_paths(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: None)

    # ① 有引用 + 末尾拒答模板行：剥离矛盾句，保留正文引用
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([
        "Final answer [E1].\n未找到依据，无法确认其余部分。"]))
    out = responder_node(_state())
    assert out["answer"] == "Final answer [E1]."
    assert "未找到依据" not in out["answer"]
    assert "partial_refusal_trimmed" in out["guardrails"]
    assert out["mode"] == "generative"

    # ② 含拒答模板的行被剔除，其余带引用正文保留
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([
        "要点 [E1] 未找到依据 后续内容\n结论保留 [E1]。"]))
    out2 = responder_node(_state())
    assert out2["answer"] == "结论保留 [E1]。"
    assert "未找到依据" not in out2["answer"]
    assert "partial_refusal_trimmed" in out2["guardrails"]

    # ③ 整条回答就是带引用的「未找到依据」：按拒答收尾 + 附最近证据
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([
        "【未找到依据】仅提及 eight GPUs [E1]。"]))
    out3 = responder_node(_state())
    assert out3["mode"] == "refusal" and out3["claims"] == []
    assert "未找到依据" in out3["answer"] and "最接近的证据" in out3["answer"]
    assert "refusal_with_citations" in out3["guardrails"]
    assert out3["trace"][0]["summary"] == "证据不足拒答 · 模型答复自带引用"

    # ④ 全文无引用 + 拒答模板：真拒答 + 附最近证据
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([
        "未找到依据，无法回答这个问题。"]))
    out4 = responder_node(_state())
    assert out4["mode"] == "refusal" and out4["claims"] == []
    assert "最接近的证据" in out4["answer"]
    assert out4["trace"][0]["summary"] == "证据不足拒答 · 已附最近证据供人工判断"


# 场景：非法引用且重生成预算用尽，及 claims 含 needs_check/unsupported；预期：警告放行不交 recover；verify_note 在摘要计数两类。
def test_responder_invalid_citation_budget_exhausted_and_verify_note(monkeypatch):
    # ① 重生成预算已尽：非法引用只警告放行（不交 recover）
    _generative(monkeypatch, ["答案 [E99]。"])
    out = responder_node(_state(regen_count=responder.MAX_REGEN))
    assert "format_accept_with_warning" in out["guardrails"]
    assert "未通过引用后验校验" in out["answer"]
    assert "[E99]" not in out["answer"]
    assert out["mode"] == "generative"

    # ② verify_note 计数：needs_check + unsupported 都要写进摘要
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([
        "The model was trained on 16 GPUs [E1]. Unsupported statement here."]))
    payload = {"claims": [
        {"text": "The model was trained on 16 GPUs.", "evidence_ids": [1],
         "quote": "trained on eight GPUs"},
        {"text": "Unsupported statement here.", "evidence_ids": [], "quote": ""}]}
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: payload)
    out2 = responder_node(_state())
    statuses = {c["text"]: c["status"] for c in out2["claims"]}
    assert statuses == {"The model was trained on 16 GPUs.": "needs_check",
                        "Unsupported statement here.": "unsupported"}
    summary = out2["trace"][0]["summary"]
    assert "L1-L4 校验完成" in summary
    assert "1 条需核对" in summary and "1 条无支撑" in summary
    assert "2 条论断" in summary


# 场景：compare agent 两篇证据+冲突对比表；预期：注入 E1/E2、输出 compare_conflict/compare_one_sided，返回 compare_table 与对比合成摘要。
def test_responder_compare_branch_injects_eids_and_guardrails(monkeypatch):
    _generative(monkeypatch, ["对比结论 [E1]。"])
    table = {"columns": ["维度", "A", "B"], "rows": [
        {"dimension": "GPU 数",
         "cells": [{"chunk_id": "c1", "text": "8 GPUs"},
                   {"chunk_id": "c2", "text": "16 GPUs"}],
         "conflict": True}]}
    out = responder_node(_state(agent="compare", compare_table=table,
                                evidence=_resp_hits(2), paper_ids=["p1"]))
    assert out["mode"] == "generative"
    cells = out["compare_table"]["rows"][0]["cells"]
    assert cells[0]["eid"] == "E1" and cells[1]["eid"] == "E2"
    assert "compare_conflict:1" in out["guardrails"]
    assert "compare_one_sided:0/1" in out["guardrails"]
    card = out["trace"][0]
    assert card["summary"].startswith("对比合成 · 0 条论断")
    assert "维度表已下发" in card["summary"]
    assert "E1" in out["answer"]


# 场景：生成路径 refine_support_blocks 抛错及 verification_manifest 打开后 seal_artifact 抛错；预期：均不阻断回答，后者记 artifact_seal_failed 且无 artifact_id。
def test_responder_refine_and_seal_failure_guardrails(monkeypatch):
    _generative(monkeypatch, ["生成答案 [E1]。"])
    monkeypatch.setattr(responder, "refine_support_blocks",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("refine down")))
    out = responder_node(_state())
    assert out["mode"] == "generative" and "[E1]" in out["answer"]

    # 证据清单落库抛错 → 记录 artifact_seal_failed，不吞回答
    monkeypatch.setattr(settings, "verification_manifest", True)
    monkeypatch.setattr(llm, "_endpoint", lambda: ("", "", "stub-model"))
    from app.verification import bus as verification_bus
    monkeypatch.setattr(verification_bus, "seal_artifact",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    out2 = responder_node(_state())
    assert "artifact_seal_failed" in out2["guardrails"]
    assert "artifact_id" not in out2
    assert out2["mode"] == "generative" and "[E1]" in out2["answer"]


# 场景：注入记忆时 detect_memory_conflicts 报 llm_unavailable 与检出冲突；预期：分别记 memory_conflict_llm_llm_unavailable 或 memory_conflict:1 并透传字段。
def test_responder_memory_conflict_guardrails(monkeypatch):
    from app.memory import conflict as mem_conflict
    from app.memory import retrieve as mem_retrieve
    anchors = {"M1": {"memory_id": "m1", "content": "我记得模型用了 8 块 GPU",
                      "ts": 100.0}}
    monkeypatch.setattr(mem_retrieve, "build_memory_block",
                        lambda q, doc_mode="paper": (
                            "<memory_timeline>M1</memory_timeline>", anchors,
                            {"trigger": False}))
    _generative(monkeypatch, ["回答 [E1]。"])
    monkeypatch.setattr(settings, "memory_conflict_detect", True)

    # 语义档不可用：如实记录 llm_unavailable guardrail，不冒充「无冲突」
    def diag_unavailable(evidence, claims, diag=None):
        if diag is not None:
            diag["status"] = "llm_unavailable"
        return []

    monkeypatch.setattr(mem_conflict, "detect_memory_conflicts", diag_unavailable)
    out = responder_node(_state(use_memory=True))
    assert "memory_conflict_llm_llm_unavailable" in out["guardrails"]
    assert "memory_anchors" in out and "M1" in out["memory_anchors"]
    assert "memory_conflicts" not in out

    # 检出冲突 → 并列下发 + guardrail 计数
    found = [{"src_memory_id": "m1", "dst_claim_id": "c1",
              "relation": "contradicts"}]
    monkeypatch.setattr(mem_conflict, "detect_memory_conflicts",
                        lambda evidence, claims, diag=None: list(found))
    out2 = responder_node(_state(use_memory=True))
    assert out2["memory_conflicts"] == found
    assert "memory_conflict:1" in out2["guardrails"]
    assert "M1" in out2["memory_anchors"]


# 场景：LLM 返回两条矛盾 claims 且 answer_conflict_detect 打开；预期：detect_conflicts 产出冲突对、写 answer_conflict:1 guardrail 与 conflicts 字段。
def test_responder_answer_conflict_guardrail(monkeypatch):
    monkeypatch.setattr(settings, "answer_conflict_detect", True)
    monkeypatch.setattr(llm, "available", lambda force=False: True)
    monkeypatch.setattr(llm, "stream_chat", lambda msgs, **kw: iter([
        "两个配置的准确率并不一致 [E1]。"]))
    claims_payload = {"claims": [
        {"text": "模型在 ImageNet 上达到 88.55% 的准确率",
         "evidence_ids": [1], "quote": "88.55%"},
        {"text": "模型在 ImageNet 上达到 90.10% 的准确率",
         "evidence_ids": [1], "quote": "90.10%"}]}
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: claims_payload)
    hits = [{"text": "模型在 ImageNet 上达到 88.55% 的准确率，另配置为 90.10% 的准确率。",
             "page": 0, "section_path": "", "chunk_id": "c1", "paper_id": "p1",
             "score": 1.0, "aspects": ["a"]}]
    out = responder_node(_state(evidence=hits))
    assert out["mode"] == "generative"
    assert "answer_conflict:1" in out["guardrails"]
    assert len(out["conflicts"]) == 1
    conflict = out["conflicts"][0]
    assert conflict["relation"] == "contradicts"
    assert {conflict["text_a"], conflict["text_b"]} == {
        "模型在 ImageNet 上达到 88.55% 的准确率",
        "模型在 ImageNet 上达到 90.10% 的准确率"}
    assert "2 条论断" in out["trace"][0]["summary"]
