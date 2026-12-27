"""MinerU 引擎几何/文本小函数补测（P2-A 任务2）：行内公式拼接、IoU、bbox 标定、
图片块入口、图注截断、行间公式取 LaTeX、子进程终止。纯函数 / tmp_path 临时 PDF，
不起真实 MinerU 子进程。"""
from __future__ import annotations

import subprocess
from pathlib import Path

import fitz
import pytest

from app.parsing import mineru_engine as me


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """密闭：本文件不涉及网络，任何 socket 连接直接失败。"""
    import socket

    def _blocked(*args, **kwargs):
        raise AssertionError("测试禁止真实出网")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


# ---------- _join_line_spans ----------

def test_join_line_spans_chinese_adjacent_math_no_extra_space():
    """中文紧邻行内公式不强加空格（如「其中$x$表示输入」）。"""
    assert me._join_line_spans(["其中", "$x$", "表示输入"]) == "其中$x$表示输入"
    assert me._join_line_spans(["视频", "$x$", "的", "$y$", "帧"]) == "视频$x$的$y$帧"


def test_join_line_spans_ascii_math_boundary_spacing_rules():
    """英文与 $ 边界按需补空格；$m$-th 不插空格；普通文本 span 原样拼接。"""
    assert me._join_line_spans(["video", "$x$", "from"]) == "video $x$ from"
    assert me._join_line_spans(["$a$", "$b$"]) == "$a$ $b$"
    assert me._join_line_spans(["$m$", "-th aligned modality"]) == "$m$-th aligned modality"
    assert me._join_line_spans(["trans", "former"]) == "transformer"
    assert me._join_line_spans(["$x$", ":"]) == "$x$:"
    assert me._join_line_spans(["(", "$x$", ")"]) == "($x$)"


def test_join_line_spans_empty_whitespace_and_empty_list():
    """空列表/空串/纯空白片段返回空串；首尾与片段空白被清理。"""
    assert me._join_line_spans([]) == ""
    assert me._join_line_spans(["", "", "   "]) == ""
    assert me._join_line_spans(["", "  ", "hello", " ", "world", "\t"]) == "hello world"
    # 普通文本 span 原样拼接（不改写内部连续空白），仅去首尾
    assert me._join_line_spans(["hello ", "world"]) == "hello world"
    assert me._join_line_spans(["hello  ", " world "]) == "hello   world"


def test_join_line_spans_punctuation_cleanup_skips_math_interior():
    """公式外标点前多余空格清理；$a , b$ 内部的空格与逗号保持 LaTeX 排版原样。"""
    assert me._join_line_spans(
        ["where noise", r"$\epsilon \sim$", " , level"]
    ) == r"where noise $\epsilon \sim$, level"
    assert me._join_line_spans(["$a , b$"]) == "$a , b$"
    assert me._join_line_spans(["$a , b$", " , next"]) == "$a , b$, next"
    assert me._join_line_spans(["hello   ", " ."]) == "hello."


# ---------- _iou ----------

def test_iou_identical_disjoint_and_touching_boxes():
    """完全重合 = 1；不相交/仅边贴合（交集面积为 0）= 0。"""
    assert me._iou([0.0, 0.0, 1.0, 1.0], [0.0, 0.0, 1.0, 1.0]) == 1.0
    assert me._iou([0.0, 0.0, 1.0, 1.0], [2.0, 2.0, 3.0, 3.0]) == 0.0
    assert me._iou([0.0, 0.0, 1.0, 1.0], [1.0, 0.0, 2.0, 1.0]) == 0.0
    assert me._iou([0.0, 0.0, 1.0, 1.0], [0.0, 1.0, 1.0, 2.0]) == 0.0


def test_iou_partial_overlap_value_containment_and_monotonicity():
    """部分重叠按 交/并 计算；包含关系正确；重叠越多 IoU 单调增大且 ≤1。"""
    low = me._iou([0.0, 0.0, 2.0, 2.0], [1.0, 1.0, 3.0, 3.0])
    assert low == pytest.approx(1.0 / 7.0)
    high = me._iou([0.0, 0.0, 2.0, 2.0], [0.5, 0.5, 2.5, 2.5])
    assert high == pytest.approx(2.25 / 5.75)
    assert 0.0 < low < high < 1.0
    assert me._iou([0.2, 0.2, 0.8, 0.8], [0.0, 0.0, 1.0, 1.0]) == pytest.approx(0.36)


