"""无幻觉论文框架（模块六 P0-2）：固定章节 + References 白名单 + 确定性后验。

核心防幻觉设计（不信任 LLM，只信代码校验）：
- 白名单只来自选中论文的 references 表 + 库内论文（Phase 0 后有真实
  authors/year/venue/doi 字段），绝不 LLM 生成文献条目；
- Round7 配额修复：按选中论文顺序每篇取前 20 条、总量 ≤60 且每篇保底 5 条
  （有则取）——旧实现 entries[:80] 会把第 3 篇选中论文的引用几乎全截掉；
- References 章节由代码从正文实际引用的 [R#] 确定性组装（无孤儿、无编造）；
- 每节起草后后验：非法 [R#] 剔除并记 guardrails；[E#] 缺证据 → 该句标警告；
- used<3 时用「补引」提示重试 1 次（只补 Intro/Related Work 引用句），
  仍不足记 guardrail refs_underused:N（前端如实标注，不强行凑引用）；
- 导出 MD：References 只列正文实际引用条目；未引用条目另列「未引用（未纳入
  正文）」且不带 [R#] 编号（旧实现把备选条目也印成 [R#] 编号，易被误认为正文引用）。
"""
from __future__ import annotations

import re

from .. import db
from ..llm import client as llm
from ..llm.prompts import resolve as _resolve
from ..rag.discovery import title_norm
from ..rag.indexing import hybrid_search

DEFAULT_SECTIONS = ["Abstract", "Introduction", "Related Work", "Method",
                    "Experiments", "Conclusion"]
_MIN_EVIDENCE = 3
_MAX_REFS = 60            # 白名单总量上限（与 prompt 全量容量一致：≤60 条全部喂给 LLM）
_PER_PAPER_REFS = 20      # 单篇选中论文配额
_MIN_REFS_PER_PAPER = 5   # 每篇至少纳入条数（有则取）
_RETRY_MIN_USED = 3       # 正文引用低于此值 → 触发一次「补引」重试并如实记 guardrail


# ---------- References 白名单 ----------

def _entry_key(e: dict) -> str:
    """去重键：doi → arxiv_id → title_norm 三级回落（全库真实字段）。"""
    if e.get("doi"):
        return f"doi:{str(e['doi']).lower()}"
    if e.get("arxiv_id"):
        return f"arxiv:{e['arxiv_id']}"
    return f"t:{title_norm(e.get('title', ''))}"


def build_reference_whitelist(paper_ids: list[str]) -> list[dict]:
    """候选 = 选中论文的 references + 库内论文本身；doi→arxiv→title_norm 去重。

    Round7 配额：按 paper_ids 顺序，每篇最多 20 条、总量 ≤60；第一轮每篇保底
    5 条（有则取，靠前论文优先），第二轮按顺序补到每篇 20 条，最后用库内论文
    兜底填满。条目字段全部来自库内真实数据；缺失字段留空并标注（不编造）。"""
    keys: set[str] = set()
    per_paper: list[list[dict]] = []

    def _try_add(e: dict, bucket: list[dict]) -> bool:
        k = _entry_key(e)
        if not k or k == "t:" or k in keys:
            return False
        bucket.append(e)
        keys.add(k)
        return True

    for pid in paper_ids:
        bucket: list[dict] = []
        for r in db.query(
                'SELECT title, authors, year, venue, arxiv_id, doi FROM "references" '
                "WHERE paper_id=? AND title != '' ORDER BY idx", (pid,)):
            _try_add({"title": r["title"] or "", "authors": r["authors"] or "",
                      "year": r["year"] or 0, "venue": r["venue"] or "",
                      "arxiv_id": (r["arxiv_id"] or "").strip(),
                      "doi": r["doi"] or ""}, bucket)
            if len(bucket) >= _PER_PAPER_REFS:
                break
        per_paper.append(bucket)

    # 第一轮：每篇保底 5 条（配额耗尽时靠前论文优先，符合「按选中顺序」语义）
    counts = [0] * len(per_paper)
    total = 0
    for i, bucket in enumerate(per_paper):
        take = min(_MIN_REFS_PER_PAPER, len(bucket), max(_MAX_REFS - total, 0))
        counts[i] = take
        total += take
    # 第二轮：按选中顺序补到每篇 20 条（总量 ≤60）
    for i, bucket in enumerate(per_paper):
        extra = min(_PER_PAPER_REFS - counts[i], len(bucket) - counts[i],
                    max(_MAX_REFS - total, 0))
        counts[i] += extra
        total += extra
    entries: list[dict] = []
    for i, bucket in enumerate(per_paper):
        entries.extend(bucket[:counts[i]])

    # 第三轮：库内论文本身作兜底候选，直到总量配额用尽
    if len(entries) < _MAX_REFS:
        for p in db.query("SELECT id, title, arxiv_id, pub_year, venue FROM papers "
                          "WHERE status='active'"):
            _try_add({"title": p["title"] or "", "authors": "",
                      "year": p["pub_year"] or 0, "venue": p["venue"] or "",
                      "arxiv_id": (p["arxiv_id"] or "").strip(), "doi": "",
                      "paper_id": p["id"]}, entries)
            if len(entries) >= _MAX_REFS:
                break

    out = entries[:_MAX_REFS]
    for i, e in enumerate(out, 1):
        e["ref_id"] = i
        e["missing_fields"] = [f for f in ("authors", "year", "venue")
                               if not e.get(f)] if not e.get("paper_id") else []
    return out


