"""生产配置对齐测试（T3-1）：conftest 把全量套件钉在降级档（ctx=none / embed off /
mineru off / vlm 关）——生产默认走的主路径长期只有间接覆盖。本文件用打桩把四条
主路径直接测到：

- chunk_context_llm（生产默认索引档 llm 的核心，22 行里 16 行没测过）
- embeddings._embed_texts / _local_model（API 批处理 + 429 退避 + 本地回退）
- llm.vision.vlm_chat（VLM 兜底通道：端点解析序 / 成功 / 失败降级 / 审计落库）
- media_desc.ensure_*（图描述 / 公式读法的缓存幂等 + 护栏丢弃）
"""
from __future__ import annotations

import json
import sys
import types

import pytest

from app.config import settings
from app.rag.chunking.context import (
    build_index_text,
    chunk_block_key,
    chunk_context_guard,
    chunk_context_llm,
)

# ---------- chunk context ----------

def test_build_index_text_llm_layer_ordering():
    t = build_index_text("Attention", "3.2 Training", "正文内容",
                         llm_context="这段位于训练小节", extra="公式读法：全连接")
    assert t == "Attention › 3.2 Training\n这段位于训练小节\n正文内容\n公式读法：全连接"
    # 空档不产生空行
    assert build_index_text("", "", "x") == "x"


def test_chunk_block_key_stable_and_sensitive():
    k1 = chunk_block_key(["b1", "b2"], "text")
    assert k1 == chunk_block_key(["b1", "b2"], "text")
    assert k1 != chunk_block_key(["b2", "b1"], "text")
    assert k1 != chunk_block_key(["b1", "b2"], "text2")


def test_chunk_context_guard_keeps_entities_in_text():
    kept, dropped = chunk_context_guard("This mentions BLEU 41.0", "the score is BLEU 41.0 on test")
    assert kept and not dropped


def test_chunk_context_guard_drops_foreign_numbers():
    kept, dropped = chunk_context_guard("uses 256 layers", "the model has 12 layers")
    assert kept == "" and dropped is True
    kept, dropped = chunk_context_guard("", "anything")
    assert kept == "" and dropped is False


def test_chunk_context_llm_keeps_valid_context(monkeypatch):
    from app.llm import client as llm
    captured = {}

    def fake_chat(messages, model_cls, **kw):
        captured["messages"] = messages
        return {"context": "The BLEU 41.0 score paragraph"}

    monkeypatch.setattr(llm, "chat_json_validated", fake_chat)
    ctx, dropped = chunk_context_llm("score of BLEU 41.0", "Attention", "6.2 Results")
    assert ctx == "The BLEU 41.0 score paragraph" and dropped is False
    user = captured["messages"][1]["content"]
    assert "<paper>Attention</paper>" in user and "BLEU 41.0" in user


def test_chunk_context_llm_drops_ungrounded_context(monkeypatch):
    from app.llm import client as llm
    monkeypatch.setattr(llm, "chat_json_validated",
                        lambda *a, **k: {"context": "mentions 999 GPUs"})
    ctx, dropped = chunk_context_llm("no numbers here", "T", "S")
    assert ctx == "" and dropped is True


def test_chunk_context_llm_llm_failure_is_retryable(monkeypatch):
    from app.llm import client as llm
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: None)
    ctx, dropped = chunk_context_llm("text", "T", "S")
    assert (ctx, dropped) == ("", False)


# ---------- embeddings ----------

def _fake_embed_response(batch: list[str]) -> dict:
    return {"data": [{"index": i, "embedding": [float(len(t)), 1.0]} for i, t in enumerate(batch)]}


def test_backend_mode_matrix(monkeypatch):
    from app.rag.indexing import embeddings as emb
    monkeypatch.setattr(settings, "embedding_backend", "api")
    assert emb._backend_mode() == "api"
    monkeypatch.setattr(settings, "embedding_backend", "off")
    assert emb._backend_mode() == "off"
    # auto 档按衍生属性求值（dense_enabled 是 property，内部探测 fastembed 可用性）
    monkeypatch.setattr(settings, "embedding_backend", "auto")
    monkeypatch.setattr(settings, "embedding_api_key", "")
    monkeypatch.setattr("app.config._fastembed_available", lambda: False)
    assert emb._backend_mode() == "off"


def test_pack_unpack_roundtrip():
    from app.rag.indexing import embeddings as emb
    blob = emb._pack([0.25, -1.0, 3.5])
    assert emb._unpack(blob).tolist() == [0.25, -1.0, 3.5]


