"""洞察共享件（R6 自 insights.py 逐字迁出）：DocIR 装载/年份归一/正则组/权重表/引用分类批量常量/percentile/时间排名/外部被引计数与图谱增强 enrich。"""
from __future__ import annotations

import math
import re
import statistics

from ... import db
from ...log import logger
from ..tools import _graph_metrics

_YEAR_RE = re.compile(r"^(\d{2})(\d{2})\.")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])|。\s*")

# 引用标记三种样式（真实语料实证：数字 [n]、分组数字 [13, 14]、字母键 [DGM06]/
# [RWC+19]、author-year (Devlin et al., 2019) / (Dolan and Brockett, 2005) /
# Devlin et al. (2019)）——统一在扫描时解析成 references 表 idx。
_CITE_BRACKET_RE = re.compile(r"\[([^\[\]\n]{1,40})\]")
_CITE_GROUP_NUM_RE = re.compile(r"^\d{1,3}(?:\s*[,;]\s*\d{1,3})*$")
_CITE_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+._\-]{0,15}$")
_KEY_PREFIX_RE = re.compile(r"^\s*\[([A-Za-z][A-Za-z0-9+._\-]{0,15})\]\s*")
_AY_PAREN_RE = re.compile(r"\(([^()\n]{1,300})\)")
# (Surname et al., 2019) / (Surname & Other, 2018) / (Dolan and Brockett, 2005)
_AY_MULTI_RE = re.compile(
    r"^(?P<surname>[A-Z][A-Za-z'\u2019\-]+)\s+"
    r"(?:et\s+al\.?|and|&)\s*(?:(?:[A-Z][A-Za-z'\u2019\-]+)\s*)?\.?\s*,?\s*"
    r"(?P<year>(?:19|20)\d{2})(?P<suffix>[a-z]?)$")
# (Surname, 1953)
_AY_SINGLE_RE = re.compile(
    r"^(?P<surname>[A-Z][A-Za-z'\u2019\-]+)\s*,\s*"
    r"(?P<year>(?:19|20)\d{2})(?P<suffix>[a-z]?)$")
# 叙述式 Surname et al. (2019)
_AY_NARR_RE = re.compile(
    r"\b(?P<surname>[A-Z][A-Za-z'\u2019\-]+)\s+et\s+al\.?\s*\(\s*"
    r"(?P<year>(?:19|20)\d{2})(?P<suffix>[a-z]?)\s*\)")

# 含金量权重（答辩口径：实质性 1.0 / 背景 0.4 / 凑数 0.1）
_CLASS_WEIGHT = {"substantive": 1.0, "background": 0.4, "perfunctory": 0.1}
# 深挖工程 1b.1：出向引用意图五档——旧三档由意图映射，边权按意图取
INTENT_TO_CLASS = {"uses": "substantive", "compares": "substantive",
                   "critiques": "substantive", "background": "background",
                   "perfunctory": "perfunctory"}
_INTENT_WEIGHT = {"uses": 1.0, "compares": 1.0, "critiques": 1.0,
                  "background": 0.4, "perfunctory": 0.1}

# LLM 增强分批参数：真实语料单篇引用句可达数千（UDL 991 条 refs），
# 一次塞 prompt 会截断/超时；分批 40 条、总量上限 240（成本可控，规则兜底）。
_CITE_LLM_BATCH = 40
_CITE_LLM_TOTAL_CAP = 240


def _load_docir(paper_id: str) -> dict:
    """R2：实现收敛至 app/docir.py。基线语义：只看 DOCIR_DIR（忽略 DB docir_path），
    缺/损坏 → {}（不返回 None——调用方按空文档降级）。"""
    from ...docir import load_docir
    return load_docir(paper_id, source="dir_only") or {}
def _year_info(paper: dict) -> tuple[int | None, str]:
    """(year, year_source)：arXiv YYMM → pub_year（1900..当前年+1 合理区间）→ created_at。

    year_source ∈ arxiv | pub_year | created | unknown——「created」是入库年，
    时间语义里按未知处理（时序生态口径，前端时间机据此刻画常显/隐藏）。
    真实语料实证：UDL 教材无 arXiv，旧实现只看 created_at 变成 2026（下载入库年）；
    pub_year 由元数据层抽取，必须优先于 created_at。"""
    m = _YEAR_RE.match(paper.get("arxiv_id") or "")
    if m:
        return 2000 + int(m.group(1)), "arxiv"   # YY（前两位）为年份后两位，MM 为月份
    import datetime
    max_year = datetime.date.today().year + 1
    try:
        pub = int(paper.get("pub_year") or 0)
    except (TypeError, ValueError):
        pub = 0
    if 1900 <= pub <= max_year:
        return pub, "pub_year"
    created = paper.get("created_at")
    if created:
        try:
            return datetime.datetime.fromtimestamp(created).year, "created"
        except (ValueError, OSError, OverflowError):
            pass
    return None, "unknown"