def test_iou_zero_area_and_inverted_boxes_return_zero():
    """零面积框（点/线段/反向框）不得除零或产生负值，统一返回 0。"""
    assert me._iou([0.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 1.0]) == 0.0
    assert me._iou([0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 1.0, 1.0]) == 0.0
    assert me._iou([1.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 1.0]) == 0.0


# ---------- _calibrate ----------

def _blank_pdf(path: Path) -> Path:
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.save(str(path))
    doc.close()
    return path


def _text_pdf(path: Path) -> tuple[Path, list[list[float]], float, float]:
    """一页含页底文本的 PDF，返回 (路径, PyMuPDF 文本块 bbox 列表, 页宽, 页高)。"""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 760), "Bottom line of calibration text", fontsize=10)
    doc.save(str(path))
    doc.close()
    doc = fitz.open(path)
    page = doc[0]
    rects = [list(blk["bbox"]) for blk in page.get_text("dict").get("blocks", [])
             if blk.get("type") == 0 and blk.get("lines")]
    pw, ph = page.rect.width, page.rect.height
    doc.close()
    return path, rects, pw, ph


def test_calibrate_no_pages_no_text_layer_or_no_middle_blocks_returns_none(tmp_path):
    """无 pages / 无文本层 / 无对应 MinerU 文本块（仅图片块）/ 页号越界 → 一律 none。"""
    blank = _blank_pdf(tmp_path / "blank.pdf")
    assert me._calibrate([], blank, 0) == "none"
    page_with_mu = {"page_idx": 0, "page_size": [595.0, 842.0], "preproc_blocks": [
        {"type": "text", "bbox": [72.0, 60.0, 300.0, 80.0]}]}
    assert me._calibrate([page_with_mu], blank, 0) == "none"
    text_pdf, _, pw, ph = _text_pdf(tmp_path / "text.pdf")
    assert me._calibrate([{"page_idx": 5, "page_size": [pw, ph]}], text_pdf, 0) == "none"
    only_image = {"page_idx": 0, "page_size": [pw, ph], "preproc_blocks": [
        {"type": "image", "bbox": [72.0, 60.0, 300.0, 80.0]}]}
    assert me._calibrate([only_image], text_pdf, 0) == "none"


def test_calibrate_returns_none_for_aligned_flip_for_upside_down_and_fallback(tmp_path):
    """同向 bbox → none；翻转后高 IoU → flip（忽略 page_offset）；偏差过大 → 回退 none。"""
    pdf, pm_rects, pw, ph = _text_pdf(tmp_path / "calib.pdf")
    assert pm_rects, "PDF 必须有文本层块"
    rect = pm_rects[0]
    same_page = {"page_idx": 0, "page_size": [pw, ph], "preproc_blocks": [
        {"type": "text", "bbox": rect}]}
    assert me._calibrate([same_page], pdf, 0) == "none"

    flipped = [rect[0], ph - rect[3], rect[2], ph - rect[1]]
    flip_page = {"page_idx": 0, "page_size": [pw, ph], "preproc_blocks": [
        {"type": "title", "bbox": flipped}]}
    assert me._calibrate([flip_page], pdf, 0) == "flip"
    assert me._calibrate([flip_page], pdf, 999) == "flip", "page_offset 不参与段内页定位"

    far_page = {"page_idx": 0, "page_size": [pw, ph], "preproc_blocks": [
        {"type": "text", "bbox": [10.0, 10.0, 40.0, 40.0]}]}
    assert me._calibrate([far_page], pdf, 0) == "none", "IoU 过低不得误判 flip"


def test_calibrate_skips_out_of_range_page_then_uses_next_page(tmp_path):
    """pages 首项 page_idx 越界应 continue，后续有效页仍可用于标定。"""
    pdf, pm_rects, pw, ph = _text_pdf(tmp_path / "multi.pdf")
    rect = pm_rects[0]
    flipped = [rect[0], ph - rect[3], rect[2], ph - rect[1]]
    pages = [
        {"page_idx": 5, "page_size": [pw, ph], "preproc_blocks": [
            {"type": "text", "bbox": flipped}]},
        {"page_idx": 0, "page_size": [pw, ph], "preproc_blocks": [
            {"type": "text", "bbox": flipped}]},
    ]
    assert me._calibrate(pages, pdf, 0) == "flip"


