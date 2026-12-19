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


def last_embed_error() -> str:
    """最近一次嵌入失败原因（进程内诊断）。以访问器取代跨模块读全局——
    `indexing._EMBED_LAST_ERROR` 此前未被导出，pipeline 直取触发 AttributeError
    把已完成的索引阶段炸成 job error（分级索引 S0 登记：嵌入限流失效模式）。
    globals().get 兜底：即便 reload/极端时序下全局被删也不抛 NameError。"""
    return globals().get("_EMBED_LAST_ERROR") or ""


def _embed_texts(texts: list[str]) -> list[list[float]] | None:
    """按后端编码文本；结果与 texts 逐位对齐，失败批的位为 None（逐批降级）。

    返回 None 仅表示「整体不可用」（后端 off / 无 key / 本地模型故障）；API 单批
    三次重试仍败只丢该批——此前任一批失败即整篇返回 None，大文档批量入库时
    一批限流就报废整篇向量（分级索引 S0 实测：3.2b 单次入库 1158 次 429，
    报废概率随索引规模线性放大）。失败原因经 last_embed_error() 查询。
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
        out: list[list[float] | None] = []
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
                out.extend(None for _ in batch)   # 逐批降级：洞位对齐，缺的走 backfill_embeddings 补
                logger.warning(f"embed batch {i // 8} 三次重试仍败 → 该批 {len(batch)} 条无向量",
                               module="embed")
            time.sleep(0.3)  # 批间隔，避开连发限流
        return out
    return None
