"""重排多通道路由（2026-12-23 重排 A/B 采纳后的用户决定）：
非深度思考 = 快通道 rerank_model（bge 免费档），失败兜底 rerank_fallback_model（Pro 档）；
深度思考 = rerank_thinking_model（Qwen3-Reranker-8B），失败不兜底直接降级；
显式 model 参数（A/B 工具）与路由字段留空 = 单模型旧行为。
httpx.post 全 mock（conftest 已把路由字段默认清空，本文件按用例自行设置）。"""
import types

import pytest

from app.config import settings
from app.rag import indexing
from app.rag.indexing import rerank as rr


@pytest.fixture(autouse=True)
def _test_key(monkeypatch):
    """conftest 密闭清空了 RERANK_API_KEY；路由测试统一给测试 key（与既有重排测试同惯例）。"""
    monkeypatch.setattr(settings, "rerank_api_key", "test-key")


def _resp():
    return types.SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {
        "results": [{"index": 0, "relevance_score": 0.9}, {"index": 1, "relevance_score": 0.1}]})


def _hits():
    return [{"chunk_id": "a", "text": "alpha"}, {"chunk_id": "b", "text": "beta"}]


class _Recorder:
    """记录每次调用的 model，可按模型注入失败。"""

    def __init__(self, fail_models=()):
        self.calls: list[str] = []
        self.fail_models = set(fail_models)

    def post(self, url, headers=None, json=None, timeout=None):
        model = json["model"]
        self.calls.append(model)
        if model in self.fail_models:
            raise RuntimeError("429 rate limited")
        return _resp()


def test_thinking_routes_to_thinking_model(monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(rr, "httpx", types.SimpleNamespace(post=rec.post))
    monkeypatch.setattr(settings, "rerank_thinking_model", "Qwen/Qwen3-Reranker-8B")
    monkeypatch.setattr(settings, "rerank_fallback_model", "Pro/BAAI/bge-reranker-v2-m3")
    out = indexing.rerank_hits("q", _hits(), top_k=2, thinking=True)
    assert rec.calls == ["Qwen/Qwen3-Reranker-8B"], "思考通道失败也不兜底：只调一次"
    assert [h["chunk_id"] for h in out] == ["a", "b"]


def test_fast_failure_falls_back_to_pro(monkeypatch):
    rec = _Recorder(fail_models={"free-bge"})
    monkeypatch.setattr(rr, "httpx", types.SimpleNamespace(post=rec.post))
    monkeypatch.setattr(settings, "rerank_model", "free-bge")
    monkeypatch.setattr(settings, "rerank_fallback_model", "pro-bge")
    out = indexing.rerank_hits("q", _hits(), top_k=2)
    assert rec.calls == ["free-bge", "pro-bge"], "快通道失败 → Pro 兜底一次"
    assert [h["chunk_id"] for h in out] == ["a", "b"]


def test_fallback_also_fails_degrades(monkeypatch):
    rec = _Recorder(fail_models={"free-bge", "pro-bge"})
    monkeypatch.setattr(rr, "httpx", types.SimpleNamespace(post=rec.post))
    monkeypatch.setattr(settings, "rerank_model", "free-bge")
    monkeypatch.setattr(settings, "rerank_fallback_model", "pro-bge")
    assert indexing.rerank_hits("q", _hits(), top_k=2) is None
    assert rec.calls == ["free-bge", "pro-bge"]


def test_routing_fields_empty_is_legacy_single_call(monkeypatch):
    rec = _Recorder(fail_models={"legacy"})
    monkeypatch.setattr(rr, "httpx", types.SimpleNamespace(post=rec.post))
    monkeypatch.setattr(settings, "rerank_model", "legacy")
    monkeypatch.setattr(settings, "rerank_thinking_model", "")   # conftest 已清空，此处显式钉住
    assert indexing.rerank_hits("q", _hits(), top_k=2, thinking=True) is None
    assert rec.calls == ["legacy"], "思考模型留空：thinking 不路由，单模型旧行为"


def test_explicit_model_skips_routing(monkeypatch):
    rec = _Recorder(fail_models={"ab-model"})
    monkeypatch.setattr(rr, "httpx", types.SimpleNamespace(post=rec.post))
    monkeypatch.setattr(settings, "rerank_fallback_model", "pro-bge")
    monkeypatch.setattr(settings, "rerank_thinking_model", "Qwen/Qwen3-Reranker-8B")
    assert indexing.rerank_hits("q", _hits(), top_k=2, model="ab-model", thinking=True) is None
    assert rec.calls == ["ab-model"], "显式 model（A/B 工具）不走路由、不兜底"


def test_no_thinking_context_uses_fast_channel(monkeypatch):
    """dedup 等无思考语境的调用（thinking 缺省 None）走快通道，不误入思考通道。"""
    rec = _Recorder()
    monkeypatch.setattr(rr, "httpx", types.SimpleNamespace(post=rec.post))
    monkeypatch.setattr(settings, "rerank_model", "free-bge")
    monkeypatch.setattr(settings, "rerank_thinking_model", "Qwen/Qwen3-Reranker-8B")
    indexing.rerank_hits("q", _hits(), top_k=2)
    assert rec.calls == ["free-bge"]