def _ref_fields(e: dict) -> str:
    """条目字段渲染：真实字段，缺失标注（绝不补编）。"""
    parts = [e.get("title") or "（标题缺失）"]
    if e.get("authors"):
        parts.append(e["authors"])
    parts.append(f"({e['year']})" if e.get("year") else "(年份缺失)")
    if e.get("venue"):
        parts.append(e["venue"])
    if e.get("arxiv_id"):
        parts.append(f"arXiv:{e['arxiv_id']}")
    if e.get("doi"):
        parts.append(e["doi"])
    return ". ".join(parts)


def _ref_line(e: dict) -> str:
    """References 条目（仅正文实际引用条目才带 [R#] 编号）。"""
    return f"[R{e['ref_id']}] " + _ref_fields(e)


def _unused_line(e: dict) -> str:
    """未引用备选条目：无 [R#] 编号（避免被误读为正文引用）。"""
    return "- " + _ref_fields(e)


# ---------- 分节起草与后验 ----------

_R_MARK = re.compile(r"\[R(\d{1,3})\]")
_E_MARK = re.compile(r"\[E(\d{1,3})\]")

_REF_CONSTRAINT = ("引用约束：Related Work/Introduction 两节至少引用 5 个不同 [R#]，"
                   "且只能从上方白名单取，禁止编造任何文献条目或编号。")


def _sanitize_section(text: str, whitelist: list[dict], eids: set[int]) -> tuple[str, list[str]]:
    """确定性后验：非法 [R#]（白名单外）整段标记剔除；[E#] 超界标记。"""
    guardrails: list[str] = []
    valid = {e["ref_id"] for e in whitelist}

    def _sub_r(m: re.Match) -> str:
        n = int(m.group(1))
        if n in valid:
            return m.group(0)
        guardrails.append(f"invalid_ref_R{n}_removed")
        return "（引用已剔除：白名单外）"

    text = _R_MARK.sub(_sub_r, text)

    def _sub_e(m: re.Match) -> str:
        n = int(m.group(1))
        if n in eids:
            return m.group(0)
        guardrails.append(f"invalid_evidence_E{n}_removed")
        return "（证据标记已剔除：超出证据包）"

    return _E_MARK.sub(_sub_e, text), guardrails


