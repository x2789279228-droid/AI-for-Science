"""研究想法与外部核查（R6 自 insights.py 逐字迁出）：idea 词元/去重 → S2/OpenAlex/arXiv 证据链 → future_checks。"""
from __future__ import annotations

import json
import re

from ...llm import client as llm
from ...llm.prompts import resolve as _resolve
from ...llm.schemas import FutureCheckList
from ...log import logger
from .future import _extract_future_ideas


def _idea_sig(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", (text or "").lower())).strip()[:120]


# ---- idea 词元：英文词 + CJK bigram ----
# 旧 tokenizer 只认 [a-z]{3,}：中文 idea 词元集恒空 → Jaccard 恒 0 → 中文去重永不生效。
_EN_TOKEN_RE = re.compile(r"[a-z]{3,}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_EN_STOP = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "has",
    "have", "into", "their", "our", "its", "can", "could", "should", "would", "may",
    "might", "will", "using", "use", "used", "such", "than", "then", "when", "where",
    "which", "while", "also", "but", "not", "via", "towards", "toward", "over", "under",
    "between", "about", "more", "most", "much", "many", "some", "any", "all", "each",
    "both", "other", "these", "those", "there", "here", "what", "how", "why", "who",
    "does", "did", "being", "been", "is", "of", "to", "in", "on", "by", "as", "at",
    "or", "an", "a", "we", "it", "be",
})


def _idea_tokens(text: str) -> set[str]:
    """英文词 + CJK bigram（连续汉字两两切分；单字段保留单字）词元集。"""
    t = (text or "").lower()
    toks = set(_EN_TOKEN_RE.findall(t))
    for run in _CJK_RUN_RE.findall(t):
        if len(run) == 1:
            toks.add(run)
        else:
            toks.update(run[i:i + 2] for i in range(len(run) - 1))
    return toks


def _rule_tokens(text: str) -> set[str]:
    return {w for w in _idea_tokens(text) if w not in _EN_STOP}


def _dedup_ideas(ideas: list[dict], threshold: float = 0.55) -> list[dict]:
    """语义去重（词元 Jaccard，离线确定性）：同一 idea 多篇提及合并，保最早论文为源。

    空词元集不参与匹配（避免 "" 与任何文本 Jaccard=0 或除零误判）；
    合并时 source_year 取较早者，mention_papers 追加。"""
    kept: list[dict] = []
    kept_toks: list[set[str]] = []
    for idea in ideas:
        tk = _idea_tokens(idea["idea_text"])
        dup_idx = -1
        if tk:
            for i, kt in enumerate(kept_toks):
                if not kt:
                    continue
                j = len(tk & kt) / max(len(tk | kt), 1)
                if j >= threshold:
                    dup_idx = i
                    break
        if dup_idx >= 0:
            kept[dup_idx]["mention_papers"] = sorted(
                set(kept[dup_idx].get("mention_papers", [kept[dup_idx]["source_paper"]]))
                | {idea["source_paper"]})
            sy = idea.get("source_year")
            cur = kept[dup_idx].get("source_year")
            if sy is not None and (cur is None or sy < cur):
                kept[dup_idx]["source_year"] = sy
        else:
            kept.append({**idea, "mention_papers": [idea["source_paper"]]})
            kept_toks.append(tk)
    return kept


# ---- 外部证据链：S2 → OpenAlex → arXiv（单源失败/无可用结果静默下一个） ----

