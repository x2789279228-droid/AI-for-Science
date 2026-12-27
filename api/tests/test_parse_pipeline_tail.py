"""解析管线收尾补测：tools 的哈希/文本层 与 main 的取消边界、表格异常分支、
参考文献起始定位、每页字符计数、作者启发式。

只用合成 PDF（fixtures_pdf），不起 MinerU/VLM 等真引擎；文件一律落在 tmp_path。
"""
from __future__ import annotations

import hashlib

import fitz
import pytest

from app.parsing._types import ParseCancelled
from app.parsing.pipeline import main as parse_main
from app.parsing.pipeline import tools as tools_mod
from tests.fixtures_pdf import make_paper_pdf

# ---------- tools：file_sha256 / _has_text_layer ----------

def test_file_sha256_matches_hashlib_and_reads_in_chunks(monkeypatch, tmp_path):
    """file_sha256：结果与 hashlib.sha256 一致；分块循环多轮读取（块上限打桩成 8 字节）。"""
    data = b"0123456789abcdefghijklmnopqrstuvwxyz" * 3
    path = tmp_path / "blob.bin"
    path.write_bytes(data)
    assert tools_mod.file_sha256(path) == hashlib.sha256(data).hexdigest()

    reads: list[int] = []
    real_open = open

    class _Reader:
        def __init__(self, f):
            self._f = f

        def read(self, n=-1):
            size = 8 if n is None or n < 0 else min(n, 8)
            chunk = self._f.read(size)
            if chunk:
                reads.append(len(chunk))
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._f.close()

    monkeypatch.setattr(tools_mod, "open", lambda p, mode="rb": _Reader(real_open(p, mode)),
                        raising=False)
    digest = tools_mod.file_sha256(path)
    assert digest == hashlib.sha256(data).hexdigest(), "分块读取不改变摘要"
    assert len(reads) >= 2 and all(n <= 8 for n in reads), "循环必须多轮读取"
    assert sum(reads) == len(data)

    empty = tmp_path / "empty.bin"
    empty.write_bytes(b"")
    assert tools_mod.file_sha256(empty) == hashlib.sha256(b"").hexdigest()


def test_has_text_layer_empty_sparse_and_dense_docs():
    """_has_text_layer：0 页 False；平均 <80 字符/页 False；≥80 字符/页 True。"""
    empty = fitz.open()
    try:
        assert empty.page_count == 0
        assert tools_mod._has_text_layer(empty) is False
    finally:
        empty.close()

    sparse = fitz.open()
    sparse.new_page(width=300, height=400).insert_text((20, 40), "hi", fontsize=10)
    sparse.new_page(width=300, height=400)
    try:
        assert tools_mod._has_text_layer(sparse) is False
    finally:
        sparse.close()

    dense = fitz.open()
    for _ in range(2):
        page = dense.new_page(width=595, height=842)
        page.insert_text((40, 60), ("A dense text layer page " * 10), fontsize=10)
    try:
        assert tools_mod._has_text_layer(dense) is True
    finally:
        dense.close()


# ---------- main.parse_pdf：取消边界与表格异常分支 ----------

def test_parse_pdf_cancel_check_at_page_boundary_raises(tmp_path):
    """parse_pdf：cancel_check 命中在页边界抛 ParseCancelled（第 0 页边界）。"""
    pdf = tmp_path / "paper.pdf"
    make_paper_pdf(pdf, "Cancel Boundary Paper", ["fact"], ["Ref 2024."])
    with pytest.raises(ParseCancelled, match="PyMuPDF 解析已取消（第 0 页边界）"):
        parse_main.parse_pdf(pdf, cancel_check=lambda: True)


def test_parse_pdf_table_empty_and_header_and_extract_failure_are_skipped(monkeypatch, tmp_path):
    """表格循环：空 markdown 跳过；header 探测异常只少结构化字段；extract 异常被外层吞掉。"""
    pdf = tmp_path / "tables.pdf"
    make_paper_pdf(pdf, "Table Branches Paper", ["fact"], ["Ref 2024."])

    class _EmptyMd:
        bbox = (0.1, 0.2, 0.5, 0.3)

        def extract(self):
            return [["x"]]

    class _HeaderRaises:
        bbox = (0.1, 0.3, 0.5, 0.4)

        def extract(self):
            return [["a", "b"], ["1", "2"]]

        @property
        def header(self):
            raise RuntimeError("header probe failed")

    class _ExtractRaises:
        bbox = (0.1, 0.4, 0.5, 0.5)

        def extract(self):
            raise RuntimeError("cell extraction failed")

    def fake_find_tables(self):
        if getattr(self, "number", 0) == 0:
            return [_EmptyMd(), _HeaderRaises(), _ExtractRaises()]
        return []

    monkeypatch.setattr(fitz.Page, "find_tables", fake_find_tables)
    calls: list[str] = []

    def fake_to_md(cells):
        calls.append("call")
        if len(calls) == 1:
            return ""       # 第一张表 markdown 为空 → continue 跳过
        return "| a | b |\n|---|---|\n| 1 | 2 |"

    monkeypatch.setattr(parse_main, "_table_to_md", fake_to_md)
    docir = parse_main.parse_pdf(pdf, progress=lambda f, m: None)
    assert len(calls) == 2, "第三张表 extract 抛错被外层 except 吞掉"
    assert len(docir["tables"]) == 1
    table = docir["tables"][0]
    assert table["markdown"].startswith("| a | b |")
    assert "headers" not in table, "header 探测异常时只少结构化字段，不得冒泡"
    assert docir["blocks"], "表格异常不得影响正文解析"


