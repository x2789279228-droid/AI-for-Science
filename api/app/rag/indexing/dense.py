"""Dense 检索（R7 自 indexing.py 逐字迁出）：查询向量缓存 + 论文向量矩阵。"""
from __future__ import annotations

import threading
from collections import OrderedDict

import numpy as np

from ... import cache, db
from ...config import settings
from ...log import logger
from .. import indexing as _pkg
from .embeddings import _unpack
from .indexer import _row_to_hit

# ---------- Dense（OpenAI 兼容 embeddings） ----------

_query_vec_lock = threading.Lock()
_query_vec_cache: OrderedDict[str, list[float]] = OrderedDict()   # LRU：查询向量复用
_QUERY_VEC_MAX = 128


_query_vec_inflight: dict[str, threading.Event] = {}   # 并发去重：同 key 等首个完成


def _query_vector(q: str) -> list[float] | None:
    """查询向量缓存：多路并行检索（Send 扇出）对同一查询文本各自调
    _pkg._embed_texts → N 次冗余 embedding API 往返（实测 8 路 ×0.7s）。
    按 (model, 文本) LRU 缓存 + in-flight 合并——并发同 key 只发一次
    embedding API，其余线程等 Event 后读缓存；持有者失败则等待者重试。"""
    key = f"{settings.embedding_model}::{q}"
    while True:
        with _query_vec_lock:
            hit = _query_vec_cache.get(key)
            if hit is not None:
                _query_vec_cache.move_to_end(key)
                return hit
            ev = _query_vec_inflight.get(key)
            if ev is None:
                _query_vec_inflight[key] = threading.Event()
                break
        ev.wait(timeout=15.0)   # 等持有者完成（超时兜底防悬挂）
    try:
        vecs = _pkg._embed_texts([q])
        qv = vecs[0] if vecs else None   # 逐批降级：失败位为 None（S1-1），不缓存空结果
        with _query_vec_lock:
            if qv:
                _query_vec_cache[key] = qv
                _query_vec_cache.move_to_end(key)
                if len(_query_vec_cache) > _QUERY_VEC_MAX:
                    _query_vec_cache.popitem(last=False)
            return qv
    finally:
        with _query_vec_lock:
            ev_done = _query_vec_inflight.pop(key, None)
        if ev_done:
            ev_done.set()   # 唤醒等待者（失败时等待者读到无缓存→自行重试）


# 按论文缓存的归一化向量矩阵（检索层小改 §三.2：零行为变化的清理）。
# 键含数据版本——重新解析/重索引 bump 后自然失效；进程外回填（backfill_embeddings.py）
# 靠 120s TTL 兜底。value=(去向量的行, 归一化 float32 矩阵)；无向量的论文不缓存。
_DENSE_BLOCK_CACHE: cache.TTLCache = cache.TTLCache(maxsize=64, ttl=120)


def _paper_dense_block(paper_id: str) -> tuple[list[dict], np.ndarray] | None:
    """取单篇的（去向量行, 归一化矩阵），带缓存。无向量 → None（不缓存）。"""
    mode = settings.chunk_context_mode or "none"
    vec_col = {"title_section": "vec_ctx", "llm": "vec_ctx_llm"}.get(mode, "vec")
    key = cache.rev_key("dense_block", settings.embedding_model, mode, paper_id)
    hit = _DENSE_BLOCK_CACHE.get(key)
    if hit is not None:
        return hit[0]
    rows = db.query(f"SELECT id AS chunk_id,paper_id,text,page,bbox_json,section_path,"
                    f"block_ids,kind,section_hier,pages_json,has_formula,figure_id,{vec_col} AS vec"
                    f" FROM chunks WHERE paper_id=? AND {vec_col} IS NOT NULL", (paper_id,))
    if not rows:
        return None
    dim = len(_unpack(rows[0]["vec"]))
    keep: list[dict] = []
    vecs: list[np.ndarray] = []
    for r in rows:
        v = _unpack(r["vec"])
        if len(v) != dim:   # 同篇内混维度（换过模型的脏数据）：逐行跳过，不炸 np.stack
            logger.warning(f"dense 跳过脏向量 chunk={r['chunk_id']} dim={len(v)}!={dim}",
                           module="retrieval")
            continue
        vecs.append(v)
        row = dict(zip(r.keys(), r))   # sqlite3.Row：keys() 出列名、迭代出值
        row.pop("vec", None)           # 缓存行去掉向量（矩阵已归一化留存）
        keep.append(row)
    if not keep:
        return None
    mat = np.stack(vecs).astype("float32")
    mat /= (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
    _DENSE_BLOCK_CACHE.set(key, (keep, mat))
    return keep, mat


def dense_search(paper_ids: list[str], q: str, top_k: int = 20) -> list[dict]:
    """Dense 检索：query 向量 × 库内落库向量（索引时已算好，查询零重算）。

    §三.2 矩阵缓存：逐论文取归一化矩阵（_pkg._paper_dense_block）拼相似度——省掉每次
    查询的读库、两次拷贝与重新归一化；结果与旧全量实现一致（同分块旧实现
    argsort 不稳定，现按稳定排序）。维度与查询不符的论文跳过并记日志（旧实现
    整路静默返回空，混维度还会 np.stack 抛异常）。

    评审 G1：paper_ids 去重保序——重复 id 此前会让同篇论文的块重复计分入选
    （同块出现两次占两个名额）。"""
    paper_ids = list(dict.fromkeys(paper_ids or []))
    if not paper_ids:
        return []
    qv_raw = _pkg._query_vector(q)
    if qv_raw is None:
        return []
    qv = np.asarray(qv_raw, dtype="float32")
    qv /= (np.linalg.norm(qv) + 1e-9)

    scored: list[tuple[float, dict]] = []
    for pid in paper_ids:
        block = _pkg._paper_dense_block(pid)
        if block is None:
            continue
        rows, mat = block
        if mat.shape[1] != len(qv):   # 换过 embedding 模型：该篇维度不匹配 → 跳过
            logger.warning(f"dense 跳过维度不符论文 {pid}: mat {mat.shape[1]} != query {len(qv)}",
                           module="retrieval")
            continue
        sims = mat @ qv
        scored.extend((float(sims[i]), rows[i]) for i in range(len(rows)))
    if not scored:
        return []
    scored.sort(key=lambda t: -t[0])
    return [_row_to_hit(r, score=s) for s, r in scored[:top_k]]
