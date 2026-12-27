"""译文导出收尾补测（A1-b）：pdf_export.py 的剩余分支。

覆盖：字体候选命中、图表 bbox/非法 bbox 跳过、_wrap_lines 换行、_flow_insert 翻页、
全过期「请先翻译」、空 DocIR、超长块溢出补遗、双语分页奇偶、缺 DocIR 的 FileNotFoundError、
越界页块跳过、export_doc 空块/标题/图表分支。
所有文件在 tmp_path 造；DB 用 tmp_path 独立 SQLite（复位线程本地连接与懒初始化标志）。
"""
from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path

import fitz
import pytest

from app import db, threads_store, trace_store, translate
from app.export import pdf_export

W, H = 612.0, 792.0


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """tmp_path 独立 SQLite + 导出目录指向 tmp_path。"""
    import app.db._runtime as _rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "pdf_export.db"))
    monkeypatch.setattr(_rt, "_local", threading.local())
    monkeypatch.setattr(threads_store, "_inited", False)
    monkeypatch.setattr(trace_store, "_inited", False)
    db.init_db()
    monkeypatch.setattr(pdf_export, "EXPORT_DIR", tmp_path / "exports")
    return tmp_path


def _norm(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    return [round(x0 / W, 4), round(y0 / H, 4), round(x1 / W, 4), round(y1 / H, 4)]


def _make_pdf(path, pages_texts: list[str]) -> str:
    doc = fitz.open()
    for text in pages_texts:
        page = doc.new_page(width=W, height=H)
        page.insert_text(fitz.Point(72, 88), text, fontsize=11)
    doc.save(str(path))
    doc.close()
    return str(path)


def _write_docir(tmp_path, pid: str, docir: dict) -> str:
    path = tmp_path / "docir" / f"{pid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(docir, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _paper(pid: str, pdf_path: str, docir_path: str) -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,docir_path,file_hash,"
                  "created_at) VALUES(?,?,?,?,?,?)",
                  (pid, pid, pdf_path, docir_path, f"hash_{pid}", 0.0))


def _insert_tr(pid: str, bid: str, src_text: str, tr_text: str, *, lang: str = "zh|academic",
               src_hash: str | None = None) -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO translations(paper_id,block_id,lang,text,src_hash,"
                  "format_ok,created_at) VALUES(?,?,?,?,?,?,?)",
                  (pid, bid, lang, tr_text,
                   src_hash if src_hash is not None else translate.src_hash(src_text), 1, 0.0))


def _new_pid() -> str:
    return f"p_pdf_{uuid.uuid4().hex[:8]}"


# ---------- 纯函数分支 ----------

def test_font_args_prefers_existing_bundled_font_and_falls_back(tmp_path, monkeypatch):
    """_font_args：候选字体存在 → notosanssc；都不存在 → 内置 china-s。"""
    missing = tmp_path / "Noto.otf"
    monkeypatch.setattr(pdf_export, "_FONT_CANDIDATES", [missing])
    assert pdf_export._font_args() == {"fontname": "china-s"}
    missing.write_bytes(b"fake-font")
    assert pdf_export._font_args() == {"fontname": "notosanssc", "fontfile": str(missing)}


