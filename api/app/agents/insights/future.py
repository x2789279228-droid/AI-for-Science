"""Future Work 抽取与去重过滤（R6 自 insights.py 逐字迁出）：尾章识别 → 可执行句过滤 → 语义去重 → future_works。"""
from __future__ import annotations

import json
import re

from ... import db
from ...llm import client as llm
from ...llm.prompts import resolve as _resolve
from ...llm.schemas import FutureWorkList, IdeaVerdictList
from ...log import logger
from ...rag.answering import validate_citations
from ...rag.indexing import hybrid_search
from ...rag.verify import verify_claims
from ..tools import _citation_graph
from . import common, dynamics

# ---------- 社区综述（洞察也抗幻觉） ----------

def community_summary(paper_ids: list[str], community_id: int) -> dict:
    """top3 pagerank 论文 → kb_search 证据 → [E#] 强制引用综述 → L1 后验 + ClaimTrace。"""
    raw = _citation_graph(paper_ids)
    g = common.enrich(raw)
    members = [n for n in g["nodes"] if n["community"] == community_id]
    if not members:
        return {"error": f"community_{community_id}_not_found"}
    top3 = [m["paper_id"] for m in sorted(members, key=lambda x: -x["pagerank"])[:3]]
    # 图谱动态化：本社区的演化线 / 经过它的研究主线 / 成员影响力趋势（计算结果，非文献证据）
    # ——「奠基期 → 发展期 → 近期」据此落到真实年份，而不是让模型凭空分阶段
    def pid(n: dict) -> str:
        return n.get("paper_id") or n.get("id")     # enrich 产物 / 原料图的节点键
    titles = {pid(n): n.get("title", "") for n in g["nodes"]}
    dyn = dynamics.compute(raw, {pid(n): n.get("year") for n in g["nodes"]},
                           {pid(n): n.get("community", 0) for n in g["nodes"]}, list(paper_ids))
    dyn_text = dynamics.thread_text(dyn, community_id, titles)
    dyn_block = f"\n\n<dynamics>\n{dyn_text}\n</dynamics>" if dyn_text else ""

    hits: list[dict] = []
    for pid in top3:
        title = next((m["title"] for m in members if m["paper_id"] == pid), "")
        r = hybrid_search([pid], title or "main contribution", top_k=4)
        hits.extend(r.get("hits", [])[:4])

    # Evidence Pack 编号制（复用 answering.format_context）
    from ...rag.answering import format_context
    context, eid_map = format_context(hits)

    system, pv = _resolve("insights", "system_community",
                          "你是学术脉络综述作者。每句带 [E#] 引用；证据不足如实说明。")
    years = sorted([m["year"] for m in members if m["year"] is not None])
    res = llm.chat(
        [{"role": "system", "content": system},
         {"role": "user", "content":
             f"<community>\n论文数 {len(members)}，年份跨度 {years[0] if years else '?'}-"
             f"{years[-1] if years else '?'}，代表作（PageRank top3）："
             f"{[m['title'][:40] for m in sorted(members, key=lambda x: -x['pagerank'])[:3]]}\n"
             f"</community>{dyn_block}\n\n<context>\n{context[:8000]}\n</context>\n\n"
             f"请写三阶段演进综述。"}],
        temperature=0.2, max_tokens=800, module="community_summary",
        audit_prompt=f"community {community_id}", prompt_version=pv)
    answer = res.get("text", "")
    guardrails: list[str] = []
    if not answer:
        return {"summary": "（LLM 不可用，无法生成综述）", "claims": [], "anchors": {},
                "guardrails": ["llm_unavailable_fallback"]}
    answer, g1 = validate_citations(answer, eid_map)
    guardrails += g1
    claims, _ = llm_claims_safe(answer, hits)
    claims, g2 = verify_claims(claims, eid_map)
    guardrails += g2
    # V1 校验总线：future_check 产物证据清单（失败不阻断综述交付）
    from ...config import settings as _settings
    from ...verification import bus as verification_bus
    from ...verification.models import VerificationResult
    if _settings.verification_manifest:
        try:
            verification_bus.seal_artifact(
                VerificationResult(artifact_type="future_check", claims=claims,
                                   guardrails=guardrails, eid_map=eid_map),
                text=answer, eid_map=eid_map,
                model=(llm._endpoint() or ("", "", ""))[2], prompt_version=pv)
        except Exception:  # noqa: BLE001
            guardrails.append("artifact_seal_failed")
    from ...rag.answering import build_anchors
    return {"summary": answer, "claims": claims,
            "anchors": build_anchors(eid_map), "guardrails": guardrails}


