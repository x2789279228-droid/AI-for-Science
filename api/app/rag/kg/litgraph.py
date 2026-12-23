"""文献关系（图通道篇级扩展的邻接来源）：引用 cites / 共引 cocites / 共享实体 shares_entities /
同社区 same_community，产出 graph_adj 邻接索引的行。

group_references 是 /graph/sky（背景星）与共引计算的共享纯函数：同一份分组逻辑，自 /graph/sky
逐字抽出（arXiv 基 id 优先，否则归一标题去空格），行为不变（test_graph_sky 钉住）。

探针实证（评测快照 20 篇）：引用边 81 条；共引对 163 对（共同外引 ≥5 的 53 对）；实体共享覆盖
全部论文对——语料同质，共享实体的边权必须做归一化才有区分度。"""
from __future__ import annotations

import math
import re
from collections import Counter
from itertools import combinations

from ..citation_match import arxiv_base

CITES = "cites"
COCITES = "cocites"
SHARES = "shares_entities"
SAME_COMM = "same_community"
ADJ_KINDS = (CITES, COCITES, SHARES, SAME_COMM)
# 每篇保留的近邻上限（邻接索引不为全连通图买单）
MAX_NEIGHBORS = 8
MIN_COMMUNITY_NODES = 5
MIN_COMMUNITY_EDGES = 3


def group_references(rows) -> tuple[dict[str, dict], int, int]:
    """references 行 → (按外部文献键分组, 总条数, 无法归键条数)。

    行需含 paper_id / arxiv_id / title_norm / title / year / doi。分组键：有 arXiv 基 id 用它，
    否则 title_norm 去空格；两者都没有的条目计入 unresolved（如实返回、不编造键）。"""
    groups: dict[str, dict] = {}
    total = unresolved = 0
    for r in rows:
        total += 1
        base = arxiv_base(r["arxiv_id"] or "")
        tn = (r["title_norm"] or "").strip()
        key = ("b:" + base) if base else ("t:" + re.sub(r"\s+", "", tn))
        if key in ("b:", "t:"):
            unresolved += 1
            continue
        g = groups.setdefault(key, {"norms": [], "titles": [], "years": [],
                                    "arxiv": "", "doi": "", "cited_by": set(), "n": 0})
        g["n"] += 1
        g["cited_by"].add(r["paper_id"] or "")
        g["norms"].append(tn)
        g["titles"].append(r["title"] or "")
        y = int(r["year"] or 0)
        if y:
            g["years"].append(y)
        g["arxiv"] = max(g["arxiv"], r["arxiv_id"] or "")
        g["doi"] = max(g["doi"], r["doi"] or "")
    return groups, total, unresolved


def cocitation_edges(groups: dict[str, dict]) -> list[tuple[str, str, float, dict]]:
    """共同引用同一外部文献的论文对：weight = 共同外引数；evidence 带前 3 条外引标题。"""
    cnt: Counter = Counter()
    ex: dict[tuple[str, str], list[str]] = {}
    for g in groups.values():
        if g["n"] < 2 or len(g["cited_by"]) < 2:
            continue
        title = max(g["titles"]) or max(g["norms"]) if (g["titles"] or g["norms"]) else ""
        for a, b in combinations(sorted(g["cited_by"]), 2):
            cnt[(a, b)] += 1
            if a and b and title and len(ex.setdefault((a, b), [])) < 3:
                ex[(a, b)].append(title[:80])
    return [(a, b, float(n), {"shared": n, "examples": ex.get((a, b), [])})
            for (a, b), n in cnt.items() if a and b]