def test_translatable_pages_skips_figure_overlap_bad_bbox_and_non_text():
    """_translatable_pages：图/表 bbox 重叠跳过（figure 分支）、非法 bbox 跳过、非段落块跳过。"""
    docir = {
        "tables": [{"id": "t1", "page": 0, "bbox": [0.4, 0.4, 0.6, 0.6]}],
        "figures": [{"id": "f1", "page": 0, "bbox": [0.1, 0.6, 0.3, 0.8]}],
        "blocks": [
            {"id": "b_ok", "type": "paragraph", "page": 0, "bbox": [0.0, 0.0, 0.5, 0.1]},
            {"id": "h_ok", "type": "heading", "page": 0, "bbox": [0.0, 0.2, 0.5, 0.3]},
            {"id": "b_fig", "type": "paragraph", "page": 0, "bbox": [0.12, 0.62, 0.28, 0.78]},
            {"id": "b_tab", "type": "paragraph", "page": 0, "bbox": [0.42, 0.42, 0.58, 0.58]},
            {"id": "b_bad", "type": "paragraph", "page": 0, "bbox": [0.0, 0.0, 0.5]},
            {"id": "b_empty_bbox", "type": "paragraph", "page": 0},
            {"id": "b_formula", "type": "formula", "page": 0, "bbox": [0.0, 0.0, 0.5, 0.1]},
            {"id": "b_notr", "type": "paragraph", "page": 0, "bbox": [0.0, 0.0, 0.5, 0.1]},
            {"id": "b_fmt", "type": "paragraph", "page": 0, "bbox": [0.0, 0.0, 0.5, 0.1]},
        ],
    }
    translated = {
        "b_ok": {"text": "正文", "format_ok": True},
        "h_ok": {"text": "标题", "format_ok": True},
        "b_fig": {"text": "图重叠块", "format_ok": True},
        "b_tab": {"text": "表重叠块", "format_ok": True},
        "b_bad": {"text": "非法 bbox", "format_ok": True},
        "b_empty_bbox": {"text": "无 bbox", "format_ok": True},
        "b_formula": {"text": "公式", "format_ok": True},
        "b_fmt": {"text": "格式坏译文", "format_ok": False},
        "ghost": {"text": "无对应块", "format_ok": True},
    }
    pages = pdf_export._translatable_pages(docir, translated)
    assert list(pages) == [0]
    assert [(b["id"], b["heading"], b["text"], b["bbox"]) for b in pages[0]] == [
        ("b_ok", False, "正文", [0.0, 0.0, 0.5, 0.1]),
        ("h_ok", True, "标题", [0.0, 0.2, 0.5, 0.3]),
    ], "只保留合法 bbox 且有合格译文/未重叠图表的段落与标题块"


def test_wrap_lines_and_flow_insert_handles_newlines_and_page_rollover():
    """_wrap_lines 保留显式换行；_flow_insert 到达页底自动在 idx+1 续新页。"""
    assert pdf_export._wrap_lines("ab\ncd", 100.0, 10.0) == ["ab", "cd"]

    doc = fitz.open()
    page = doc.new_page(width=300, height=200)
    page, idx, y = pdf_export._flow_insert(
        doc, page, 0, 190.0, "第一行\n第二行\n第三行", 8.0, x0=10, x1=280)
    assert idx == 1 and doc.page_count == 2, "起始 y 已越过页底（200-52）→ 新建一页"
    assert y == pytest.approx(60.0 + 3 * 8.0 * 1.5)
    text_page2 = doc[1].get_text()
    assert "第一行" in text_page2 and "第三行" in text_page2
    assert doc[0].get_text().strip() == ""
    doc.close()


# ---------- export_pdf：全过期 / 空 DocIR / 越界页 / 溢出 / 双语 ----------

def test_export_pdf_all_stale_translations_raises_no_translations_hint(fresh_db, tmp_path):
    """译文全部过期（src_hash 不一致）：过滤后为空 → LookupError 提示先翻译。"""
    pid = _new_pid()
    pdf = _make_pdf(tmp_path / f"{pid}.pdf", ["Current source sentence."])
    docir = {"meta": {"title": "Stale"}, "tables": [], "figures": [],
             "blocks": [{"id": "b1", "type": "paragraph", "text": "Current source sentence.",
                         "page": 0, "bbox": _norm(70, 74, 320, 96)}]}
    docir_path = _write_docir(tmp_path, pid, docir)
    _paper(pid, pdf, docir_path)
    _insert_tr(pid, "b1", "Old source sentence.", "过期译文", src_hash=translate.src_hash("Old source sentence."))
    with pytest.raises(LookupError, match="no_translations:请先翻译"):
        pdf_export.export_pdf(pid, target_lang="zh", mode="academic", layout="overlay")