def _retry_citation_boost(idea: str, whitelist: list[dict], drafted: list[dict],
                          wl_text: str) -> list[str]:
    """used<3 补引重试（仅 1 次）：只向 Introduction / Related Work 追补引用句。
    返回新增 guardrails；正文就地追加，且仍走 _sanitize_section——编造 [R#] 必被剔除。"""
    targets = [s for s in drafted
               if s["title"] in ("Introduction", "Related Work")
               and "待补" not in s["content"] and "LLM 不可用" not in s["content"]]
    if not targets:
        return []
    excerpt = "\n\n".join(f"## {s['title']}\n{s['content'][:1200]}" for s in targets)
    try:
        system, pv = _resolve(
            "copilot", "system_copilot_citation_boost",
            "你是学术写作助手。只为已有章节补充文献引用句，引用只能取自白名单 [R#]，禁止编造。")
        res = llm.chat(
            [{"role": "system", "content": system},
             {"role": "user", "content":
                 f"研究 idea：{idea}\n\n已有章节：\n{excerpt}\n\n"
                 f"<references>\n{wl_text}\n</references>\n\n"
                 "任务：为 Introduction 与 Related Work 各补 1-2 句文献引用句，"
                 "至少引用 2 个不同 [R#]，只能从白名单取，禁止编造。"
                 "严格按两行输出：\nIntroduction: <补充句>\nRelated Work: <补充句>\n"
                 "不需要补充的节输出空行，不要重复原文。"}],
            temperature=0.2, max_tokens=300, module="copilot_writing_retry",
            audit_prompt=f"{idea[:80]}/refs_boost", prompt_version=pv)
        text = (res.get("text") or "").strip()
    except Exception:  # noqa: BLE001 —— 补引失败不阻断主流程
        return ["refs_boost_failed"]
    if not text:
        return ["refs_boost_empty"]

    parsed: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*(Introduction|Related Work)\s*[:：]\s*(.+)$",
                     line, re.IGNORECASE)
        if m:
            parsed[m.group(1).strip().lower()] = m.group(2).strip()
    if not parsed:
        # 未按格式输出 → 整段并入 Related Work（仍经后验消毒，不会引入编造）
        first = next((s for s in targets if s["title"] == "Related Work"), targets[0])
        parsed[first["title"].lower()] = text[:600]

    guardrails: list[str] = []
    for s in targets:
        add = parsed.get(s["title"].lower())
        if not add:
            continue
        cleaned, g = _sanitize_section(add, whitelist, set())   # 补引句不允许 [E#]
        guardrails += g
        if cleaned.strip():
            s["content"] = f"{s['content']}\n\n{cleaned.strip()}"
            cited = sorted({int(m.group(1)) for m in _R_MARK.finditer(cleaned)})
            s["cited_refs"] = sorted(set(s.get("cited_refs") or []) | set(cited))
    return guardrails


