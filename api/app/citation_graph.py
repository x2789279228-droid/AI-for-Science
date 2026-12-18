"""库内引用图构建：references 表 → nodes/edges 原料（R2 自 agents/tools.py 迁出）。

迁出动机：rag/timewindow（引用时效）此前反向依赖 `agents.tools._citation_graph`
（惰性导入绕环）。本模块为根级领域模块，只依赖 db / textutil / rag.citation_match——
rag 与 agents 都可以干净地导入它，agents.tools 保留同名别名（导入面契约不变）。

函数体逐字迁入（仅 `jobs._split_arxiv` → `textutil.split_arxiv` 两处调用点改名）；
边匹配口径、canonical 合并、自环剔除、去重键全部不变。
"""
from __future__ import annotations

from . import db
from .textutil import split_arxiv


def _reference_rows_by_paper(paper_ids: list[str]) -> dict[str, list[dict]]:
    """按论文取 references 行（title / arxiv_id，idx 升序）：一次 IN 查询取全，分块
    避开 SQLite 变量个数上限。此前逐篇一次查询——freshness_for 经 _citation_graph
    取全库时是 N+1（每次时效画像随论文数线性增加查询次数）。"""
    out: dict[str, list[dict]] = {}
    ids = list(dict.fromkeys(p for p in paper_ids if p))
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        ph = ",".join("?" * len(chunk))
        for r in db.query(f'SELECT paper_id, title, arxiv_id, raw FROM "references" '
                          f'WHERE paper_id IN ({ph}) ORDER BY paper_id, idx', tuple(chunk)):
            out.setdefault(r["paper_id"], []).append(dict(r))
    return out


def citation_graph(paper_ids: list[str]) -> dict:
    """从 references 表建库内引用图：仅保留能对回 library 论文的边（arXiv id / 精确标题）。

    自环剔除；外部引用记入 external_count 但不成边（不编造节点）。返回 nodes/edges 原料。
    """
    papers = {r["id"]: dict(r) for r in db.query(
        "SELECT id,title,arxiv_id,created_at FROM papers WHERE status= 'active'") if r["id"]}
    # 同族 canonical 合并（Round6 修复「同论文多版本/副本在图里各成节点、引用边
    # 分裂、外部被引错位」）：同 arXiv 基 id 或同标题归一 → 只保留最新一行，
    # 其余行的节点/边全部重映射到 canonical。
    base_canon: dict[str, str] = {}      # arXiv 基 id → canonical pid
    title_canon: dict[str, str] = {}     # 归一标题 → canonical pid
    # 同 base/同标题：**最新 created_at 胜出**（canonical=最新版本代表整族，
    # 与家族视图 canonical 语义一致）
    for p in sorted(papers.values(), key=lambda x: (x["created_at"], x["id"])):
        base = split_arxiv(p.get("arxiv_id") or "")[0]
        tl = (p.get("title") or "").strip().lower()
        if base:
            prev = papers.get(base_canon.get(base, ""))
            if prev is None or p["created_at"] >= prev.get("created_at", 0):
                base_canon[base] = p["id"]
        if tl:
            prev_t = papers.get(title_canon.get(tl, ""))
            if prev_t is None or p["created_at"] >= prev_t.get("created_at", 0):
                title_canon[tl] = p["id"]
    node_map: dict[str, str] = {}        # 任意行 pid → canonical pid
    canonical_pids: list[str] = []
    for p in papers.values():
        base = split_arxiv(p.get("arxiv_id") or "")[0]
        tl = (p.get("title") or "").strip().lower()
        target = base_canon.get(base) if base else None
        target = target or title_canon.get(tl) or p["id"]
        node_map[p["id"]] = target
        if target == p["id"] and p["id"] not in canonical_pids:
            canonical_pids.append(p["id"])

    nodes = [{"id": pid, "title": papers[pid].get("title") or pid,
              "arxiv_id": papers[pid].get("arxiv_id") or ""}
             for pid in canonical_pids]
    edges: list[dict] = []
    external_count = 0
    # 深挖工程 1a.3：连边消歧走共享纯函数（legacy 档逐条复现旧规则；
    # strict/fuzzy 见 rag/citation_match.py）。每条边带 match:{kind,score}（旧结构超集）。
    from .config import settings as _settings
    from .rag import citation_match as cm
    mode = _settings.citation_match_mode or "fuzzy"
    lib_rows = [{"id": node_map[p["id"]], "title": p.get("title"),
                 "arxiv_id": p.get("arxiv_id")} for p in papers.values()]
    cindex = cm.build_lib_index(lib_rows)
    # 一次取全（替代逐篇查询）：结果与逐篇 ORDER BY idx 完全一致
    ref_rows = _reference_rows_by_paper([pid for pid in paper_ids if pid in papers])
    for pid in paper_ids:
        if pid not in papers:
            continue
        refs = ref_rows.get(pid, [])
        for ref in refs:
            target, match = cm.match_ref(ref, cindex, mode)
            if target is None:
                external_count += 1
            else:
                src = node_map.get(pid, pid)
                tgt = node_map.get(target, target)
                if tgt != src:  # 自环剔除（含 canonical 合并后的自环）
                    edges.append({"source": src, "target": tgt, "match": match})
    # 去重边（无向键）
    seen: set[tuple[str, str]] = set()
    unique_edges: list[dict] = []
    for e in edges:
        key = tuple(sorted((e["source"], e["target"])))
        if key not in seen:
            seen.add(key)
            unique_edges.append(e)
    return {"nodes": nodes, "edges": unique_edges, "external_count": external_count,
            "source_papers": list(paper_ids)}
