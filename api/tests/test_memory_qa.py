"""模块七 r9：记忆问答（memory_qa）单测——离线确定性兜底 / LLM 路 / 分流门。

背景：A/B 三轮实测发现文献问答角色框把记忆问题错答成分级拒答 → 架构级分流：
用户历史研究问题由记忆时间线直接作答（[M#] 引用，不走论文证据环）。
"""
from __future__ import annotations

from datetime import datetime

import pytest

from app.llm.client import LLMResult
from app.memory import memory_qa, retrieve, store
from app.memory.timeparse import LOCAL_TZ

TZ = LOCAL_TZ
NOW = datetime(2026, 11, 23, 10, 0, tzinfo=TZ).timestamp()


@pytest.fixture(autouse=True)
def _llm_off(monkeypatch):
    monkeypatch.setattr(memory_qa.llm, "available", lambda: False)


def _anchors():
    ref = store.add_event("experiment_result",
                          "复现实验推翻了稀疏注意力降低 40% 显存的假设：实测仅 12%",
                          user_id="u_mqa", conversation_id="mqa", turn=2, ts=NOW - 6 * 86400,
                          source="rule")
    return {"M1": {"memory_id": ref["id"], "kind": "experiment_result", "status": "active",
                   "conversation_id": "mqa", "turn": 2, "thread_id": "mqa:2",
                   "content": ref["content"], "ts": ref["ts"]}}


def test_offline_fallback_lists_timeline_with_citations():
    anchors = _anchors()
    out = memory_qa.answer_from_memory("显存优化的假设现状如何？", anchors, use_llm=False)
    assert out["mode"] == "extractive"
    assert "[M1]" in out["answer"]
    assert "12%" in out["answer"], "离线兜底必须引用时间线原文（可溯源）"
    assert out["m_citations"] >= 1


def test_offline_fallback_marks_hypothesis_status():
    h = store.add_event("hypothesis", "我假设待标注状态的假设", user_id="u_mqa2",
                        conversation_id="mqa2", turn=1, source="rule")
    store.transition(h["id"], "active", why="测试前置")
    store.transition(h["id"], "refuted", why="测试")
    anchors = {"M1": {"memory_id": h["id"], "kind": "hypothesis", "status": "refuted",
                      "conversation_id": "mqa2", "turn": 1, "thread_id": "mqa2:1",
                      "content": h["content"], "ts": NOW}}
    out = memory_qa.answer_from_memory("问题", anchors, use_llm=False)
    assert "已推翻" in out["answer"], "hypothesis 记忆必须带 FSM 状态标注"


def test_llm_path_returns_synthesized_answer(monkeypatch):
    monkeypatch.setattr(memory_qa.llm, "available", lambda: True)
    monkeypatch.setattr(memory_qa.llm, "chat", lambda *a, **k: LLMResult(
        {"text": "你的显存优化假设已被复现实验推翻，实测仅 12% [M1]。"}))
    out = memory_qa.answer_from_memory("问题", _anchors(), use_llm=True)
    assert out["mode"] == "llm" and out["m_citations"] == 1


def test_llm_output_without_citation_falls_back(monkeypatch):
    monkeypatch.setattr(memory_qa.llm, "available", lambda: True)
    monkeypatch.setattr(memory_qa.llm, "chat",
                        lambda *a, **k: LLMResult({"text": "泛泛而谈没有引用"}))
    out = memory_qa.answer_from_memory("问题", _anchors(), use_llm=True)
    assert out["mode"] == "extractive", "缺 [M#] 引用的 LLM 输出必须回落确定性兜底"


def test_gate_threshold():
    own_q = "我之前的假设现在怎么样了？"
    items = [{"scores": {"hops": 0, "relevance_raw": 0.3}},
             {"scores": {"hops": 0, "relevance_raw": 0.05}}]
    assert memory_qa.gate_from_ranked(items, own_q)["trigger"] is True
    weak = [{"scores": {"hops": 0, "relevance_raw": 0.05}}]
    assert memory_qa.gate_from_ranked(weak, own_q)["trigger"] is False