def llm_claims_safe(answer: str, hits: list[dict]) -> tuple[list[dict], dict[int, dict]]:
    from ...rag.answering import llm_claims
    try:
        return llm_claims(answer, hits)
    except Exception:  # noqa: BLE001 —— ClaimTrace 失败不阻塞综述交付
        return [], {}


# ---------- Future Work 去重过滤 ----------

# future 关键句：只认明确的 future 意图短语。裸 "further"/"remains" 会把
# "Our major contribution is further generalizing…"/"remains competitive" 这类
# 贡献总结句当 future work（真实语料实证噪声），因此收紧为短语级匹配。
_FUTURE_KEYWORDS = ("future work", "future works", "future direction", "future research",
                    "future study", "future studies", "future investigation",
                    "future exploration", "future extension", "future applications",
                    "in the future", "we plan", "we intend", "we leave",
                    "further work", "further research", "further study",
                    "further investigation", "further explore", "further exploration",
                    "remains to be", "remains open", "remains unclear",
                    "remains challenging", "remains unexplored", "remains an open")
_FUTURE_ZH = ("未来工作", "后续研究", "进一步", "有待")

_TAIL_SECTIONS = ("conclusion", "limitation", "discussion", "future", "concluding")
_TAIL_SECTIONS_ZH = ("结论", "局限", "讨论", "展望", "总结")
_TAIL_HEAD_RE = re.compile(r"(conclusion|concluding|limitation|discussion|future|"
                           r"结论|局限|讨论|展望|总结)", re.IGNORECASE)
# 后区边界：References/Appendix/Acknowledgements/Index 之后不再是论文尾章
_BACKMATTER_HEAD_RE = re.compile(
    r"\b(references|bibliography|appendix|appendices|acknowledg\w*|index|notation|glossary)\b",
    re.IGNORECASE)
# 附录编号标题（"A.5 Discussion and Analysis"）：不能当论文尾章用
_APPENDIX_LABEL_RE = re.compile(r"^\s*[A-Z](?:\s*\.\s*\d+)*\.?\s+[A-Z]")
# 非 actionable 句（真实语料噪声实证）：附录指路/更形式化分析/纯引用行
_NON_ACTIONABLE_RE = re.compile(
    r"please\s+refer|refer\s+(?:the\s+reader\s+)?to\s+(?:the\s+)?"
    r"(?:appendix|appendices|supplementary|supp\.)"
    r"|for\s+(?:more|further)\s+(?:formal\s+|detailed\s+|comprehensive\s+|thorough\s+)?"
    r"(?:analysis|details?|discussion|information|results?)"
    r"|see\s+(?:the\s+)?(?:appendix|appendices|supplementary)"
    r"|(?:in|given\s+in|shown\s+in|presented\s+in|described\s+in)\s+(?:the\s+)?"
    r"(?:appendix|appendices)"
    r"|appendix\s+[A-Z0-9]"
    r"|we\s+(?:discuss|present|detail|describe|summari[sz]e)\s+(?:the\s+|our\s+)?"
    r"(?:limitations?|future\s+(?:work|directions?))"
    r"|we\s+hope\s+(?:our|this)\s+(?:work|paper)\s+inspires?"
    r"|^(?:there\s+are\s+)?(?:many|several)\s+(?:directions|avenues)\s+for\s+future"
    r"|详细(?:内容|推导|分析|结果)?(?:请)?见|见附录|参见附录|附录",
    re.IGNORECASE)


def _plain_block_text(text: str) -> str:
    """PDF 文本清洗：连字符跨行合词、空白归一。"""
    t = re.sub(r"-\s*\n\s*", "", text or "")
    return re.sub(r"\s+", " ", t).strip()


def _split_sentences(text: str) -> list[str]:
    t = _plain_block_text(text)
    if not t:
        return []
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\"“‘])|(?<=[。！？])", t)
    return [p.strip() for p in parts if p.strip()]


def _section_has_tail(section: str) -> bool:
    s = (section or "").lower()
    return any(k in s for k in _TAIL_SECTIONS) or any(k in section for k in _TAIL_SECTIONS_ZH)


