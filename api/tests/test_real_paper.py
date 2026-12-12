"""真实论文集成测试（官方用例：1706.03762v7 矢量双栏 PDF）。

PDF 不存在时跳过；存在则验证：标题/标题树/文献/表格提取 + 事实检索。
素材解析（优先级）：SCHOLAR_REAL_PDF env > <仓库上级>/downloads/1706.03762/1706.03762v7.pdf。
不写死盘符——换机器/CI 上由 env 注入或如实跳过。
下载：https://arxiv.org/pdf/1706.03762v7 → 放到 downloads/1706.03762/
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ["MINERU_ENABLED"] = "off"  # 密闭测试禁用 MinerU 子进程（走 PyMuPDF 基线）

from app.parsing.pipeline import parse_pdf
from app.rag import indexing
from app.rag.chunking import chunk_docir

_DOWNLOADS = Path(__file__).resolve().parents[3] / "downloads" / "1706.03762" / "1706.03762v7.pdf"
PDF = Path(os.environ.get("SCHOLAR_REAL_PDF", str(_DOWNLOADS)))

pytestmark = pytest.mark.skipif(not PDF.exists(), reason=f"未找到真实论文 {PDF}")


def test_real_paper_parse_and_retrieve():
    docir = parse_pdf(PDF)
    assert docir["meta"]["title"] == "Attention Is All You Need"
    assert docir["meta"]["page_count"] == 15
    assert docir["meta"]["arxiv_id"] == "1706.03762"
    assert len(docir["toc"]) >= 15          # 真实标题树
    assert len(docir["references"]) >= 30   # References 逐条解析
    assert docir["tables"], "应提取出表格"
    assert docir["figures"], "应提取出图"

    chunks = chunk_docir(docir)
    assert 40 <= len(chunks) <= 150
    indexing.index_chunks("p_realtest", chunks)

    # 事实级检索（方案验收点：GPU / BLEU）
    hits = indexing.fts_search(["p_realtest"], "8 NVIDIA P100 GPUs", top_k=3)
    assert hits and "P100" in hits[0]["text"]
    hits = indexing.fts_search(["p_realtest"], "BLEU 41.0 English-to-French", top_k=3)
    assert hits and "41" in hits[0]["text"]


# ---------- CI 集成夹具（随仓库分发，419KB arXiv 真论文）：本机素材缺席时保底 ----------

_FIXTURE_PDF = Path(__file__).resolve().parent / "fixtures_ci" / "ALBERT_1909.11942.pdf"


@pytest.mark.skipif(not _FIXTURE_PDF.exists(), reason="fixtures_ci/ALBERT 夹具缺失")
def test_fixture_paper_parse_and_retrieve():
    """夹具论文（ALBERT）走完整链路：解析 → 标题树/References → 切块 → 事实检索。

    test_real_paper_* 依赖 downloads/ 真素材（CI 无），这条保证 CI 上始终有一条
    「真 PDF 全链路」集成在跑，而不是只有合成夹具（fixtures_pdf 的模板文本）。"""
    docir = parse_pdf(_FIXTURE_PDF)
    assert "ALBERT" in (docir["meta"]["title"] or "").upper()
    assert len(docir["toc"]) >= 6            # 真实标题树
    assert len(docir["references"]) >= 30    # ALBERT refs 丰富（§6 参考文献约 60 条）
    # 图结构化属 MinerU/VLM 通道（PyMuPDF 基线不产 figures——引擎边界，如实断言）

    chunks = chunk_docir(docir)
    assert 30 <= len(chunks) <= 400          # 24 页双栏（块密度高于单栏 Attention）
    indexing.index_chunks("p_fixt_albert", chunks)
    hits = indexing.fts_search(["p_fixt_albert"], "sentence order prediction", top_k=3)
    assert hits, "事实检索应命中（ALBERT 的 SOP 目标）"
