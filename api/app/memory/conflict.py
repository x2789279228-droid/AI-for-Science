"""V8 · 记忆冲突治理（方案 V8 步骤 1-2 的确定性层）。

记忆是用户自己的研究状态——论文证据**不得静默覆盖**用户的决定/假设（方针注意
事项）：检出冲突时并列 `[M#]` 与 `[E#]` 并给时间戳，裁决权在用户/人工。

detect_memory_conflicts：确定性规则——记忆事件内容 vs 论文论断复用 V2
rule_relation（保守版：模板完全相同 + 单数值位不一致 → contradicts）；事件 origin（user/literature）
如实随冲突入册（「用户决定 vs 论文结论」的区分依据）；LLM 语义冲突档未启用
（source 如实标 rule）；改述/数值相同不误报（replicates 不是冲突）。

时间窗/版本：事件 t_valid_from/t_valid_to 与论断（论文版本）随冲突记录——陈旧
记忆标 superseded 的策略留待时间线层，这里只显式并列不裁决。
"""
from __future__ import annotations

import re

from ..rag.claims.extract import normalize_claim_text
from ..rag.claims.relations import rule_relation


def detect_memory_conflicts(memory_events: list[dict],
                            paper_claims: list[dict]) -> list[dict]:
    """记忆事件 × 论文论断的确定性冲突对。

    memory_events：注入时间线的记忆事件（store._dump_event 形状，含 id/content/
    origin/t_valid_from/t_valid_to）；paper_claims：verify 产物 claims（text/status/
    support）。冲突形状：双方文本 + M#/E# 定位 + 事件时间戳 + origin + source=rule。
    无冲突路径零开销（无记忆或无论断 → []）。"""
    conflicts: list[dict] = []
    evs = [e for e in (memory_events or []) if str(e.get("content") or "").strip()]
    cls = [c for c in (paper_claims or [])
           if str(c.get("text") or "").strip() and c.get("status") in
           ("supported", "needs_check")]
    if not evs or not cls:
        return conflicts
    for ev, c in combinations_bucket(evs, cls):
        mem_text = _label_strip(str(ev.get("content") or ""))
        # F1 修复一轮：V8 的 0.70 阈值撤回，回到默认口径（保守版模板相同 + 单数值位不同；
        # sim_conflict 已不参与 contradicts）。
        rel = rule_relation(mem_text, str(c.get("text") or ""))
        if rel is None or rel.get("relation") != "contradicts":
            continue
        s = (c.get("support") or [{}])[0]
        conflicts.append({
            "memory_id": ev.get("id"),
            "memory_text": ev.get("content"),
            "memory_origin": ev.get("origin") or "user",
            "memory_time": ev.get("t_valid_from") or ev.get("ts"),
            "claim_index": c.get("_idx"),
            "claim_text": c.get("text"),
            "evidence": {"eid": s.get("eid"), "chunk_id": s.get("chunk_id"),
                         "page": s.get("page")},
            "relation": "contradicts",
            "confidence": rel.get("confidence"),
            "source": rel.get("relation_source", "rule"),
        })
    return conflicts


def combinations_bucket(evs: list[dict], cls: list[dict]):
    """候选对生成：同主体粗筛（归一文本共享任一 4-gram 或实体词）控组合成本，
    否则记忆×论断全组合在大时间线下不可控。带 _idx 回填供定位。"""
    for idx, c in enumerate(cls):
        c["_idx"] = idx
    cn = {normalize_claim_text(str(c.get("text") or "")) for c in cls}
    cn = {x for x in cn if x}
    for ev in evs:
        en = normalize_claim_text(str(ev.get("content") or ""))
        for c in cls:
            ccn = normalize_claim_text(str(c.get("text") or ""))
            if _share_subject(en, ccn):
                yield ev, c


_LABEL_RE = None  # 延迟编译（模块级正则编译一次复用）
_LEADIN_RE = None


def _label_strip(content: str) -> str:
    """剥记忆内容开头不属于论断本体的引导语（修复一轮 F6 补第一人称引导）：
    1. 短标签段：「我的实验记录：」「假设：」——首段 ≤12 字且带冒号；
    2. 第一人称引导语：「我记录 / 我假设 / 我测得 / 我们发现 …」——记忆是从用户原话抽的，
       几乎都是第一人称口吻；不剥的话保守版规则（模板完全相同）对真实记忆永远命不中
       （G4 金标：13 个真冲突检出 0）。只剥「人称 + 引导动词」，不碰否定：「我不认为 X」
       原样保留，极性不被改写。两类可以叠着出现（「实验记录：我测得 …」）。"""
    global _LABEL_RE, _LEADIN_RE
    if _LABEL_RE is None:
        _LABEL_RE = re.compile(r"^[^：:]{1,12}[：:][ \t]*")
    if _LEADIN_RE is None:
        _LEADIN_RE = re.compile(
            r"^(?:我们|我俩|咱们|我)\s*(?:假设|猜想|推测|猜测|认为|相信|记得|记录|记下|发现|注意到|"
            r"观察到|测得|测出|实测|估计|预估|预期|打算|计划|决定|听说|读到|看到|了解到|确认|"
            r"验证了|证明了)(?:过|了|到)?\s*[，,：:]?\s*")
    out = str(content or "")
    for strip in (_LABEL_RE, _LEADIN_RE, _LABEL_RE):
        out = strip.sub("", out, count=1)
    return out


def _share_subject(norm_a: str, norm_b: str) -> bool:
    """同主体粗筛：共享任一 4-gram（CJK/拉丁统一）。粗筛只控成本，误留由
    rule_relation 的相似度门槛过滤。"""
    if not norm_a or not norm_b:
        return False
    grams_a = {norm_a[i:i + 4] for i in range(max(1, len(norm_a) - 3))}
    return any(norm_b[i:i + 4] in grams_a for i in range(max(1, len(norm_b) - 3)))
