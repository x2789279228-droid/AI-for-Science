"""fixparse #5 / #9 回归：VLM 扫描件通道与灰区救援（stub 掉 vision.vlm_chat，不触网）。

#5 扫描件通道跳过有文本层的页：整页扫描图+OCR 文本层的 PDF 解析成 0 块 parse_empty；
   混合文档里文本层那一页整页丢失；长文档 scanned 路由报 qwen-vl 但 VLM 一次不调、
   0 产出且无空产出提示。
#9 灰区救援页的块 id 从 b1 重排，与正文块撞号、追加在末尾、无 section_path。
"""
from __future__ import annotations

import fitz
import pytest

from app.config import DOCIR_DIR
from app.parsing import pipeline, router, vlm_engine
from app.parsing.router import parse_document, probe_pdf, route

DATA = DOCIR_DIR.parent
W, H = 595, 842

_STUB_MD = ("# VLM Heading\n\nVLM paragraph text.\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n[图] Figure 9: cap\n")


@pytest.fixture
def vlm_calls(monkeypatch):
    """VLM 可用 + 假识别结果；返回收到的 audit_prompt 列表（断言哪些页真的调了 VLM）。"""
    calls: list[str] = []
    monkeypatch.setattr(vlm_engine, "available", lambda force=False: True)

    def fake_vlm(prompt, images_png, **kw):
        calls.append(kw.get("audit_prompt", ""))
        return _STUB_MD

    monkeypatch.setattr(vlm_engine.vision, "vlm_chat", fake_vlm)
    return calls


def _rows(i: int) -> list[tuple[float, float, str, int]]:
    return [(72, 80, f"Scanned Chapter Title Number {i + 1}", 14)] + [
        (72, 130 + k * 90, (f"Page {i + 1} paragraph {k + 1}: the model was trained on many "
                            f"GPUs and reaches a high BLEU score."), 9) for k in range(6)]


def _ocr_scan_pdf(path, n_pages: int = 3):
    """整页扫描图 + OCR 文本层（不可见文本 render_mode=3）。"""
    doc = fitz.open()
    for i in range(n_pages):
        rows = _rows(i)
        src = fitz.open()
        sp = src.new_page(width=W, height=H)
        for x, y, t, fs in rows:
            sp.insert_text((x, y), t, fontsize=fs)
        page = doc.new_page(width=W, height=H)
        page.insert_image(page.rect, pixmap=sp.get_pixmap(dpi=72))
        for x, y, t, fs in rows:   # OCR 文本层
            page.insert_text((x, y), t, fontsize=fs, render_mode=3)
        src.close()
    doc.save(str(path))
    doc.close()
    return path


def _scan_page(doc, lines: list[str]) -> None:
    src = fitz.open()
    sp = src.new_page(width=W, height=H)
    for k, ln in enumerate(lines):
        sp.insert_text((72, 100 + k * 90), ln, fontsize=10)
    page = doc.new_page(width=W, height=H)
    page.insert_image(page.rect, pixmap=sp.get_pixmap(dpi=72))
    src.close()


def _text_page(doc, heading: str, n_lines: int) -> None:
    page = doc.new_page(width=W, height=H)
    page.insert_text((72, 80), heading, fontsize=14, fontname="hebo")
    for k in range(n_lines):
        page.insert_text((72, 120 + k * 40),
                         f"Text page paragraph {k + 1}: this page has a real text layer.", fontsize=10)


@pytest.fixture(scope="module")
def ocr_scan_pdf() -> str:
    return _ocr_scan_pdf(DATA / "fixparse_ocr_scan.pdf")