def writing_framework(idea: str, paper_ids: list[str], *,
                      sections: list[str] | None = None, progress=None) -> dict:
    """生成论文框架：大纲 → 分节（证据包 → LLM 起草 → 后验）→ 确定性 References。"""
    from ..rag.answering import format_context

    secs = [s for s in (sections or DEFAULT_SECTIONS) if s] or DEFAULT_SECTIONS
    whitelist = build_reference_whitelist(paper_ids)
    if not whitelist:
        return {"error": "whitelist_empty:选中论文无可用的真实参考文献（先完成解析）"}

    valid_ids = {e["ref_id"] for e in whitelist}
    # Round7：白名单已 ≤60 条，全量喂给 LLM（旧实现只喂前 60 条，配套 80 条配额）
    wl_text = "\n".join(f"[R{e['ref_id']}] {e['title'][:80]}"
                        + (f"（{e['year']}）" if e.get("year") else "")
                        for e in whitelist)
    drafted: list[dict] = []
    guardrails_all: list[str] = []
    evidence_by_section: dict[str, dict] = {}

    for name in secs:
        if progress:
            progress(name)
        hits = hybrid_search(paper_ids, f"{idea} {name}", top_k=5).get("hits", [])
        if len(hits) < _MIN_EVIDENCE:
            drafted.append({"title": name, "content": "待补：证据不足（库内相关证据 < 3 条，"
                            "宁缺毋滥——请补充相关论文入库或缩小 idea 范围）",
                            "cited_refs": [], "evidence_count": len(hits)})
            continue
        context, eid_map = format_context(hits)
        evidence_by_section[name] = {"context": context, "eid_map": eid_map}
        if not llm.available():
            drafted.append({"title": name, "content": "（LLM 不可用，正文待生成；证据已就绪）",
                            "cited_refs": [], "evidence_count": len(hits)})
            continue
        system, pv = _resolve("copilot", "system_copilot_section",
                              "你是学术论文写作助手。只写证据支撑的内容，引用只用白名单 [R#]。")
        res = llm.chat(
            [{"role": "system", "content": system},
             {"role": "user", "content":
                 f"研究 idea：{idea}\n章节：{name}\n\n<references>\n{wl_text}\n</references>\n\n"
                 f"<evidence>\n{context[:6000]}\n</evidence>\n{_REF_CONSTRAINT}\n请写该章节草稿。"}],
            temperature=0.2, max_tokens=800, module="copilot_writing",
            audit_prompt=f"{idea[:80]}/{name}", prompt_version=pv)
        text = (res.get("text") or "").strip() or "（生成失败，待补）"
        text, g = _sanitize_section(text, whitelist, set(eid_map.keys()))
        guardrails_all += g
        cited = sorted({int(m.group(1)) for m in _R_MARK.finditer(text)
                        if int(m.group(1)) in valid_ids})
        drafted.append({"title": name, "content": text, "cited_refs": cited,
                        "evidence_count": len(hits)})

    def _cited_now() -> set[int]:
        return {int(m.group(1)) for s in drafted for m in _R_MARK.finditer(s["content"])
                if int(m.group(1)) in valid_ids}

    cited_refs = _cited_now()
    used = [e for e in whitelist if e["ref_id"] in cited_refs]
    if len(used) < _RETRY_MIN_USED and llm.available():
        # 真实 LLM 归档 used=0~2 近乎空集 → 补引重试 1 次（只补 Intro / Related Work 引用句）
        guardrails_all += _retry_citation_boost(idea, whitelist, drafted, wl_text)
        cited_refs = _cited_now()
        used = [e for e in whitelist if e["ref_id"] in cited_refs]
    if len(used) < _RETRY_MIN_USED:
        guardrails_all.append(f"refs_underused:{len(used)}")   # 前端如实展示「引用不足」

    unused = [e for e in whitelist if e["ref_id"] not in cited_refs]
    references_md = "\n".join(_ref_line(e) for e in used) or "（正文暂未引用任何白名单文献）"
    drafted.append({"title": "References", "content": references_md,
                    "cited_refs": sorted(cited_refs), "deterministic": True})

    outline = {"idea": idea, "sections": secs, "papers": len(paper_ids),
               "whitelist_size": len(whitelist), "refs_used": len(used)}
    content_md = (f"# {idea[:60]}\n\n"
                  + "\n\n".join(f"## {s['title']}\n\n{s['content']}" for s in drafted))
    if unused:
        # 未引用条目单独成节、不带 [R#] 编号（避免导出稿被误读为正文引用）
        shown = unused[:20]
        content_md += ("\n\n## 未引用（未纳入正文）\n\n"
                       + "\n".join(_unused_line(e) for e in shown))
        if len(unused) > len(shown):
            content_md += f"\n\n（另有 {len(unused) - len(shown)} 条未引用白名单条目未展示）"
    return {"outline": outline, "sections": drafted,
            "references": {"used": used, "unused_count": len(unused),
                           "whitelist_size": len(whitelist)},
            "content_md": content_md, "guardrails": guardrails_all}


# ---------- V6（纵向拓展方针）· 可验证写作：计划 → 校验起草 → 续跑 ----------

_V6_EVIDENCE_CAP = 8      # 每节证据上限（llm_claims 内部 6000 字截断，方案 V6 注意事项）
_REWRITE_ROUNDS = 2       # 未支持句定向改写轮数上限


