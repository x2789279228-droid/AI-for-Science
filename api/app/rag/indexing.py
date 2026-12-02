"""索引层：SQLite FTS5（Sparse/BM25，必开）+ Dense（向量在索引时计算并落库）。

Dense 后端三选一（EMBEDDING_BACKEND）：
- api   ：OpenAI 兼容 /embeddings（SiliconFlow BGE-M3 / 方舟 doubao-embedding-vision）
- local ：fastembed 本地 BGE-M3（零 API 依赖）
- off   ：纯 BM25
无向量落库时该 paper 的 Dense 通道自动关闭，检索管线不变（RRF 单路=退化为排序）。
"""
from __future__ import annotations

import json
import re
import struct
import threading
import time
from collections import OrderedDict
from typing import Any

import httpx
import numpy as np

from .. import cache, db
from ..config import settings
from ..log import logger
from .cjk import cjk_bigram

_MODEL_CACHE: dict[str, Any] = {}
_EMBED_LAST_ERROR: str = ""  # 最近一次向量化失败原因（诊断用，任务消息会带出）
_RERANK_LAST_ERROR: str = ""  # 最近一次 rerank 失败原因（诊断用）


# ---------- 本地 fastembed ----------

# fastembed 支持的本地多语模型（BGE-M3 不在本机 fastembed 版本列表内；
# 按可用性选最优：e5-large 多语最强，依次降级）。向量维度不同源——dense 通道
# 全库同源即可自洽；跨后端混用会在检索质量上如实降级。
_LOCAL_FALLBACK_MODELS = ["intfloat/multilingual-e5-large",
                          "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"]


def _local_model():
    from fastembed import TextEmbedding
    key = f"local:{settings.embedding_model}"
    if key not in _MODEL_CACHE:
        try:
            _MODEL_CACHE[key] = TextEmbedding(model_name=settings.embedding_model)
        except ValueError:
            # embedding_model 配的是云端模型名（如方舟 doubao-embedding-vision）时
            # fastembed 不支持 → 按可用性回退本地多语模型
            global _EMBED_LAST_ERROR
            resolved = ""
            last_err: Exception | None = None
            for name in _LOCAL_FALLBACK_MODELS:
                try:
                    resolved = name
                    _MODEL_CACHE[key] = TextEmbedding(model_name=name)
                    break
                except Exception as e:  # noqa: BLE001 —— 逐个探测（含模型下载失败）
                    last_err = e
            if key not in _MODEL_CACHE:
                raise RuntimeError(
                    f"本地嵌入不可用：{settings.embedding_model} 与回退模型均失败"
                    f"（最后错误 {type(last_err).__name__}）") from last_err
            _EMBED_LAST_ERROR = (f"local:{settings.embedding_model} 不被 fastembed 支持，"
                                 f"回退 {resolved}")
            logger.warning(_EMBED_LAST_ERROR, module="embed")
    return _MODEL_CACHE[key]