@pytest.fixture(scope="module")
def mixed_pdf() -> str:
    """前 2 页纯扫描图（无文本层），第 3 页文本层 → 图片占比 2/3 > 0.6 走扫描件路由。"""
    path = DATA / "fixparse_mixed.pdf"
    doc = fitz.open()
    for i in range(2):
        _scan_page(doc, [f"Scan page {i + 1} line {k + 1} of body text." for k in range(5)])
    _text_page(doc, "Text Layer Heading", 8)
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture(scope="module")
def interleaved_pdf() -> str:
    """文本层页与扫描页交错（文本页不连续 → 多段 PyMuPDF 页范围调用）：均字符 ≤100 走扫描件路由。"""
    path = DATA / "fixparse_interleaved.pdf"
    doc = fitz.open()
    _text_page(doc, "First Text Heading", 2)
    _scan_page(doc, [f"Scan page line {k + 1} of body text." for k in range(5)])
    _text_page(doc, "Second Text Heading", 2)
    _scan_page(doc, [f"Other scan page line {k + 1} of body text." for k in range(5)])
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture(scope="module")
def gray_pdf() -> str:
    """灰区文档：第 0/2 页有文本、第 1 页空白（无文本层）→ PyMuPDF 主路 + VLM 救援第 1 页。"""
    path = DATA / "fixparse_gray.pdf"
    body = ("This is a normal text page with enough characters to keep the document in the "
            "gray route zone between scanned and native thresholds. " * 2)
    doc = fitz.open()
    for i in range(3):
        if i == 1:
            doc.new_page(width=W, height=H)   # 空白页
            continue
        page = doc.new_page(width=W, height=H)
        page.insert_text((72, 80), f"Section Heading {i}", fontsize=12, fontname="hebo")
        page.insert_textbox(fitz.Rect(72, 110, W - 72, 300), body, fontsize=9)
    doc.save(str(path))
    doc.close()
    return path


def _long_scan_pdf(path, pages: int = 205):
    """纯扫描件（整页图、无文本层），页数 > LONG_DOC_PAGES → 长文档 + scanned 路由。"""
    doc = fitz.open()
    for _ in range(pages):
        _scan_page(doc, ["Scanned only page."])
    doc.save(str(path))
    doc.close()
    return path


# ---------- #5 扫描件通道：有文本层的页不得丢弃 ----------

def test_ocr_text_layer_scan_yields_text(vlm_calls, ocr_scan_pdf):
    probe = probe_pdf(ocr_scan_pdf)
    assert route(probe)["mode"] == "scanned" and route(probe)["engine"] == "qwen-vl"
    docir = parse_document(ocr_scan_pdf)
    assert vlm_calls == [], "每页都有文本层：不应调 VLM"
    assert {b["page"] for b in docir["blocks"]} == {0, 1, 2}
    assert "parse_empty" not in docir["meta"]
    # 与 VLM 关闭时的 PyMuPDF 通道同口径：正文逐块一致、首页启发式标题
    assert [b["text"] for b in docir["blocks"]] == [b["text"] for b in pipeline.parse_pdf(ocr_scan_pdf)["blocks"]]
    assert docir["meta"]["title"] == "Scanned Chapter Title Number 1"
    assert docir["meta"]["parse_engine"] == "pymupdf", "VLM 零产出：不冒充 qwen-vl"
    assert docir["meta"]["text_layer_pages"] == [0, 1, 2]


def test_mixed_scan_keeps_text_layer_page(vlm_calls, mixed_pdf):
    docir = parse_document(mixed_pdf)
    assert len(vlm_calls) == 2 and all(c.startswith("scanned p") for c in vlm_calls), \
        "只对无文本层的页调 VLM"
    pages = [b["page"] for b in docir["blocks"]]
    assert pages == sorted(pages) and set(pages) == {0, 1, 2}, "文本层页并入且按页序"
    texts = [b["text"] for b in docir["blocks"] if b["page"] == 2]
    assert "Text Layer Heading" in texts and any("Text page paragraph" in t for t in texts)
    ids = [b["id"] for b in docir["blocks"]]
    assert ids == [f"b{i}" for i in range(1, len(ids) + 1)]        # id 全局连续
    assert docir["meta"]["parse_engine"] == "mixed"
    assert docir["meta"]["text_layer_pages"] == [2]
    assert docir["meta"]["scanned_pages"] == [0, 1]


def test_interleaved_text_pages_merged_in_page_order(vlm_calls, interleaved_pdf):
    docir = parse_document(interleaved_pdf)
    assert [c.split()[1] for c in vlm_calls] == ["p2", "p4"], "VLM 只认第 2/4 页（扫描页）"
    by_page = {p: [b["text"] for b in docir["blocks"] if b["page"] == p] for p in range(4)}
    assert "First Text Heading" in by_page[0] and "Second Text Heading" in by_page[2]
    assert by_page[1] == ["VLM Heading", "VLM paragraph text."]
    assert [b["page"] for b in docir["blocks"]] == sorted(b["page"] for b in docir["blocks"])
    assert docir["meta"]["text_layer_pages"] == [0, 2]