def test_embed_texts_api_batches_and_orders(monkeypatch):
    from app.rag.indexing import embeddings as emb
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, json))
        batch = json["input"]
        return types.SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: _fake_embed_response(batch))

    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    monkeypatch.setattr(settings, "embed_batch_size", 8)
    monkeypatch.setattr(emb.httpx, "post", fake_post)
    monkeypatch.setattr(emb.time, "sleep", lambda *_: None)
    texts = [f"t{i}" for i in range(19)]          # 8+8+3 三批
    out = emb._embed_texts(texts)
    assert out is not None and len(out) == 19
    assert len(calls) == 3
    assert all(len(c[1]["input"]) <= 8 for c in calls)
    assert calls[0][1]["input"] == texts[:8]
    # index 排序回填（服务端乱序返回也按 index 对齐）
    assert out[0] == [float(len("t0")), 1.0]


def test_embed_texts_api_429_retries_then_succeeds(monkeypatch):
    from app.rag.indexing import embeddings as emb
    state = {"n": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        state["n"] += 1
        if state["n"] <= 2:                     # 两次 429 后成功
            return types.SimpleNamespace(status_code=429, raise_for_status=lambda: None,
                                         json=dict)
        batch = json["input"]
        return types.SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                                     json=lambda: _fake_embed_response(batch))

    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    monkeypatch.setattr(settings, "embed_batch_size", 8)
    monkeypatch.setattr(emb.httpx, "post", fake_post)
    sleeps: list[float] = []
    monkeypatch.setattr(emb.time, "sleep", sleeps.append)
    out = emb._embed_texts(["a", "b"])
    assert out is not None and len(out) == 2
    assert state["n"] == 3
    assert sleeps, "429 后必须退避"


def test_embed_texts_api_exhausted_returns_none(monkeypatch):
    """S1-1 语义更新：整体不可用（后端 off / 无 key / 本地故障）才返回 None；
    API 单批三次重试仍败 → 逐批降级为 None 洞位（与 texts 逐位对齐），不再整篇报废。"""
    from app.rag.indexing import embeddings as emb

    def always_fail(url, headers=None, json=None, timeout=None):
        raise ConnectionError("network down")

    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    monkeypatch.setattr(settings, "embed_batch_size", 8)
    monkeypatch.setattr(emb.httpx, "post", always_fail)
    monkeypatch.setattr(emb.time, "sleep", lambda *_: None)
    out = emb._embed_texts(["x"])
    assert out is not None and len(out) == 1 and out[0] is None
    assert "ConnectionError" in emb.last_embed_error()
    monkeypatch.setattr(settings, "embedding_backend", "off")
    assert emb._embed_texts(["x"]) is None   # off = 整体不可用，维持 None


def test_embed_texts_partial_batch_failure_leaves_holes(monkeypatch):
    """S1-1：第 1 批恒败、第 2 批成功 → 仅第 1 批位为 None，成功批照常返回（10 条 = 8+2）。"""
    from app.rag.indexing import embeddings as emb
    state = {"calls": 0}

    def flaky_first_batch(url, headers=None, json=None, timeout=None):
        state["calls"] += 1
        if json["input"][0] == "t0":   # 只让第 1 批失败
            raise ConnectionError("first batch down")
        batch = json["input"]
        return types.SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                                     json=lambda: _fake_embed_response(batch))

    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    monkeypatch.setattr(settings, "embed_batch_size", 8)
    monkeypatch.setattr(emb.httpx, "post", flaky_first_batch)
    monkeypatch.setattr(emb.time, "sleep", lambda *_: None)
    texts = [f"t{i}" for i in range(10)]
    out = emb._embed_texts(texts)
    assert out is not None and len(out) == 10
    assert all(v is None for v in out[:8]), "失败批的 8 位必须为 None 洞"
    assert out[8] == [2.0, 1.0] and out[9] == [2.0, 1.0], "成功批（t8/t9）必须照常返回"
    assert state["calls"] == 3 + 1, "第 1 批重试 3 次 + 第 2 批 1 次"


def test_embed_texts_off_backend_none(monkeypatch):
    from app.rag.indexing import embeddings as emb
    monkeypatch.setattr(settings, "embedding_backend", "off")
    assert emb._embed_texts(["x"]) is None


def test_embed_texts_local_backend(monkeypatch):
    from app.rag.indexing import embeddings as emb

    class FakeModel:
        def embed(self, texts):
            return [[0.5, 0.5] for _ in texts]

    monkeypatch.setattr(settings, "embedding_backend", "local")
    monkeypatch.setattr(emb, "_local_model", lambda: FakeModel())
    out = emb._embed_texts(["a", "b"])
    assert out == [[0.5, 0.5], [0.5, 0.5]]


