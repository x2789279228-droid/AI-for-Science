"""V2 · claim 关系判定（规则优先，保守版）：同论文池内的 contradicts / replicates 候选。

规则口径（修复一轮 F1：用召回换精确率，徽标给用户看，误报比漏报伤）：
- 极性不同 → 不产出任何关系（否定句和肯定句不走规则）；
- 取「数值位」：数字不与英文字母粘连才算数值（紧挨字母的是型号、版本号，留在模板里），
  量级后缀 k/m/b/g 和百分号随数值一起取；
- 数值位换成占位符得「模板」：两条论断**模板完全相同**（同主体、同指标、同条件）且
  数值序列等长、恰好只有一个位置不同 → contradicts（其余位置数值是条件，条件变了不冲突）；
- 模板相同、数值全等 → 不产出（那是同一条论断）；数值等价按 F5 数值归一（小数尾零、
  千分位、百分号换算：88.55% ≡ 0.8855）；
- 模板不同、数值相同、相似度 ≥0.9 的改述 → replicates（原规则保留，极性不同除外）；
- sim_conflict 参数保留但不再用于 contradicts（兼容旧调用签名）；V8 记忆域阈值改回默认。
extends/supports 语义判定留给 LLM 档（未启用，不产出假关系）。
只对共享论文池的候选对判定——全图两两比对成本不可控（V2 注意事项）。
"""
from __future__ import annotations

import re

from .extract import (
    _WIDTH,
    canonical_number,
    normalize_claim_text,
    polarity_of,
    text_similarity,
)

_SIM_CONFLICT = 0.80
_SIM_REPLICATE = 0.90

# 数值位（在保留空白的轻归一文本上定位）：数字（可带小数）不能紧挨字母/数字/连字符/下划线
# （P100 / GPT-3 / BERT-large / h_dim 内的数字留在模板里）；量级后缀 k/m/b/g 与百分号
# 随数值一起取；其后同样不能紧跟字母数字/连字符/下划线。
_MEASURE_RE = re.compile(
    r"(?<![a-z0-9\-_.])(\d+(?:\.\d+)?(?:[kmbg])?%?)(?![a-z0-9\-_])")
_PLACEHOLDER = "#"


def _light(text: str) -> str:
    """轻归一：全角→半角 + 小写，保留空白与标点（数值位需要词边界信息）。"""
    return str(text or "").translate(_WIDTH).lower()


def _template_and_numbers(text: str) -> tuple[str, list[str]]:
    """返回 (模板, 归一后的数值序列)。模板 = 数值位替换 # 后再走常规归一化。"""
    light = _light(text)
    nums: list[str] = []

    def _sub(m: re.Match) -> str:
        nums.append(canonical_number(m.group(1)))
        return _PLACEHOLDER

    replaced = _MEASURE_RE.sub(_sub, light)
    return normalize_claim_text(replaced), nums


def rule_relation(text_a: str, text_b: str, *, sim_conflict: float = _SIM_CONFLICT,
                  sim_replicate: float = _SIM_REPLICATE) -> dict | None:
    """两条论断文本的规则关系判定。无关系返回 None（不硬凑）。

    sim_conflict 保留签名兼容（不再用于 contradicts——模板相同才进入判定，相似度
    不再是门槛；低于 0.80 的旧阈值语义已收敛为「模板完全相同」）；sim_replicate
    控制改述 replicates 的相似度门槛。"""
    del sim_conflict
    if polarity_of(text_a) != polarity_of(text_b):
        return None
    template_a, nums_a = _template_and_numbers(str(text_a or ""))
    template_b, nums_b = _template_and_numbers(str(text_b or ""))
    if not template_a or not template_b:
        return None
    if template_a == template_b:
        # 模板完全相同 = 同主体同指标同条件（代理条件）
        if not nums_a or len(nums_a) != len(nums_b) or nums_a == nums_b:
            return None   # 数值全等 = 同一条论断
        diff_positions = sum(1 for x, y in zip(nums_a, nums_b) if x != y)
        if diff_positions != 1:
            return None   # 多个位置不同 = 条件不同，不是矛盾
        return {"relation": "contradicts", "confidence": 1.0,
                "relation_source": "rule",
                "evidence": {"numbers_a": nums_a, "numbers_b": nums_b,
                             "template": template_a}}
    if not nums_a or nums_a != nums_b:
        return None
    sim = text_similarity(template_a, template_b)
    if sim >= sim_replicate:
        return {"relation": "replicates", "confidence": round(sim, 3),
                "relation_source": "rule",
                "evidence": {"numbers": nums_a, "sim": round(sim, 3)}}
    return None
