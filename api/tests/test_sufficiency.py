"""V3 充分性与冲突推理单测：assess_sufficiency / detect_conflicts（0 次 LLM）。

验收口径（纵向拓展方针 V3）：
- 单跳题（无 aspects）直接 sufficient，不造「假不充分」；
- 每个子问题按证据覆盖判定 covered/missing → sufficient/partial/insufficient；
- 冲突：同主体同指标数值不一致 → contradicts（确定性规则，source=rule）；
  改述（数值相同）不误报；给双方论断与证据定位。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.sufficiency import assess_sufficiency, detect_conflicts


def _hit(aspect: str, text: str = "证据文本", page: int = 1) -> dict:
    return {"text": text, "aspect": aspect, "aspects": [aspect],
            "page": page, "chunk_id": f"c_{aspect}"}


def test_single_hop_is_sufficient():
    rep = assess_sufficiency(question="BERT 有多少参数？", aspects=[],
                             hits=[_hit("参数量")], claims=[])
    assert rep["verdict"] == "sufficient"
    assert rep["missing"] == []
    assert rep["confidence"] == 1.0


def test_partial_when_some_aspects_covered():
    rep = assess_sufficiency(
        question="对比 A 和 B",
        aspects=["A 的方法", "B 的方法"],
        hits=[_hit("A 的方法")], claims=[])
    assert rep["verdict"] == "partial"
    assert rep["covered"] == ["A 的方法"]
    assert rep["missing"] == ["B 的方法"]
    assert 0 < rep["confidence"] < 1


def test_insufficient_when_nothing_covered():
    rep = assess_sufficiency(question="对比 A 和 B", aspects=["X", "Y"], hits=[], claims=[])
    assert rep["verdict"] == "insufficient"
    assert rep["missing"] == ["X", "Y"]
    assert rep["confidence"] == 0.0


def test_sufficient_all_covered():
    rep = assess_sufficiency(question="q", aspects=["X", "Y"],
                             hits=[_hit("X"), _hit("Y")], claims=[])
    assert rep["verdict"] == "sufficient"
    assert rep["missing"] == []


def test_verdicts_override_aspect_labels():
    """verifier 可答性 judge 优先于机械 aspect 标签（表格命中≠可回答）。

    answerable 真实形状：{aspect: [命中的 E#…]}（verifier judge 的 JSON 契约）。"""
    rep = assess_sufficiency(question="q", aspects=["X", "Y"],
                             hits=[_hit("X"), _hit("Y")], claims=[],
                             aspect_verdicts={"answerable": {"X": ["E1"]}})
    assert rep["verdict"] == "partial"
    assert rep["missing"] == ["Y"]


def test_conflict_detected_with_both_sides():
    claims = [
        {"text": "最优模型在 ImageNet 上达到 88.55% 的准确率", "status": "supported",
         "support": [{"eid": "E1", "chunk_id": "c1", "page": 5, "quote": "88.55%"}]},
        {"text": "最优模型在 ImageNet 上达到 90.10% 的准确率", "status": "supported",
         "support": [{"eid": "E2", "chunk_id": "c2", "page": 6, "quote": "90.10%"}]},
    ]
    conflicts = detect_conflicts(claims)
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c["relation"] == "contradicts"
    assert c["source"] == "rule"
    assert c["claim_a"] == 0 and c["claim_b"] == 1
    assert c["text_a"] and c["text_b"]
    assert c["evidence_a"]["chunk_id"] == "c1" and c["evidence_b"]["chunk_id"] == "c2"


def test_conflict_paraphrase_not_flagged():
    """改述（数值相同）不误报冲突。"""
    claims = [
        {"text": "BERT base 的总参数量为 110M", "status": "supported",
         "support": [{"eid": "E1", "chunk_id": "c1", "page": 4, "quote": "110M"}]},
        {"text": "BERT-Base 一共有 110M 参数", "status": "supported",
         "support": [{"eid": "E2", "chunk_id": "c2", "page": 4, "quote": "110M"}]},
    ]
    assert detect_conflicts(claims) == []


def test_conflict_pairs_deduped():
    """同一对只报一次（i<j 遍历天然去重）；无冲突返回空。"""
    claims = [{"text": "训练用了 8 块 P100", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c1", "page": 7, "quote": "8 P100"}]}]
    assert detect_conflicts(claims) == []
