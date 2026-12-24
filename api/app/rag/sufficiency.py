"""V3 · 充分性与冲突推理（方案 V3 步骤 1-3 的确定性层）。

assess_sufficiency：复用 planner 的 aspects + 证据覆盖 + verifier 可答性 verdicts，
把 responder 既有的布尔判定形式化为结构化 SufficiencyReport
（covered[]/missing[]/verdict/confidence）——「充分」是问题相关的，不硬编码规则；
单跳题（无 aspects）直接 sufficient，不造「假不充分」。

detect_conflicts：回答自身 claims 的确定性冲突检测——复用 V2 claims.relations 的
rule_relation（同主体同指标数值不一致 → contradicts，改述数值相同不误报）；
LLM 语义冲突档未启用（source 如实标 rule）；版本差异/实验条件不同的区分需要
claim 级版本元数据（V2 已登记缺口），当前规则天然只命中「同语境数值不一致」，
改述与版本差异按设计不误报。

冲突并列规则（qa.yaml conflict_note）在 regen 轮注入——首轮生成时冲突尚未产生
（claims 在答案之后），只有定向重生成轮能把上轮冲突告知模型并列双方。
"""
from __future__ import annotations

from itertools import combinations

from .claims.relations import rule_relation


def assess_sufficiency(question: str, aspects: list[str], hits: list[dict],
                       claims: list[dict], *,
                       aspect_verdicts: dict | None = None) -> dict:
    """SufficiencyReport：单跳题恒 sufficient；多跳按子问题覆盖面判定。

    verdict: sufficient（全部覆盖）/ partial（部分）/ insufficient（全部无据）；
    confidence = 覆盖面比例。claims 参数保留在签名上（方案口径：supported claim
    覆盖子问题属于升级判定），当前以证据覆盖为准——claims 与 aspects 的归属
    映射待抽取器写 aspect 标签后启用。"""
    plan = [a.strip() for a in (aspects or []) if a and a.strip()]
    if not plan:
        return {"question": question, "verdict": "sufficient", "covered": [],
                "missing": [], "confidence": 1.0, "single_hop": True}
    verdicts = aspect_verdicts or {}
    answerable = verdicts.get("answerable")
    if isinstance(answerable, dict) and answerable:
        covered_set = {a for a in answerable if a}
    else:
        covered_set = set()
        for h in hits or []:
            for a in (h.get("aspects") or [h.get("aspect")]):
                if a:
                    covered_set.add(a)
    covered = [a for a in plan if a in covered_set]
    missing = [a for a in plan if a not in covered_set]
    ratio = len(covered) / len(plan)
    verdict = ("sufficient" if not missing
               else "partial" if covered else "insufficient")
    return {"question": question, "verdict": verdict, "covered": covered,
            "missing": missing, "confidence": round(ratio, 3), "single_hop": False}


def detect_conflicts(claims: list[dict]) -> list[dict]:
    """回答自身 claims 的确定性冲突对（i<j 每对至多一次）。

    复用 V2 rule_relation（source=rule 如实标）；带双方 claim 下标、文本与
    首证据定位——前端并列展示与审计的形状。"""
    conflicts: list[dict] = []
    for ia, ib in combinations(range(len(claims)), 2):
        ta, tb = str(claims[ia].get("text") or ""), str(claims[ib].get("text") or "")
        rel = rule_relation(ta, tb)
        if rel is None or rel.get("relation") != "contradicts":
            continue
        sa = (claims[ia].get("support") or [{}])[0]
        sb = (claims[ib].get("support") or [{}])[0]
        conflicts.append({
            "claim_a": ia, "claim_b": ib,
            "text_a": ta, "text_b": tb,
            "evidence_a": {"eid": sa.get("eid"), "chunk_id": sa.get("chunk_id"),
                           "page": sa.get("page")},
            "evidence_b": {"eid": sb.get("eid"), "chunk_id": sb.get("chunk_id"),
                           "page": sb.get("page")},
            "relation": "contradicts",
            "confidence": rel.get("confidence"),
            "source": rel.get("relation_source", "rule"),
        })
    return conflicts
