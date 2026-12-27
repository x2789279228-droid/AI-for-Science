"""图块向量合成与图像向量补测（A1）：rag/indexing/media.py。

覆盖 _figure_vec 四档（none / desc / image / fused）、图像向量失败与文件缺失回落、
引擎不同源时退回文本向量且只告警一次、非 figure 块直通；顺带经 HTTP 边界补测
embed_image 的守卫 / 成功 / 失败分支（模块覆盖率 ≥85%）。
所有 settings 字段显式钉住；全局 _engines_mismatch_warned 在每个用例前复位。
"""
from __future__ import annotations

import base64
import types

import pytest

from app.config import settings
from app.rag import indexing
from app.rag.indexing import media


@pytest.fixture(autouse=True)
def _vec_env(monkeypatch, tmp_path):
    """钉死文本/视觉引擎同源（视觉三项留空 → 逐项回退文本引擎），复位告警标志。"""
    monkeypatch.setattr(settings, "figure_vector_mode", "desc")
    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_base_url", "https://text.example/v1")
    monkeypatch.setattr(settings, "embedding_api_key", "k-text")
    monkeypatch.setattr(settings, "embedding_model", "text-model")
    monkeypatch.setattr(settings, "vision_embedding_base_url", "")
    monkeypatch.setattr(settings, "vision_embedding_api_key", "")
    monkeypatch.setattr(settings, "vision_embedding_model", "")
    monkeypatch.setattr(media, "_engines_mismatch_warned", False)
    return tmp_path


def _figure(tmp_path, name: str = "fig.png", data: bytes | None = b"PNG-BYTES") -> dict:
    p = tmp_path / name
    if data is not None:
        p.write_bytes(data)
    return {"kind": "figure", "image_path": str(p)}


def _no_image_embed(monkeypatch):
    def boom(_b):
        raise AssertionError("此档/此场景不应调用图像向量")

    monkeypatch.setattr(indexing, "embed_image", boom)


# ---------- 四档模式 ----------

def test_figure_vec_none_mode_returns_text_vec(monkeypatch, _vec_env):
    """none 档：不碰图像向量，直接返回文本向量。"""
    monkeypatch.setattr(settings, "figure_vector_mode", "none")
    _no_image_embed(monkeypatch)
    text_vec = [1.0, 0.0]
    assert indexing._figure_vec(_figure(_vec_env), text_vec) == text_vec


def test_figure_vec_desc_mode_and_empty_mode_return_text_vec(monkeypatch, _vec_env):
    """desc 档（及空串按 desc 处理）：返回文本向量且不读图/不调图像引擎。"""
    _no_image_embed(monkeypatch)
    text_vec = [0.25, 0.75]
    monkeypatch.setattr(settings, "figure_vector_mode", "desc")
    assert indexing._figure_vec(_figure(_vec_env), text_vec) == text_vec
    monkeypatch.setattr(settings, "figure_vector_mode", "")
    assert indexing._figure_vec(_figure(_vec_env), text_vec) == text_vec


def test_figure_vec_non_figure_block_passes_through_in_all_modes(monkeypatch, _vec_env):
    """非 figure 块任何档都直通文本向量（不读图、不告警）。"""
    _no_image_embed(monkeypatch)
    ch = {"kind": "paragraph", "image_path": str(_vec_env / "fig.png")}
    for mode in ("none", "desc", "image", "fused"):
        monkeypatch.setattr(settings, "figure_vector_mode", mode)
        assert indexing._figure_vec(ch, [1.0]) == [1.0], mode
    assert media._engines_mismatch_warned is False


