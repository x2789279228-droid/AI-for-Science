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
    # F1：同主体同指标同模板（模板完全相同 + 单数值位不同）才报冲突；
    # 记忆标签「我的实验记录：」被剥除后模板一致。
    evs = [_ev("我的实验记录：方法 A 在 ImageNet 上准确率为 82%")]
    claims = [_claim("方法 A 在 ImageNet 上准确率为 88.55%")]
    out = detect_memory_conflicts(evs, claims)
    assert len(out) == 1
    c = out[0]
    assert c["relation"] == "contradicts" and c["source"] == "rule"
    assert c["memory_origin"] == "user"
    assert c["claim_index"] == 0
    assert c["evidence"]["eid"] == "E1"
    assert c["memory_time"]


def test_paraphrase_same_number_not_conflict():
    evs = [_ev("方法 A 在 ImageNet 上准确率为 88.55%")]
    claims = [_claim("方法 A 在 ImageNet 上准确率为 88.55%")]
    assert detect_memory_conflicts(evs, claims) == []
    # 改述（模板不同、数值相同）同样不报
    evs2 = [_ev("方法 A 在 ImageNet 上达到 88.55% 准确率")]
    claims2 = [_claim("论文报告方法 A 的 ImageNet 准确率为 88.55%")]
    assert detect_memory_conflicts(evs2, claims2) == []


def test_unrelated_memory_and_claim_no_conflict():
    evs = [_ev("我打算下周做消融实验")]
    claims = [_claim("模型达到 88.55% 准确率")]
    assert detect_memory_conflicts(evs, claims) == []


def test_empty_paths_zero_cost():
    assert detect_memory_conflicts([], [_claim("x")]) == []
    assert detect_memory_conflicts([_ev("x")], []) == []


def test_literature_origin_marked():
    # F1 改写旧样例：RoBERTa batch size 不同属于「同实验不同条件」不是冲突；
    # 改成同主体同指标同模板的数值差异 → 冲突；origin=literature 如实入册
    evs = [_ev("文献笔记：RoBERTa 的预训练步数为 500K", origin="literature", eid="M2")]
    claims = [_claim("RoBERTa 的预训练步数为 2M", eid="E2")]
    out = detect_memory_conflicts(evs, claims)
    assert out and out[0]["memory_origin"] == "literature"


def test_cross_entity_is_not_conflict():
    """同实体不同主体（方法 B vs RoBERTa）的数值差异不是冲突（V8 注意事项）。"""
    evs = [_ev("文献笔记：方法 B 的批大小为 256", origin="literature", eid="M2")]
    claims = [_claim("RoBERTa 的批大小为 8K", eid="E2")]
    assert detect_memory_conflicts(evs, claims) == []


def test_first_person_leadin_is_stripped():
    """F6（修复一轮）：记忆是从用户原话抽的，几乎都是「我记录 / 我假设 / 我测得」口吻。
    引导语不剥掉，保守版规则（模板完全相同）对真实记忆永远命不中——G4 金标 13 个
    真冲突检出 0 就是这个原因。"""
    evs = [_ev("我记录 Transformer 在 WMT14 英德上的 BLEU 为 28.4。")]
    claims = [_claim("Transformer 在 WMT14 英德上的 BLEU 为 27.1。")]
    out = detect_memory_conflicts(evs, claims)
    assert len(out) == 1 and out[0]["relation"] == "contradicts"
    # 标签 + 引导语叠加
    evs2 = [_ev("实验记录：我测得推荐模型单次推理延迟为 250 毫秒。")]
    claims2 = [_claim("推荐模型单次推理延迟为 300 毫秒。")]
    assert len(detect_memory_conflicts(evs2, claims2)) == 1


def test_leadin_strip_does_not_rewrite_polarity_or_content():
    from app.memory.conflict import _label_strip

    assert _label_strip("我不认为 dropout 有用") == "我不认为 dropout 有用"   # 否定不动
    assert _label_strip("我用 8 卡训练了 12 小时") == "我用 8 卡训练了 12 小时"  # 非引导动词不动
    assert _label_strip("我记录方法 A 准确率为 82%") == "方法 A 准确率为 82%"
    assert _label_strip("我们发现，批大小不影响收敛。") == "批大小不影响收敛。"
    assert _label_strip("方法 A 准确率为 82%") == "方法 A 准确率为 82%"
