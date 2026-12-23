"""图像向量与图块向量合成（R7 自 indexing.py 逐字迁出）。"""
from __future__ import annotations

import httpx

from ...config import settings
from ...log import logger
from .. import indexing as _pkg


def embed_image(png_bytes: bytes) -> list[float] | None:
    """多模态图像向量：POST {vision_base_url}/embeddings/multimodal（视觉引擎）。

    响应里 `data` 是**单个对象**（data.embedding，实测套餐端点口径），不是文本
    接口那种列表——解析分开处理。失败返回 None（图块降级为描述文本向量）。
    引擎拆分后走 embedding_engine("vision")：未单独配置视觉引擎时与文本引擎同端点。"""
    import base64
    eng = _pkg.embedding_engine("vision")
    if not (eng and eng[1] and png_bytes):
        return None
    try:
        resp = httpx.post(
            f"{eng[0]}/embeddings/multimodal",
            headers={"Authorization": f"Bearer {eng[1]}"},
            json={"model": eng[2],
                  "input": [{"type": "image_url", "image_url": {
                      "url": "data:image/png;base64," + base64.b64encode(png_bytes).decode()}}]},
            timeout=60)
        resp.raise_for_status()
        data = resp.json().get("data")
        if isinstance(data, list):
            data = data[0] if data else None
        vec = (data or {}).get("embedding")
        return list(vec) if vec else None
    except Exception:  # noqa: BLE001 —— 图向量属增强项，失败降级描述文本向量
        return None


_engines_mismatch_warned = False


def _figure_vec(ch: dict, text_vec: list[float] | None) -> list[float] | None:
    """图块向量按 figure_vector_mode 合成：desc=文本向量；image=图像向量；
    fused=两者归一化平均；none=None。

    引擎拆分后文本引擎与视觉引擎可以不同源——两个向量空间不可相加也不可比较：
    不同源时 image/fused 档退回文本向量（图像向量归独立的视觉通道），记一次日志。"""
    global _engines_mismatch_warned
    mode = settings.figure_vector_mode or "desc"
    if mode == "none" or ch.get("kind") != "figure":
        return text_vec
    if mode in ("image", "fused") and _pkg.engines_differ():
        if not _engines_mismatch_warned:
            _engines_mismatch_warned = True
            logger.warning(f"figure_vector_mode={mode} 需要文本与视觉引擎同源；当前文本引擎 "
                           f"{settings.embedding_model} ≠ 视觉引擎 "
                           f"{settings.vision_embedding_model or settings.embedding_model}——"
                           f"图块稠密向量退回描述文本向量，图像向量由视觉通道（通道 4）独立检索",
                           module="retrieval")
        return text_vec
    img_vec = None
    path = ch.get("image_path") or ""
    if mode in ("image", "fused") and path:
        try:
            with open(path, "rb") as fh:
                img_vec = _pkg.embed_image(fh.read())
        except OSError:
            img_vec = None
    if mode == "image":
        return img_vec if img_vec is not None else text_vec
    if mode == "fused" and img_vec is not None and text_vec is not None:
        import numpy as _np
        a = _np.asarray(img_vec, dtype="float32")
        b = _np.asarray(text_vec, dtype="float32")
        if a.shape == b.shape:
            a = a / (_np.linalg.norm(a) + 1e-9)
            b = b / (_np.linalg.norm(b) + 1e-9)
            fused = (a + b) / 2.0
            return list(fused)
    return text_vec