# ---------- _cap_caption ----------

def test_cap_caption_short_exact_limit_and_empty_unchanged():
    """长度 ≤ limit 原样返回（含空串）；恰等于 limit 不截断。"""
    assert me._cap_caption("") == ""
    assert me._cap_caption("短图注") == "短图注"
    assert me._cap_caption("a" * 200, 200) == "a" * 200
    assert me._cap_caption("a" * 201, 200) == "a" * 200


def test_cap_caption_long_plain_rstrips_cut_tail():
    """无 $ 的长文本按 limit 截断并去掉截点前的尾随空白。"""
    assert me._cap_caption("x" * 198 + "   tail", 200) == "x" * 198
    s = "a" * 150 + " " * 10 + "b" * 100
    assert me._cap_caption(s, 200) == s[:200]


def test_cap_caption_cut_inside_math_retreats_to_opening_dollar():
    """截点落在 $...$ 内（奇数个 $）退到该公式开 $ 前并 rstrip；$ 在开头可退成空串。"""
    text = "A" * 10 + " $formula$ " + "B" * 300
    assert me._cap_caption(text, 15) == "A" * 10
    text2 = "A" * 5 + " $x$ " + "$y_{verylong}$"
    assert me._cap_caption(text2, 12) == "A" * 5 + " $x$"
    assert me._cap_caption("$" + "x" * 30, 10) == ""
    complete = "$x$ " + "b" * 300
    capped = me._cap_caption(complete, 200)
    assert len(capped) == 200 and capped.count("$") == 2


# ---------- _figure_entry ----------

def _img_block(image_path: str | None, caption: str | None = None) -> dict:
    """构造 MinerU image block：image_body 可选 image_path，image_caption 可选。"""
    blocks: list[dict] = []
    body_spans: list[dict] = [{"type": "image"}]
    if image_path is not None:
        body_spans[0]["image_path"] = image_path
    blocks.append({"type": "image_body",
                   "lines": [{"spans": body_spans}]})
    if caption is not None:
        blocks.append({"type": "image_caption",
                       "lines": [{"spans": [{"type": "text", "content": caption}]}]})
    return {"type": "image", "blocks": blocks}


def test_figure_entry_returns_none_without_caption_and_image_path():
    """既无图注也无 image_path（或只有无路径的 image span）→ 返回 None。"""
    assert me._figure_entry({}, 0, [0.0, 0.0, 1.0, 1.0], 0) is None
    assert me._figure_entry({"blocks": [{"type": "image_caption", "lines": []}]},
                            0, [0.0, 0.0, 1.0, 1.0], 1) is None
    assert me._figure_entry(_img_block(None), 0, [0.0, 0.0, 1.0, 1.0], 2) is None


def test_figure_entry_caption_with_inline_math_and_multiple_captions_joined():
    """多个 image_caption 用「；」连接；caption 内行内公式由 _block_text 包回 $...$。"""
    blk = {"blocks": [
        {"type": "image_caption", "lines": [{"spans": [
            {"type": "text", "content": "Figure 2: clean video "},
            {"type": "inline_equation", "content": "x_{t}"}]}]},
        {"type": "image_caption", "lines": [{"spans": [
            {"type": "text", "content": "and noise"}]}]},
    ]}
    entry = me._figure_entry(blk, 3, [0.1, 0.2, 0.9, 0.8], 7)
    assert entry == {"page": 3, "bbox": [0.1, 0.2, 0.9, 0.8],
                     "caption": "Figure 2: clean video $x_{t}$；and noise"}


def test_figure_entry_caption_only_inline_math_truncated_safely():
    """图注 >200 字时经 _cap_caption 截断，不得留下半个未闭合的 $。"""
    blk = {"blocks": [
        {"type": "image_caption", "lines": [{"spans": [
            {"type": "text", "content": "F" * 195},
            {"type": "inline_equation", "content": "x_{t}"},
            {"type": "text", "content": " tail"}]}]},
    ]}
    entry = me._figure_entry(blk, 0, [0.0, 0.0, 1.0, 1.0], 0)
    assert entry is not None
    assert entry["caption"] == "F" * 195
    assert entry["caption"].count("$") % 2 == 0 and "image_path" not in entry