def writing_plan(idea: str, paper_ids: list[str], *,
                 sections: list[str] | None = None) -> dict:
    """V6 步骤 1：LLM 视角 + 每节子问题（严格 JSON）→ 逐问题 hybrid_search →
    证据池按 chunk_id 去重（每节 ≤8 条）。**提纲只产出不起草**——落库
    status=planned，用户确认后才走 draft（copilot_routes）。LLM 不可用/解析失败
    回退规则计划（节 × idea 作为子问题），guardrail 如实记录。"""
    secs = [s for s in (sections or DEFAULT_SECTIONS) if s] or DEFAULT_SECTIONS
    guardrails: list[str] = []
    plan_secs: list[dict] = []
    perspectives: list[str] = []
    if llm.available():
        try:
            from ..llm.schemas import WritingPlanSpec
            system, pv = _resolve(
                "copilot", "system_copilot_plan",
                "你是学术写作规划器。只输出 JSON。")
            res = llm.chat_json_validated(
                [{"role": "system", "content": system},
                 {"role": "user", "content":
                     f"研究 idea：{idea}\n章节：{('、'.join(secs))}\n\n"
                     "任务：给 2-3 个可行写作视角；为每个章节拟 2-3 个可用库内证据回答的"
                     "具体子问题（不要泛泛而谈）。"
                     '输出 JSON：{"perspectives":["…"],"sections":'
                     '[{"title":"章节名","questions":["…"]}]}}，title 必须取自给定章节。'}],
                WritingPlanSpec, retries=1, module="copilot_plan",
                audit_prompt=idea[:200], temperature=0.2, max_tokens=900,
                prompt_version=pv)
            if res:
                perspectives = [p for p in res.get("perspectives", []) if p][:3]
                by_title = {s["title"]: s["questions"] for s in res.get("sections", [])
                            if s.get("title") in secs and s.get("questions")}
                plan_secs = [{"title": t, "questions": by_title.get(t, [])} for t in secs]
                if not any(s["questions"] for s in plan_secs):
                    plan_secs = []
        except Exception:  # noqa: BLE001 —— 计划失败回退规则路径
            guardrails.append("plan_llm_failed")
    if not plan_secs:
        guardrails.append("plan_rule_fallback")
        plan_secs = [{"title": t, "questions": [f"{idea} {t}"]} for t in secs]

    # 证据池：逐节逐问题检索，chunk_id 去重，每节上限 _V6_EVIDENCE_CAP
    for s in plan_secs:
        pool: dict[str, dict] = {}
        for q in (s["questions"] or [f"{idea} {s['title']}"]):
            for h in hybrid_search(paper_ids, q, top_k=3).get("hits", []):
                cid = h.get("chunk_id") or f"{h.get('paper_id')}:{h.get('page')}"
                if cid not in pool:
                    pool[cid] = h
        ev = list(pool.values())[:_V6_EVIDENCE_CAP]
        s["evidence"] = ev
        s["evidence_count"] = len(ev)
    return {"idea": idea, "sections": plan_secs, "perspectives": perspectives,
            "guardrails": guardrails}


def _split_sentences(text: str) -> list[str]:
    """按句切分（保留句末标点；换行也作为边界）——改写定位的句级单元。"""
    parts = re.split(r"(?<=[。！？.!?])\s*|\n+", str(text or ""))
    return [p for p in parts if p and p.strip()]


def _find_rewrite_target(text: str, claim_text: str) -> str | None:
    """正文里与 claim 文本最相似且 ≥0.6 的句子（逐字子串）；找不到返回 None。"""
    from ..rag.claims.extract import normalize_claim_text, text_similarity
    target_norm = normalize_claim_text(claim_text)
    if not target_norm:
        return None
    best, best_sim = None, 0.0
    for sent in _split_sentences(text):
        sim = text_similarity(normalize_claim_text(sent), target_norm)
        if sim > best_sim:
            best, best_sim = sent, sim
    if best is None or best_sim < 0.6:
        return None
    return best if best in text else None


