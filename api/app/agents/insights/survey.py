"""整批领域综述（R6 自 insights.py 逐字迁出）：证据包 + 五节结构 + ClaimTrace 校验（community_summary 由 graph_routes 直接调用）。"""
from __future__ import annotations

from ... import db
from ...config import settings as _settings
from ...llm import client as llm
from ...llm.prompts import resolve as _resolve
from ...rag.answering import validate_citations
from ...rag.indexing import hybrid_search
from ...rag.kg import communities as _kg_communities
from ...rag.verify import verify_claims
from ...verification import bus as verification_bus
from ..tools import _citation_graph
from . import common, dynamics

# 原 insights.py 1043 行常量（区段切分线前，归属 survey）
_SURVEY_SECTIONS = ["背景与问题", "时间线与演进", "方法族（社区）", "基石与边缘", "开放问题"]
# 图谱动态化数据块只注入这两节：时间线 / 方法族需要真实的演化事实，其余节只看证据
_DYNAMICS_SECTIONS = ("时间线与演进", "方法族（社区）")
# 实体社区（GraphRAG 层 3，按实体共现划分）的计算事实只进「方法族」：只给标签 / 规模 / 论文数 /
# 年份这类算得出来的事实——LLM 生成的社区摘要正文不进综述 prompt
_KG_FACTS_SECTION = "方法族（社区）"
from .future import llm_claims_safe


def _evidence_pack(paper_ids: list[str], per_paper: int = 2) -> tuple[list[dict], dict[int, dict]]:
    """批量证据池：每篇论文取其最有代表性的段落（标题+首段检索），编号 [E#]。"""
    from ...rag.answering import format_context

    hits: list[dict] = []
    titles: dict[str, str] = {}
    for pid in paper_ids:
        rows = db.query("SELECT title FROM papers WHERE id=?", (pid,))
        title = (rows[0]["title"] if rows else "") or pid
        titles[pid] = title
        r = hybrid_search([pid], title or "main contribution method", top_k=per_paper)
        for h in r.get("hits", []):
            h = dict(h)
            h["_paper_title"] = title
            hits.append(h)
    context, eid_map = format_context(hits)
    return hits, {"context": context, "eid_map": eid_map, "titles": titles}


