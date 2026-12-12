"""问答管线审查修复的回归（2026-12）：检索复核 / 引用校验 / 恢复重检索 / 出图溯源 /
续跑上下文 / 用户停止 / 抽取式降级。

每条都对应一个此前线上可复现的行为，见各用例 docstring。数据目录由 conftest 会话隔离。
"""
from __future__ import annotations

import queue
import uuid

from app.agents import cancel, runner
from app.agents.nodes import executor, recover, responder_node
from app.agents.specialists import viz
from app.llm import client as llm
from app.rag import answering
from app.rag.answering import compose

# ---------- 抽取式降级：中文问题 ----------

_CN_HITS = [
    {"text": "我们在 8 块 GPU 上训练了 5 天。模型参数量为 3.3B。该数据集包含 2 万条样本。",
     "page": 0, "section_path": "3.1", "chunk_id": "c1", "paper_id": "p", "score": 1.0},
    {"text": "References", "page": 9, "section_path": "", "chunk_id": "c2",
     "paper_id": "p", "score": 0.5},
]


def test_extractive_answer_finds_sentences_for_chinese_question():
    """LLM 不可用时的降级问答：中文问题此前必然「未找到依据」——整句中文被当成一个
    匹配词，等于要求证据句包含整句问题。"""
    answer, claims = answering.extractive_answer("模型用了多少块 GPU？", _CN_HITS)
    assert claims, "中文问题应能摘出相关句"
    assert "8 块 GPU" in answer and "[E1]" in answer
    assert "2 万条样本" not in answer.split("抽取式证据模式")[0], "不含问题词的句子不该入选"


def test_extractive_answer_splits_chinese_sentences_without_spaces():
    """中文句号后通常没有空格：此前整段被当成一句、因超长整段跳过，一句也摘不出。"""
    answer, claims = answering.extractive_answer("模型的参数量是多少？", _CN_HITS)
    assert "参数量为 3.3B" in answer
    assert len(claims) == 1 and claims[0]["support"][0]["quote"].startswith("模型参数量")


def test_extractive_answer_english_behaviour_unchanged():
    """英文问题仍按整词匹配，功能词不参与打分。"""
    hits = [{"text": "The model achieves a BLEU score of 28.4 on the WMT test set. "
                     "It is trained for 100k steps in total.",
             "page": 0, "section_path": "", "chunk_id": "c", "paper_id": "p", "score": 1.0}]
    answer, claims = answering.extractive_answer("What is the BLEU score?", hits)
    assert len(claims) == 1 and "BLEU score of 28.4" in answer
    assert "100k steps" not in answer


# ---------- 引用后验校验 ----------

_V = {1: {}, 2: {}, 3: {}, 5: {}}


def test_merged_and_zero_padded_citations_are_normalized_then_validated():
    """合并写法 [E2,E3] 此前不匹配引用正则：不被校验、不被剔除、原样留在正文里。"""
    cleaned, guards = compose.validate_citations("结论甲 [E2,E3]。结论乙 [E02]。", _V)
    assert cleaned == "结论甲 [E2][E3]。结论乙 [E2]。"
    assert guards == []


def test_out_of_range_citation_inside_merged_form_is_removed():
    cleaned, guards = compose.validate_citations("见 [E2,E9]。", _V)
    assert cleaned == "见 [E2]。"
    assert guards == ["invalid_citation:E9"]


def test_invalid_citation_leaves_no_dangling_space():
    cleaned, guards = compose.validate_citations("结论一 [E1]。结论二 [E9]。", _V)
    assert cleaned == "结论一 [E1]。结论二。" and guards == ["invalid_citation:E9"]
    cleaned, _ = compose.validate_citations("首行\n[E9] 次行内容。", _V)
    assert cleaned == "首行\n次行内容。", "行首引用被剔除后不得吞掉换行、也不留行首空格"