def _year_of(paper: dict) -> int | None:
    """发表年份薄封装（时序生态第 3 步：拆出 `_year_info` 供 year_source 口径复用）。"""
    return _year_info(paper)[0]


# ---------- 图谱增强：社区 / 时间 / 角色 ----------

_S2_CIT_TTL = 7 * 86400.0   # 外部被引缓存 7 天（S2 共享池限速，必须缓存）


def _external_citation_counts(arxiv_ids: list[str]) -> dict[str, int]:
    """arXiv id → S2 外部被引数（S2 Graph batch API；meta_json 缓存 7 天）。

    用途：库内 20 篇的引用图统计意义稀疏（边只来自互相引用），基石判定需
    外部被引量做语义锚（BERT ~13 万 vs XLNet ~1 万，一档即换位）。
    失败/断网静默返回空 dict（角色判定回退纯库内信号，不阻塞）。"""
    import json as _json
    import time as _time

    import httpx as _httpx

    want = [a for a in dict.fromkeys(a.strip() for a in arxiv_ids if a and a.strip())]
    if not want:
        return {}
    out: dict[str, int] = {}
    need: list[str] = []
    rows = db.query("SELECT id, arxiv_id, meta_json FROM papers WHERE arxiv_id IN "
                    f"({','.join('?' * len(want))})", tuple(want))
    now = _time.time()
    for r in rows:
        try:
            meta = _json.loads(r["meta_json"] or "{}")
        except ValueError:
            continue
        cached = meta.get("s2_citations") or {}
        entry = cached.get("counts") or {}
        if cached.get("ts") and now - cached["ts"] < _S2_CIT_TTL:
            for aid, cnt in entry.items():
                out[aid] = int(cnt)
        else:
            need.append(r["arxiv_id"])
    fetch_ids = [a for a in want if a not in out and a not in need]
    need.extend(fetch_ids)
    if not need:
        return out
    try:
        resp = _httpx.post(
            "https://api.semanticscholar.org/graph/v1/paper/batch",
            params={"fields": "externalIds,citationCount"},
            json={"ids": [f"ARXIV:{a}" for a in need]},
            timeout=25,
        )
        resp.raise_for_status()
        by_arxiv = {}
        for item in resp.json() or []:
            if not item:
                continue
            aid = ((item.get("externalIds") or {}).get("ArXiv") or "").strip()
            if aid:
                by_arxiv[aid] = int(item.get("citationCount") or 0)
        out.update(by_arxiv)
        # 回写缓存：每个命中的论文行更新 meta_json.s2_citations
        if by_arxiv:
            for r in rows:
                aid = r["arxiv_id"]
                if aid in by_arxiv:
                    try:
                        meta = _json.loads(r["meta_json"] or "{}")
                    except ValueError:
                        meta = {}
                    meta["s2_citations"] = {"ts": now, "counts": {aid: by_arxiv[aid]}}
                    with db.tx() as c:
                        c.execute("UPDATE papers SET meta_json=? WHERE id=?",
                                  (_json.dumps(meta, ensure_ascii=False), r["id"]))
    except Exception as e:  # noqa: BLE001 —— S2 失败静默降级（纯库内信号兜底）
        logger.warning(f"S2 外部被引查询失败 → 纯库内信号: {type(e).__name__}: {e}",
                       module="insights")
    return out