def test_local_model_falls_back_when_cloud_name_unsupported(monkeypatch):
    from app.rag.indexing import embeddings as emb
    emb._MODEL_CACHE.clear()

    created = []

    class FakeFE:
        def __init__(self, model_name):
            created.append(model_name)
            if "doubao" in model_name or model_name == emb._LOCAL_FALLBACK_MODELS[1]:
                raise ValueError("model not supported locally")

    fake_mod = types.ModuleType("fastembed")
    fake_mod.TextEmbedding = FakeFE
    monkeypatch.setitem(sys.modules, "fastembed", fake_mod)
    monkeypatch.setattr(settings, "embedding_model", "doubao-embedding-vision")
    model = emb._local_model()
    assert created[0] == "doubao-embedding-vision"          # 云端名先试
    assert created[1] == emb._LOCAL_FALLBACK_MODELS[0]      # 回退第一个可用
    assert model is emb._MODEL_CACHE[f"local:{settings.embedding_model}"]
    emb._MODEL_CACHE.clear()


def test_local_model_all_fallbacks_fail_raises(monkeypatch):
    from app.rag.indexing import embeddings as emb
    emb._MODEL_CACHE.clear()

    class FakeFE:
        def __init__(self, model_name):
            raise ValueError(f"no local model {model_name}")

    fake_mod = types.ModuleType("fastembed")
    fake_mod.TextEmbedding = FakeFE
    monkeypatch.setitem(sys.modules, "fastembed", fake_mod)
    monkeypatch.setattr(settings, "embedding_model", "doubao-embedding-vision")
    with pytest.raises(RuntimeError, match="本地嵌入不可用"):
        emb._local_model()
    emb._MODEL_CACHE.clear()


# ---------- VLM 视觉通道 ----------

def test_vlm_endpoint_priority(monkeypatch):
    from app.llm import vision as v
    monkeypatch.setattr(settings, "vlm_base_url", "http://explicit")
    monkeypatch.setattr(settings, "vlm_api_key", "vk")
    monkeypatch.setattr(settings, "vlm_model", "")
    monkeypatch.setattr(settings, "dashscope_api_key", "dk")
    # 跟随 LLM 档：provider=custom 时端点 = (llm_base_url, llm_api_key, llm_model)
    monkeypatch.setattr(settings, "llm_provider", "custom")
    monkeypatch.setattr(settings, "llm_base_url", "http://llm")
    monkeypatch.setattr(settings, "llm_api_key", "lk")
    monkeypatch.setattr(settings, "llm_model", "llm-m")
    assert v._endpoint() == ("http://explicit", "vk", "qwen-vl-max")
    monkeypatch.setattr(settings, "vlm_api_key", "")
    assert v._endpoint() == (v._DASHSCOPE_BASE, "dk", "qwen-vl-max")
    monkeypatch.setattr(settings, "dashscope_api_key", "")
    assert v._endpoint() == ("http://llm", "lk", "llm-m")
    monkeypatch.setattr(settings, "llm_api_key", "")
    assert v._endpoint() is None


def test_vlm_available_gated_by_flag(monkeypatch):
    from app.llm import vision as v
    monkeypatch.setattr(settings, "vlm_enabled", False)
    monkeypatch.setattr(settings, "vlm_base_url", "http://x")
    monkeypatch.setattr(settings, "vlm_api_key", "k")
    assert v.available() is False
    monkeypatch.setattr(settings, "vlm_enabled", True)
    assert v.available() is True


def test_vlm_chat_success_and_payload(monkeypatch):
    from app.llm import vision as v
    monkeypatch.setattr(settings, "vlm_enabled", True)
    monkeypatch.setattr(settings, "vlm_base_url", "http://vlm")
    monkeypatch.setattr(settings, "vlm_api_key", "k")
    monkeypatch.setattr(settings, "vlm_model", "vlm-m")
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(url=url, payload=json)
        return types.SimpleNamespace(
            status_code=200, raise_for_status=lambda: None,
            json=lambda: {"choices": [{"message": {"content": " # 图 1 架构图\n"}}]})

    monkeypatch.setattr(v.httpx, "post", fake_post)
    out = v.vlm_chat("describe", [b"\x89PNGfake"], system="sys", thinking="disabled")
    assert out == "# 图 1 架构图"                       # strip 落实
    assert captured["payload"]["thinking"] == {"type": "disabled"}
    assert captured["payload"]["messages"][0]["content"] == "sys"
    img = captured["payload"]["messages"][1]["content"][0]
    assert img["image_url"]["url"].startswith("data:image/png;base64,")