def test_gate_needs_the_question_to_be_about_own_history():
    """分流门是双条件：文献问题与记忆字面重叠再高也不走记忆问答。
    回归（线上 trace：19 轮误入记忆问答，几乎全是文献问题）。"""
    hot = [{"scores": {"hops": 0, "relevance_raw": 0.9}}]
    for q in ["训练用了多少块 GPU？", "How many GPUs were the base models trained on?",
              "这篇论文的核心方法是什么？", "2019 年及以后发表的论文里哪些用了自注意力",
              "β1、β2 设置为多少？", "长文档处理的最新进展和研究现状是什么？"]:
        g = memory_qa.gate_from_ranked(hot, q)
        assert g["trigger"] is False, q
        assert g["asks_own_history"] is False
        assert g["top_relevance_raw"] == 0.9, "相关度照常上报（只是不再单独放行）"
    lit = [dict(hot[0], meta={"origin": "literature"})]
    assert memory_qa.gate_from_ranked(lit, "我之前的结论是什么？")["top_relevance_raw"] == 0.0, \
        "文献摘录不参与相关度：它们本就来自论文，和文献问题天然重叠"


def test_asks_own_history_cues():
    yes = ["我之前的假设现在怎么样了？", "我们上次决定用哪种检索？", "上次提到的方法是什么",
           "有哪些假设还没验证？我提过的", "之前讨论过的决定", "曾提出稀疏注意力的猜想",
           "帮我盘点一下假设", "记得我说过用 BLEU 吗", "what was my previous hypothesis?",
           "recall what we decided earlier"]
    no = ["注意力机制是怎么计算的？", "最近有哪些稀疏注意力论文？", "长文档处理的最新进展？",
          "2019 年以来的高效注意力变体", "稀疏注意力适合长文档吗", "i.e. 是什么缩写"]
    for q in yes:
        assert memory_qa.asks_own_history(q), q
    for q in no:
        assert not memory_qa.asks_own_history(q), q


def test_gate_via_build_memory_block():
    store.add_event("hypothesis", "我假设稀疏注意力可以降低显存占用", user_id="u_gate",
                    conversation_id="gt", turn=1, ts=NOW - 86400, source="rule")
    _, _, gate = retrieve.build_memory_block("我之前关于稀疏注意力、显存的假设怎么样了？",
                                             doc_mode="paper", user_id="u_gate", now_ts=NOW)
    assert gate["trigger"] is True
    _, _, gate2 = retrieve.build_memory_block("稀疏注意力 显存", doc_mode="paper",
                                              user_id="u_gate", now_ts=NOW)
    assert gate2["trigger"] is False, "词面重叠但不是在问自己的历史 → 不分流"


def test_llm_out_of_range_citations_are_stripped(monkeypatch):
    """回归（线上 trace：锚点 1–5 条，回答引用到 [M14]/[M48]/[M55]）：越界编号不得留在
    回答里渲染成点开无回放的死芯片。"""
    monkeypatch.setattr(memory_qa.llm, "available", lambda: True)
    monkeypatch.setattr(memory_qa.llm, "chat", lambda *a, **k: LLMResult(
        {"text": "你的假设已被推翻，实测仅 12% [M1]；另有 [M7] 与 [M12] 是不存在的编号。"}))
    out = memory_qa.answer_from_memory("问题", _anchors(), use_llm=True)
    assert out["mode"] == "llm" and out["m_citations"] == 1
    assert "[M7]" not in out["answer"] and "[M12]" not in out["answer"] and "[M1]" in out["answer"]
    assert out["invalid"] == ["invalid_memory_citation:M12", "invalid_memory_citation:M7"]


def test_llm_output_with_only_invalid_citations_falls_back(monkeypatch):
    monkeypatch.setattr(memory_qa.llm, "available", lambda: True)
    monkeypatch.setattr(memory_qa.llm, "chat",
                        lambda *a, **k: LLMResult({"text": "泛泛而谈 [M9]"}))
    out = memory_qa.answer_from_memory("问题", _anchors(), use_llm=True)
    assert out["mode"] == "extractive", "剔掉越界编号后无任何有效引用 → 回落确定性兜底"
