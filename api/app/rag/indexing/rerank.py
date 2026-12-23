"""Rerank 精排（R7 自 indexing.py 逐字迁出；2026-12-23 起支持快通道/兜底/深度思考通道路由）。"""
from __future__ import annotations

import httpx

from ... import db
from ...config import settings
from ...log import logger
from .. import indexing as _pkg

_RERANK_LAST_ERROR = ""   # 最近一次 rerank 失败原因（hybrid 如实标注数据源）


def rerank_available() -> bool:
    return bool(settings.rerank_api_key)


def _paper_titles(paper_ids: list[str]) -> dict[str, str]:
    if not paper_ids:
        return {}
    ph = ",".join("?" * len(paper_ids))
    return {r["id"]: (r["title"] or "")
            for r in db.query(f"SELECT id, title FROM papers WHERE id IN ({ph})", tuple(paper_ids))}


def build_rerank_docs(hits: list[dict], *, chars: int | None = None,
                      with_context: bool | None = None,
                      title_of: dict[str, str] | None = None) -> list[str]:
    """重排输入构造（§三.3 开关的唯一实现点）：截断 rerank_doc_chars +
    可选「论文标题 › 章节路径」前缀 rerank_doc_context。显式 chars/with_context
    覆盖 settings（A/B 工具扫描用，与 _pkg.rerank_hits 的 documents 参数配套）；
    缺省与旧版逐字节一致（1200 截断、无前缀）。"""
    n = settings.rerank_doc_chars if chars is None else chars
    ctx = settings.rerank_doc_context if with_context is None else with_context
    titles = title_of
    if ctx and titles is None:
        titles = _paper_titles(list({h.get("paper_id") for h in hits if h.get("paper_id")}))
    docs = []
    for h in hits:
        text = (h.get("text") or "")[:n]
        if ctx:
            parts = [p for p in ((titles or {}).get(h.get("paper_id") or "", ""),
                                 h.get("section_path") or "") if p]
            if parts:
                text = " › ".join(parts) + "\n" + text
        docs.append(text)
    return docs


def _rerank_call(query: str, hits: list[dict], top_k: int, timeout: float,
                 model: str, documents: list[str] | None) -> list[dict] | None:
    """单次重排调用（模型显式给定）；失败记 _RERANK_LAST_ERROR 并返回 None（调用方决定是否兜底）。"""
    global _RERANK_LAST_ERROR
    if documents is not None:
        if len(documents) != len(hits):
            logger.warning(f"rerank_hits documents 长度不符（{len(documents)} != "
                           f"{len(hits)}）→ 降级融合排序", module="rerank")
            return None
        docs = documents
        idx_map = list(range(len(hits)))
    else:
        usable = [(i, h) for i, h in enumerate(hits) if (h.get("text") or "").strip()]
        if not usable:
            logger.warning("rerank_hits 全部命中缺失 text → 降级融合排序", module="rerank")
            return None
        docs = _pkg.build_rerank_docs([h for _, h in usable])
        idx_map = [i for i, _ in usable]
    try:
        resp = httpx.post(
            f"{settings.rerank_base_url.rstrip('/')}/rerank",
            headers={"Authorization": f"Bearer {settings.rerank_api_key}"},
            json={"model": model, "query": query[:1000],
                  "top_n": top_k, "documents": docs},
            timeout=timeout,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
        _RERANK_LAST_ERROR = ""   # 评审 G3：成功复位（此前失败态会一直挂着）
    except Exception as e:  # noqa: BLE001 —— rerank 属增强项，失败由调用方决定是否兜底
        _RERANK_LAST_ERROR = f"{type(e).__name__}: {e}"[:200]
        logger.warning(f"rerank[{model}] 失败: {_RERANK_LAST_ERROR}", module="rerank")
        return None
    out: list[dict] = []
    for item in results:
        idx = item.get("index")
        if not isinstance(idx, int) or not (0 <= idx < len(idx_map)):
            continue
        # 兼容字段名：智谱/SiliconFlow 用 relevance_score，部分兼容端点用 score
        score = item.get("relevance_score")
        if score is None:
            score = item.get("score", 0.0)
        h = {**hits[idx_map[idx]], "rerank": round(float(score or 0.0), 4)}
        out.append(h)
        if len(out) >= top_k:
            break
    return out or None


def rerank_hits(query: str, hits: list[dict], top_k: int = 8, timeout: float = 5.0,
                model: str | None = None, documents: list[str] | None = None,
                thinking: bool | None = None) -> list[dict] | None:
    """精排：query × 候选块相关性重排。失败返回 None（调用方降级回融合排序）。

    接口：POST {rerank_base_url}/rerank {"model", "query", "top_n", "documents"}
    → results[{index, relevance_score}]（智谱 BigModel / SiliconFlow / Jina 兼容格式）。

    通道路由（2026-12-23 重排 A/B 采纳后的用户决定；两个路由字段留空 = 单模型旧行为）：
    - thinking=True 且 rerank_thinking_model 非空 → 深度思考通道（Qwen/Qwen3-Reranker-8B），
      失败不兜底（质量通道无等价替身）→ 降级融合排序；
    - 否则 rerank_model 快通道（BAAI/bge-reranker-v2-m3 免费档），失败且 rerank_fallback_model
      非空 → 兜底模型（Pro 档，同底模更稳）再试一次，仍失败 → 降级；
    - 显式 model（检索层小改 §三.1，A/B 工具逐配置扫描）→ 单次调用，路由不生效，
      缺省请求体与旧版逐字节一致。

    评审 G3 边界处理：documents 长度与 hits 不一致 → 记日志返回 None（索引映射
    已失义，静默错位比降级更危险）；缺省路径缺失 text 的命中跳过（空文本块进
    重排是纯噪声）；成功时复位 _RERANK_LAST_ERROR。"""
    if not hits:
        return []
    if not settings.rerank_api_key:
        return None
    if model:   # A/B 工具显式指定：单模型旧行为，路由不生效
        return _rerank_call(query, hits, top_k, timeout, model, documents)
    if thinking and settings.rerank_thinking_model:
        out = _rerank_call(query, hits, top_k, timeout, settings.rerank_thinking_model, documents)
        if out is None:
            logger.warning("深度思考重排通道失败且无兜底 → 降级融合排序", module="rerank")
        return out
    out = _rerank_call(query, hits, top_k, timeout, settings.rerank_model, documents)
    fallback = settings.rerank_fallback_model
    if out is None and fallback and fallback != settings.rerank_model:
        logger.warning(f"重排快通道 {settings.rerank_model} 失败 → 兜底 {fallback}", module="rerank")
        out = _rerank_call(query, hits, top_k, timeout, fallback, documents)
        if out is None:
            logger.warning("兜底重排也失败 → 降级融合排序", module="rerank")
    return out
