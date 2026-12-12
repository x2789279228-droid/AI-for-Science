"""引擎冒烟门（T3-5）：分两层。

- pytest 层（本文件）：验证「密闭不被打破」——即使设了 SCHOLAR_ENGINE_TESTS=1，
  pytest 进程里的凭据仍被 conftest 清空、外呼通道如实降级。这是密闭性的回归测试。
- 真实连通层：tests 的密闭进程里测不了（凭据被清），走独立脚本
  scripts/engine_smoke.py（不经 conftest，读真实 .env）——CI/验收手动跑。
"""
from __future__ import annotations

import os

import pytest

_ENGINE = os.environ.get("SCHOLAR_ENGINE_TESTS") == "1"
pytestmark = pytest.mark.skipif(not _ENGINE, reason="设 SCHOLAR_ENGINE_TESTS=1 才跑密闭自证")


def test_mineru_cli_discoverable():
    """MinerU 是本地 CLI（无凭据），密闭进程内也能真实探测。"""
    from app.config import settings
    from app.parsing import mineru_engine
    settings.mineru_enabled = "auto"
    assert mineru_engine.available(), f"mineru CLI 不可用：{settings.mineru_cmd}"


def test_seal_holds_llm_credentials_blanked():
    """密闭自证：即使引擎门开着，pytest 进程内 LLM 凭据仍必须为空。"""
    from app.config import settings
    assert not (settings.llm_api_key or ""), "密闭被打破：pytest 进程里出现了 LLM key"
    assert not (settings.deepseek_api_key or ""), "密闭被打破：deepseek key 泄入"


def test_seal_holds_embedding_off_degrades_honestly():
    from app.rag.indexing import embeddings as emb
    monkey_backend = emb.settings.embedding_backend
    try:
        emb.settings.embedding_backend = "auto"
        # 密闭进程无 key 且 fastembed 本地模型未下载 → 如实 None/降级，不炸不外呼
        out = emb._embed_texts(["x"])
        if out is not None:
            # 本地 fastembed 可用（模型已缓存）——也算密闭合规：没外呼
            assert len(out) == 1
    finally:
        emb.settings.embedding_backend = monkey_backend


def test_seal_holds_vlm_endpoint_none_or_local_config_only():
    """密闭进程内 VLM 端点只能来自**配置形状**（dashscope key 等），不得有真 key。"""
    from app.config import settings
    from app.llm import vision
    assert not (settings.llm_api_key or "")
    ep = vision._endpoint()
    if ep is not None:
        assert ep[1] == "", f"密闭被打破：VLM 端点带出了非空 key（{ep[0]}）"
