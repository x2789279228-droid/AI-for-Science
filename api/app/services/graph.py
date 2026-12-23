"""引用图谱用例编排（R4 自 api_routes/graph_routes.py 逐字迁出）。

缓存实例随迁（键 rev_key("graph", sorted ids, weighted) 与 300s TTL 不变）。
含金量加权走 insights.classify_citations（领域包）；`_build_graph` 旧名在
graph_routes 保留 re-export（tests 导入面不变）。
"""
from __future__ import annotations

from fastapi import HTTPException

from .. import cache, db
from ..agents.insights import citations as _cite_mod
from ..agents.insights import classify_citations, dynamics, enrich
from ..agents.tools import _citation_graph

# 图谱重计算（建图+Louvain+LLM分类）5min TTL
graph_cache = cache.TTLCache(maxsize=8, ttl=300.0)


def parse_paper_ids(paper_ids: str | None) -> list[str]:
    if paper_ids:
        return [p.strip() for p in paper_ids.split(",") if p.strip()]
    rows = [r["id"] for r in db.query("SELECT id FROM papers WHERE status='active' ORDER BY created_at")]
    return rows


def require_papers_or_400(paper_ids: str | None) -> list[str]:
    ids = parse_paper_ids(paper_ids)
    if not ids:
        raise HTTPException(400, "文献库为空")
    return ids


def build_graph(ids: list[str], weighted: bool) -> dict:
    """构图 + 指标 + 社区 + 角色 +（可选）引用含金量加权边。

    顺带修双建图：此前 enrich 与 classify_citations 各建一次引用图，现复用同一份。
    （函数体逐字迁出，含 class_stat/mention_count 双写与边年份装饰。）"""
    graph = _citation_graph(ids)
    g = enrich(graph)
    if weighted:
        # 请求路径标记：未判的引用意图交后台线程补判，本次不阻塞在 LLM 批次上
        # （此前冷缓存首访要同步等 6 批 LLM ≈ 45 秒）
        _token = _cite_mod.REQUEST_PATH.set(True)
        try:
            w = classify_citations(ids, graph=graph)   # 复用已建图（此前内部重复建一遍）
        finally:
            _cite_mod.REQUEST_PATH.reset(_token)
        weight_map = {f"{e['source']}|{e['target']}": e for e in w["edges"]}
        g["edges"] = [weight_map.get(f"{e['source']}|{e['target']}",
                                     {"source": e["source"], "target": e["target"],
                                      "weight": 0.0, "examples": []}) for e in g["edges"]]
        g["class_stat"] = w["class_stat"]
        g["mention_count"] = w["mention_count"]
    # insights：基石/边缘角色汇总；含金量统计双写——insights 内给新前端读，
    # 顶层 class_stat/mention_count 保留兼容旧前端与既有缓存载荷。
    g["insights"] = {
        "cornerstone": [n for n in g["nodes"] if n.get("role") == "cornerstone"],
        "peripheral": [n for n in g["nodes"] if n.get("role") == "peripheral"],
    }
    if weighted:
        g["insights"]["class_stat"] = g["class_stat"]
        g["insights"]["mention_count"] = g["mention_count"]
    # 时序生态（第 3 步）：每条边带引用方年份（enrich 后节点已带 year，含金量合并
    # 会重建边对象，故最后统一装饰）——前端星图时间机/谱系由 edge.year 推演，不新增端点。
    _node_year = {(n.get("paper_id") or n.get("id")): n.get("year")
                  for n in g.get("nodes", [])}
    for _e in g.get("edges", []):
        _e["year"] = _node_year.get(_e.get("source"))
    # 图谱动态化（纯加法）：社区演化 / 研究谱系（主路径）/ 主题爆发。年份与社区号沿用 enrich
    # 的口径（末快照 = enrich 划分 → 时间机拖回末年时颜色与默认视图一致）；结果随 graph_cache
    # 缓存，新增 / 删除论文经 data_revision 自动失效。子分析各自降级，不拖垮图谱主载荷。
    try:
        g["dynamics"] = dynamics.compute(
            graph,
            {n.get("paper_id"): n.get("year") for n in g.get("nodes", [])},
            {n.get("paper_id"): n.get("community", 0) for n in g.get("nodes", [])},
            list(ids))
    except Exception as e:  # noqa: BLE001 —— 动态分析只是增强，失败不影响图本身
        g["dynamics"] = {"status": "error", "error": type(e).__name__,
                         "evolution": None, "lineage": None, "bursts": None, "caveats": []}
    return g
