"""fixparse #11 回归：MinerU 批切页段级路径（不依赖 MinerU 服务，直接测纯函数）。

(a) _calibrate 段内页号：批切页第 2 段起 doc[page_idx + offset] 越界（IndexError 被
    middle_to_docir 的 except 吞掉 → 标定恒 none；需 y 翻转的环境 100 页后高亮全错位）。
(b) 段级 MinerU 输出（含裁图）在 tmp_root 下，rmtree 后 figures[].image_path 全部悬空，
    /papers/{id}/figure/{fid} 404——迁移 data/figures 的既有修复用本文件钉住。
"""
from __future__ import annotations

from pathlib import Path

import fitz
import pytest

from app.config import DOCIR_DIR, settings
from app.parsing import mineru_engine, router
from app.parsing.router import parse_document

DATA = DOCIR_DIR.parent
W, H = 595.0, 842.0


def _seg_pdf(path: Path, n_pages: int = 2) -> None:
    """段 PDF：文本贴近页底（y≈760）——MinerU 翻转坐标形态的标定素材。"""
    doc = fitz.open()
    for i in range(n_pages):
        page = doc.new_page(width=int(W), height=int(H))
        page.insert_text((72, 760), f"Bottom line of segment page {i}", fontsize=10)
    doc.save(str(path))
    doc.close()


def _flipped_middle(seg_path: Path) -> dict:
    """middle.json：把段 PDF 实测文本块 bbox 精确翻转到「左上原点」形态——
    仅在 y 翻转后与 PyMuPDF 页底文本块 IoU≈1 对齐 → _calibrate 必须判 flip。"""
    doc = fitz.open(seg_path)
    rects: list[list[float]] = []
    for page in doc:
        for blk in page.get_text("dict").get("blocks", []):
            if blk.get("type") == 0 and blk.get("lines"):
                rects.append(list(blk["bbox"]))
    ph = doc[0].rect.height
    doc.close()
    return {"pdf_info": [
        {"page_idx": i, "page_size": [W, ph], "preproc_blocks": [
            {"type": "text", "bbox": [r[0], ph - r[3], r[2], ph - r[1]],
             "lines": [{"spans": [{"type": "text",
                                   "content": f"Bottom line of segment page {i}"}]}]}]}
        for i, r in enumerate(rects)]}


@pytest.fixture(scope="module")
def seg_pdf():
    p = DATA / "fixparse_seg.pdf"
    _seg_pdf(p)
    return p


def test_calibrate_uses_segment_page_with_offset(seg_pdf):
    """批切页第 2 段（page_offset=100、段 PDF 只有 2 页）：标定必须仍按段内页号取
    PyMuPDF 页——旧实现 doc[0+100] 越界被吞，翻转型坐标被静默当 none。"""
    d = mineru_engine.middle_to_docir(_flipped_middle(seg_pdf), seg_pdf, page_offset=100)
    assert d["meta"]["bbox_transform"] == "flip", "段内标定不得因 page_offset 越界退化为 none"
    b = d["blocks"][0]
    assert b["page"] == 100
    # flip 后归一化 bbox 必须还原成段 PDF 实测块的真实位置（页底）
    doc = fitz.open(seg_pdf)
    pm = next(blk["bbox"] for blk in doc[0].get_text("dict").get("blocks", [])
              if blk.get("type") == 0)
    doc.close()
    assert b["bbox"][0] == pytest.approx(pm[0] / W, abs=1e-3)
    assert b["bbox"][1] == pytest.approx(pm[1] / H, abs=1e-3), "flip 归一化 y 必须落回页底"
    assert b["bbox"][3] == pytest.approx(pm[3] / H, abs=1e-3)


def test_calibrate_without_offset_unchanged(seg_pdf):
    """段 1（offset=0）行为不变：同一翻转素材照旧判 flip。"""
    d = mineru_engine.middle_to_docir(_flipped_middle(seg_pdf), seg_pdf, page_offset=0)
    assert d["meta"]["bbox_transform"] == "flip"


def _fake_parse(pdf_path, progress=None, page_offset=0, out_dir=None,
                timeout_s=None, cancel_check=None):
    """模拟 mineru CLI：输出目录落裁图，middle 经真实 middle_to_docir 映射（同口径）。"""
    out_dir = Path(out_dir)
    auto = out_dir / f"{Path(pdf_path).stem}" / "auto"
    (auto / "images").mkdir(parents=True, exist_ok=True)
    (auto / "images" / "f1.jpg").write_bytes(b"\xff\xd8fakejpg")
    doc = fitz.open(pdf_path)
    n = doc.page_count
    doc.close()
    pages = [{"page_idx": i, "page_size": [W, H], "preproc_blocks": [
        {"type": "text", "bbox": [72.0, 60.0, 520.0, 100.0],
         "lines": [{"spans": [{"type": "text", "content": f"seg text page {i}"}]}]},
        {"type": "image", "bbox": [100.0, 300.0, 400.0, 500.0], "blocks": [
            {"type": "image_body", "lines": [{"spans": [{"type": "image", "image_path": "f1.jpg"}]}]},
            {"type": "image_caption", "lines": [{"spans": [{"type": "text",
                                                            "content": "Figure 1: cap"}]}]}]},
    ]} for i in range(n)]
    d = mineru_engine.middle_to_docir({"pdf_info": pages}, pdf_path,
                                      page_offset=page_offset, base_dir=auto)
    d["meta"]["mineru_output"] = str(auto)
    return d


@pytest.fixture(scope="module")
def book12_pdf():
    """12 页、每页 ~250 字符（灰区）：路由走长文档通道 + MinerU（100 页/段 → 2 段）。"""
    p = DATA / "fixparse_book12.pdf"
    doc = fitz.open()
    for i in range(12):
        page = doc.new_page(width=int(W), height=int(H))
        page.insert_text((72, 80), f"Chapter heading {i}", fontsize=12, fontname="hebo")
        for k in range(2):
            page.insert_text((72, 120 + k * 40),
                             f"Page {i + 1} paragraph {k + 1}: the model was trained on many "
                             f"GPUs and reaches a solid BLEU score on every translation task.",
                             fontsize=10)
    doc.save(str(p))
    doc.close()
    return p


def test_chunked_mineru_figures_survive_tmp_cleanup(book12_pdf, monkeypatch):
    """批切页裁图：清理 tmp_root 前迁入 data/figures，image_path 不悬空、端点可达。"""
    monkeypatch.setattr(router, "LONG_DOC_PAGES", 5)          # 12 页 → 长文档通道
    monkeypatch.setattr(mineru_engine, "available", lambda: True)
    monkeypatch.setattr(mineru_engine, "parse", _fake_parse)
    monkeypatch.setattr(settings, "mineru_chunk_pages", 10)   # 12 页 → 2 段

    d = parse_document(book12_pdf, progress=lambda f, m: None)
    m = d["meta"]
    assert m["parse_engine"] == "mineru-chunked"
    assert m["chunked"] == {"segments": 2, "mineru_ok": 2}
    figures = d["figures"]
    assert figures, "段输出应合并出 figures"
    fig_dir = (DOCIR_DIR.parent / "figures").resolve()
    for f in figures:
        img = Path(f["image_path"])
        assert img.exists(), f"裁图被 tmp_root 清理悬空：{img}"
        assert img.resolve().parent == fig_dir, "裁图必须落在 data/figures（与 PyMuPDF 通道同口径）"
    assert "mineru_output" not in m or not Path(m["mineru_output"]).exists(), \
        "指向已清理临时目录的 mineru_output 必须移除，不留悬空引用"
