"""本地 fastembed 与文本向量化（R7 自 indexing.py 逐字迁出）。"""
from __future__ import annotations

import struct
import time

import httpx
import numpy as np

from ... import db
from ...config import settings
from ...log import logger
from .. import indexing as _pkg

# 本地 fastembed 模型缓存（key = model_name）
_MODEL_CACHE: dict = {}

# 最近一次嵌入失败原因。**必须在模块级初始化**：`last_embed_error()` 在「首次失败
# 之前」被调用（如 library/pipeline.py:213 的向量缺失归因路径）时，若全局尚未经
# 失败分支赋值，`_EMBED_LAST_ERROR` 处于未定义状态 → NameError 把整个解析作业
# 炸掉（2026-12-19 e2e ㊺ 实证：mini.pdf 首次 429 即触发）。S0/S1 修了「跨模块
# 直取」的 AttributeError，漏了「首读未定义」的 NameError。
_EMBED_LAST_ERROR: str = ""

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


# R2：向量打包/查询向量原语的公开名（memory/retrieve 等跨包消费方不再依赖
# 私有名；私有名保留为别名——scripts/backfill_embeddings 等导入面契约不变）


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


# ---------- 引擎拆分（四通道检索：文本引擎 vs 视觉引擎） ----------

def embedding_engine(kind: str = "text") -> tuple[str, str, str] | None:
    """嵌入引擎三元组 (base_url, api_key, model)。

    kind="vision"（通道 4 的图像向量与视觉查询向量）逐项回退到文本引擎配置——未单独
    配置视觉引擎时与文本引擎同一端点、同一模型，旧的单引擎配置行为逐字节不变。
    """
    if kind == "vision":
        base = settings.vision_embedding_base_url or settings.embedding_base_url
        key = settings.vision_embedding_api_key or settings.embedding_api_key
        model = settings.vision_embedding_model or settings.embedding_model
    else:
        base, key, model = (settings.embedding_base_url, settings.embedding_api_key,
                            settings.embedding_model)
    return (base.rstrip("/"), key, model) if base else None


def vision_available() -> bool:
    """视觉引擎是否可用（图像向量只能走 API 多模态端点；本地后端无图像模型）。"""
    eng = embedding_engine("vision")
    return bool(eng and eng[1] and settings.embedding_backend != "off")


def engines_differ() -> bool:
    """文本引擎与视觉引擎是否不同源（不同源时两个向量空间不可混用）。"""
    t, v = embedding_engine("text"), embedding_engine("vision")
    return bool(t and v and (t[0], t[2]) != (v[0], v[2]))


# ---------- 向量引擎账本（embed_ledger） ----------
# 每篇论文每一列的向量由哪个模型产出。换引擎时按篇判定是否需要重嵌——dense 的维度检查
# 挡不住「同维不同模型」（两个 1024 维模型的空间毫无关系，静默混用比缺席更糟）。
CHUNK_VEC_COLS = ("vec", "vec_ctx", "vec_ctx_llm")