def test_export_pdf_empty_docir_raises_and_export_doc_empty_docir_ok(fresh_db, tmp_path):
    """空 DocIR：export_pdf 无可用译文 → LookupError；export_doc 产出仅标题的 MD 且不崩。"""
    pid = _new_pid()
    pdf = _make_pdf(tmp_path / f"{pid}.pdf", ["placeholder"])
    docir = {"meta": {"title": "Empty DocIR"}, "blocks": [], "tables": [], "figures": []}
    docir_path = _write_docir(tmp_path, pid, docir)
    _paper(pid, pdf, docir_path)
    _insert_tr(pid, "ghost", "anything", "孤儿译文", src_hash="h")
    with pytest.raises(LookupError, match="no_translations"):
        pdf_export.export_pdf(pid)

    out = pdf_export.export_doc(pid, fmt="md", target_lang="zh", mode="academic")
    text = Path(out["path"]).read_text(encoding="utf-8")
    assert "# Empty DocIR" in text and "机器翻译草稿" in text
    assert out["blocks"] == 0 and out["translated"] == 0


def test_export_doc_missing_docir_raises_file_not_found(fresh_db):
    """export_doc：DocIR 缺失（无文件无行）→ FileNotFoundError(docir_missing)。"""
    pid = _new_pid()
    with pytest.raises(FileNotFoundError, match="docir_missing"):
        pdf_export.export_doc(pid, fmt="md")


def test_export_pdf_overlay_skips_block_on_page_beyond_pdf(fresh_db, tmp_path):
    """DocIR 块页码超出 PDF 实际页数：overlay 跳过该块，不抛 IndexError。"""
    pid = _new_pid()
    pdf = _make_pdf(tmp_path / f"{pid}.pdf", ["In range text."])
    docir = {"meta": {"title": "Out of range"}, "tables": [], "figures": [], "blocks": [
        {"id": "b1", "type": "paragraph", "text": "In range text.", "page": 0,
         "bbox": _norm(70, 74, 320, 96)},
        {"id": "b2", "type": "paragraph", "text": "Beyond page text.", "page": 5,
         "bbox": _norm(70, 74, 320, 96)},
    ]}
    docir_path = _write_docir(tmp_path, pid, docir)
    _paper(pid, pdf, docir_path)
    _insert_tr(pid, "b1", "In range text.", "范围内译文。")
    _insert_tr(pid, "b2", "Beyond page text.", "越界页译文。")
    out = pdf_export.export_pdf(pid, target_lang="zh", mode="academic", layout="overlay")
    assert out["pages"] == 1 and out["replaced"] == 1, "越界页块被跳过，只替换第 0 页"
    doc = fitz.open(out["path"])
    assert "范围内译文" in doc[0].get_text() and "越界页译文" not in doc[0].get_text()
    doc.close()


def test_export_pdf_long_block_goes_to_overflow_appendix(fresh_db, tmp_path):
    """原位最小字号仍放不下的超长译文进补遗页，overflow_blocks 如实记录。"""
    pid = _new_pid()
    pdf = _make_pdf(tmp_path / f"{pid}.pdf", ["Tiny box text."])
    docir = {"meta": {"title": "Overflow"}, "tables": [], "figures": [], "blocks": [
        {"id": "b1", "type": "paragraph", "text": "Tiny box text.", "page": 0,
         "bbox": _norm(70, 40, 220, 64)},
    ]}
    docir_path = _write_docir(tmp_path, pid, docir)
    _paper(pid, pdf, docir_path)
    long_tr = "这是无法放进原位小框里的超长译文。" * 80
    _insert_tr(pid, "b1", "Tiny box text.", long_tr)
    out = pdf_export.export_pdf(pid, target_lang="zh", mode="academic", layout="overlay")
    assert out["overflow_blocks"] == [{"block_id": "b1", "page": 0}]
    assert out["replaced"] == 0 and out["pages"] >= 2
    doc = fitz.open(out["path"])
    appendix = "".join(doc[p].get_text() for p in range(1, doc.page_count))
    assert "译文补遗" in appendix and "超长译文" in appendix
    doc.close()