def survey(paper_ids: list[str], *, progress=None) -> dict:
    """整批领域综述（模块五 P0-2）：五节结构，每节 Evidence Pack + 完整抗幻觉链。

    结构来自图谱客观信号（年份跨度/社区/角色），生成走 LLM；每节独立
    validate_citations → llm_claims → verify_claims（与社区综述同链）。
    LLM 不可用 → 结构化骨架 + 图谱客观数据如实交付（不冒充综述正文）。"""
    if len(paper_ids) < 2:
        return {"error": "survey_needs_2_papers"}
    raw = _citation_graph(paper_ids)
    graph = common.enrich(raw)
    nodes = graph.get("nodes", [])
    communities = graph.get("communities", [])
    years = sorted({n.get("year") for n in nodes if n.get("year")})
    cornerstones = [n for n in nodes if n.get("role") == "cornerstone"]
    peripherals = [n for n in nodes if n.get("role") == "peripheral"]
    stats = {"papers": len(paper_ids), "edges": len(graph.get("edges", [])),
             "communities": len(communities), "years": [years[0], years[-1]] if years else [],
             "cornerstones": [n["title"] for n in cornerstones][:5],
             "peripherals_count": len(peripherals),
             "external_count": graph.get("external_count", 0)}
    hits, pack = _evidence_pack(paper_ids)
    titles = pack["titles"]
    # 图谱动态化：社区演化 / 研究谱系 / 主题爆发（计算结果，非文献证据）——
    # 「时间线与演进」「方法族」两节据此写，而不是让模型凭年份跨度臆测演进
    def pid(n: dict) -> str:
        return n.get("paper_id") or n.get("id")     # enrich 产物 / 原料图的节点键
    graph_titles = {pid(n): n.get("title", "") for n in nodes}
    dyn = dynamics.compute(raw, {pid(n): n.get("year") for n in nodes},
                           {pid(n): n.get("community", 0) for n in nodes}, list(paper_ids))
    dyn_text = dynamics.dynamics_text(dyn, graph_titles)
    # 实体社区（GraphRAG 层 3）：与所选论文有交集的社区的计算事实，只进「方法族」小节
    kg_comms = _kg_communities.scoped_communities(paper_ids)
    kg_facts = _kg_communities.facts_text(kg_comms)
    stats["entity_communities"] = len(kg_comms)

    def kg_block_for(name: str) -> str:
        return f"\n\n<entity_communities>\n{kg_facts}\n</entity_communities>" \
            if kg_facts and name == _KG_FACTS_SECTION else ""

    community_note = "；".join(
        f"社区{c['id']}（{c['size']} 篇）" for c in communities[:6]) or "单社区"
    section_briefs = {
        "背景与问题": f"这 {len(paper_ids)} 篇论文共同的研究问题与动机。涉及论文：" +
                      "、".join((titles.get(p) or p)[:30] for p in paper_ids[:6]),
        "时间线与演进": f"按年份梳理方法演进脉络。年份跨度 {stats['years']}。",
        "方法族（社区）": f"按引用社区归纳方法流派：{community_note}。",
        "基石与边缘": f"基石论文（PageRank+高被引+早期）与边缘衍生论文的角色分化；"
                      f"基石示例：{'、'.join(stats['cornerstones']) or '（样本不足）'}。",
        "开放问题": "基于证据中的 limitation/future work 表述，提炼尚待解决的问题。",
    }

    sections: list[dict] = []
    guardrails_all: list[str] = []
    if not llm.available():
        # 骨架同样附上计算得到的动态数据（客观结果，不冒充综述正文）
        def brief(name: str) -> str:
            extra = f"\n\n{dyn_text}" if dyn_text and name in _DYNAMICS_SECTIONS else ""
            if kg_facts and name == _KG_FACTS_SECTION:
                extra += f"\n\n{kg_facts}"
            return section_briefs[name] + extra

        skeleton = [f"## {name}\n\n{brief(name)}\n\n（LLM 不可用：以上为图谱客观数据，综述正文待生成）"
                    for name in _SURVEY_SECTIONS]
        return {"sections": [{"title": n, "content": c, "claims": [], "anchors": {}}
                             for n, c in zip(_SURVEY_SECTIONS, skeleton)],
                "stats": stats, "guardrails": ["llm_unavailable_skeleton"],
                "content_md": "# 领域综述（骨架 · 图谱客观数据）\n\n" + "\n\n".join(skeleton)}

    for name in _SURVEY_SECTIONS:
        if progress:
            progress(name)
        system, pv = _resolve("insights", "system_survey",
                              "你是领域综述作者。只写证据支撑的事实，每论断带 [E#] 引用。")
        dyn_block = (f"\n\n<dynamics>\n{dyn_text}\n</dynamics>"
                     if dyn_text and name in _DYNAMICS_SECTIONS else "")
        res = llm.chat(
            [{"role": "system", "content": system},
             {"role": "user", "content":
                 f"综述小节：{name}\n小节要点：{section_briefs[name]}\n\n"
                 f"<evidence>\n{pack['context'][:6000]}\n</evidence>{dyn_block}{kg_block_for(name)}\n"
                 f"请写出该小节内容。"}],
            temperature=0.2, max_tokens=700, module="survey",
            audit_prompt=f"survey:{name}", prompt_version=pv)
        answer = (res.get("text") or "").strip()
        if not answer:
            answer = f"（{name} 生成失败，证据待补）"
        answer, g1 = validate_citations(answer, pack["eid_map"])
        claims, _ = llm_claims_safe(answer, hits)
        claims, g2 = verify_claims(claims, pack["eid_map"])
        guardrails_all += g1 + g2
        from ...rag.answering import build_anchors
        sections.append({"title": name, "content": answer, "claims": claims,
                         "anchors": build_anchors(pack["eid_map"])})
        # V1 校验总线：每小节一条证据清单（survey 产物；失败不阻断综述交付）
        if _settings.verification_manifest:
            try:
                from ...verification.models import VerificationResult
                verification_bus.seal_artifact(
                    VerificationResult(artifact_type="survey", claims=claims,
                                       guardrails=g1 + g2, eid_map=pack["eid_map"]),
                    text=answer, eid_map=pack["eid_map"],
                    model=(llm._endpoint() or ("", "", ""))[2], prompt_version=pv)
            except Exception:  # noqa: BLE001 —— 清单失败不吞综述
                guardrails_all.append("artifact_seal_failed")

    content_md = ("# 领域综述（自动生成 · 机器草稿）\n\n"
                  + "\n\n".join(f"## {s['title']}\n\n{s['content']}" for s in sections))
    return {"sections": sections, "stats": stats, "guardrails": guardrails_all,
            "content_md": content_md}


# ---------- 模块五 P0-3：Future Work 外部最新进展核查 ----------
