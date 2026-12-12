"""fixparse #4 回归：长文档重解析被取消/失败后，完整 DocIR 不得被半成品覆盖。

缺陷形态：解析中途每批直接覆盖正式 {paper_id}.json——205 页书重解析第 1 批后取消，
任务终态 cancelled 但接口读到的 DocIR 只剩前 50 页（阅读器后 155 页空白），直到下次
成功重解析。修复口径：增量写 {paper_id}.json.partial 侧车，全部完成后原子替换正式
文件；取消/异常丢弃 partial、正式文件保持上次完整版。
"""
from __future__ import annotations

import json

import pytest

from app.config import DOCIR_DIR
from app.parsing import pipeline
from app.parsing._types import ParseCancelled
from app.parsing.router import parse_document
from tests.fixtures_pdf import make_long_pdf

DATA = DOCIR_DIR.parent
PID = "p_fixparse_reparse"


def _old_complete_docir() -> dict:
    """上次成功解析留下的完整 DocIR：205 页 / 410 块 / 可识别的旧标题。"""
    return {"paper_id": PID, "meta": {"title": "完整旧标题", "page_count": 205},
            "toc": [{"level": 1, "title": "Old Chapter", "page": 0}],
            "blocks": [{"id": f"b{i}", "type": "paragraph", "text": f"old block {i}",
                        "page": (i - 1) // 2, "bbox": [0.0, 0.0, 1.0, 1.0]}
                       for i in range(1, 411)],
            "tables": [], "figures": [], "references": []}


@pytest.fixture(scope="module")
def book_pdf():
    p = DATA / "fixparse_book205.pdf"
    make_long_pdf(p, pages=205)
    return p


def _write_formal() -> None:
    DOCIR_DIR.mkdir(parents=True, exist_ok=True)
    (DOCIR_DIR / f"{PID}.json").write_text(
        json.dumps(_old_complete_docir(), ensure_ascii=False), encoding="utf-8")


def _formal() -> dict:
    return json.loads((DOCIR_DIR / f"{PID}.json").read_text(encoding="utf-8"))


def _partial_path():
    return DOCIR_DIR / f"{PID}.json.partial"


def test_cancelled_reparse_keeps_previous_docir(book_pdf):
    _write_formal()
    calls = {"n": 0}

    def cancel() -> bool:
        calls["n"] += 1
        return calls["n"] > 51   # 批 1（边界 + 50 页逐页）之后、批 2 边界取消

    with pytest.raises(ParseCancelled):
        parse_document(book_pdf, progress=lambda f, m: None, paper_id=PID,
                       cancel_check=cancel)
    formal = _formal()
    assert formal["meta"]["title"] == "完整旧标题", "取消后正式 DocIR 必须保持上次完整版"
    assert len(formal["blocks"]) == 410, "不得被前 50 页的半成品覆盖"
    assert not _partial_path().exists(), "取消路径必须丢弃 partial 侧车"


def test_failed_reparse_keeps_previous_docir(book_pdf, monkeypatch):
    _write_formal()
    orig = pipeline.parse_pdf

    def flaky(pdf_path, progress=None, pages=None, cancel_check=None):
        if pages and pages[0] == 50:   # 第 2 批起抛错（路由层兜底回全文 PyMuPDF）
            raise RuntimeError("boom")
        return orig(pdf_path, progress=progress, pages=pages, cancel_check=cancel_check)

    monkeypatch.setattr(pipeline, "parse_pdf", flaky)
    d = parse_document(book_pdf, progress=lambda f, m: None, paper_id=PID)
    assert d["meta"]["fallback_reason"] == "pymupdf:RuntimeError"
    formal = _formal()
    assert formal["meta"]["title"] == "完整旧标题", "异常路径同样不得覆盖正式 DocIR"
    assert len(formal["blocks"]) == 410
    assert not _partial_path().exists()


def test_successful_reparse_replaces_formal_and_cleans_partial(book_pdf):
    _write_formal()
    d = parse_document(book_pdf, progress=lambda f, m: None, paper_id=PID)
    formal = _formal()
    assert formal["meta"]["title"] == d["meta"]["title"] != "完整旧标题", \
        "成功后正式文件必须替换为本次完整结果"
    assert len(formal["blocks"]) == len(d["blocks"]) > 100
    assert len(formal["toc"]) == len(d["toc"]) == 11
    assert not _partial_path().exists(), "成功路径不允许残留 partial 侧车"
