"""本地 fastembed 与文本向量化（R7 自 indexing.py 逐字迁出）。"""
from __future__ import annotations

import struct
import time

import httpx
import numpy as np

from ...config import settings
from ...log import logger
from .. import indexing as _pkg

# 本地 fastembed 模型缓存（key = model_name）
_MODEL_CACHE: dict = {}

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


def _embed_texts(texts: list[str]) -> list[list[float]] | None:
    """按后端编码文本；失败返回 None（该批无向量，Dense 自动降级）。

    API 后端：批 8（方舟 Embeddings 单批上限 10）+ 指数退避重试
    （订阅套餐按请求计积分，连发会触发限流，必须留间隔）。
    """
    global _EMBED_LAST_ERROR
    mode = _pkg._backend_mode()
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
