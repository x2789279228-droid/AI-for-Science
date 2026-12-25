"""V1 轻量契约（O3）：translation / memory_brief 两类产物的 seal。

方针 V1 注意事项：「翻译/记忆简报不一定有 [E#] 论断：给它们定义轻量契约
（保真标志 / M# 引用），不要硬套 claim 结构」。本模块只做两件事：

1. `translation_extra(fidelity, src_hash, lang, mode)` → manifest.extra：
   保真标志（fidelity_ok / warnings 计数）、源文指纹、方向——不产生 claims；
2. `memory_brief_refs(brief)` → manifest.extra：
   简报引用的假设 `M#`（hypothesis.id）与证据 `memory_id`（去重排序）、engine、判定分布——
   不产生 claims（简报是指标摘要，不是逐句论断）。

两类产物都走 bus.seal_light：确定性 manifest（键排序、空白归一、无时间戳）+ artifacts 行，
type 取 ARTIFACT_TYPES 里既有取值（translation / memory_brief），不写 claims 表（persist_claims
只接 answer，天然跳过）。"""
from __future__ import annotations

from .bus import seal_artifact
from .models import VerificationResult


def translation_extra(fidelity: dict | None, *, src_hash: str = "", lang: str = "",
                      mode: str = "academic", block_id: str = "") -> dict:
    """译文产物 → manifest.extra（保真标志 + 源文指纹 + 方向）。"""
    warnings = list((fidelity or {}).get("warnings") or [])
    f_ok = (fidelity or {}).get("fidelity_ok")
    return {
        "kind": "translation",
        "block_id": str(block_id or ""),
        "src_hash": str(src_hash or ""),
        "lang": str(lang or ""),
        "mode": str(mode or ""),
        # 轻量契约的「保真标志」：三态（True/False/None=未检查），与 format_ok（占位符）正交
        "fidelity_ok": None if f_ok is None else bool(f_ok),
        "fidelity_warnings_n": len(warnings),
        "fidelity_high_n": sum(1 for w in warnings if str(w.get("severity")) == "high"),
    }


def memory_brief_refs(brief: dict) -> dict:
    """记忆简报 → manifest.extra（M# 假设引用 + 证据 memory_id 去重 + engine + 判定分布）。"""
    items: list[dict] = list(brief.get("items") or [])
    hyp_ids: list[str] = []
    mem_ids: set[str] = set()
    verdicts: dict[str, int] = {}
    for it in items:
        h = it.get("hypothesis") or {}
        hid = str(h.get("id") or "")
        if hid:
            hyp_ids.append(hid)
        v = str(it.get("verdict") or "")
        if v:
            verdicts[v] = verdicts.get(v, 0) + 1
        for ev in it.get("evidence") or []:
            mid = str(ev.get("memory_id") or "")
            if mid:
                mem_ids.add(mid)
    return {
        "kind": "memory_brief",
        "engine": str(brief.get("engine") or ""),
        "m_refs": sorted(set(hyp_ids)),          # M#：假设事件 id（简报的「引用」）
        "memory_refs": sorted(mem_ids),          # 证据链 memory_id
        "verdicts": dict(sorted(verdicts.items())),
        "n_items": len(items),
        "n_past": len(brief.get("past_hypotheses") or []),
    }


def _light_result(artifact_type: str, text: str, guardrails: list[str],
                  eid_map: dict[int, dict] | None = None) -> VerificationResult:
    """轻量产物：没有 claim 结构（claims=[]），但 manifest 仍可构建 / 可复核。"""
    return VerificationResult(artifact_type=artifact_type, claims=[],
                              guardrails=list(guardrails or []),
                              eid_map=dict(eid_map or {}))


def seal_translation(*, text: str, fidelity: dict | None, src_hash: str, lang: str,
                     mode: str = "academic", block_id: str = "", paper_ids: list[str] | None = None,
                     thread_id: str = "", model: str = "", prompt_version: str = "",
                     guardrails: list[str] | None = None, extra: dict | None = None,
                     record: bool = True) -> tuple[str, VerificationResult]:
    """译文产物 seal → (artifact_id, VerificationResult)；type=translation、claims=[]。

    extra 传额外字段（如 block_id 已由 translation_extra 带入）；不写 claims 图。"""
    ex = {"translation": translation_extra(fidelity, src_hash=src_hash, lang=lang,
                                            mode=mode, block_id=block_id)}
    if extra:
        ex["translation"].update(extra)
    res = _light_result("translation", text, guardrails or [])
    aid = seal_artifact(res, text=text, thread_id=thread_id, paper_ids=paper_ids or [],
                        model=model, prompt_version=prompt_version, extra=ex, record=record)
    return aid, res


def seal_memory_brief(*, text: str, brief: dict, user_id: str = "local",
                      conversation_id: str = "", thread_id: str = "",
                      paper_ids: list[str] | None = None, model: str = "",
                      prompt_version: str = "", guardrails: list[str] | None = None,
                      extra: dict | None = None, record: bool = True
                      ) -> tuple[str, VerificationResult]:
    """记忆简报 seal → (artifact_id, VerificationResult)；type=memory_brief、claims=[]。

    text 由调用方给（简报的可读文本，用于 text_sha256）；extra 里带 M# 引用与 engine。"""
    ex = {"memory_brief": memory_brief_refs(brief)}
    if conversation_id:
        ex["memory_brief"]["conversation_id"] = conversation_id
    if extra:
        ex["memory_brief"].update(extra)
    res = _light_result("memory_brief", text, guardrails or [])
    aid = seal_artifact(res, text=text, thread_id=thread_id, paper_ids=paper_ids or [],
                        model=model, prompt_version=prompt_version, extra=ex, record=record)
    return aid, res


def brief_text(brief: dict) -> str:
    """简报 → 可读文本（仅用于 text_sha256 与 manifest 复核；不参与业务逻辑）。"""
    if brief.get("empty"):
        return "empty"
    lines: list[str] = [f"engine={brief.get('engine') or ''}"]
    for it in brief.get("items") or []:
        h = it.get("hypothesis") or {}
        lines.append(f"{h.get('id') or ''}\t{it.get('verdict') or ''}\t"
                     f"{len(it.get('evidence') or [])}")
    return "\n".join(lines)


# 防止 lint 误删「未使用」导入（类型提示只在此文件内使用）
__all__ = ["brief_text", "memory_brief_refs", "seal_memory_brief",
           "seal_translation", "translation_extra"]