def test_judge_context_is_not_cut_at_6000_chars(monkeypatch):
    """检索面可答性判定与论断拆分此前只看到证据包的前 6000 字符（第五条证据起整条消失）。"""
    assert compose.CONTEXT_CAP > 6000
    seen: list[str] = []

    def fake_chat(messages, **kwargs):
        seen.append(messages[-1]["content"])
        return {"text": '{"answerable":{"甲":["E9"]},"unanswerable":[]}'}

    monkeypatch.setattr(llm, "chat", fake_chat)
    monkeypatch.setattr(llm, "available", lambda *a, **k: True)
    from app.agents.nodes import verifier

    evidence = [{"text": f"证据{i} " + "x" * 1100, "page": 0, "section_path": "", "chunk_id": f"c{i}",
                 "paper_id": "p", "aspect": "甲"} for i in range(1, 10)]
    verifier._aspect_judge({"question": "q", "evidence": evidence,
                            "plan": {"steps": [{"paper_id": "p", "aspect": "甲", "query": "甲"}]}})
    assert seen and "[E9]" in seen[0], "第九条证据必须进入可答性判定的证据包"


# ---------- 恢复 · 重检索：保留规划器对未缺失检索面的改写 ----------

def test_recover_keeps_planner_rewrites_for_aspects_that_were_not_missing(monkeypatch):
    """重检索重建计划时，不在缺失名单里的检索面被打回原文——规划器的改写全部丢失。"""
    monkeypatch.setattr(recover, "_rewrite_aspects",
                        lambda missing, question, doc_mode="paper": {m: f"改写·{m}" for m in missing})
    state = {"question": "冰块在配方里的作用和替代方案",
             "paper_ids": ["p1"], "retries": 0, "recover_count": 0,
             "plan": {"mode": "multi", "steps": [
                 {"paper_id": "p1", "aspect": "冰块作用", "query": "冰块 在饮品配方中的功能"},
                 {"paper_id": "p1", "aspect": "替代方案", "query": "冰块 替代物 冷镇"}]},
             "pending_failure": {"kind": "insufficient_evidence", "missing": ["替代方案"]}}
    out = recover.recover_node(state)
    queries = {s["aspect"]: s["query"] for s in out["plan"]["steps"]}
    assert queries["替代方案"] == "改写·替代方案"
    assert queries["冰块作用"] == "冰块 在饮品配方中的功能", "未缺失的面沿用规划器的改写"


# ---------- Viz：表格溯源跟抽取它的那篇论文 ----------

def test_viz_tables_keep_their_source_paper(monkeypatch):
    """多论文出图时，所有表都被记到第一篇名下（工具只把 paper_id 放在返回值顶层）。"""
    tables = {"pa": [{"headers": ["x", "y"], "rows": [["a", "1"]]}],
             "pb": [{"headers": ["x", "y"], "rows": [["b", "2"]]}]}

    def fake_call_tool(group, name, config, step_id="", paper_id=None, **kw):
        if name == "extract_table":
            return {"ok": True, "data": {"paper_id": paper_id, "tables": tables[paper_id],
                                         "parsed": True}}
        return {"ok": True, "data": {"valid": False}}

    monkeypatch.setattr(viz, "call_tool", fake_call_tool)
    seen: list[str] = []
    orig_setdefault = dict.setdefault

    class Spy(dict):
        def setdefault(self, k, default):
            if k == "paper_id":
                seen.append(default)
            return orig_setdefault(self, k, default)

    for ts in tables.values():
        ts[0] = Spy(ts[0])
    viz.viz_extract_node({"paper_ids": ["pa", "pb"], "doc_mode": "paper"})
    assert seen == ["pa", "pb"], "每张表的 paper_id 应是它来源的那篇论文"


# ---------- 断点续跑：绑定运行上下文 ----------