def _tail_blocks(docir: dict) -> list[dict]:
    """按 heading 块序列定位尾章（Conclusion/Limitation/Discussion/Future/Concluding）
    后续段落；无 heading（旧解析）才退到 section_path 尾章匹配。

    旧实现兜底取「末尾 6 块」——真实语料里那 6 块常是 References/Appendix 表格
    残片，是 "For more formal analysis…" 类噪声的根因，已移除。"""
    blocks = docir.get("blocks") or []
    if not blocks:
        return []
    heading_idx = [i for i, b in enumerate(blocks) if b.get("type") == "heading"]
    if not heading_idx:
        out = [b for b in blocks if b.get("type") == "paragraph"
               and _section_has_tail(b.get("section_path") or "")]
        return out[:8]
    boundary = len(blocks)
    for i in heading_idx:
        if _BACKMATTER_HEAD_RE.search(blocks[i].get("text") or ""):
            boundary = i
            break
    tail_starts = [
        i for i in heading_idx
        if i < boundary
        and _TAIL_HEAD_RE.search(blocks[i].get("text") or "")
        and not _APPENDIX_LABEL_RE.match((blocks[i].get("text") or "").strip())]
    if not tail_starts:
        return []
    out: list[dict] = []
    for b in blocks[tail_starts[-1] + 1:]:
        if b.get("type") == "heading":
            break               # 只取该尾章标题后的连续段落
        if b.get("type") == "paragraph" and (b.get("text") or "").strip():
            out.append(b)
        if len(out) >= 8:
            break
    return out


def _is_actionable_future_sentence(sent: str) -> bool:
    """尾章句子 → 是否可执行的 future/limitation 句（过滤附录指路与引用行）。"""
    s = (sent or "").strip()
    if len(s) < 25:
        return False
    low = s.lower()
    if _NON_ACTIONABLE_RE.search(s):
        return False
    # 参考文献条目：以 [n]/[KEY] 开头
    if re.match(r"^\s*(?:\[\d{1,3}\]|\[[A-Za-z][A-Za-z0-9+._\-]{0,15}\])", s):
        return False
    # 纯引用/书目行特征
    if re.search(r"(arxiv preprint|in proceedings|in advances in|pp\.\s*\d+\s*[-–]\s*\d+)",
                 low):
        return False
    # 表格/公式残片：可读词太少
    if len(re.sub(r"[\W\d_]", "", s)) < 12:
        return False
    return any(k in low for k in _FUTURE_KEYWORDS) or any(k in s for k in _FUTURE_ZH)


def _extract_future_ideas(paper_ids: list[str]) -> list[dict]:
    """尾章抽取：规则（future 关键句）→ LLM 批量概括（失败逐句直用）。

    每条 idea 带 source_year（来自 _year_of：arXiv YYMM → pub_year → created_at），
    供 future_checks 的「只保留 year >= source_year」外部证据过滤。"""
    papers: dict[str, dict] = {}
    wanted = list(dict.fromkeys(paper_ids))
    if wanted:
        rows = db.query("SELECT id,arxiv_id,pub_year,created_at FROM papers WHERE id IN ("
                        f"{','.join('?' * len(wanted))})", tuple(wanted))
        papers = {r["id"]: dict(r) for r in rows}
    ideas: list[dict] = []
    for pid in paper_ids:
        docir = common._load_docir(pid)
        source_year = common._year_of(papers.get(pid, {}))
        cand: list[str] = []
        seen_sent: set[str] = set()
        for b in _tail_blocks(docir):
            for sent in _split_sentences(b.get("text") or ""):
                if not _is_actionable_future_sentence(sent):
                    continue
                sig = re.sub(r"\s+", " ", sent.lower())[:160]
                if sig in seen_sent:
                    continue
                seen_sent.add(sig)
                cand.append(sent[:300])
        if not cand:
            continue
        if llm.available():
            try:
                system, pv = _resolve("insights", "system_future_extract",
                                      "你是研究机会抽取器。输出 JSON ideas。")
                data = llm.chat_json_validated(
                    [{"role": "system", "content": system},
                     {"role": "user", "content":
                         f"<passages>\n{chr(10).join('- ' + c for c in cand[:12])}\n</passages>"}],
                    FutureWorkList, retries=1, module="future_extract",
                    audit_prompt=cand[0][:200], prompt_version=pv, temperature=0.0)
                got = [i["idea_text"] for i in (data or {}).get("ideas", []) if i.get("idea_text")]
                if got:
                    ideas.extend({"idea_text": t, "source_paper": pid,
                                  "source_year": source_year,
                                  "anchor": _anchor_of(docir, cand[0])} for t in got[:5])
                    continue
            except Exception as e:  # noqa: BLE001 —— LLM 概括失败 → 原句直用
                logger.warning(f"future 概括失败 → 原句直用: {e}", module="insights")
        ideas.extend({"idea_text": c, "source_paper": pid, "source_year": source_year,
                      "anchor": _anchor_of(docir, c)} for c in cand[:6])
    return ideas


def _anchor_of(docir: dict, sentence: str) -> dict:
    """句子 → {page, bbox} 锚点（命中块的首个匹配；扫描件 bbox 为全页占位）。"""
    low = sentence[:60].lower()
    for b in docir.get("blocks", []):
        if low and low in (b.get("text") or "").lower():
            return {"page": (b.get("page") or 0) + 1, "bbox": b.get("bbox") or [],
                    "section_path": b.get("section_path") or ""}
    return {"page": None, "bbox": [], "section_path": ""}


