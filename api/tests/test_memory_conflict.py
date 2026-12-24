"""V8 记忆冲突治理单测（确定性层，0 次 LLM）。

验收口径（纵向拓展方针 V8）：
- 同主体同指标数值不一致 → 记忆×论断 contradicts（双方文本+M#/E# 定位+origin）；
- 改述/数值相同不误报；无冲突路径零开销；
- 事件 origin（user/literature）随冲突如实入册——「用户决定 vs 论文结论」的
  区分依据，不静默取一边。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.memory.conflict import detect_memory_conflicts


def _ev(content: str, *, origin: str = "user", eid: str = "M1") -> dict:
    return {"id": eid, "content": content, "origin": origin,
            "t_valid_from": 1700000000.0, "ts": 1700000000.0}


def _claim(text: str, eid: str = "E1") -> dict:
    return {"text": text, "status": "supported",
            "support": [{"eid": eid, "chunk_id": "c1", "page": 5, "quote": "q"}]}


def test_conflict_detected_with_origin_and_refs():
    evs = [_ev("我的实验记录：方法 A 在 ImageNet 上达到 82% 准确率")]
    claims = [_claim("论文报告方法 A 在 ImageNet 上达到 88.55% 的准确率")]
    out = detect_memory_conflicts(evs, claims)
    assert len(out) == 1
    c = out[0]
    assert c["relation"] == "contradicts" and c["source"] == "rule"
    assert c["memory_origin"] == "user"
    assert c["claim_index"] == 0
    assert c["evidence"]["eid"] == "E1"
    assert c["memory_time"]


def test_paraphrase_same_number_not_conflict():
    evs = [_ev("方法 A 在 ImageNet 上达到 88.55% 准确率")]
    claims = [_claim("论文报告方法 A 的 ImageNet 准确率为 88.55%")]
    assert detect_memory_conflicts(evs, claims) == []


def test_unrelated_memory_and_claim_no_conflict():
    evs = [_ev("我打算下周做消融实验")]
    claims = [_claim("模型达到 88.55% 准确率")]
    assert detect_memory_conflicts(evs, claims) == []


def test_empty_paths_zero_cost():
    assert detect_memory_conflicts([], [_claim("x")]) == []
    assert detect_memory_conflicts([_ev("x")], []) == []


def test_literature_origin_marked():
    # 同主体（RoBERTa 后期实验批大小）数值不一致 → 冲突；origin=literature 如实入册
    evs = [_ev("文献笔记：RoBERTa 后期实验的批大小为 256", origin="literature", eid="M2")]
    claims = [_claim("RoBERTa 后期实验使用 8K 序列的批大小", eid="E2")]
    out = detect_memory_conflicts(evs, claims)
    assert out and out[0]["memory_origin"] == "literature"


def test_cross_entity_is_not_conflict():
    """同实体不同主体（方法 B vs RoBERTa）的数值差异不是冲突（V8 注意事项）。"""
    evs = [_ev("文献笔记：方法 B 的批大小为 256", origin="literature", eid="M2")]
    claims = [_claim("RoBERTa 后期实验使用 8K 序列的批大小", eid="E2")]
    assert detect_memory_conflicts(evs, claims) == []