def _pack(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f4")


# ---------- 向量化（索引时） ----------

def _backend_mode() -> str:
    backend = settings.embedding_backend
    if backend in ("api", "local", "off"):
        return backend
    return "api" if settings.embedding_api_key else ("local" if settings.dense_enabled else "off")


def _embed_texts(texts: list[str]) -> list[list[float]] | None:
    """按后端编码文本；失败返回 None（该批无向量，Dense 自动降级）。

    API 后端：批 8（方舟 Embeddings 单批上限 10）+ 指数退避重试
    （订阅套餐按请求计积分，连发会触发限流，必须留间隔）。
    """
    global _EMBED_LAST_ERROR
    mode = _backend_mode()
    logger.info(f"embed 启动 mode={mode} n={len(texts)} model={settings.embedding_model}", module="embed")
    if mode == "local":
        try:
            model = _local_model()
            return [list(v) for v in model.embed(texts)]
        except Exception as e:  # noqa: BLE001 —— 本地模型故障降级记录
            _EMBED_LAST_ERROR = f"local:{type(e).__name__}: {e}"
            return None
    if mode == "api" and settings.embedding_api_key:
        out: list[list[float]] = []
        for i in range(0, len(texts), 8):
            batch = texts[i:i + 8]
            ok = False
            # Round6：429 专用长退避 2/6/15s——分钟级令牌桶窗口内短退避（旧 2/4/6s
            # 合计 ~12s）三连撞墙，dense 整轮缺席致 zh 检索崩（round5 eval 0.4 实证）
            _BACKOFF_429 = (2.0, 6.0, 15.0)
            for attempt in range(3):
                try:
                    resp = httpx.post(
                        f"{settings.embedding_base_url.rstrip('/')}/embeddings",
                        headers={"Authorization": f"Bearer {settings.embedding_api_key}"},
                        json={"model": settings.embedding_model, "input": batch},
                        timeout=120,
                    )
                    if resp.status_code == 429:  # 限流：退避后重试
                        _EMBED_LAST_ERROR = f"api:429 rate_limited (batch {i // 8})"
                        logger.warning(f"embed 限流退避 batch {i // 8} attempt {attempt}: {_EMBED_LAST_ERROR}", module="embed")
                        time.sleep(_BACKOFF_429[min(attempt, len(_BACKOFF_429) - 1)])
                        continue
                    resp.raise_for_status()
                    data = sorted(resp.json()["data"], key=lambda d: d["index"])
                    out.extend(d["embedding"] for d in data)
                    ok = True
                    break
                except Exception as e:  # noqa: BLE001 —— 网络异常退避重试
                    _EMBED_LAST_ERROR = f"api:{type(e).__name__}: {e}"[:200]
                    logger.warning(f"embed 异常退避 batch {i // 8} attempt {attempt}: {_EMBED_LAST_ERROR}", module="embed")
                    time.sleep(1.0 * (attempt + 1))
            if not ok:
                return None  # 任一批重试仍败 → 整批降级，由调用方如实报告
            time.sleep(0.3)  # 批间隔，避开连发限流
        return out
    return None


def index_chunks(paper_id: str, chunks: list[dict], with_context: bool = False) -> int:
    """落库 + 双索引（深挖工程 2.1）。

    展示文本 text 只管展示与引文核对；检索文本 text_index 按 chunk_context_mode
    组成（none=与 text 一致；title_section=「论文标题 › 层级章节」前缀；llm=再加
    LLM 上下文句——上下文句从 chunk_contexts 缓存取，缺失则该块不带句）。vec 照旧；
    vec_ctx 在档位不为 none 时一并算出。影子全文表 chunks_fts_ctx 始终与 chunks
    行数一致（验收线），none 档查询读 chunks_fts 不受影响。
    """
    from .chunking import build_index_text, chunk_block_key

    title_row = db.query("SELECT title FROM papers WHERE id=?", (paper_id,))
    paper_title = (title_row[0]["title"] if title_row else "") or ""
    mode = settings.chunk_context_mode or "none"
    texts = [ch["text"] for ch in chunks]
    index_texts: list[str] = []
    ctx_rows = db.query("SELECT block_key, context FROM chunk_contexts WHERE paper_id=?",
                        (paper_id,)) if chunks else []
    ctx_map = {r["block_key"]: r["context"] for r in ctx_rows}
    # with_context=True：新旧两套一起建（2.4 三变体 A/B 切配置不重建）；
    # 否则按档位建（none 档与旧版逐字节一致）
    build_title = with_context or mode in ("title_section", "llm")
    build_llm = with_context or mode == "llm"
    llm_texts: list[str] = []
    for ch in chunks:
        hier = ch.get("section_hier") or ch.get("section_path") or ""
        llm_ctx = ctx_map.get(chunk_block_key(ch.get("block_ids") or [], ch["text"]), "") or ""
        extra = ch.get("index_extra") or ""
        index_texts.append(build_index_text(paper_title, hier, ch["text"], None, extra)
                           if build_title else ch["text"])
        # llm 档：title 前缀 + LLM 上下文句 + 正文（上下文句缺失时退化为 title 档文本）
        llm_texts.append(build_index_text(paper_title, hier, ch["text"], llm_ctx or None, extra))
    vecs = _embed_texts(texts) if chunks else None
    vecs_ctx = _embed_texts(index_texts) if (chunks and build_title) else None
    vecs_ctx_llm = _embed_texts(llm_texts) if (chunks and build_llm) else None

    def _vec_at(col_vecs, seq):
        return col_vecs[seq] if col_vecs is not None else None
    with db.tx() as c:
        c.execute("DELETE FROM chunks WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts_ctx WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts_ctx_llm WHERE paper_id=?", (paper_id,))
        for seq, ch in enumerate(chunks):
            cid = db.new_id("c_")
            v0 = _vec_at(vecs, seq)
            v1 = _vec_at(vecs_ctx, seq) if vecs_ctx is not None else None
            v2 = _vec_at(vecs_ctx_llm, seq) if vecs_ctx_llm is not None else None
            vec_blob = _pack(v0) if v0 else None
            vec_ctx_blob = _pack(v1) if v1 else None
            vec_ctx_llm_blob = _pack(v2) if v2 else None
            c.execute(
                "INSERT INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,section_path,"
                "block_ids,kind,vec,text_index,section_hier,pages_json,vec_ctx,"
                "text_index_llm,vec_ctx_llm,figure_id,has_formula) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, paper_id, seq, ch["text"], cjk_bigram(ch["text"]), ch["page"],
                 json.dumps(ch["bbox"]), ch["section_path"], json.dumps(ch["block_ids"]),
                 ch["kind"], vec_blob, index_texts[seq], ch.get("section_hier", ""),
                 json.dumps(ch.get("pages") or []), vec_ctx_blob,
                 llm_texts[seq] if build_llm else "", vec_ctx_llm_blob,
                 ch.get("figure_id", ""), int(bool(ch.get("has_formula")))),
            )
            c.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (cid, paper_id, cjk_bigram(ch["text"])))
            c.execute("INSERT INTO chunks_fts_ctx(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (cid, paper_id, cjk_bigram(index_texts[seq])))
            c.execute("INSERT INTO chunks_fts_ctx_llm(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (cid, paper_id, cjk_bigram(llm_texts[seq])))
    cache.bump_revision()   # 重索引即失效 dense 矩阵缓存（jobs 解析链路末尾另有一 bump）
    return len(chunks)


def fts_search(paper_ids: list[str], q: str, top_k: int = 20) -> list[dict]:
    """BM25 检索。查询先过 CJK bigram（中文可命中），英文词安全转义；多词 OR 提高召回。"""
    if not paper_ids:
        return []
    terms = [t for t in "".join(ch if ch.isalnum() else " " for ch in cjk_bigram(q)).split() if t][:16]
    if not terms:
        return []
    match = " OR ".join(f'"{t}"' for t in terms)
    ph = ",".join("?" * len(paper_ids))
    # 2.1：按档位选全文表（none 与旧版逐字节一致；title/llm 读对应影子表）
    fts_table = {"title_section": "chunks_fts_ctx", "llm": "chunks_fts_ctx_llm"}.get(
        settings.chunk_context_mode or "none", "chunks_fts")
    try:
        rows = db.query(
            f"SELECT f.chunk_id, f.paper_id, bm25({fts_table}) AS score, c.text, c.page,"
            f" c.bbox_json, c.section_path, c.block_ids, c.kind, c.section_hier, c.pages_json,"
            f" c.has_formula, c.figure_id"
            f" FROM {fts_table} f JOIN chunks c ON c.id=f.chunk_id"
            f" WHERE {fts_table} MATCH ? AND f.paper_id IN ({ph})"
            f" ORDER BY score LIMIT ?",
            (match, *paper_ids, top_k),
        )
    except Exception:  # noqa: BLE001 —— FTS 查询失败返回空集
        return []
    return [_row_to_hit(r, score=-r["score"]) for r in rows]


def _row_to_hit(r: Any, score: float) -> dict:
    hit = {"chunk_id": r["chunk_id"], "paper_id": r["paper_id"], "text": r["text"],
           "page": r["page"], "bbox": json.loads(r["bbox_json"] or "[]"),
           "section_path": r["section_path"], "block_ids": json.loads(r["block_ids"] or "[]"),
           "kind": r["kind"], "score": round(float(score), 4)}
    # 2.1：层级章节路径与页集只增不改（旧消费者不感知）
    keys = r.keys() if hasattr(r, "keys") else []
    if "section_hier" in keys:
        hit["section_hier"] = r["section_hier"] or ""
    if "pages_json" in keys:
        hit["pages"] = json.loads(r["pages_json"] or "[]")
    if "has_formula" in keys:
        hit["has_formula"] = bool(r["has_formula"])
    if "figure_id" in keys:
        hit["figure_id"] = r["figure_id"] or ""
    return hit


# ---------- Dense（OpenAI 兼容 embeddings） ----------

_query_vec_lock = threading.Lock()
_query_vec_cache: OrderedDict[str, list[float]] = OrderedDict()   # LRU：查询向量复用
_QUERY_VEC_MAX = 128


_query_vec_inflight: dict[str, threading.Event] = {}   # 并发去重：同 key 等首个完成


def _query_vector(q: str) -> list[float] | None:
    """查询向量缓存：多路并行检索（Send 扇出）对同一查询文本各自调
    _embed_texts → N 次冗余 embedding API 往返（实测 8 路 ×0.7s）。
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
        vecs = _embed_texts([q])
        with _query_vec_lock:
            if vecs:
                _query_vec_cache[key] = vecs[0]
                _query_vec_cache.move_to_end(key)
                if len(_query_vec_cache) > _QUERY_VEC_MAX:
                    _query_vec_cache.popitem(last=False)
            return vecs[0] if vecs else None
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

    §三.2 矩阵缓存：逐论文取归一化矩阵（_paper_dense_block）拼相似度——省掉每次
    查询的读库、两次拷贝与重新归一化；结果与旧全量实现一致（同分块旧实现
    argsort 不稳定，现按稳定排序）。维度与查询不符的论文跳过并记日志（旧实现
    整路静默返回空，混维度还会 np.stack 抛异常）。

    评审 G1：paper_ids 去重保序——重复 id 此前会让同篇论文的块重复计分入选
    （同块出现两次占两个名额）。"""
    paper_ids = list(dict.fromkeys(paper_ids or []))
    if not paper_ids:
        return []
    qv_raw = _query_vector(q)
    if qv_raw is None:
        return []
    qv = np.asarray(qv_raw, dtype="float32")
    qv /= (np.linalg.norm(qv) + 1e-9)

    scored: list[tuple[float, dict]] = []
    for pid in paper_ids:
        block = _paper_dense_block(pid)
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


# ---------- Rerank（bge-reranker，OpenAI 兼容 /rerank） ----------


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
    覆盖 settings（A/B 工具扫描用，与 rerank_hits 的 documents 参数配套）；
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
        docs = build_rerank_docs([h for _, h in usable])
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


# ---------- 图像向量（深挖工程 3.3） ----------

def _boost_table_hits(hits: list[dict]) -> list[dict]:
    """标识符类问题 → 已命中的表格块加权（×2.5）后重排。

    数值参数主要住在表里（Table 1/3 的 d_model=512 一行）；RRF 均值化会稀释
    BM25 的表格强命中，导致「d_model=512」这类题 top-5 检索缺失（round3 实证：
    正文块 model/dimension 双词命中 BM25 ~7.3 分压过表格块 ~3.8 分）。
    只对已在结果内的 kind=table 命中加权（不引入表外块），非标识符问题零影响。
    """
    out: list[dict] = []
    for h in hits:
        if h.get("kind") == "table":
            key = "rrf" if h.get("rrf") is not None else "score"
            h = {**h, key: round(float(h[key] or 0.0) * 2.5, 6), "table_boosted": True}
        out.append(h)

    def _s(h: dict) -> float:
        return float(h.get("rrf") or h.get("score") or 0.0)

    return sorted(out, key=lambda h: -_s(h))


# ---------- RRF 融合 ----------

def rrf_fuse(*channel_lists: tuple[str, list[dict]], k: int = 60, top_k: int = 20,
             channel_weights: dict[str, float] | None = None) -> list[dict]:
    """Reciprocal Rank Fusion：多路检索结果按 rank 融合，保留元数据与来源通道。

    v2.3.0 多面归并：同一 chunk 被多个检索面分支命中时聚合 `aspects`（sorted 去重），
    `aspect` 保留首分支值向后兼容——修复「一块证据只归属一个检索面」造成的
    机械性覆盖误判（该块实际同时支撑两个面时，另一面被误记缺失）。

    channel_weights（检索层小改 §三）：通道分数权重，缺省全 1.0=旧版行为；
    仅评测扫描传入（dense 通道权重），生产不传。
    """
    scores: dict[str, float] = {}
    meta: dict[str, dict] = {}
    for channel, lst in channel_lists:
        w = (channel_weights or {}).get(channel, 1.0)
        for rank, hit in enumerate(lst):
            cid = hit["chunk_id"]
            scores[cid] = scores.get(cid, 0.0) + w * 1.0 / (k + rank + 1)
            if cid not in meta:
                meta[cid] = {**hit, "sources": []}
            else:
                # 多面归并：二次出现的同块聚合检索面标签（首分支 aspect 不变）
                prev = {a for a in (meta[cid].get("aspects")
                                    or [meta[cid].get("aspect")]) if a}
                cur = hit.get("aspect")
                if cur:
                    prev.add(cur)
                meta[cid]["aspects"] = sorted(prev)
            meta[cid]["sources"].append({"channel": channel, "rank": rank, "score": hit["score"]})
    fused = sorted(meta.values(), key=lambda h: -scores[h["chunk_id"]])[:top_k]
    for h in fused:
        h["rrf"] = round(scores[h["chunk_id"]], 6)
        if not h.get("aspects") and h.get("aspect"):
            h["aspects"] = [h["aspect"]]
    return fused


_TABLE_HINT_ZH = re.compile(r"层数|参数量|参数个数|模型大小|模型规模|隐藏层|维度|头数")
def hybrid_search(paper_ids: list[str], q: str, top_k: int = 20, *,
                  rrf_k: int = 60, dense_weight: float = 1.0,
                  summary_weight: float | None = None) -> dict:
    """混合检索入口：BM25 +（可选）Dense → RRF。返回 hits + 诊断信息。

    rrf_k / dense_weight / summary_weight 仅评测扫描用（scripts/eval_rerank_ab.py）；
    缺省与旧版逐序一致，生产调用不传即行为不变。"""
    bm25 = fts_search(paper_ids, q, top_k)
    dense = dense_search(paper_ids, q, top_k) if settings.dense_enabled else []
    channels = ["bm25"] + (["dense"] if dense else [])
    if dense:
        hits = rrf_fuse(("bm25", bm25), ("dense", dense), k=rrf_k, top_k=top_k,
                        channel_weights={"dense": dense_weight} if dense_weight != 1.0 else None)
    else:
        hits = bm25
    sw = settings.summary_rrf_weight if summary_weight is None else summary_weight
    if sw != 1.0:
        hits = _apply_summary_weight(hits, sw)[:top_k]
    # Round5：中文超参词（层数/参数量…）与 d_model 类标识符同触发表块加权——
    # 「模型层数与参数量」维度此前 dense 泛相似正文块压过 Table 1（eval 实证）
    is_table_query = bool(_IDENT_TOKEN.search(q or "") or _TABLE_HINT_ZH.search(q or ""))
    if is_table_query:
        hits = _boost_table_hits(hits)[:top_k]
        # Round8 表块保位：若 top_k 内无 kind=table 命中（被 summary/正文块挤掉），
        # 强制注入 BM25 最优表块——超参数值的唯一可靠来源是表格，不许丢失
        if not any(h.get("kind") == "table" for h in hits):
            rescued = _table_only_search(paper_ids, top_k=2)
            if rescued:
                seen = {h.get("chunk_id") for h in hits}
                for r in rescued:
                    r = {**r, "table_rescued": True}
                    if r["chunk_id"] not in seen:
                        hits = hits[:-1] + [r] if len(hits) >= top_k else hits + [r]
                channels = sorted(set(channels + ["table_rescue"]))
    return {"hits": hits, "channels": channels, "bm25_count": len(bm25), "dense_count": len(dense)}
