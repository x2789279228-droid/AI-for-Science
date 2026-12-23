"""图检索通道（通道 3）：块级 kg_search + 篇级 kg_paper_prior。每条命中都是真实 chunk。

kg_search：查询 → 实体链接（kg_entities 的名字与别名，最长匹配）→ 种子实体（idf 加权）→ 一跳扩展
（条件概率 P(邻居|种子) 压 hub）→ 提及块打分（kg_mentions 接地）→ 与检索命中同形的 hits。
- 范围与现检索一致：只在给定论文内取块；实体 / 边是全库共享的
- 库里没有图 / 查询链接不到实体 / 范围内无提及 → 返回空（通道如实缺席，不编造命中）
- 社区摘要的落点：已生成摘要的社区若含查询实体，其证据锚点块加成（摘要因此「可检索」）

kg_paper_prior：检索探查命中的论文之间按文献关系（graph_adj）互相加先验分——彼此相关的命中论文
排到无关命中论文之前。接入 probe_doc_scope 的论文范围收窄（开关 kg_paper_prior_enabled，默认关）；
只重排命中的论文，零命中的论文不拉进范围。
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

from ... import cache, db
from .indexer import _row_to_hit

EXPAND_TOP = 12          # 每个种子实体一跳扩展保留的邻居数
EXPAND_WEIGHT = 0.5      # 扩展实体相对种子实体的权重
COMMUNITY_WEIGHT = 0.3   # 社区摘要锚点块的加成（× 种子 idf 的最大值）
TF_CAP = 3               # 单块内同一实体的出现次数上限
KIND_WEIGHT = {"cites": 1.0, "cocites": 0.5, "shares_entities": 0.6, "same_community": 0.3}
PRIOR_LAMBDA = 0.5       # 邻篇先验相对种子命中数的权重

_lex_cache = cache.TTLCache(maxsize=2, ttl=300.0)     # 词表（按 data_revision 失效）

_HIT_COLS = ("c.id AS chunk_id", "c.paper_id", "c.text", "c.page", "c.bbox_json", "c.section_path",
             "c.block_ids", "c.kind", "c.section_hier", "c.pages_json", "c.has_formula", "c.figure_id")


class _Graph:
    """查询期的图视图：词表 + 论文数 / 文档频率 / 度。"""

    def __init__(self) -> None:
        from ..kg import extract  # 延迟导入：kg.summaries 依赖 rag.answering，避免包初始化成环
        lx = extract.Lexicon()
        self.df: dict[str, int] = {}
        self.degree: dict[str, float] = {}
        for r in db.query("SELECT id, name, type, aliases_json, paper_count, degree FROM kg_entities"):
            lx.add(r["name"], r["type"], json.loads(r["aliases_json"] or "[]"))
            self.df[r["id"]] = int(r["paper_count"] or 0)
            self.degree[r["id"]] = float(r["degree"] or 0)
        self.lex = lx.build()
        self.n_papers = db.query("SELECT COUNT(*) n FROM kg_papers")[0]["n"]


def _graph() -> _Graph | None:
    """没有图（未构建）→ None。"""
    g, _age, _hit = _lex_cache.get_or_build(cache.rev_key("kg_lexicon"), _Graph)
    return g if g.n_papers and len(g.lex) else None


def _neighbors(eid: str, limit: int) -> list[tuple[str, float]]:
    rows = db.query(
        "SELECT CASE WHEN src=? THEN dst ELSE src END AS nb, weight FROM kg_edges "
        "WHERE src=? OR dst=? ORDER BY weight DESC, nb LIMIT ?", (eid, eid, eid, limit))
    return [(r["nb"], float(r["weight"] or 0)) for r in rows]


def _community_anchors(seed_ids: list[str]) -> Counter:
    """含查询实体的、摘要已生成的社区 → 其证据锚点块计数（一个块被几个社区引用）。"""
    ph = ",".join("?" * len(seed_ids))
    comms = {r["community"] for r in db.query(
        f"SELECT DISTINCT community FROM kg_entities WHERE id IN ({ph}) AND community >= 0", tuple(seed_ids))}
    if not comms:
        return Counter()
    pc = ",".join("?" * len(comms))
    out: Counter = Counter()
    for r in db.query(f"SELECT anchors_json FROM kg_communities WHERE summary_status='done' "
                      f"AND community_id IN ({pc})", tuple(sorted(comms))):
        for a in (json.loads(r["anchors_json"] or "{}")).values():
            if a.get("chunk_id"):
                out[a["chunk_id"]] += 1
    return out


def kg_search(paper_ids: list[str], q: str, top_k: int = 20, *, expand: bool = True,
              communities: bool = True) -> list[dict]:
    """块级图检索：→ hits（与 bm25 / dense 同形，另带 kg = {entities, seed} 说明「因哪些实体被召回」）。"""
    paper_ids = list(dict.fromkeys(paper_ids or []))
    if not paper_ids or not (q or "").strip() or top_k <= 0:
        return []
    g = _graph()
    if g is None:
        return []
    seeds = [eid for eid, _surf in g.lex.link(q) if eid in g.df]
    if not seeds:
        return []
    n = max(1, g.n_papers)
    idf = {e: math.log(1.0 + n / max(1, g.df.get(e, 1))) for e in seeds}
    weights: dict[str, float] = dict(idf)
    if expand:
        for s in seeds:
            for nb, w in _neighbors(s, EXPAND_TOP):
                if nb in idf or nb not in g.df:
                    continue
                cond = w / max(g.degree.get(s, w), w)        # P(邻居 | 种子)：hub 的条件概率被度数摊薄
                weights[nb] = weights.get(nb, 0.0) + EXPAND_WEIGHT * idf[s] * cond

    eph = ",".join("?" * len(weights))
    pph = ",".join("?" * len(paper_ids))
    rows = db.query(
        f"SELECT chunk_id, entity_id, n FROM kg_mentions WHERE entity_id IN ({eph}) AND paper_id IN ({pph})",
        (*weights, *paper_ids))
    direct: Counter = Counter()
    indirect: Counter = Counter()
    ents_of: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        e = r["entity_id"]
        tf = min(int(r["n"] or 1), TF_CAP)
        (direct if e in idf else indirect)[r["chunk_id"]] += weights[e] * tf
        ents_of[r["chunk_id"]].append(e)
    scores: dict[str, float] = {cid: direct[cid] + indirect.get(cid, 0.0)
                                for cid in set(direct) | set(indirect)}
    if communities and direct:
        boost = COMMUNITY_WEIGHT * max(idf.values())
        for cid, k in _community_anchors(seeds).items():
            if cid in scores:                                # 只加成范围内的候选块
                scores[cid] += boost * k

    order = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:top_k]
    cph = ",".join("?" * len(order))
    by_id = {r["chunk_id"]: r for r in db.query(
        f"SELECT {', '.join(_HIT_COLS)} FROM chunks c WHERE c.id IN ({cph})", [cid for cid, _s in order])}
    hits: list[dict] = []
    for cid, s in order:
        r = by_id.get(cid)
        if r is None:                                        # 块已删而图尚未重建：不编造命中
            continue
        hit = _row_to_hit(dict(r), score=s)
        names = g.lex.ents
        hit["kg"] = {"seed": bool(direct.get(cid)),
                     "entities": [names[e].name for e in ents_of[cid] if e in names][:8]}
        hits.append(hit)
    return hits


def kg_paper_prior(seed_scores: dict[str, float], paper_ids: list[str],
                   kinds: tuple[str, ...] | None = None) -> dict[str, float]:
    """篇级图先验：种子论文沿文献关系扩展 → {邻篇: 先验分}（只收候选集内的论文）。
    先验 = Σ 种子分 × 关系权重（cites 1.0 / shares 余弦 / cocites min(1, 共引数/5) / 同社区 0.3）。"""
    allowed = set(paper_ids or [])
    kinds = tuple(kinds or KIND_WEIGHT)
    prior: dict[str, float] = defaultdict(float)
    for seed, score in seed_scores.items():
        for nb in db.query("SELECT src, dst, kind, weight FROM graph_adj WHERE src=? OR dst=?",
                           (seed, seed)):
            other = nb["dst"] if nb["src"] == seed else nb["src"]
            if other == seed or other not in allowed or nb["kind"] not in kinds:
                continue
            w = float(nb["weight"] or 0)
            if nb["kind"] == "cocites":
                w = min(1.0, w / 5.0)
            elif nb["kind"] == "same_community":
                w = 1.0
            prior[other] += score * KIND_WEIGHT[nb["kind"]] * w
    return dict(prior)


def rank_papers_with_prior(counts: dict[str, int], paper_ids: list[str], keep: int,
                           kinds: tuple[str, ...] | None = None) -> list[str]:
    """probe_doc_scope 的论文排序 + 图先验：score = 命中数 + λ × 先验；同分按论文 id 稳定。"""
    prior = kg_paper_prior(counts, paper_ids, kinds)
    scored = {p: float(c) + PRIOR_LAMBDA * prior.get(p, 0.0) for p, c in counts.items()}
    return sorted(scored, key=lambda p: (-scored[p], p))[:keep]