def record_ledger(paper_id: str, cols: tuple[str, ...] | None = None,
                  model: str = "") -> dict:
    """把论文各列向量的引擎型号写入 embed_ledger（幂等 upsert）；返回 {col: (model, dim, n)}。"""
    model = model or settings.embedding_model
    cols = cols or (*CHUNK_VEC_COLS, "paper_vec")
    out: dict = {}
    with db.tx() as c:
        for col in cols:
            if col == "paper_vec":
                r = c.execute("SELECT LENGTH(paper_vec) d FROM papers WHERE id=?",
                              (paper_id,)).fetchone()
                n, d = (1, r["d"] if r else 0) if (r and r["d"]) else (0, 0)
            else:
                r = c.execute(f"SELECT COUNT(*) n, MAX(LENGTH({col})) d FROM chunks "
                              f"WHERE paper_id=? AND {col} IS NOT NULL", (paper_id,)).fetchone()
                n, d = (r["n"], r["d"]) if r else (0, 0)
            dim = (d // 4) if d else 0
            c.execute(
                "INSERT INTO embed_ledger(paper_id,col,model,dim,n,built_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(paper_id,col) DO UPDATE SET model=excluded.model, dim=excluded.dim, "
                "n=excluded.n, built_at=excluded.built_at",
                (paper_id, col, model, dim, n, time.time()))
            out[col] = (model, dim, n)
    return out


def ledger_model(paper_id: str, col: str = "vec") -> str | None:
    """该论文该列向量的引擎型号；无账本行（拆分前入库的旧论文）返回 None → 按维度兼容。"""
    rows = db.query("SELECT model FROM embed_ledger WHERE paper_id=? AND col=?", (paper_id, col))
    return rows[0]["model"] if rows else None


# 探针得到的「型号 → 维度」（账本里还没有该型号的记录时用；进程内缓存）
_ENGINE_DIM_PROBED: dict[str, int] = {}


def engine_dim(probe: bool = False) -> int | None:
    """当前文本引擎的向量维度：账本里有同型号记录就直接取；没有时 probe=True 才嵌一条短探针
    （1 次调用）。只有 CLI 类调用方可以 probe——健康 / 状态类路径不得打嵌入端点，拿到 None
    就当不知道。"""
    model = settings.embedding_model
    rows = db.query("SELECT dim FROM embed_ledger WHERE model=? AND dim>0 LIMIT 1", (model,))
    if rows:
        return int(rows[0]["dim"])
    if not probe or settings.embedding_backend == "off":
        return None
    if model not in _ENGINE_DIM_PROBED:
        v = _embed_texts(["dimension probe"])
        if v and v[0]:
            _ENGINE_DIM_PROBED[model] = len(v[0])
    return _ENGINE_DIM_PROBED.get(model)


def engine_status() -> dict:
    """全库向量与当前文本引擎的一致性：ok / stale（需重嵌）/ unknown（无账本行）。"""
    model = settings.embedding_model
    rows = db.query(
        "SELECT p.id, (SELECT model FROM embed_ledger l WHERE l.paper_id=p.id AND l.col='vec') AS m "
        "FROM papers p WHERE p.status='active'")
    out = {"model": model, "ok": 0, "stale": 0, "unknown": 0, "stale_papers": []}
    for r in rows:
        if not r["m"]:
            out["unknown"] += 1
        elif r["m"] == model:
            out["ok"] += 1
        else:
            out["stale"] += 1
            out["stale_papers"].append(r["id"])
    return out


def last_embed_error() -> str:
    """最近一次嵌入失败原因（进程内诊断）。以访问器取代跨模块读全局——
    `indexing._EMBED_LAST_ERROR` 此前未被导出，pipeline 直取触发 AttributeError
    把已完成的索引阶段炸成 job error（分级索引 S0 登记：嵌入限流失效模式）。
    globals().get 兜底：即便 reload/极端时序下全局被删也不抛 NameError。"""
    return globals().get("_EMBED_LAST_ERROR") or ""


def _embed_texts(texts: list[str], kind: str = "text", progress=None) -> list[list[float]] | None:
    """按后端编码文本；结果与 texts 逐位对齐，失败批的位为 None（逐批降级）。
    progress(done, total)：可选进度回调（同步段建索引用，每批完成后调用一次）。

    kind="vision"（视觉通道的查询向量）：用视觉引擎编码文本——图像向量与查询向量必须同源
    才可比；未单独配置视觉引擎时与文本引擎同一端点（逐字节同旧行为）。

    返回 None 仅表示「整体不可用」（后端 off / 无 key / 本地模型故障）；API 单批
    三次重试仍败只丢该批——此前任一批失败即整篇返回 None，大文档批量入库时
    一批限流就报废整篇向量（分级索引 S0 实测：3.2b 单次入库 1158 次 429，
    报废概率随索引规模线性放大）。失败原因经 last_embed_error() 查询。
    API 后端：批 8（方舟 Embeddings 单批上限 10）+ 指数退避重试
    （订阅套餐按请求计积分，连发会触发限流，必须留间隔）。
    """
    global _EMBED_LAST_ERROR
    mode = _pkg._backend_mode()
    eng = embedding_engine(kind)
    logger.info(f"embed 启动 mode={mode} n={len(texts)} model={eng[2] if eng else settings.embedding_model}",
                module="embed")
    if mode == "local":
        try:
            model = _local_model()
            out = [list(v) for v in model.embed(texts)]
            if progress is not None:
                progress(len(texts), len(texts))
            return out
        except Exception as e:  # noqa: BLE001 —— 本地模型故障降级记录
            _EMBED_LAST_ERROR = f"local:{type(e).__name__}: {e}"
            return None
    if mode == "api" and eng and eng[1]:
        out: list[list[float] | None] = []
        # P10#3：批大小配置化（默认 8 与既往一致；EMBED_BATCH_SIZE 可调，供应商上限
        # 不同——方舟 10、OpenAI 兼容端点通常更大）
        bs = max(1, int(settings.embed_batch_size or 8))
        for i in range(0, len(texts), bs):
            batch = texts[i:i + bs]
            ok = False
            # Round6：429 专用长退避 2/6/15s——分钟级令牌桶窗口内短退避（旧 2/4/6s
            # 合计 ~12s）三连撞墙，dense 整轮缺席致 zh 检索崩（round5 eval 0.4 实证）
            _BACKOFF_429 = (2.0, 6.0, 15.0)
            for attempt in range(3):
                try:
                    resp = httpx.post(
                        f"{eng[0]}/embeddings",
                        headers={"Authorization": f"Bearer {eng[1]}"},
                        json={"model": eng[2], "input": batch},
                        timeout=120,
                    )
                    if resp.status_code == 429:  # 限流：退避后重试
                        _EMBED_LAST_ERROR = f"api:429 rate_limited (batch {i // bs})"
                        logger.warning(f"embed 限流退避 batch {i // bs} attempt {attempt}: {_EMBED_LAST_ERROR}", module="embed")
                        time.sleep(_BACKOFF_429[min(attempt, len(_BACKOFF_429) - 1)])
                        continue
                    resp.raise_for_status()
                    data = sorted(resp.json()["data"], key=lambda d: d["index"])
                    out.extend(d["embedding"] for d in data)
                    ok = True
                    break
                except Exception as e:  # noqa: BLE001 —— 网络异常退避重试
                    _EMBED_LAST_ERROR = f"api:{type(e).__name__}: {e}"[:200]
                    logger.warning(f"embed 异常退避 batch {i // bs} attempt {attempt}: {_EMBED_LAST_ERROR}", module="embed")
                    time.sleep(1.0 * (attempt + 1))
            if not ok:
                out.extend(None for _ in batch)   # 逐批降级：洞位对齐，缺的走 backfill_embeddings 补
                logger.warning(f"embed batch {i // bs} 三次重试仍败 → 该批 {len(batch)} 条无向量",
                               module="embed")
            time.sleep(0.3)  # 批间隔，避开连发限流
            if progress is not None:
                progress(min(i + len(batch), len(texts)), len(texts))
        return out
    return None