def test_figure_vec_image_mode_reads_image_bytes_and_returns_image_vec(monkeypatch, _vec_env):
    """image 档：读取 chunk.image_path 的字节交给 embed_image，返回图像向量。"""
    monkeypatch.setattr(settings, "figure_vector_mode", "image")
    ch = _figure(_vec_env, data=b"\x89PNG-specific-bytes")
    seen: list[bytes] = []

    def fake_embed_image(data: bytes):
        seen.append(data)
        return [0.5, 0.25]

    monkeypatch.setattr(indexing, "embed_image", fake_embed_image)
    assert indexing._figure_vec(ch, [1.0]) == [0.5, 0.25]
    assert seen == [b"\x89PNG-specific-bytes"], "必须把图片文件的真实字节传给图像引擎"


def test_figure_vec_image_mode_falls_back_when_image_embed_fails(monkeypatch, _vec_env):
    """image 档：图像向量失败（None）→ 回退文本向量。"""
    monkeypatch.setattr(settings, "figure_vector_mode", "image")
    monkeypatch.setattr(indexing, "embed_image", lambda b: None)
    assert indexing._figure_vec(_figure(_vec_env), [1.0]) == [1.0]


def test_figure_vec_image_mode_missing_or_empty_path_falls_back(monkeypatch, _vec_env):
    """image 档：图片文件不存在 / 路径为空 → 不调图像引擎，回退文本向量。"""
    monkeypatch.setattr(settings, "figure_vector_mode", "image")
    _no_image_embed(monkeypatch)
    missing = {"kind": "figure", "image_path": str(_vec_env / "does-not-exist.png")}
    assert indexing._figure_vec(missing, [1.0]) == [1.0]
    assert indexing._figure_vec({"kind": "figure", "image_path": ""}, [1.0]) == [1.0]
    assert indexing._figure_vec({"kind": "figure"}, [1.0]) == [1.0]


def test_figure_vec_fused_mode_averages_normalized_vectors(monkeypatch, _vec_env):
    """fused 档：图像向量与文本向量各自 L2 归一化后平均（3,4 + 0,1 → 0.3,0.9）。"""
    monkeypatch.setattr(settings, "figure_vector_mode", "fused")
    monkeypatch.setattr(indexing, "embed_image", lambda b: [3.0, 4.0])
    out = indexing._figure_vec(_figure(_vec_env), [0.0, 1.0])
    assert out == pytest.approx([0.3, 0.9], abs=1e-6)


def test_figure_vec_fused_mode_falls_back_on_dim_mismatch_or_missing_vector(monkeypatch, _vec_env):
    """fused 档：维度不一致 / 图像失败 → 回退文本向量；文本向量缺失时保持 None。"""
    monkeypatch.setattr(settings, "figure_vector_mode", "fused")
    ch = _figure(_vec_env)
    monkeypatch.setattr(indexing, "embed_image", lambda b: [1.0, 2.0, 3.0])
    assert indexing._figure_vec(ch, [1.0, 0.0]) == [1.0, 0.0], "维度不同不可相加"
    monkeypatch.setattr(indexing, "embed_image", lambda b: None)
    assert indexing._figure_vec(ch, [1.0, 0.0]) == [1.0, 0.0], "图像向量缺席回退文本"
    monkeypatch.setattr(indexing, "embed_image", lambda b: [1.0, 0.0])
    assert indexing._figure_vec(ch, None) is None, "无文本向量也不凭空造向量"


# ---------- 引擎不同源 ----------

def test_figure_vec_mismatched_engines_fall_back_to_text_and_warn_once(monkeypatch, _vec_env):
    """文本/视觉引擎不同源：image 与 fused 档都退回文本向量、不调图像引擎，且只告警一次。"""
    monkeypatch.setattr(settings, "vision_embedding_model", "vision-model")
    assert indexing.engines_differ() is True
    _no_image_embed(monkeypatch)
    warnings: list[str] = []
    monkeypatch.setattr(media, "logger",
                        types.SimpleNamespace(warning=lambda msg, **kw: warnings.append(msg)))

    monkeypatch.setattr(settings, "figure_vector_mode", "image")
    assert indexing._figure_vec(_figure(_vec_env), [1.0]) == [1.0]
    assert len(warnings) == 1 and "figure_vector_mode=image" in warnings[0]
    assert "text-model" in warnings[0] and "vision-model" in warnings[0]

    monkeypatch.setattr(settings, "figure_vector_mode", "fused")
    assert indexing._figure_vec(_figure(_vec_env), [1.0]) == [1.0]
    assert len(warnings) == 1, "引擎不同源只在首次告警（全局 _engines_mismatch_warned）"
    assert media._engines_mismatch_warned is True