# ---------- main._find_refs_start：多候选簇 ----------

def test_find_refs_start_density_pass_single_and_no_candidate():
    """_find_refs_start：无候选 -1；单候选直接返回；后验密度通过取最后通过候选。"""
    assert parse_main._find_refs_start([{"text": "Introduction"}]) == -1
    one = [{"text": "References"},
           {"text": "[1] Alpha 2024"}, {"text": "[2] Beta 2023"}, {"text": "[3] Gamma"}]
    assert parse_main._find_refs_start(one) == 0

    two = [{"text": "Body text."}, {"text": "References"}, {"text": "[1] A"}, {"text": "[2] B"}]
    assert parse_main._find_refs_start(two) == 1


def test_find_refs_start_same_cluster_and_split_cluster():
    """多候选无密度：相邻 ≤300 索引的归簇取最大簇首；跨簇且都单元素取最后候选。"""
    same_cluster = ([{"text": "References"}] + [{"text": "plain body"}] * 99
                    + [{"text": "References"}] + [{"text": "plain body"}] * 5)
    assert parse_main._find_refs_start(same_cluster) == 0, "同簇（间隔 100 ≤ 300）取簇首"

    split_cluster = ([{"text": "References"}] + [{"text": "plain body"}] * 349
                     + [{"text": "References"}] + [{"text": "plain body"}] * 5)
    assert parse_main._find_refs_start(split_cluster) == 350, \
        "两簇均单元素（间隔 350 > 300）取最后候选"


# ---------- main.page_char_counts / _author_candidates ----------

def test_page_char_counts_strips_and_counts_per_page():
    """page_char_counts：逐页返回 strip 后的文本字符数，空页为 0。"""
    doc = fitz.open()
    try:
        p0 = doc.new_page(width=300, height=400)
        p0.insert_text((20, 40), "  hello  ", fontsize=10)
        doc.new_page(width=300, height=400)
        p2 = doc.new_page(width=300, height=400)
        p2.insert_text((20, 40), "世界", fontsize=10)
        assert parse_main.page_char_counts(doc) == [5, 0, 2]
    finally:
        doc.close()


def test_author_candidates_stops_at_twenty_and_handles_empty():
    """_author_candidates：空输入 []；标题与 Abstract 之间的姓名行拆分，满 20 人即停。"""
    assert parse_main._author_candidates([]) == []
    names_line = "Alice Smith, Bob Jones, Carol White, David Brown, Eve Clark, " \
                 "Frank Lewis, Grace Hall, Henry Young"
    blocks = [
        {"text": "A Paper Title", "size": 14, "bbox": [0.1, 0.10, 0.9, 0.12]},
        {"text": "user@example.com", "size": 8, "bbox": [0.1, 0.13, 0.9, 0.14]},
        {"text": names_line, "size": 8, "bbox": [0.1, 0.15, 0.9, 0.16]},
        {"text": names_line, "size": 8, "bbox": [0.1, 0.18, 0.9, 0.19]},
        {"text": names_line, "size": 8, "bbox": [0.1, 0.21, 0.9, 0.22]},
        {"text": names_line, "size": 8, "bbox": [0.1, 0.24, 0.9, 0.25]},
        {"text": "Abstract", "size": 10, "bbox": [0.1, 0.40, 0.9, 0.42]},
    ]
    out = parse_main._author_candidates(blocks)
    assert len(out) == 24, "第三行后满 20 人即 break，第四行不再处理"
    assert all(set(item) == {"name", "affiliation"} and item["affiliation"] == ""
               for item in out)
    assert out[0]["name"] == "Alice Smith" and out[-1]["name"] == "Henry Young"


