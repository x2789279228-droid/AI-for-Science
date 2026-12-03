"""Rerank 精排（R7 自 indexing.py 逐字迁出）。"""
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


def rerank_hits(query: str, hits: list[dict], top_k: int = 8, timeout: float = 5.0,
                model: str | None = None, documents: list[str] | None = None) -> list[dict] | None:
    """精排：query × 候选块相关性重排。失败返回 None（调用方降级回融合排序）。

    接口：POST {rerank_base_url}/rerank {"model", "query", "top_n", "documents"}
    → results[{index, relevance_score}]（智谱 BigModel / SiliconFlow / Jina 兼容格式；
    v2.3.0 起默认端点为智谱 open.bigmodel.cn 的 rerank 模型，实测响应字段同名兼容）。

    model / documents 为可选覆盖（检索层小改 §三.1，A/B 工具逐配置扫描用）；
    缺省请求体与旧版逐字节一致。

    评审 G3 边界处理：documents 长度与 hits 不一致 → 记日志返回 None（索引映射
    已失义，静默错位比降级更危险）；缺省路径缺失 text 的命中跳过（空文本块进
    重排是纯噪声）；成功时复位 _RERANK_LAST_ERROR。"""
    global _RERANK_LAST_ERROR
    if not hits:
        return []
    if not settings.rerank_api_key:
        return None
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
            json={"model": model or settings.rerank_model, "query": query[:1000],
                  "top_n": top_k, "documents": docs},
            timeout=timeout,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
        _RERANK_LAST_ERROR = ""   # 评审 G3：成功复位（此前失败态会一直挂着）
    except Exception as e:  # noqa: BLE001 —— rerank 属增强项，失败静默降级
        _RERANK_LAST_ERROR = f"{type(e).__name__}: {e}"[:200]
        logger.warning(f"rerank 失败 → 降级融合排序: {_RERANK_LAST_ERROR}", module="rerank")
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