def test_resume_binds_run_context(monkeypatch):
    """续跑在新的 worker 线程里执行，此前只恢复了工具的双模式一项：续跑期间的调用日志
    没有 doc_mode / run_tag，普通模式的续跑被记进专业模式的统计。"""
    from app import db, threads_store
    from app.memory import extract

    class FakeGraph:
        def invoke(self, _state, _config):
            return {"answer": "续跑后的答案", "claims": [], "mode": "none", "guardrails": []}

    monkeypatch.setattr(runner, "get_graph", lambda: FakeGraph())
    conv = f"conv_fq_{uuid.uuid4().hex[:8]}"
    tid = threads_store.make_thread_id(conv, 3)
    threads_store.start_thread(tid, conv, 3, "续跑的问题是什么？", [], doc_mode="paper")
    threads_store.finish_thread(tid, "failed", error="RuntimeError: injected")
    db.qa_run_tag.set("")
    db.qa_doc_mode.set("")
    extract.question_ctx.set("")
    extract.turn_ctx.set(("", 0, ""))
    try:
        runner.resume_stream(tid, queue.Queue())
        assert db.qa_run_tag.get() == conv
        assert db.qa_doc_mode.get() == "paper"
        assert extract.question_ctx.get() == "续跑的问题是什么？"
        assert extract.turn_ctx.get()[:2] == (conv, 3)
    finally:
        db.qa_run_tag.set("")
        db.qa_doc_mode.set("")
        extract.question_ctx.set("")
        extract.turn_ctx.set(("", 0, ""))


# ---------- responder：用户停止 / 无记忆时的 [M#] ----------

def _hits() -> list[dict]:
    return [{"text": "Training used 8 GPUs for 5 days.", "page": 0, "section_path": "3",
             "chunk_id": "c1", "paper_id": "p", "score": 1.0}]


def _generative(monkeypatch, pieces: list[str]) -> None:
    monkeypatch.setattr(llm, "available", lambda *a, **k: True)

    def fake_stream(messages, **kwargs):
        yield from pieces

    monkeypatch.setattr(llm, "stream_chat", fake_stream)
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: None)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: {"text": ""})


def test_stopped_answer_does_not_enter_regeneration(monkeypatch):
    """用户在正文刚出半句时停止：残句没有引用 → 此前被判「缺引用」进定向重生成，
    而取消标志还在，新一轮的流刚开头又被打断，白跑到重生成预算耗尽。"""
    from app.agents.nodes import responder

    _generative(monkeypatch, ["Training used"])
    tid = f"{uuid.uuid4().hex}:1"
    cancel.register(tid)
    cancel.cancel(tid)
    try:
        out = responder_node({"question": "How many GPUs?", "use_memory": False,
                              "evidence": _hits(), "doc_mode": "paper", "retries": 0},
                             {"configurable": {"thread_id": tid}})
    finally:
        cancel.pop(tid)
    assert "user_stopped" in out["guardrails"]
    assert "pending_failure" not in out, "已停止的残句不得再进重生成"
    assert responder.MAX_REGEN >= 1


def test_hallucinated_memory_citation_is_removed_when_no_memory_injected(monkeypatch):
    """没有注入任何记忆的轮次，模型凭空写出的 [M3] 此前原样留在正文里：既没有可回放的
    锚点，也没被记为越界引用。"""
    _generative(monkeypatch, ["训练用了 8 块 GPU [E1]，沿用我之前的假设 [M3]。"])
    out = responder_node({"question": "How many GPUs?", "use_memory": False,
                          "evidence": _hits(), "doc_mode": "paper", "retries": 0})
    assert "[M3]" not in out["answer"]
    assert "[E1]" in out["answer"]
    assert "invalid_memory_citation:M3" in out["guardrails"]


# ---------- 检索：参考文献通道标记 ----------

def test_reference_channel_marker_follows_pseudo_hits(monkeypatch):
    """通道标记此前写在样板重排的分支里：有参考文献伪命中不标，只有样板重排却标了。"""
    monkeypatch.setattr(executor.indexing, "hybrid_search",
                        lambda *a, **k: {"hits": [], "channels": ["bm25", "dense"],
                                         "bm25_count": 0, "dense_count": 0})
    monkeypatch.setattr(executor, "_citation_reference_hits",
                        lambda pid: [{"chunk_id": "r1", "paper_id": pid, "text": "[1] A ref.",
                                      "page": 0, "bbox": [], "section_path": "References",
                                      "block_ids": [], "kind": "reference", "score": 0.0}])
    step = {"paper_id": "p", "query": "参考文献有哪些", "aspect": "参考文献有哪些", "step_id": "s1"}
    out = executor.retrieve_task_node({"step": step, "question": "这篇论文的参考文献有哪些？",
                                       "retries": 0})
    assert out["branch_stats"][0]["channels"] == ["bm25", "dense", "references"]