def future_works(paper_ids: list[str]) -> dict:
    """抽取 → 反向引用找后续 → 逐条判定 solved/partial/open。

    无后续论文引用的 idea 直接 open（没人跟进 = 缝隙还在，逻辑必然而非 LLM 猜测）。
    """
    ideas = _extract_future_ideas(paper_ids)
    graph = _citation_graph(paper_ids)
    successors: dict[str, list[str]] = {}
    for e in graph.get("edges", []):
        successors.setdefault(e["target"], []).append(e["source"])   # 反边：谁引用了它
    # 被引数（升序=越没人做越靠前）
    cited_count = {pid: len({s for s in v}) for pid, v in successors.items()}

    out: list[dict] = []
    pending: list[int] = []          # 需 LLM 判定的下标
    for i, idea in enumerate(ideas):
        src = idea["source_paper"]
        succ = list(dict.fromkeys(successors.get(src, [])))
        item = {**idea, "id": i, "successors": succ, "cited_count": cited_count.get(src, 0),
                "status": "open", "reason": "", "evidence": []}
        if succ:
            # 后续论文检索相关段落
            query = idea["idea_text"][:120]
            r = hybrid_search(succ[:4], query, top_k=3)
            item["evidence"] = [{"paper_id": h.get("paper_id"),
                                 "page": (h.get("page") or 0) + 1,
                                 "text": (h.get("text") or "")[:200]}
                                for h in r.get("hits", [])]
            pending.append(i)
        else:
            item["reason"] = "无库内后续论文引用该方向 → 缝隙仍在"
        out.append(item)

    # LLM 批量判定（有后续证据的）
    if pending and llm.available():
        try:
            system, pv = _resolve("insights", "system_future_judge",
                                  "你是研究缝隙判定器。输出 JSON verdicts。")
            lines = []
            for i in pending:
                ev = "；".join(f"[{e['paper_id'][:8]}] {e['text'][:120]}"
                               for e in out[i]["evidence"]) or "（无可依据段落）"
                lines.append(f'{{"id":{i},"idea":{json.dumps(out[i]["idea_text"], ensure_ascii=False)},'
                             f'"followup":{json.dumps(ev, ensure_ascii=False)}}}')
            data = llm.chat_json_validated(
                [{"role": "system", "content": system},
                 {"role": "user", "content": f"<ideas>\n[{', '.join(lines)}]\n</ideas>"}],
                IdeaVerdictList, retries=1, module="future_judge",
                audit_prompt=out[pending[0]]["idea_text"][:200], prompt_version=pv,
                temperature=0.0)
            by_id = {int(v["id"]): v for v in (data or {}).get("verdicts", [])
                     if v.get("verdict") in ("solved", "partial", "open")}
            for i in pending:
                v = by_id.get(i)
                if v:
                    out[i]["status"] = v["verdict"]
                    out[i]["reason"] = v.get("reason", "")
        except Exception as e:  # noqa: BLE001 —— 判定失败保持 open + 如实 reason
            logger.warning(f"future 判定失败 → 全部保持 open: {e}", module="insights")
            for i in pending:
                out[i]["reason"] = "（判定不可用，保守标记 open）"

    solved = [x for x in out if x["status"] in ("solved", "partial")]
    opened = sorted([x for x in out if x["status"] == "open"],
                    key=lambda x: x["cited_count"])   # 越没人做越靠前
    _tag_topic_bursts(opened, paper_ids)
    return {"solved": solved, "open": opened, "total": len(out)}


def _tag_topic_bursts(items: list[dict], paper_ids: list[str]) -> None:
    """「值得做的方向」× 主题爆发：想法文本命中的爆发词 → 标 topic_burst（所属主题是否正在升温）。

    缝隙仍在且所属主题正在爆发的方向更值得优先做。只读；失败静默（标签是锦上添花，
    不阻塞研究缝隙分析）。"""
    if not items:
        return
    try:
        corpus = dynamics.load_corpus(paper_ids)
        missing = (0.0 if not corpus["total_refs"] else
                   min(1.0, max(0.0, 1 - corpus["with_year_refs"] / corpus["total_refs"])))
        tags = dynamics.match_bursts([x.get("idea_text", "") for x in items],
                                     corpus["docs"], missing)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"研究缝隙 × 主题爆发标注失败 → 不加标签: {type(e).__name__}: {e}",
                       module="insights")
        return
    for item, hit in zip(items, tags, strict=True):
        if hit:
            item["topic_burst"] = hit


# ---------- 模块五 P0-2：整批领域综述 ----------

_SURVEY_SECTIONS = ["背景与问题", "时间线与演进", "方法族（社区）", "基石与边缘", "开放问题"]