def test_figure_entry_image_path_resolution_direct_images_absolute_and_no_base(tmp_path):
    """相对路径：存在 base/p 用 p，否则落 base/images/p；绝对路径原样；无 base 保留原串。"""
    base = tmp_path
    (base / "images").mkdir()
    (base / "sub").mkdir()
    (base / "fig1.jpg").write_bytes(b"jpg")
    (base / "images" / "fig2.jpg").write_bytes(b"jpg")
    (base / "sub" / "fig3.jpg").write_bytes(b"jpg")
    abs_path = tmp_path / "abs_fig.jpg"
    abs_path.write_bytes(b"jpg")

    direct = me._figure_entry(_img_block("fig1.jpg"), 1, [0.1, 0.2, 0.3, 0.4], 0, base)
    assert direct is not None and direct["image_path"] == str(base / "fig1.jpg")
    assert direct["caption"] == ""

    via_images = me._figure_entry(_img_block("fig2.jpg", caption="Fig 2"),
                                  1, [0.1, 0.2, 0.3, 0.4], 1, base)
    assert via_images is not None
    assert via_images["image_path"] == str(base / "images" / "fig2.jpg")
    assert via_images["caption"] == "Fig 2"

    nested = me._figure_entry(_img_block("sub/fig3.jpg"), 1, [0.1, 0.2, 0.3, 0.4], 2, base)
    assert nested is not None and nested["image_path"] == str(base / "sub" / "fig3.jpg")

    absolute = me._figure_entry(_img_block(str(abs_path)), 1, [0.1, 0.2, 0.3, 0.4], 3, base)
    assert absolute is not None and absolute["image_path"] == str(abs_path)

    no_base = me._figure_entry(_img_block("fig2.jpg"), 1, [0.1, 0.2, 0.3, 0.4], 4, None)
    assert no_base is not None and no_base["image_path"] == "fig2.jpg"


def test_figure_entry_image_without_path_but_with_caption_keeps_caption_only():
    """image span 缺 image_path 但存在图注：返回图注条目且不写 image_path 键。"""
    blk = _img_block(None, caption="Figure 9: no crop")
    entry = me._figure_entry(blk, 2, [0.0, 0.0, 1.0, 1.0], 5)
    assert entry == {"page": 2, "bbox": [0.0, 0.0, 1.0, 1.0],
                     "caption": "Figure 9: no crop"}


# ---------- _block_latex ----------

def test_block_latex_prefers_latex_field_and_falls_back_to_interline_content():
    """同一 span 同时有 latex/content 时 latex 优先；仅 interline_equation 的 content 可兜底。"""
    blk = {"lines": [{"spans": [
        {"type": "text", "content": "plain"},
        {"type": "interline_equation", "content": "from_content",
         "latex": "from_latex"},
    ]}]}
    assert me._block_latex(blk) == "from_latex"
    blk2 = {"lines": [
        {"spans": [{"type": "text", "content": "x", "latex": ""}]},
        {"spans": [{"type": "interline_equation", "content": "$E=mc^2$"}]},
    ]}
    assert me._block_latex(blk2) == "$E=mc^2$"
    # latex 字段不限于 interline_equation 类型
    blk3 = {"lines": [{"spans": [{"type": "text", "latex": "\\alpha"}]}]}
    assert me._block_latex(blk3) == "\\alpha"


def test_block_latex_all_empty_returns_empty_string():
    """缺 lines/spans、仅有普通 text content、interline content 为空 → 返回空串。"""
    blocks = (
        {},
        {"lines": []},
        {"lines": [{"spans": []}]},
        {"lines": [{"spans": [{"type": "text", "content": "plain"}]}]},
        {"lines": [{"spans": [{"type": "interline_equation", "content": ""}]}]},
        {"lines": [{"spans": [{"type": "interline_equation", "content": ""},
                              {"type": "text", "latex": ""}]}]},
    )
    for blk in blocks:
        assert me._block_latex(blk) == ""