def test_mark_appendix_tags_toc_meta_and_blocks():
    """_mark_appendix：Appendix/附录 起条目打标 + meta.appendix；起始页后的块带 appendix；无则不动。"""
    toc = [{"title": "1 Introduction", "page": 0}, {"title": "A Appendix", "page": 5},
           {"title": "A.1 Proofs", "page": 6}]
    blocks = [{"id": "b1", "page": 0}, {"id": "b2", "page": 5}, {"id": "b3", "page": 8}]
    meta: dict = {}
    tools_mod._mark_appendix(toc, meta, blocks)
    assert meta["appendix"] == {"start_page": 5, "sections": ["A Appendix", "A.1 Proofs"]}
    assert toc[0].get("appendix") is None and toc[1]["appendix"] is True
    assert toc[2]["appendix"] is True
    assert blocks[0].get("appendix") is None and blocks[1]["appendix"] is True
    assert blocks[2]["appendix"] is True

    toc2 = [{"title": "Introduction", "page": 0}]
    meta2: dict = {}
    b2 = [{"id": "b1", "page": 0}]
    tools_mod._mark_appendix(toc2, meta2, b2)
    assert meta2 == {} and "appendix" not in toc2[0] and "appendix" not in b2[0]


def test_merge_cross_page_tables_merges_only_when_shape_position_contiguous(monkeypatch):
    """_merge_cross_page_tables：同表头/相邻页/前表近底后表近顶才合并；续页重复表头丢弃。"""
    t1 = {"id": "t1", "page": 1, "bbox": [0.1, 0.88, 0.9, 0.98],
          "headers": ["A", "B"], "rows": [["1", "2"]], "markdown": "old"}
    t2 = {"id": "t2", "page": 2, "bbox": [0.1, 0.05, 0.9, 0.2],
          "headers": ["A", "B"], "rows": [["A", "B"], ["3", "4"]], "markdown": "old2"}
    t3 = {"id": "t3", "page": 2, "bbox": [0.1, 0.05, 0.9, 0.2],
          "headers": ["X"], "rows": [["9"]], "markdown": "| x |"}
    tables = [t1, t2, t3]
    parse_main._merge_cross_page_tables(tables)
    assert len(tables) == 2, "t2 与 t1 合并；t3 表头不同不合并"
    assert [t["id"] for t in tables] == ["t1", "t2"]
    assert tables[0]["rows"] == [["1", "2"], ["3", "4"]], "续页重复表头行丢弃"
    assert tables[0]["markdown"].startswith("| A | B |")
    assert tables[1] is t3

    # 不连续 / 位置不符：不合并（i += 1 分支）
    t4 = {"id": "t1", "page": 1, "bbox": [0.1, 0.2, 0.9, 0.3],
          "headers": ["A"], "rows": [["1"]], "markdown": "m1"}
    t5 = {"id": "t2", "page": 2, "bbox": [0.1, 0.2, 0.9, 0.3],
          "headers": ["A"], "rows": [["2"]], "markdown": "m2"}
    parse_main._merge_cross_page_tables([t4, t5])
    assert [t["id"] for t in (t4, t5)] == ["t1", "t2"] and len(t4["rows"]) == 1


def test_figures_dir_uses_config_docir_parent(monkeypatch, tmp_path):
    """_figures_dir：落在 config.DOCIR_DIR 同级 figures 目录并自动建目录。"""
    from app import config

    docir_dir = tmp_path / "data" / "docir"
    monkeypatch.setattr(config, "DOCIR_DIR", docir_dir)
    out = parse_main._figures_dir()
    assert out == tmp_path / "data" / "figures" and out.is_dir()


def _image_pdf(path, *, with_second_page=False):
    """合成带一大一小两张图的文本页 PDF（大图触发裁图落盘，小图被面积阈值跳过）。"""
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), False)
    pix.clear_with(180)
    png = pix.tobytes("png")
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    text = "This page has a dense text layer for the parser to read. " * 3
    page.insert_text((60, 60), text, fontsize=10)
    page.insert_image(fitz.Rect(10, 120, 14, 124), stream=png)       # 面积过小 → 跳过
    page.insert_image(fitz.Rect(100, 300, 400, 500), stream=png)     # 大图 → 裁图
    page.insert_text((72, 525), "Figure 1: Big image caption", fontsize=9)
    if with_second_page:
        doc.new_page(width=595, height=842).insert_text(
            (60, 60), "Second page dense text for parser to read. " * 3, fontsize=10)
    doc.save(str(path))
    doc.close()
    return path


