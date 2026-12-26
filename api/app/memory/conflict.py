"""V8 · 记忆冲突治理（方案 V8 步骤 1-2 的确定性层）。

记忆是用户自己的研究状态——论文证据**不得静默覆盖**用户的决定/假设（方针注意
事项）：检出冲突时并列 `[M#]` 与 `[E#]` 并给时间戳，裁决权在用户/人工。

detect_memory_conflicts：规则档先行——记忆事件内容 vs 论文论断复用 V2
rule_relation（保守版：模板完全相同 + 单数值位不一致 → contradicts）；事件 origin（user/literature）
如实随冲突入册（「用户决定 vs 论文结论」的区分依据）；改述/数值相同不误报（replicates 不是冲突）。
规则档一对都没检出时走 LLM 语义档（settings.memory_conflict_llm，默认关、置 1 开启）：
候选对批量送一次 relations.llm_relation_tier，source 如实标 llm；拿不准不产出。

时间窗/版本：事件 t_valid_from/t_valid_to 与论断（论文版本）随冲突记录——陈旧
记忆标 superseded 的策略留待时间线层，这里只显式并列不裁决。
"""
from __future__ import annotations

import re

from ..config import settings
from ..rag.claims.extract import normalize_claim_text
from ..rag.claims.relations import _pair_key, llm_relation_tier, rule_relation


def detect_memory_conflicts(memory_events: list[dict], paper_claims: list[dict],
                            *, diag: dict | None = None) -> list[dict]:
    """记忆事件 × 论文论断的冲突对：规则档先行（保守）；规则档一对都没检出且
    settings.memory_conflict_llm 开着时，候选对再送一次 LLM 语义档（见 _llm_tier）。

    memory_events：注入时间线的记忆事件（store._dump_event 形状，含 id/content/
    origin/t_valid_from/t_valid_to）；paper_claims：verify 产物 claims（text/status/
    support）。冲突形状：双方文本 + M#/E# 定位 + 事件时间戳 + origin + source=rule|llm。
    无冲突路径零开销（无记忆或无论断 → []）；规则档检出后不再调 LLM。
    diag（可选）：LLM 档的落点（见 relations.llm_relation_tier），调用方据此记护栏。"""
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
    if conflicts or not settings.memory_conflict_llm:
        return conflicts
    return _llm_tier(evs, cls, conflicts, diag)


_LLM_MAX_PAIRS = 40            # 候选对上限（控 prompt 与时延；超出按顺序截断）
_TOPIC_WORD = re.compile(r"[a-z0-9][a-z0-9_\-]{2,}")
_TOPIC_CJK = re.compile(r"[\u4e00-\u9fff]+")


def _share_topic(norm_a: str, norm_b: str) -> bool:
    """LLM 档的同主体粗筛（比规则档的 4-gram 略宽）：共享任一 4-gram / 任一拉丁词（≥3 字符）/
    两个汉字二元组。只为控成本，判不判冲突由 LLM 按口径决定。"""
    if not norm_a or not norm_b:
        return False
    grams_a = {norm_a[i:i + 4] for i in range(max(1, len(norm_a) - 3))}
    if any(norm_b[i:i + 4] in grams_a for i in range(max(1, len(norm_b) - 3))):
        return True
    if set(_TOPIC_WORD.findall(norm_a)) & set(_TOPIC_WORD.findall(norm_b)):
        return True
    bi_a = {run[i:i + 2] for run in _TOPIC_CJK.findall(norm_a) for i in range(len(run) - 1)}
    bi_b = {run[i:i + 2] for run in _TOPIC_CJK.findall(norm_b) for i in range(len(run) - 1)}
    return len(bi_a & bi_b) >= 2


def _llm_tier(evs: list[dict], cls: list[dict], conflicts: list[dict],
             diag: dict | None = None) -> list[dict]:
    """LLM 语义档（修复四轮收口）：规则档一对都没检出时才走。两遍法真跑里 10 个冲突规则档只
    检出 1 个——论文侧换个说法（「one machine with 8 P100」对「equipped with 4 P100」）模板就
    对不上，而回答正文其实已经把双方并列出来了。候选对送 relations.llm_relation_tier 批量判
    一次（规则已判出的对不会送；LLM 不可用 / 失败 / 拿不准 → 不产出，回退规则档口径）。"""
    todo: list[tuple[dict, dict, str, str]] = []
    for ev in evs:
        mem_text = _label_strip(str(ev.get("content") or ""))
        mem_norm = normalize_claim_text(mem_text)
        for c in cls:
            claim_text = str(c.get("text") or "")
            if _share_topic(mem_norm, normalize_claim_text(claim_text)):
                todo.append((ev, c, mem_text, claim_text))
    todo = todo[:_LLM_MAX_PAIRS]
    if not todo:
        return conflicts
    verdicts = llm_relation_tier([(m, t) for _, _, m, t in todo], use_llm=True,
                                 gate=settings.memory_conflict_llm, diag=diag)
    for ev, c, mem_text, claim_text in todo:
        v = verdicts.get(_pair_key(mem_text, claim_text))
        if not v or v.get("relation") != "contradicts":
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
            "confidence": v.get("confidence"),
            "source": "llm",
            "reason": v.get("reason"),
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
