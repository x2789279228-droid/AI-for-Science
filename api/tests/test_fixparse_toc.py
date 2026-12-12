"""fixparse #10 回归：文本 span 不足 3 个且无书签的 PDF 解析不得越界崩溃。

缺陷形态：_build_toc 字号分位下标写死取到 sizes[2]，span < 3 时 IndexError；
parse_document 的 PyMuPDF 兜底再调同一个 parse_pdf 再抛一次 → 任务终态 IndexError。
"""
from __future__ import annotations

import fitz
import pytest

from app.config import DOCIR_DIR
from app.parsing import pipeline
from app.parsing.router import parse_document

DATA = DOCIR_DIR.parent


def _tiny_pdf(name: str, lines: list[str]):
    path = DATA / f"fixparse_{name}.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    for i, ln in enumerate(lines):
        page.insert_text((72, 80 + 18 * i), ln, fontsize=10)
    doc.save(str(path))
    doc.close()
    return path


@pytest.mark.parametrize("lines", [["Attention Is All You Need"],
                                   ["Attention Is All You Need", "Second short line"]],
                         ids=["1-span", "2-span"])
def test_parse_document_tiny_pdf_no_crash(lines):
    path = _tiny_pdf(f"tiny{len(lines)}", lines)
    docir = parse_document(path)
    assert [b["text"] for b in docir["blocks"]] == lines
    assert docir["toc"] == []          # 样本太少字号树无统计意义：空 toc，不编造标题层级
    assert docir["meta"]["parse_engine"] == "pymupdf"
    assert docir["meta"]["page_count"] == 1


def _one(text: str, size: float) -> dict:
    return {"bbox": [0.1, 0.0, 0.9, 0.05], "text": text, "size": size,
            "lines": [{"spans": [{"size": size, "text": text}]}]}


def test_build_toc_fewer_than_three_spans_returns_empty():
    blk = _one("Only Line", 10.0)
    assert pipeline._build_toc(None, {0: []}) == []
    assert pipeline._build_toc(None, {0: [blk]}) == []
    assert pipeline._build_toc(None, {0: [blk, _one("Other Line", 12.0)]}) == []


def test_build_toc_three_spans_boundary_unchanged():
    """恰好 3 个 span：分位下标各自落位，三档标题树照常产出（≥3 的路径不受影响）。"""
    toc = pipeline._build_toc(None, {0: [_one("Big Title", 24.0), _one("Mid Head", 17.0),
                                         _one("Small Head", 14.0)]})
    assert [(t["title"], t["level"]) for t in toc] == [
        ("Big Title", 1), ("Mid Head", 2), ("Small Head", 3)]