def _rewrite_unsupported(idea: str, section_title: str, text: str, res,
                         whitelist: list[dict], eid_map: dict[int, dict], *,
                         progress=None, prompt_version: str = ""):
    """V6 步骤 2 后半：未支持句定向改写（1-2 轮）——只动未支持句，其余字节不变。

    F4 修复一轮：正文按句定位（与 claim 文本相似度最高且 ≥0.6 的句子），old 在正文
    才替换、不追加任何标记；找不到原句 → guardrail rewrite_target_missing（不再拼
    「（此句已按证据保守化改写）」污染正文）。返回 (text, VerificationResult, guardrails)。"""
    guardrails: list[str] = []
    rounds = 0
    claims = res.claims
    while rounds < _REWRITE_ROUNDS:
        unsup = [c for c in claims if c.get("status") == "unsupported"
                 and c.get("support")]
        if not unsup or not llm.available():
            break
        rounds += 1
        if progress:
            progress(f"{section_title}·改写#{rounds}")
        sentences = "\n".join(f"- {c['text']}" for c in unsup)
        try:
            system, pv = _resolve(
                "copilot", "system_copilot_rewrite",
                "你是学术写作修订器。只改写列出的句子，其余内容一字不动。")
            chat_res = llm.chat(
                [{"role": "system", "content": system},
                 {"role": "user", "content":
                     f"研究 idea：{idea}\n章节：{section_title}\n\n"
                     f"以下句子经校验未获证据支持，请基于原句重写为证据可支撑的保守表述"
                     f"（去掉无依据的数值/断言，保留可支撑部分），或改写为明确的「证据未直接"
                     f"说明」表述：\n{sentences}\n\n严格按行输出，每行一个改写句，顺序与输入一致。"}],
                temperature=0.2, max_tokens=600, module="copilot_writing_rewrite",
                audit_prompt=f"{idea[:60]}/{section_title}/rw{rounds}", prompt_version=pv)
            lines = [ln.strip("-• ").strip() for ln in (chat_res.get("text") or "").splitlines()
                     if ln.strip("-• ").strip()]
        except Exception:  # noqa: BLE001 —— 改写失败如实记，原句保留
            guardrails.append(f"rewrite_round{rounds}_failed")
            break
        if len(lines) != len(unsup):
            guardrails.append(f"rewrite_round{rounds}_shape_mismatch")
            break
        missing_targets = 0
        for c, new_s in zip(unsup, lines):
            if not new_s:
                continue
            target = _find_rewrite_target(text, str(c.get("text") or ""))
            if not target or target not in text:
                missing_targets += 1
                continue
            text = text.replace(target, new_s, 1)   # old 在正文才替换，不追加标记
        if missing_targets:
            guardrails.append("rewrite_target_missing")
        # 就地重校验（V1 总线同一条流水；轮数计入 rewrite guardrails）
        text, g2 = _sanitize_section(text, whitelist, set(eid_map.keys()))
        guardrails += g2
        hits = _hits_from_eid_map(eid_map)
        res = _verify_text(text, hits, prompt_version=prompt_version)
        claims = res.claims
    return text, res, guardrails


def _hits_from_eid_map(eid_map: dict[int, dict]) -> list[dict]:
    """eid_map → hits（verify/llm_claims 的输入形状）。"""
    out = []
    for i, h in sorted(eid_map.items()):
        out.append({"text": h.get("text", ""), "page": h.get("page", 0),
                    "section_path": h.get("section_path", ""),
                    "chunk_id": h.get("chunk_id", ""), "paper_id": h.get("paper_id", "")})
    return out


def _verify_text(text: str, hits: list[dict], *,
                 thread_id: str = "", prompt_version: str = ""):
    """V1 总线同一条流水（llm_claims → verify_claims），返回 VerificationResult（F4）。

    thread_id 非空且 settings.verification_manifest 开时 seal（artifacts 行）；
    写作节走 writing_section 类型——persist_claims 只接 answer，写作节不进论断图谱。"""
    from ..config import settings
    from ..verification import bus as verification_bus
    res = verification_bus.verify_artifact("writing_section", text, hits,
                                           prompt_version=prompt_version)
    if thread_id and settings.verification_manifest:
        try:
            verification_bus.seal_artifact(res, text=text, eid_map=res.eid_map,
                                           thread_id=thread_id,
                                           prompt_version=prompt_version)
        except Exception:  # noqa: BLE001, S110 —— 清单失败不阻断写作
            pass
    return res


def check_cross_section(drafted: list[dict], claims_by_section: dict[str, list[dict]]) -> dict:
    """V6 步骤 3：跨节一致性——重复论断（相似 ≥0.9）与数值冲突，**只标记不合并**。"""
    from ..rag.claims.extract import text_similarity
    from ..rag.claims.relations import rule_relation
    marks: list[dict] = []
    titles = [s["title"] for s in drafted if s.get("title") != "References"]
    for i, a in enumerate(titles):
        for b in titles[i + 1:]:
            for ca in claims_by_section.get(a, []):
                for cb in claims_by_section.get(b, []):
                    sim = text_similarity(str(ca.get("text") or ""), str(cb.get("text") or ""))
                    if sim >= 0.9:
                        marks.append({"kind": "duplicate", "sections": [a, b],
                                      "text_a": ca.get("text"), "text_b": cb.get("text"),
                                      "sim": round(sim, 3)})
                    else:
                        rel = rule_relation(str(ca.get("text") or ""), str(cb.get("text") or ""))
                        if rel and rel["relation"] == "contradicts":
                            marks.append({"kind": "conflict", "sections": [a, b],
                                          "text_a": ca.get("text"), "text_b": cb.get("text")})
    return {"marks": marks}