def test_block_latex_dollar_delimiters_stripped_in_middle_to_docir(tmp_path):
    """带 $ 定界符的公式在 middle_to_docir 中剥净；空 equation 块被跳过。"""
    pdf = _blank_pdf(tmp_path / "formula.pdf")
    middle = {"pdf_info": [{"page_idx": 0, "page_size": [595.0, 842.0],
                            "preproc_blocks": [
        {"type": "equation", "bbox": [100.0, 100.0, 300.0, 140.0], "lines": [
            {"spans": [{"type": "interline_equation",
                        "content": " $E=mc^2$ "}]}]},
        {"type": "equation", "bbox": [100.0, 160.0, 300.0, 200.0], "lines": [
            {"spans": [{"type": "interline_equation", "content": "ignored",
                        "latex": " $$ \\alpha $$ "}]}]},
        {"type": "equation", "bbox": [100.0, 220.0, 300.0, 260.0], "lines": [
            {"spans": [{"type": "interline_equation", "content": ""}]}]},
    ]}]}
    docir = me.middle_to_docir(middle, pdf)
    formulas = [b for b in docir["blocks"] if b["type"] == "formula"]
    assert [(b["text"], b["latex"]) for b in formulas] == [
        ("E=mc^2", "E=mc^2"), ("\\alpha", "\\alpha")]
    assert all("$" not in b["text"] for b in formulas)


def test_middle_to_docir_skips_dollar_only_and_whitespace_formula_blocks(tmp_path):
    """D3：content 为 $$ / 纯空白 / $ $ 的 equation 块不得产出空公式块；正常公式仍产块。"""
    pdf = _blank_pdf(tmp_path / "empty_formula.pdf")
    middle = {"pdf_info": [{"page_idx": 0, "page_size": [595.0, 842.0],
                            "preproc_blocks": [
        {"type": "equation", "bbox": [100.0, 100.0, 300.0, 140.0], "lines": [
            {"spans": [{"type": "interline_equation", "content": "$$"}]}]},
        {"type": "equation", "bbox": [100.0, 160.0, 300.0, 200.0], "lines": [
            {"spans": [{"type": "interline_equation", "content": "   "}]}]},
        {"type": "equation", "bbox": [100.0, 220.0, 300.0, 260.0], "lines": [
            {"spans": [{"type": "interline_equation", "content": "$ $"}]}]},
        {"type": "equation", "bbox": [100.0, 280.0, 300.0, 320.0], "lines": [
            {"spans": [{"type": "interline_equation", "content": "$E=mc^2$"}]}]},
    ]}]}
    docir = me.middle_to_docir(middle, pdf)
    formulas = [b for b in docir["blocks"] if b["type"] == "formula"]
    assert [(b["text"], b["latex"]) for b in formulas] == [("E=mc^2", "E=mc^2")]
    # 行内公式 span 的同类空值也不产出 $...$
    inline_empty = {"lines": [{"spans": [{"type": "inline_equation", "content": "$$"}]}]}
    inline_ok = {"lines": [{"spans": [{"type": "inline_equation", "content": "$x_1$"}]}]}
    assert me._block_text(inline_empty) == ""
    assert me._block_text(inline_ok) == "$x_1$"


# ---------- _kill ----------

class _FakeProc:
    """假 Popen：记录 terminate/kill/wait 调用，按 outcomes 序列返回或抛 TimeoutExpired。"""

    def __init__(self, outcomes: list):
        self.outcomes = list(outcomes)
        self.calls: list = []

    def terminate(self):
        self.calls.append("terminate")

    def kill(self):
        self.calls.append("kill")

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        outcome = self.outcomes.pop(0)
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(cmd="mineru", timeout=timeout)
        return outcome


def test_kill_terminates_and_waits_when_process_already_exits():
    """子进程收到 terminate 后正常退出：只 wait 一次，不 escalate 到 kill。"""
    proc = _FakeProc([0])
    me._kill(proc)
    assert proc.calls == ["terminate", ("wait", 2)]


def test_kill_escalates_to_kill_after_wait_timeout():
    """2s 内未退出：发起 kill 并再等 5s（超时后继续）→ 调用序列 terminate/wait2/kill/wait5。"""
    proc = _FakeProc(["timeout", 0])
    me._kill(proc)
    assert proc.calls == ["terminate", ("wait", 2), "kill", ("wait", 5)]


def test_kill_swallows_second_timeout_without_raising():
    """kill 后仍 wait 超时（杀不掉）也不抛异常，吞掉第二次 TimeoutExpired。"""
    proc = _FakeProc(["timeout", "timeout"])
    assert me._kill(proc) is None
    assert proc.calls == ["terminate", ("wait", 2), "kill", ("wait", 5)]
