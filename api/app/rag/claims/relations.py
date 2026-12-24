"""V2 · claim 关系判定（规则优先）：同论文池内的 contradicts / replicates 候选。

规则口径（V2 方案：先确定性规则，LLM 分类默认关、失败走规则并如实标 relation_source）：
- 数值剥除后的文本相似度 ≥0.8 且数值集合不同 → contradicts（同主体同指标数值不一致）；
- 相似度 ≥0.9 且数值集合相同（非空） → replicates；
- extends/supports 语义判定留给 LLM 档（未启用，不产出假关系）。
只对共享论文池的候选对判定——全图两两比对成本不可控（V2 注意事项）。
"""
from __future__ import annotations

import re

from .extract import extract_numbers, normalize_claim_text, text_similarity

_SIM_CONFLICT = 0.80
_SIM_REPLICATE = 0.90


def rule_relation(text_a: str, text_b: str, *, sim_conflict: float = _SIM_CONFLICT,
                  sim_replicate: float = _SIM_REPLICATE) -> dict | None:
    """两条论断文本的规则关系判定。无关系返回 None（不硬凑）。

    sim_conflict/sim_replicate 可调：V8 记忆域文本噪声更大（记录性措辞），
    memory/conflict 以 0.70/0.90 调用——同主体门控与「数值必须不同」条件不变，
    改述（数值相同）仍不会误报 contradicts。"""
    a, b = normalize_claim_text(text_a), normalize_claim_text(text_b)
    if not a or not b:
        return None
    nums_a, nums_b = extract_numbers(a), extract_numbers(b)
    stripped_a = _strip_nums(a)
    stripped_b = _strip_nums(b)
    sim = text_similarity(stripped_a, stripped_b)
    if sim >= sim_conflict and nums_a and nums_b and nums_a != nums_b:
        return {"relation": "contradicts", "confidence": round(sim, 3),
                "relation_source": "rule",
                "evidence": {"numbers_a": nums_a, "numbers_b": nums_b, "sim": round(sim, 3)}}
    if sim >= sim_replicate and nums_a and nums_b and nums_a == nums_b:
        return {"relation": "replicates", "confidence": round(sim, 3),
                "relation_source": "rule",
                "evidence": {"numbers": nums_a, "sim": round(sim, 3)}}
    return None


def _strip_nums(text_norm: str) -> str:
    """数值剥除（同主体同指标对齐：数值本身不参与相似度）。"""
    return re.sub(r"\d+(?:\.\d+)?", "#", text_norm)