def test_parse_pdf_crops_large_image_skips_tiny_and_records_raw_orders(monkeypatch, tmp_path):
    """parse_pdf 图片分支：小图面积跳过、大图裁图落 data/figures、图注关联；重解析幂等。"""
    from app import config

    docir_dir = tmp_path / "data" / "docir"
    monkeypatch.setattr(config, "DOCIR_DIR", docir_dir)
    monkeypatch.setattr(parse_main._pkg, "_raw_order_perm", lambda p, r: [0, 1])
    pdf = _image_pdf(tmp_path / "figs.pdf", with_second_page=True)

    docir = parse_main.parse_pdf(pdf, progress=lambda f, m: None)
    figures = docir["figures"]
    assert len(figures) == 1, "小图（<0.5% 页面积）不产出 figure"
    fig = figures[0]
    assert fig["id"] == "f1" and fig["page"] == 0
    assert fig["caption"].startswith("Figure 1: Big image caption")
    assert fig["bbox"] == [pytest.approx(150 / 595, abs=1e-3), pytest.approx(300 / 842, abs=1e-3),
                           pytest.approx(350 / 595, abs=1e-3), pytest.approx(500 / 842, abs=1e-3)]
    img = fig["image_path"]
    assert img.endswith("figs_p0_f1.png") and (tmp_path / "data" / "figures" / "figs_p0_f1.png").exists()
    assert docir["meta"]["raw_orders"] == {"0": [0, 1], "1": [0, 1]}

    again = parse_main.parse_pdf(pdf, progress=lambda f, m: None)
    assert again["figures"][0]["image_path"] == img, "已存在裁图时幂等复用（不重渲染）"

    # _figures_dir 失败：保留 caption 但无 image_path，不阻断解析
    monkeypatch.setattr(parse_main._pkg, "_figures_dir",
                        lambda: (_ for _ in ()).throw(RuntimeError("figures dir denied")))
    failed = parse_main.parse_pdf(pdf, progress=lambda f, m: None)
    assert failed["figures"][0]["caption"].startswith("Figure 1:")
    assert "image_path" not in failed["figures"][0]
    assert failed["blocks"]


def test_parse_pdf_scanned_pdf_reports_no_text_layer(monkeypatch, tmp_path):
    """无文本层 PDF：progress 上报 (0.0, 'no_text_layer')；解析仍不崩且产出可读。"""
    from app import config
    from tests.fixtures_pdf import make_scanned_pdf

    docir_dir = tmp_path / "data2" / "docir"
    monkeypatch.setattr(config, "DOCIR_DIR", docir_dir)
    pdf = tmp_path / "scanned.pdf"
    make_scanned_pdf(pdf, "Scanned Page Title", body_facts=["fact"])
    calls: list[tuple[float, str]] = []
    docir = parse_main.parse_pdf(pdf, progress=lambda f, m: calls.append((f, m)))
    assert (0.0, "no_text_layer") in calls
    assert docir["meta"]["page_count"] == 3
    assert docir["figures"], "扫描页整页图应产出 figures"


def test_parse_pdf_table_headers_rows_and_caption_number(monkeypatch, tmp_path):
    """表格分支：header.names 生成 headers/rows（None 单元格归一空串）；上方 Table N 定标题编号。"""
    import types

    pdf = tmp_path / "table_caption.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 60), "Table 1: Accuracy results\n" + "Dense text line. " * 12,
                     fontsize=10)
    page.insert_text((72, 300), "Table 1: Accuracy results", fontsize=10)
    pblocks = parse_main._pkg._pymupdf_page_blocks(page)
    cap_block = next(b for b in pblocks if "Table 1" in b["text"])
    y0 = (cap_block["bbox"][3] + 0.01) * 842
    doc.save(str(pdf))
    doc.close()

    class _GoodTable:
        bbox = (72.0, y0, 300.0, y0 + 30.0)

        @property
        def header(self):
            return types.SimpleNamespace(names=["Metric", "Score"], external=False)

        def extract(self):
            return [["Metric", "Score"], ["Accuracy", None]]

    monkeypatch.setattr(fitz.Page, "find_tables",
                        lambda self: [_GoodTable()] if getattr(self, "number", 0) == 0 else [])
    monkeypatch.setattr(parse_main, "_table_to_md",
                        lambda cells: "| Metric | Score |\n|---|---|\n| Accuracy |  |")
    docir = parse_main.parse_pdf(pdf)
    assert len(docir["tables"]) == 1
    t = docir["tables"][0]
    assert t["headers"] == ["Metric", "Score"]
    assert t["rows"] == [["Accuracy", ""]], "None 单元格归一为空串"
    assert t["title"].startswith("Table 1: Accuracy results")
    assert t["number"] == 1
    assert t["markdown"].startswith("| Metric | Score |")
