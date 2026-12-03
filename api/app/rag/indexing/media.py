"""图像向量与图块向量合成（R7 自 indexing.py 逐字迁出）。"""
from __future__ import annotations

import httpx

from ...config import settings
from .. import indexing as _pkg


def embed_image(png_bytes: bytes) -> list[float] | None:
    """多模态图像向量：POST {embedding_base_url}/embeddings/multimodal。

    响应里 `data` 是**单个对象**（data.embedding，实测套餐端点口径），不是文本
    接口那种列表——解析分开处理。失败返回 None（图块降级为描述文本向量）。"""
    import base64
    if not (settings.embedding_api_key and png_bytes):
        return None
    try:
        resp = httpx.post(
            f"{settings.embedding_base_url.rstrip('/')}/embeddings/multimodal",
            headers={"Authorization": f"Bearer {settings.embedding_api_key}"},
            json={"model": settings.embedding_model,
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


def _figure_vec(ch: dict, text_vec: list[float] | None) -> list[float] | None:
    """图块向量按 figure_vector_mode 合成：desc=文本向量；image=图像向量；
    fused=两者归一化平均；none=None。"""
    mode = settings.figure_vector_mode or "desc"
    if mode == "none" or ch.get("kind") != "figure":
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
