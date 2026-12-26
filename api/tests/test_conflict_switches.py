"""F1/V8 开关与 responder 接线单测（0 次 LLM：stub llm.chat 固定 JSON）。

- answer_conflict_detect 关 → 不调 detect_conflicts、final 无 conflicts 字段与 guardrail；
- 开 → 同模板单数值位冲突进入 final.conflicts + answer_conflict guardrail；
- memory_conflict_detect 默认开（修复四轮产品决策；Settings 字段默认 True）；
- 关 → 无 memory_conflicts 字段；
- 开 → 记忆×论文冲突进入 final.memory_conflicts + memory_conflict guardrail。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.nodes import responder as responder_mod
from app.agents.nodes.responder import responder_node
from app.config import Settings

HITS = [{"chunk_id": "c1", "paper_id": "p1", "page": 0, "section_path": "Results",
         "text": "BERT base has 110M parameters or 220M parameters.", "score": 0.9,
         "bbox": [], "block_ids": []}]


def _stub_llm(monkeypatch, claims: list[dict]):
    from app.llm import client as llm_client
    claims_json = json.dumps({"claims": claims}, ensure_ascii=False)

    def fake_chat(messages, **kwargs):
        if kwargs.get("json_mode"):
            return {"text": claims_json, "model": "stub"}
        return {"text": "答案 [E1]。", "model": "stub"}

    monkeypatch.setattr(llm_client, "available", lambda force=False: True)
    monkeypatch.setattr(llm_client, "stream_chat",
                        lambda msgs, **kw: iter(["BERT base 参数量为 110M [E1]。"]))
    monkeypatch.setattr(llm_client, "chat", fake_chat)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))


def _state(**extra) -> dict:
    return {"question": "BERT base 的参数量是多少？",
            "intent": {"type": "qa_single", "language": "zh"},
            "agent": "reader", "doc_mode": "paper", "paper_ids": ["p1"],
            "plan": {"mode": "single", "steps": []},
            "evidence": HITS, "retries": 0, "use_memory": False, **extra}


CONFLICT_CLAIMS = [
    {"text": "BERT base 的参数量为 110M", "evidence_ids": [1], "quote": "110M"},
    {"text": "BERT base 的参数量为 220M", "evidence_ids": [1], "quote": "220M"},
]


def test_answer_conflict_detect_on_emits_conflicts(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "answer_conflict_detect", True)
    _stub_llm(monkeypatch, CONFLICT_CLAIMS)
    out = responder_node(_state())
    assert out.get("conflicts") and len(out["conflicts"]) == 1
    assert any(g.startswith("answer_conflict:") for g in out["guardrails"])


def test_answer_conflict_detect_off_no_field_no_guardrail(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "answer_conflict_detect", False)
    _stub_llm(monkeypatch, CONFLICT_CLAIMS)
    out = responder_node(_state())
    assert "conflicts" not in out
    assert not any(g.startswith("answer_conflict:") for g in out["guardrails"])


def test_refusal_sentence_with_citations_is_not_trimmed_to_empty(monkeypatch):
    """修复四轮真跑：整条回答就是一句带 [E#] 的「未找到依据」——旧的「剥离尾部矛盾句」把唯一
    一行剥掉，final 是**空答案**且 mode=generative。现在按拒答收尾、原文（含可点的引用）保留。"""
    from app.llm import client as llm_client
    text = ("【未找到依据】检索到的片段仅提及训练硬件为 8 块 P100 GPU[E1]，"
            "未提及 TPU 数量，无法回答该问题。")
    _stub_llm(monkeypatch, [])
    monkeypatch.setattr(llm_client, "stream_chat", lambda msgs, **kw: iter([text]))
    out = responder_node(_state(question="训练用了多少块 TPU？"))
    assert out["mode"] == "refusal" and out["claims"] == []
    assert "未找到依据" in out["answer"] and "[E1]" in out["answer"]
    assert "refusal_with_citations" in out["guardrails"]
    assert "partial_refusal_trimmed" not in out["guardrails"]


def test_memory_conflict_detect_default_on():
    """修复四轮产品决策：记忆×论文冲突检测默认开（保守规则，G4 精确率 1.0）；回答内冲突检测默认开。"""
    assert Settings.model_fields["memory_conflict_detect"].default is True
    assert Settings.model_fields["answer_conflict_detect"].default is True


def test_memory_conflict_llm_default_off():
    """性能优先：LLM 语义档默认关（避免带记忆回答多 1 次调用）；显式置 1 才启用。"""
    assert Settings.model_fields["memory_conflict_llm"].default is False


def test_switches_default_on_after_round4():
    """范围外短路（金标误判 0 后）与事件驱动预热（接线 + 兜底 tick 齐）默认开。"""
    assert Settings.model_fields["oos_shortcircuit_enabled"].default is True
    assert Settings.model_fields["memory_event_warm_enabled"].default is True


def _patch_memory(monkeypatch):
    from app.memory import retrieve as retrieve_mod
    anchors = {"M1": {"memory_id": "m1", "kind": "hypothesis",
                      "content": "我的假设：BERT base 的参数量为 220M",
                      "ts": 1700000000.0, "turn": 1, "conversation_id": "cv1",
                      "thread_id": "t1", "status": "active", "user_id": "local"}}

    def fake_block(question, doc_mode="paper"):
        return "", anchors, {"trigger": False}

    monkeypatch.setattr(retrieve_mod, "build_memory_block", fake_block)


def test_memory_conflict_off_no_field(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "memory_conflict_detect", False)
    _stub_llm(monkeypatch, CONFLICT_CLAIMS[:1])
    _patch_memory(monkeypatch)
    out = responder_node(_state(use_memory=True))
    assert "memory_conflicts" not in out
    assert not any(g.startswith("memory_conflict:") for g in out["guardrails"])


def test_memory_conflict_on_emits_field_and_guardrail(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "memory_conflict_detect", True)
    _stub_llm(monkeypatch, [{"text": "BERT base 的参数量为 110M",
                             "evidence_ids": [1], "quote": "110M"}])
    _patch_memory(monkeypatch)
    out = responder_node(_state(use_memory=True))
    assert out.get("memory_conflicts"), out.get("guardrails")
    assert out["memory_conflicts"][0]["memory_id"] == "m1"
    assert any(g.startswith("memory_conflict:") for g in out["guardrails"])
    assert responder_mod is not None