def test_figure_vec_mismatched_engines_desc_mode_does_not_warn(monkeypatch, _vec_env):
    """不同源但 desc 档本来就不碰图像引擎 → 不告警。"""
    monkeypatch.setattr(settings, "vision_embedding_model", "vision-model")
    monkeypatch.setattr(settings, "figure_vector_mode", "desc")
    warnings: list[str] = []
    monkeypatch.setattr(media, "logger",
                        types.SimpleNamespace(warning=lambda msg, **kw: warnings.append(msg)))
    assert indexing._figure_vec(_figure(_vec_env), [1.0]) == [1.0]
    assert warnings == [] and media._engines_mismatch_warned is False


# ---------- embed_image（HTTP 边界） ----------

def _resp(status=200, payload=None):
    def _json():
        if isinstance(payload, Exception):
            raise payload
        return payload

    def _raise():
        if status >= 400:
            raise RuntimeError(f"HTTP {status}")

    return types.SimpleNamespace(status_code=status, raise_for_status=_raise, json=_json)


def test_embed_image_guards_no_key_and_empty_bytes(monkeypatch):
    """守卫：无 key 或空图片字节 → 直接 None，不发请求。"""
    monkeypatch.setattr(media.httpx, "post",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应发请求")))
    monkeypatch.setattr(settings, "embedding_api_key", "")
    assert media.embed_image(b"PNG") is None
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    assert media.embed_image(b"") is None


def test_embed_image_success_dict_and_list_payload_and_request_shape(monkeypatch):
    """成功路径：POST {base}/embeddings/multimodal，data 支持单对象与列表两种响应形态。"""
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(url=url, headers=headers, payload=json)
        if "list" in captured.get("mode", ""):
            return _resp(200, {"data": [{"embedding": [0.3, 0.4]}]})
        return _resp(200, {"data": {"embedding": [0.1, 0.2]}})

    monkeypatch.setattr(media.httpx, "post", fake_post)
    assert media.embed_image(b"PNG") == [0.1, 0.2]
    assert captured["url"] == "https://text.example/v1/embeddings/multimodal"
    assert captured["headers"] == {"Authorization": "Bearer k-text"}
    assert captured["payload"]["model"] == "text-model"
    url = captured["payload"]["input"][0]["image_url"]["url"]
    assert url == "data:image/png;base64," + base64.b64encode(b"PNG").decode()

    captured["mode"] = "list"
    assert media.embed_image(b"PNG") == [0.3, 0.4]


def test_embed_image_empty_or_missing_embedding_returns_none(monkeypatch):
    """响应里没有可用 embedding（空 data / 空列表）→ None。"""
    for payload in ({"data": {"embedding": []}}, {"data": []}, {"data": None}, {}):
        monkeypatch.setattr(media.httpx, "post", lambda *a, _p=payload, **k: _resp(200, _p))
        assert media.embed_image(b"PNG") is None, payload


def test_embed_image_network_http_and_json_failures_return_none(monkeypatch):
    """网络异常 / HTTP 错误 / 坏 JSON 一律吞掉返回 None（图向量是增强项，失败降级）。"""
    def boom(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr(media.httpx, "post", boom)
    assert media.embed_image(b"PNG") is None

    monkeypatch.setattr(media.httpx, "post", lambda *a, **k: _resp(500, {}))
    assert media.embed_image(b"PNG") is None

    monkeypatch.setattr(media.httpx, "post",
                        lambda *a, **k: _resp(200, ValueError("bad json")))
    assert media.embed_image(b"PNG") is None