def test_vlm_chat_failure_returns_none_and_audits(monkeypatch):
    from app.llm import vision as v
    monkeypatch.setattr(settings, "vlm_enabled", True)
    monkeypatch.setattr(settings, "vlm_base_url", "http://vlm")
    monkeypatch.setattr(settings, "vlm_api_key", "k")

    def always_fail(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr(v.httpx, "post", always_fail)
    monkeypatch.setattr(v.time, "sleep", lambda *_: None)
    audits = []
    monkeypatch.setattr(v, "_audit", lambda *a, **k: audits.append(a))
    assert v.vlm_chat("p", [b"x"]) is None
    assert audits and "error" in audits[0][3]


def test_vlm_no_endpoint_returns_none(monkeypatch):
    from app.llm import vision as v
    monkeypatch.setattr(settings, "vlm_enabled", True)
    monkeypatch.setattr(settings, "vlm_base_url", "")
    monkeypatch.setattr(settings, "vlm_api_key", "")
    monkeypatch.setattr(settings, "dashscope_api_key", "")
    monkeypatch.setattr(settings, "llm_provider", "custom")
    monkeypatch.setattr(settings, "llm_api_key", "")
    assert v.vlm_chat("p", [b"x"]) is None


# ---------- media_desc：图描述 / 公式读法 ----------

def test_figure_key_changes_with_image_bytes():
    from app.rag.media_desc import figure_key
    a = figure_key("p1", "f1", b"img-a")
    assert a == figure_key("p1", "f1", b"img-a")
    assert a != figure_key("p1", "f1", b"img-b")
    assert a != figure_key("p2", "f1", b"img-a")


@pytest.fixture()
def _png(tmp_path):
    p = tmp_path / "f1.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\nfakeimage")
    return str(p)


def test_ensure_figure_descs_add_skip_nocrop(monkeypatch, _png):
    from app import db
    from app.llm import client as llm
    from app.llm import vision as v
    from app.rag import media_desc as md

    monkeypatch.setattr(llm, "available", lambda: True)
    calls = []

    def fake_vlm(prompt, images, **kw):
        calls.append(prompt)
        return json.dumps({"desc": "架构示意图", "type": "图"})

    monkeypatch.setattr(v, "vlm_chat", fake_vlm)
    docir = {"figures": [
        {"id": "f1", "caption": "图 1", "image_path": _png},
        {"id": "f2", "caption": "图 2", "image_path": ""},   # 无裁图 → nocrop
    ]}
    added, skipped, nocrop = md.ensure_figure_descs("p_md1", docir)
    assert (added, skipped, nocrop) == (1, 0, 1)
    row = db.query("SELECT descr, has_readout FROM figure_descs WHERE paper_id='p_md1'")[0]
    assert row["descr"] == "[图] 架构示意图"
    # 幂等：同图同键 → skipped
    added2, skipped2, nocrop2 = md.ensure_figure_descs("p_md1", docir)
    assert (added2, skipped2, nocrop2) == (0, 1, 1)
    # 图片变了 → 重算（键含图片哈希）
    docir["figures"][0]["image_path"] = _png
    import pathlib
    pathlib.Path(_png).write_bytes(b"\x89PNG\r\n\x1a\nchanged")
    added3, _, _ = md.ensure_figure_descs("p_md1", docir)
    assert added3 == 1


def test_ensure_figure_descs_requires_llm(monkeypatch):
    from app.llm import client as llm
    from app.rag import media_desc as md
    monkeypatch.setattr(llm, "available", lambda: False)
    assert md.ensure_figure_descs("p_md2", {"figures": [{"id": "f"}]}) == (0, 0, 1)


def test_ensure_formula_reads_guard_drops_ungrounded(monkeypatch):
    from app import db
    from app.llm import client as llm
    from app.rag import media_desc as md

    monkeypatch.setattr(llm, "available", lambda: True)
    # 读法里出现块里没有的数字 128 → 护栏丢弃；合规读法 → 落库
    answers = {"f1": "这是一个关于 128 层的公式", "f2": "这是注意力分数的缩放公式"}
    monkeypatch.setattr(
        llm, "chat_json_validated",
        lambda messages, model_cls, **kw: {"reading": answers["f1"]}, )
    docir = {"blocks": [
        {"id": "f1", "latex": "L = 12", "text": "the model has 12 layers"},
        {"id": "f2", "latex": "S = QK", "text": "scaled dot-product"},
    ]}
    added, _skipped, dropped = md.ensure_formula_reads("p_md3", docir)
    # f1 读法带块外数字 → dropped；f2 因打桩固定返回 f1 读法（含 128）→ 也 dropped
    assert added == 0 and dropped == 2

    def per_block(messages, model_cls, **kw):
        user = messages[1]["content"]
        return {"reading": answers["f1"]} if "L = 12" in user else {"reading": answers["f2"]}

    db.tx()
    monkeypatch.setattr(llm, "chat_json_validated", per_block)
    db.query("DELETE FROM formula_reads WHERE paper_id='p_md3'")
    added, _skipped, dropped = md.ensure_formula_reads("p_md3", docir)
    assert added == 1 and dropped == 1
    row = db.query("SELECT reading FROM formula_reads WHERE paper_id='p_md3'")[0]
    assert row["reading"] == answers["f2"]
    # 幂等
    added2, skipped2, _ = md.ensure_formula_reads("p_md3", docir)
    assert (added2, skipped2) == (0, 1)