def future_checks(paper_ids: list[str], *, max_ideas: int = 8, progress=None) -> list[dict]:
    """外部最新进展核查：抽取 → 语义去重 → 多源查后续论文 → 证据判定。

    外部证据链 S2 → OpenAlex → arXiv（单源失败或无 year≥source_year 的可用条目
    静默下一个），按 title_norm 去重，证据记录 source。
    诚实性约定：无外部证据时 verdict=open_unverified（与「库内确认没人做」的
    open 区分——外部没查到 ≠ 不存在）；LLM 不可用时做规则初判（词元重叠 ≥0.5 →
    partial/0.4，verdict_source=rule，evidence 里明标规则来源），否则不冒充。"""
    ideas = _dedup_ideas(_extract_future_ideas(paper_ids))[:max_ideas]
    if progress:
        progress(f"extracted:{len(ideas)}")
    from ...rag import discovery as _disc

    out: list[dict] = []
    pending: list[int] = []
    for i, idea in enumerate(ideas):
        if progress:
            progress(f"external:{i + 1}/{len(ideas)}")
        sy = idea.get("source_year")
        ext: list[dict] = []
        seen_titles: set[str] = set()
        for name in ("s2", "openalex", "arxiv"):
            provider = getattr(_disc, f"_{name}_provider", None)
            if provider is None:
                continue
            try:
                r = provider(idea["idea_text"][:120], 5)
            except Exception as e:  # noqa: BLE001 —— 单源失败静默下一个
                logger.warning(f"future_check {name} 失败 → 下一源: {e}", module="insights")
                continue
            if not r or not r.get("ok"):
                continue
            got: list[dict] = []
            for e in r.get("entries") or []:
                tn = _disc.title_norm(e.get("title", "") or "")
                if not tn or tn in seen_titles:
                    continue
                y = _ext_year(e)
                if sy is not None:
                    if y < sy:               # 只保留不早于 idea 来源论文的进展
                        continue
                elif y <= 0:
                    continue
                seen_titles.add(tn)
                got.append({"title": e.get("title") or "", "year": y,
                            "citation_count": e.get("citation_count"),
                            "abstract": (e.get("abstract") or "")[:200],
                            "source": name})
            if got:
                ext.extend(got)
                break                        # 该源已有可用证据，不再叠加（避免重复/时延）
        ext = ext[:4]
        item = {**idea, "verdict": "open_unverified", "confidence": 0.0,
                "verdict_source": "", "external": ext, "reason": ""}
        if ext:
            pending.append(i)
        else:
            item["reason"] = ("未获取到外部进展证据（S2/OpenAlex/arXiv 均无命中或断网）"
                              "→ 未验证，不冒充已排除")
        out.append(item)

    # LLM 判定（有外部证据的）
    if pending and llm.available():
        try:
            system, pv = _resolve("insights", "system_future_check",
                                  "你是学术进展核查员。输出 JSON checks。")
            lines = []
            for i in pending:
                ev = "；".join(f"[{e['title'][:60]} ({e['year']})] {e['abstract'][:100]}"
                               for e in out[i]["external"]) or "（无）"
                lines.append(f'{{"id":{i},"idea":{json.dumps(out[i]["idea_text"], ensure_ascii=False)},'
                             f'"external":{json.dumps(ev, ensure_ascii=False)}}}')
            data = llm.chat_json_validated(
                [{"role": "system", "content": system},
                 {"role": "user", "content": f"<ideas>\n[{', '.join(lines)}]\n</ideas>"}],
                FutureCheckList, retries=1, module="future_check",
                audit_prompt=out[pending[0]]["idea_text"][:200], prompt_version=pv,
                temperature=0.0)
            by_id = {int(c["id"]): c for c in (data or {}).get("checks", [])
                     if c.get("verdict") in ("solved", "partial", "open")}
            for i in pending:
                c = by_id.get(i)
                if c:
                    out[i]["verdict"] = c["verdict"]
                    out[i]["confidence"] = min(1.0, max(0.0, float(c.get("confidence", 0.5))))
                    out[i]["reason"] = c.get("reason", "")
                    out[i]["verdict_source"] = "llm"
        except Exception as e:  # noqa: BLE001 —— 判定失败 → 规则初判兜底
            logger.warning(f"future_check 判定失败 → 规则初判兜底: {e}", module="insights")

    # 规则初判兜底：LLM 不可用/未给出结论时，只对有外部证据的条目，明标规则来源
    for i in pending:
        if out[i]["verdict"] != "open_unverified":
            continue
        rv = _rule_verdict(out[i]["idea_text"], out[i]["external"])
        if rv is None:
            out[i]["reason"] = ("有外部候选论文，但 LLM 未参与且 idea 与证据词元重叠 < "
                                f"{_RULE_TOKEN_OVERLAP} → 未验证，不冒充已排除")
            continue
        verdict, conf, reason = rv
        out[i]["verdict"] = verdict
        out[i]["confidence"] = conf
        out[i]["reason"] = reason
        out[i]["verdict_source"] = "rule"
        # verdict_source 落 evidence JSON（graph_routes 落库 evidence=external[]）
        for ev in out[i]["external"]:
            ev["verdict_source"] = "rule"
    return out


# ---- 外部证据链：S2 → OpenAlex → arXiv（单源失败/无可用结果静默下一个） ----

def _ext_year(entry: dict) -> int:
    raw = entry.get("year")
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        m = re.search(r"\b(19|20)\d{2}\b", str(raw or ""))
        return int(m.group(0)) if m else 0


_RULE_TOKEN_OVERLAP = 0.5


def _rule_overlap(idea_text: str, external: list[dict]) -> float:
    """idea 词元被外部 title+abstract 覆盖的比例（去停用词，0~1）。"""
    it = _rule_tokens(idea_text)
    if not it:
        return 0.0
    best = 0.0
    for e in external:
        et = _rule_tokens(f"{e.get('title') or ''} {e.get('abstract') or ''}")
        if not et:
            continue
        best = max(best, len(it & et) / len(it))
    return best


def _rule_verdict(idea_text: str, external: list[dict]) -> tuple[str, float, str] | None:
    """LLM 不可用/失败时的规则初判：词元重叠 ≥0.5 → partial（置信度 0.4，明标规则）。"""
    overlap = _rule_overlap(idea_text, external)
    if overlap >= _RULE_TOKEN_OVERLAP:
        msg = (f"规则初判：idea 与外部证据 title+abstract 词元重叠 {overlap:.2f} ≥ "
               f"{_RULE_TOKEN_OVERLAP} → partial（LLM 未参与，置信度 0.4）")
        return ("partial", 0.4, msg)
    return None