def draft_verified_sections(idea: str, paper_ids: list[str],
                            plan_sections: list[dict], *,
                            whitelist: list[dict] | None = None,
                            progress=None, done_titles: set[str] | None = None,
                            claims_by_section: dict[str, list[dict]] | None = None,
                            guardrails_all: list[str] | None = None,
                            draft_id: str = "", on_section=None) -> dict:
    """V6 步骤 2：分节「[E#] 生成 → V1 总线校验 → 未支持句定向改写」。

    done_titles（续跑口径）：已完成节**字节不变、0 次 LLM**，直接沿用既有内容；
    claims_by_section/guardrails_all（续跑口径）：沿用已有产物，新节增量并入。
    References 仍由代码从实际引用 [R#] 确定性组装（与 writing_framework 同款）。"""
    whitelist = whitelist if whitelist is not None else build_reference_whitelist(paper_ids)
    if not whitelist:
        return {"error": "whitelist_empty:选中论文无可用的真实参考文献（先完成解析）"}
    valid_ids = {e["ref_id"] for e in whitelist}
    wl_text = "\n".join(f"[R{e['ref_id']}] {e['title'][:80]}"
                        + (f"（{e['year']}）" if e.get("year") else "")
                        for e in whitelist)
    done_titles = set(done_titles or set())
    drafted: list[dict] = [s for s in (claims_by_section or {}).get("__drafted__", [])
                           if s.get("title") != "References"]
    claims_by_section = {k: v for k, v in (claims_by_section or {}).items()
                         if k != "__drafted__"}
    guardrails_all = list(guardrails_all or [])
    pv_used = ""

    for sec in plan_sections:
        name = sec["title"]
        if name in done_titles:
            continue   # 续跑：已完成节字节不变（含 References 之外的全部内容）
        if progress:
            progress(name)
        hits = (sec.get("evidence") or [])[:_V6_EVIDENCE_CAP]
        if len(hits) < _MIN_EVIDENCE:
            drafted.append({"title": name, "content": "待补：证据不足（库内相关证据 < 3 条，"
                            "宁缺毋滥——请补充相关论文入库或缩小 idea 范围）",
                            "cited_refs": [], "evidence_count": len(hits),
                            "status": "no_evidence"})
            if on_section is not None:
                on_section({"sections": list(drafted),
                            "claims_by_section": dict(claims_by_section),
                            "coverage": {s["title"]: s.get("coverage") for s in drafted
                                         if s.get("coverage")},
                            "guardrails": list(guardrails_all)})
            continue
        context, eid_map = _fmt(hits)
        if not llm.available():
            drafted.append({"title": name, "content": "（LLM 不可用，正文待生成；证据已就绪）",
                            "cited_refs": [], "evidence_count": len(hits),
                            "status": "llm_off"})
            if on_section is not None:
                on_section({"sections": list(drafted),
                            "claims_by_section": dict(claims_by_section),
                            "coverage": {s["title"]: s.get("coverage") for s in drafted
                                         if s.get("coverage")},
                            "guardrails": list(guardrails_all)})
            continue
        system, pv = _resolve("copilot", "system_copilot_section_v6",
                              "你是学术论文写作助手。每个事实性论断句末紧跟 [E编号] 引用，"
                              "编号取自证据标签；文献引用只用白名单 [R#]。")
        pv_used = pv
        chat_res = llm.chat(
            [{"role": "system", "content": system},
             {"role": "user", "content":
                 f"研究 idea：{idea}\n章节：{name}\n子问题：{'；'.join(sec.get('questions') or [])}\n\n"
                 f"<references>\n{wl_text}\n</references>\n\n"
                 f"<evidence>\n{context[:6000]}\n</evidence>\n{_REF_CONSTRAINT}\n"
                 "请写该章节草稿（每个事实句带 [E编号]）。"}],
            temperature=0.2, max_tokens=800, module="copilot_writing_v6",
            audit_prompt=f"{idea[:80]}/{name}", prompt_version=pv)
        text = (chat_res.get("text") or "").strip() or "（生成失败，待补）"
        text, g = _sanitize_section(text, whitelist, set(eid_map.keys()))
        guardrails_all += g
        # V1 总线：同一条 llm_claims → verify_claims 流水（不重写、不新增语义）
        res = _verify_text(text, _hits_from_eid_map(eid_map), prompt_version=pv)
        # 未支持句定向改写（只动未支持句，1-2 轮）
        text, res, gr = _rewrite_unsupported(idea, name, text, res,
                                             whitelist, eid_map, progress=progress,
                                             prompt_version=pv)
        claims = res.claims
        guardrails_all += gr
        # F4 每节 seal：writing_section 产物落 artifacts（thread_id=f"writing:{draft_id}"）；
        # persist_claims 只接 answer 类型 → 写作节不入论断图谱。
        from ..config import settings as _settings
        if _settings.verification_manifest:
            from ..log import logger as _logger
            from ..verification import bus as verification_bus
            try:
                verification_bus.seal_artifact(
                    res, text=text, eid_map=res.eid_map,
                    thread_id=f"writing:{draft_id}" if draft_id else "",
                    paper_ids=list(paper_ids), prompt_version=pv)
            except Exception as e:  # noqa: BLE001 —— 清单失败不阻断写作
                _logger.warning(f"写作节清单落库失败: {type(e).__name__}: {e}",
                                module="verify")
                guardrails_all.append("artifact_seal_failed")
        n_sup = sum(1 for c in claims if c.get("status") == "supported")
        cited = sorted({int(m.group(1)) for m in _R_MARK.finditer(text)
                        if int(m.group(1)) in valid_ids})
        drafted.append({"title": name, "content": text, "cited_refs": cited,
                        "evidence_count": len(hits), "status": "done",
                        "claims": claims,
                        "coverage": {"claims_n": len(claims), "supported_n": n_sup,
                                     "unsupported_n": sum(1 for c in claims
                                                          if c.get("status") == "unsupported"),
                                     "needs_check_n": sum(1 for c in claims
                                                          if c.get("status") == "needs_check")}})
        claims_by_section[name] = claims
        if on_section is not None:
            # F4 节级落库：每节完成即回调（路由 worker 落 sections/claims/coverage/
            # guardrails/steps、status=partial——中途被杀不丢已完成节）
            on_section({
                "sections": list(drafted),
                "claims_by_section": dict(claims_by_section),
                "coverage": {s["title"]: s.get("coverage") for s in drafted
                             if s.get("coverage")},
                "guardrails": list(guardrails_all),
            })

    def _cited_now() -> set[int]:
        return {int(m.group(1)) for s in drafted for m in _R_MARK.finditer(s["content"])
                if int(m.group(1)) in valid_ids}

    cited_refs = _cited_now()
    used = [e for e in whitelist if e["ref_id"] in cited_refs]
    unused = [e for e in whitelist if e["ref_id"] not in cited_refs]
    references_md = "\n".join(_ref_line(e) for e in used) or "（正文暂未引用任何白名单文献）"
    drafted.append({"title": "References", "content": references_md,
                    "cited_refs": sorted(cited_refs), "deterministic": True})

    # V6 步骤 3：跨节一致性——只标记不合并
    cross = check_cross_section(drafted, claims_by_section)
    if cross["marks"]:
        guardrails_all.append(f"cross_section_marks:{len(cross['marks'])}")

    outline = {"idea": idea, "sections": [s["title"] for s in drafted
                                          if s["title"] != "References"],
               "papers": len(paper_ids), "whitelist_size": len(whitelist),
               "refs_used": len(used)}
    content_md = (f"# {idea[:60]}\n\n"
                  + "\n\n".join(f"## {s['title']}\n\n{s['content']}" for s in drafted))
    coverage_all = {s["title"]: s.get("coverage") for s in drafted
                    if s.get("coverage")}
    return {"outline": outline, "sections": drafted,
            "references": {"used": used, "unused_count": len(unused),
                           "whitelist_size": len(whitelist)},
            "guardrails": guardrails_all, "claims_by_section": claims_by_section,
            "coverage": coverage_all, "cross_section": cross,
            "prompt_version": pv_used, "content_md": content_md}


def _fmt(hits: list[dict]) -> tuple[str, dict[int, dict]]:
    """format_context 的薄封装（import 放函数内防环——与 writing_framework 同款）。"""
    from ..rag.answering import format_context
    return format_context(hits)