def enrich(graph: dict) -> dict:
    """在 _citation_graph 产物上补 community/year/time_rank/role/modularity。"""
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    papers = {r["id"]: dict(r) for r in db.query(
        "SELECT id,title,arxiv_id,created_at,pub_year FROM papers WHERE status='active'")}
    # 时序生态（第 3 步）：年份 + 来源口径（arxiv/pub_year/created/unknown）——
    # created=入库年在时间语义按未知处理，前端时间机据此决定论文星的常显/年检。
    year_info = {n["id"]: _year_info(papers.get(n["id"], {})) for n in nodes}
    years = {pid: y for pid, (y, _s) in year_info.items()}

    communities: dict[str, int] = {}
    modularity = None
    try:
        import networkx as nx
        g = nx.Graph()
        g.add_nodes_from(n["id"] for n in nodes)
        g.add_edges_from((e["source"], e["target"]) for e in edges)
        if g.number_of_nodes() and g.number_of_edges():
            cs = nx.community.louvain_communities(g, seed=42)
            comm_of = {}
            for cid, members in enumerate(sorted(cs, key=lambda s: -len(s))):
                for pid in members:
                    comm_of[pid] = cid
            communities = comm_of
            modularity = round(nx.community.modularity(g, cs), 4)
    except Exception as e:  # noqa: BLE001 —— 社区划分失败 → 全体同一社区（如实降级）
        logger.warning(f"louvain 失败 → 单社区降级: {type(e).__name__}: {e}", module="insights")
        communities = {n["id"]: 0 for n in nodes}

    # 社区统计：中位年 / 邻居跨社区比例
    members_by_comm: dict[int, list[str]] = {}
    for pid, cid in communities.items():
        members_by_comm.setdefault(cid, []).append(pid)
    median_year = {}
    for cid, pids in members_by_comm.items():
        ys = [years[p] for p in pids if years[p] is not None]
        median_year[cid] = statistics.median(ys) if ys else None
    neighbors: dict[str, set[str]] = {}
    cross_ratio: dict[str, float] = {}
    for e in edges:
        neighbors.setdefault(e["source"], set()).add(e["target"])
        neighbors.setdefault(e["target"], set()).add(e["source"])
    for pid, nb in neighbors.items():
        my_c = communities.get(pid)
        cross = sum(1 for x in nb if communities.get(x) != my_c)
        cross_ratio[pid] = cross / len(nb) if nb else 0.0

    # 指标（复用 _graph_metrics，PageRank/介数）
    metrics = _graph_metrics(graph)
    pr_by_pid = {m["paper_id"]: m for m in metrics.get("nodes", [])}
    pr_vals = [m["pagerank"] for m in metrics.get("nodes", [])]
    in_vals = [m["in_degree"] for m in metrics.get("nodes", [])]
    p70_pr = _percentile(pr_vals, 0.70)
    p70_in = _percentile(in_vals, 0.70)
    p30_in = _percentile(in_vals, 0.30)

    # 外部被引信号（Round6）：库内引用图边稀疏（仅互相引用），统计意义有限——
    # S2 外部被引量 ≥5000 的论文即便库内 PageRank 未达 P70 也具备基石的学术事实地位。
    arxiv_by_pid = {pid: (papers.get(pid, {}) or {}).get("arxiv_id") or ""
                    for pid in {n["id"] for n in nodes}}
    ext_cit = _external_citation_counts(list(arxiv_by_pid.values()))
    EXT_CIT_BASELINE = 5000

    out_nodes = []
    for m in metrics.get("nodes", []):
        pid = m["paper_id"]
        cid = communities.get(pid, 0)
        year = years.get(pid)
        role = ""
        role_reason = ""
        med = median_year.get(cid)
        ext_n = ext_cit.get(arxiv_by_pid.get(pid, ""), 0)
        if med is not None and year is not None:
            if year <= med and m["pagerank"] >= p70_pr and m["in_degree"] >= p70_in:
                role = "cornerstone"     # 基石论文：早期 + 高 PageRank + 高被引
                role_reason = (f"{year} 年发表（早于社区中位年 {med}）· "
                               f"PageRank {m['pagerank']:.3f} ≥ P70({p70_pr:.3f}) · "
                               f"被引 {m['in_degree']} ≥ P70({p70_in}) → 基石")
            elif (year <= med and ext_n >= EXT_CIT_BASELINE
                  and m["in_degree"] >= p70_in):
                role = "cornerstone"     # 外部证据通道：S2 被引量远超库内图的稀疏统计
                role_reason = (f"{year} 年发表（早于社区中位年 {med}）· "
                               f"库内 PageRank {m['pagerank']:.3f}（引用图边稀疏）· "
                               f"外部被引 {ext_n} ≥ {EXT_CIT_BASELINE}（S2）→ 基石")
            elif year > med and m["in_degree"] <= p30_in and cross_ratio.get(pid, 0) >= 0.5:
                role = "peripheral"      # 边缘衍生：新 + 低被引 + 跨社区桥接
                role_reason = (f"{year} 年发表（晚于社区中位年 {med}）· "
                               f"被引 {m['in_degree']} ≤ P30({p30_in}) · "
                               f"跨社区邻居占比 {cross_ratio.get(pid, 0):.0%} → 边缘衍生")
        fused = round(m["pagerank"] * math.log10(2 + ext_n), 4) if ext_n else m["pagerank"]
        out_nodes.append({**m, "year": year, "year_source": year_info.get(pid, (None, "unknown"))[1],
                          "community": cid, "role": role,
                          "role_reason": role_reason,
                          "external_citations": ext_n,
                          "fused_score": fused,
                          "time_rank": _time_rank(pid, members_by_comm.get(cid, []), years)})

    return {
        "backend": metrics.get("backend", "none"),
        "edge_count": len(edges),
        "nodes": out_nodes,
        "edges": edges,
        "external_count": graph.get("external_count", 0),
        "communities": [{"id": cid, "size": len(pids),
                         "top_paper": max(pids, key=lambda p: pr_by_pid.get(p, {}).get("pagerank", 0),
                                          default=None)}
                        for cid, pids in sorted(members_by_comm.items())],
        "modularity": modularity,
    }


def _percentile(vals: list, q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(q * (len(s) - 1))))
    return s[idx]


def _time_rank(pid: str, members: list[str], years: dict) -> float | None:
    """社区内按年排序的百分位（0=最早/奠基，1=最新）。"""
    ys = sorted(years[p] for p in members if years[p] is not None)
    y = years.get(pid)
    if y is None or not ys:
        return None
    return round(sum(1 for x in ys if x <= y) / len(ys), 3)