def shares_entities_edges(paper_ents: dict[str, set[str]], idf: dict[str, float], names: dict[str, str]
                          ) -> list[tuple[str, str, float, dict]]:
    """实体集合的 idf 加权余弦相似度（0..1）：共享的越稀有越像。每篇只留 top-MAX_NEIGHBORS。"""
    pids = sorted(paper_ents)
    norm: dict[str, float] = {}
    for pid in pids:
        norm[pid] = math.sqrt(sum(idf.get(e, 1.0) ** 2 for e in paper_ents[pid])) or 1.0
    scored: list[tuple[str, str, float, dict]] = []
    for a, b in combinations(pids, 2):
        shared = paper_ents[a] & paper_ents[b]
        if not shared:
            continue
        w = sum(idf.get(e, 1.0) ** 2 for e in shared) / (norm[a] * norm[b])
        top = sorted(shared, key=lambda e: -idf.get(e, 1.0))[:5]
        scored.append((a, b, round(w, 4), {"shared": [names.get(e, e) for e in top], "n": len(shared)}))
    keep: dict[str, list[tuple[float, str]]] = {}
    for a, b, w, _ev in scored:
        keep.setdefault(a, []).append((w, b))
        keep.setdefault(b, []).append((w, a))
    allowed = {(pid, nb) for pid, lst in keep.items() for _w, nb in sorted(lst, reverse=True)[:MAX_NEIGHBORS]}
    return [row for row in scored if (row[0], row[1]) in allowed and (row[1], row[0]) in allowed]


def louvain(nodes: list[str], weighted_edges: list[tuple[str, str, float]]
            ) -> tuple[dict[str, int], float | None, bool]:
    """加权 Louvain（seed=42，结果可复现）→ (节点 → 社区 id, 模块度, 是否因规模不足退化)。

    门槛与图谱动态化同一口径：节点 <5 或边 <3 不跑 Louvain、全体同一社区（insufficient 如实返回）；
    社区按规模降序编号（最大的为 0），同规模按成员名排序，保证编号稳定。"""
    if len(nodes) < MIN_COMMUNITY_NODES or len(weighted_edges) < MIN_COMMUNITY_EDGES:
        return {p: 0 for p in nodes}, None, True
    try:
        import networkx as nx
        g = nx.Graph()
        g.add_nodes_from(nodes)
        g.add_weighted_edges_from([(a, b, w) for a, b, w in weighted_edges if a != b])
        cs = nx.community.louvain_communities(g, seed=42, weight="weight")
        comm_of: dict[str, int] = {}
        for cid, members in enumerate(sorted(cs, key=lambda s: (-len(s), sorted(s)))):
            for pid in members:
                comm_of[pid] = cid
        mod = round(float(nx.community.modularity(g, cs, weight="weight")), 4)
        return comm_of, mod, False
    except Exception:  # noqa: BLE001 —— networkx 缺失 / 划分失败 → 单社区降级
        return {p: 0 for p in nodes}, None, True


def paper_communities(nodes: list[str], weighted_edges: list[tuple[str, str, float]]
                      ) -> tuple[dict[str, int], float | None, bool]:
    """合并文献图（引用 + 共引 + 共享实体）上的 Louvain 社区；门槛与编号口径见 louvain。"""
    return louvain(nodes, weighted_edges)


def adjacency(paper_ids: list[str], cite_edges: list[tuple[str, str]], cocites: list[tuple],
              shares: list[tuple], communities: dict[str, int]) -> list[tuple[str, str, str, float, str]]:
    """汇总 graph_adj 行 (src, dst, kind, weight, evidence_json 由调用方序列化)。"""
    import json

    rows: list[tuple[str, str, str, float, str]] = []
    for s, t in cite_edges:
        if s in communities and t in communities and s != t:
            rows.append((s, t, CITES, 1.0, json.dumps({})))
    for a, b, w, ev in cocites:
        if a in communities and b in communities:
            rows.append((a, b, COCITES, w, json.dumps(ev, ensure_ascii=False)))
    for a, b, w, ev in shares:
        rows.append((a, b, SHARES, w, json.dumps(ev, ensure_ascii=False)))
    by_c: dict[int, list[str]] = {}
    for pid, cid in communities.items():
        by_c.setdefault(cid, []).append(pid)
    for cid, members in by_c.items():
        for a, b in combinations(sorted(members), 2):
            rows.append((a, b, SAME_COMM, 1.0, json.dumps({"community": cid})))
    return rows