def test_text_layer_survives_when_vlm_fails(mixed_pdf, monkeypatch):
    """VLM 全部失败（返回 None）：文本层页仍在，且如实记 vlm_failed_pages。"""
    monkeypatch.setattr(vlm_engine, "available", lambda force=False: True)
    monkeypatch.setattr(vlm_engine.vision, "vlm_chat", lambda prompt, images_png, **kw: None)
    docir = parse_document(mixed_pdf)
    assert {b["page"] for b in docir["blocks"]} == {2}
    assert docir["meta"]["vlm_failed_pages"] == [0, 1]
    assert "parse_empty" not in docir["meta"]
    assert docir["meta"]["parse_engine"] == "pymupdf"


def test_long_scanned_flags_parse_empty(vlm_calls):
    """205 页纯扫描件：长文档通道只有 MinerU/PyMuPDF 两个分支（VLM 不逐页调用）——
    路由如实报 pymupdf，0 产出必须标 parse_empty（此前「完成：0 chunks」且无提示）。"""
    path = _long_scan_pdf(DATA / "fixparse_long_scan.pdf")
    probe = probe_pdf(path)
    assert probe["page_count"] == 205 and route(probe)["mode"] == "scanned"
    assert route(probe)["engine"] == "pymupdf", "长文档通道无 VLM 分支：不得报 qwen-vl"
    docir = parse_document(path, progress=lambda f, m: None)
    assert vlm_calls == []
    assert docir["meta"]["long_doc"] is True and docir["meta"]["parse_engine"] == "pymupdf"
    assert not docir["blocks"] and not docir["tables"]
    assert docir["meta"]["parse_empty"] is True


def test_long_scanned_with_text_layer_not_empty(vlm_calls, ocr_scan_pdf, monkeypatch):
    """同一扫描件路由落到长文档通道：文本层页至少由 PyMuPDF 批解析取到，不标 parse_empty。"""
    monkeypatch.setattr(router, "LONG_DOC_PAGES", 2)
    docir = parse_document(ocr_scan_pdf, progress=lambda f, m: None)
    assert docir["meta"]["long_doc"] is True and docir["meta"]["route_mode"] == "scanned"
    assert {b["page"] for b in docir["blocks"]} == {0, 1, 2}
    assert "parse_empty" not in docir["meta"]


# ---------- #9 灰区救援：块 id 撞号 / 页序 / section ----------

def test_rescued_blocks_get_unique_ids_and_sections(vlm_calls, gray_pdf):
    docir = parse_document(gray_pdf)
    assert vlm_calls == ["rescue p2"]
    assert [b["page"] for b in docir["blocks"]] == [0, 0, 1, 1, 2, 2], "救援块按页序并入，不再甩在末尾"
    assert [b["id"] for b in docir["blocks"]] == ["b1", "b2", "b3", "b4", "b5", "b6"]
    rescued = [b for b in docir["blocks"] if b["page"] == 1]
    assert [b["type"] for b in rescued] == ["heading", "paragraph"]
    assert all(b["section_path"] == "Section Heading 0" for b in rescued), "救援块须回填所属章节"
    assert [t["id"] for t in docir["tables"]] == ["t1"]
    assert [f["id"] for f in docir["figures"]] == ["f1"]
    assert docir["meta"]["parse_engine"] == "mixed"
    assert docir["meta"]["rescued_pages"] == [1]


def test_rescue_leaves_existing_blocks_unchanged(gray_pdf, monkeypatch):
    """救援只动救援页：正文页各块的文本/类型/章节与 VLM 关闭时逐块一致。"""
    assert vlm_engine.available() is False            # 密闭环境默认 VLM 不可用
    base = parse_document(gray_pdf)
    assert {b["page"] for b in base["blocks"]} == {0, 2}

    def fake_vlm(prompt, images_png, **kw):
        return _STUB_MD

    monkeypatch.setattr(vlm_engine, "available", lambda force=False: True)
    monkeypatch.setattr(vlm_engine.vision, "vlm_chat", fake_vlm)
    with_rescue = parse_document(gray_pdf)
    keys = ("text", "type", "section_path", "section_id", "bbox")
    for page in (0, 2):
        assert [tuple(b[k] for k in keys) for b in with_rescue["blocks"] if b["page"] == page] == \
               [tuple(b[k] for k in keys) for b in base["blocks"] if b["page"] == page]
    assert [b["id"] for b in with_rescue["blocks"] if b["page"] == 0] == ["b1", "b2"]