def test_export_pdf_bilingual_inserts_translated_page_per_translated_page(fresh_db, tmp_path):
    """双语版式页数奇偶：N 原页 + M 有译文页 = N+M；译文页紧跟在各自原页后。"""
    # 1 原页、1 有译文 → 2 页
    pid1 = _new_pid()
    pdf1 = _make_pdf(tmp_path / f"{pid1}.pdf", ["Only page body."])
    docir1 = {"meta": {"title": "Bi 1"}, "tables": [], "figures": [], "blocks": [
        {"id": "b1", "type": "paragraph", "text": "Only page body.", "page": 0,
         "bbox": _norm(70, 74, 320, 96)}]}
    p1 = _write_docir(tmp_path, pid1, docir1)
    _paper(pid1, pdf1, p1)
    _insert_tr(pid1, "b1", "Only page body.", "第一页译文。")
    out1 = pdf_export.export_pdf(pid1, layout="bilingual")
    doc1 = fitz.open(out1["path"])
    assert doc1.page_count == 2 and "译文页" in doc1[1].get_text()
    assert "Only page body" in doc1[0].get_text()
    doc1.close()

    # 2 原页、仅第 0 页有译文 → 3 页：[原0, 译0, 原1]；再补第 1 页译文 → 4 页
    pid2 = _new_pid()
    pdf2 = _make_pdf(tmp_path / f"{pid2}.pdf", ["Page zero body.", "Page one body."])
    docir2 = {"meta": {"title": "Bi 2"}, "tables": [], "figures": [], "blocks": [
        {"id": "b0", "type": "paragraph", "text": "Page zero body.", "page": 0,
         "bbox": _norm(70, 74, 320, 96)},
        {"id": "b1", "type": "paragraph", "text": "Page one body.", "page": 1,
         "bbox": _norm(70, 74, 320, 96)},
    ]}
    p2 = _write_docir(tmp_path, pid2, docir2)
    _paper(pid2, pdf2, p2)
    _insert_tr(pid2, "b0", "Page zero body.", "第零页译文。")
    out2 = pdf_export.export_pdf(pid2, layout="bilingual")
    doc2 = fitz.open(out2["path"])
    assert doc2.page_count == 3
    assert "第零页译文" in doc2[1].get_text() and "译文页" in doc2[1].get_text()
    assert "Page one body" in doc2[2].get_text(), "未翻译原页保持原页尾"
    assert out2["translated_pages"] == 1 and out2["source_pages"] == 2
    doc2.close()

    _insert_tr(pid2, "b1", "Page one body.", "第一页译文。")
    out3 = pdf_export.export_pdf(pid2, layout="bilingual")
    doc3 = fitz.open(out3["path"])
    assert doc3.page_count == 4
    assert "第零页译文" in doc3[1].get_text() and "第一页译文" in doc3[3].get_text()
    assert out3["translated_pages"] == 2 and out3["replaced"] == 2
    doc3.close()


# ---------- export_doc：空文本块 / 标题 / 表格 / 图注 ----------

def test_export_doc_heading_empty_block_table_and_figure_branches(fresh_db, tmp_path):
    """export_doc：空文本块跳过、heading 层级（默认 level=2→3 级）、表格/图注占位与译文。"""
    pid = _new_pid()
    docir = {
        "meta": {"title": "Tail Doc"},
        "blocks": [
            {"id": "b_empty", "type": "paragraph", "text": "   "},
            {"id": "h1", "type": "heading", "text": "Heading No Level"},
            {"id": "h2", "type": "heading", "text": "L6 Heading", "level": 6},
            {"id": "b1", "type": "paragraph", "text": "Body text."},
        ],
        "tables": [{"id": "t1", "page": 0, "title": "指标表", "markdown": "| a | b |"}],
        "figures": [{"id": "f1", "page": 1, "caption": "  Figure 1: 图注  "}],
    }
    docir_path = _write_docir(tmp_path, pid, docir)
    _insert_tr(pid, "f1", "Figure 1: 图注", "图注译文。")
    _paper(pid, _make_pdf(tmp_path / f"{pid}.pdf", ["placeholder"]), docir_path)

    out = pdf_export.export_doc(pid, fmt="md", target_lang="zh", mode="academic")
    md = Path(out["path"]).read_text(encoding="utf-8")
    assert "### Heading No Level" in md, "heading 缺 level 默认 2 → 输出 3 级"
    assert "####### L6 Heading" not in md and "###### L6 Heading" in md, "level 上限钳到 6 级"
    assert "Body text." in md, "无译文段落回落原文"
    assert "**Table（第 1 页）**：指标表" in md and "| a | b |" in md
    assert "**Figure（第 2 页）**：图注译文。" in md, "图注伪块按 strip 后 src_hash 取新鲜译文"
    assert out["blocks"] == 4 and out["translated"] == 1
