"""可靠性补测（S5 测试补充计划 P3-5，密闭）。

定位：分级索引 S 线引入的新保证的回归 + 既有机制的可观测性：
1. 嵌入批失败逐批降级（S1 修复 726b0a5 的回归锚）：部分批失败 → 洞位对齐 None、
   其余批向量正常，last_embed_error 可读——不再「任一批失败整篇报废」；
2. 429 长退避后恢复（Round6 口径 2/6/15s）；
3. jobs 门面缝合点不回归（R3 拆分承诺：可 patch 缝合点经 facade 运行时解析）。

锚点用例：TC-SYS-R001 / TC-SYS-R002 / TC-SYS-R007
"""
from __future__ import annotations

import pytest

from app.rag.indexing import embeddings as emb


class _FakeResp:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _vec_payload(texts, offset):
    return {"data": [{"index": i, "embedding": [float(offset + i)] * 4}
                     for i, _ in enumerate(texts)]}


@pytest.fixture()
def _api_mode(monkeypatch):
    """密闭改 API 模式 + 关掉真实退避 sleep。"""
    from app.config import settings

    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "test-key")
    monkeypatch.setattr(settings, "embedding_base_url", "https://ark.example")
    # 批大小钉死 8：本机 .env 可能配置 EMBED_BATCH_SIZE=20，否则 8/8/1 分批判言失效
    monkeypatch.setattr(settings, "embed_batch_size", 8)
    # _EMBED_LAST_ERROR 是函数内声明的模块全局，导入期可能尚不存在
    monkeypatch.setattr(emb, "_EMBED_LAST_ERROR", "", raising=False)
    sleeps: list[float] = []
    monkeypatch.setattr(emb.time, "sleep", sleeps.append)
    return sleeps


def test_embed_partial_batch_failure_degrades_not_discards(_api_mode, monkeypatch):
    """3 批（8/8/1）：中间批持续失败 → 该批 8 位 None，前后批向量正常。"""
    calls = {"n": 0}

    def fake_post(url, **kw):
        calls["n"] += 1
        texts = kw["json"]["input"]
        # 第 2 批（全局 offset=8）始终失败（连接异常路径）
        if texts and kw["json"]["input"][0].startswith("b-"):
            raise ConnectionError("boom batch1")
        return _FakeResp(200, _vec_payload(texts, offset=0))

    monkeypatch.setattr(emb.httpx, "post", fake_post)
    texts = ([f"a-{i}" for i in range(8)] + [f"b-{i}" for i in range(8)]
             + ["c-0"])
    out = emb._embed_texts(texts)
    assert out is not None, "部分批失败不得再返回整篇 None（S0 失效模式已修）"
    assert len(out) == len(texts)
    assert all(v is not None for v in out[:8]), "第 1 批向量应正常"
    assert all(v is None for v in out[8:16]), "失败批应逐位降级为 None（洞位对齐）"
    assert out[16] is not None, "第 3 批不受牵连"
    assert "boom batch1" in emb.last_embed_error(), "失败原因经 last_embed_error 可查"
    assert calls["n"] >= 3 + 1, "失败批应有重试（3 次）+ 成功批调用"


def test_embed_429_backoff_then_success(_api_mode, monkeypatch):
    """单批先 429 后成功 → 退避 2.0s（Round6 长退避首档）后向量入库。"""
    state = {"calls": 0}
    sleeps = _api_mode

    def fake_post(url, **kw):
        state["calls"] += 1
        if state["calls"] == 1:
            return _FakeResp(429)
        texts = kw["json"]["input"]
        return _FakeResp(200, _vec_payload(texts, offset=0))

    monkeypatch.setattr(emb.httpx, "post", fake_post)
    out = emb._embed_texts(["x-0", "x-1"])
    assert out is not None and all(v is not None for v in out)
    assert any(abs(s - 2.0) < 1e-6 for s in sleeps), "429 首档退避应 sleep 2.0s"
    assert "429" in emb.last_embed_error()


def test_embed_backend_off_returns_none_not_crash(monkeypatch):
    """backend=off（密闭默认）→ 整体 None（上层走无向量路径），不抛异常。"""
    from app.config import settings

    monkeypatch.setattr(settings, "embedding_backend", "off")
    assert emb._embed_texts(["t"]) is None


def test_jobs_facade_patch_points_resolvable():
    """R3 拆分承诺：可 patch 缝合点经 jobs 门面运行时解析——测试打桩语义不回归。"""
    from app import jobs

    for name in ("parse_document", "post_parse_dedup", "_llm_judge_pair"):
        assert hasattr(jobs, name), f"jobs 门面缺缝合点 {name}（打桩面破坏）"


def test_last_embed_error_never_nameerror_before_first_failure(monkeypatch):
    """S5 实证回归（2026-12-19 e2e ㊺）：首次失败前调用访问器不得 NameError——
    模块全局仅在失败分支赋值，library/pipeline.py:213 的归因路径首读即炸。
    修复：模块级初始化 + globals().get 兜底。"""
    monkeypatch.delattr(emb, "_EMBED_LAST_ERROR", raising=False)
    assert emb.last_embed_error() == ""          # 未失败过 → 空串，不抛
    monkeypatch.setattr(emb, "_EMBED_LAST_ERROR", "api:429 (batch 0)", raising=False)
    assert emb.last_embed_error() == "api:429 (batch 0)"
