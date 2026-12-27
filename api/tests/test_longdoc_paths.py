"""parsing/longdoc.py 定向补测：整书/批切页 MinerU、分块合并、裁图抢救、心跳与落盘原语。

官方 3.2b「541 页超长书」背后的长文档通道此前无单测（整书 MinerU / 分块合并 /
内存脉冲 / 原子落盘）。这里把 MinerU 引擎调用、VLM 救援、PyMuPDF 解析与时钟边界
全部打桩，不跑真解析；数据目录一律指向 tmp_path，不依赖 .env / 网络 / 系统临时目录。
"""
from __future__ import annotations

import json
import time
import types
from pathlib import Path

import fitz
import pytest

from app import config
from app.config import settings
from app.parsing import longdoc
from app.parsing._types import ParseCancelled
from tests.fixtures_pdf import make_long_pdf, make_paper_pdf

# ---------- 夹具与桩 ----------

def _isolate(monkeypatch, tmp_path):
    """把落盘目录钉到 tmp_path，并显式钉住 longdoc 读的两个 settings 字段。"""
    data = tmp_path / "data"
    docir_dir = data / "docir"
    docir_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(longdoc, "DOCIR_DIR", docir_dir)
    monkeypatch.setattr(config, "DOCIR_DIR", docir_dir)   # pipeline._figures_dir 运行期读 config
    monkeypatch.setattr(settings, "mineru_chunk_pages", 100)
    monkeypatch.setattr(settings, "mineru_timeout_s", 1800)
    return docir_dir, data


def _long_pdf(tmp_path, pages: int = 12):
    p = tmp_path / f"book_{pages}.pdf"
    make_long_pdf(p, pages=pages)
    return p


def _paper_pdf(tmp_path, title: str = "Longdoc Meta Title"):
    p = tmp_path / "mini.pdf"
    make_paper_pdf(p, title, body_facts=["A fact about long documents."],
                   refs=["Sample reference 2024."], arxiv_line="arXiv:2401.01234v2")
    return p


def _block(bid: str, page: int, text: str, type_: str = "paragraph", **extra) -> dict:
    return {"id": bid, "type": type_, "text": text, "latex": None, "page": page,
            "bbox": [0.1, 0.1, 0.9, 0.2], "section_path": "", **extra}


def _part(pages: list[int], *, bbox_transform: str | None = "none") -> dict:
    """一段 MinerU 产出的最小 DocIR 形状（blocks 按绝对页码给出）。"""
    meta = {"title": "Part", "page_count": len(pages)}
    if bbox_transform is not None:
        meta["bbox_transform"] = bbox_transform
    return {
        "paper_id": "x",
        "meta": meta,
        "toc": [],
        "blocks": [_block(f"x{i}", p, f"Body paragraph on page {p + 1}.") for i, p in enumerate(pages)],
        "tables": [{"id": "xt", "page": pages[0] if pages else 0, "bbox": [0.1, 0.1, 0.9, 0.2],
                    "markdown": "| a |\n|---|\n| 1 |"}],
        "figures": [{"id": "xf", "page": pages[0] if pages else 0, "caption": "Fig",
                     "bbox": [0.1, 0.1, 0.9, 0.2]}],
        "references": [{"index": 1, "raw": "[1] One"}, {"index": 2, "raw": "[2] Two"}],
    }


@pytest.fixture()
def mineru_available(monkeypatch):
    seen: list[bool] = []

    def available() -> bool:
        seen.append(True)
        return True

    monkeypatch.setattr(longdoc.mineru_engine, "available", available)
    return seen


def _progress_collector():
    calls: list[tuple[float, str]] = []

    def progress(frac: float, msg: str) -> None:
        calls.append((frac, msg))

    return calls, progress


# ---------- 路径选择：整书 vs 分块 ----------

def test_mineru_selection_whole_vs_chunked_share_docir_structure(monkeypatch, tmp_path,
                                                                 mineru_available):
    """批切关闭（mineru_chunk_pages=0）走整书单次调用；打开则按段切页，两路结构一致。"""
    _isolate(monkeypatch, tmp_path)
    pdf = _long_pdf(tmp_path, 12)

    seg_page_counts: list[int] = []

    def fake_parse(pdf_path, progress=None, page_offset=0, out_dir=None, timeout_s=None,
                   cancel_check=None):
        doc = fitz.open(pdf_path)
        seg_page_counts.append(doc.page_count)
        pages = list(range(page_offset, page_offset + doc.page_count))
        doc.close()
        return _part(pages, bbox_transform="yflip")

    calls: list[dict] = []

    def spy_parse(pdf_path, **kw):
        calls.append({"path": str(pdf_path), "page_offset": kw.get("page_offset", 0),
                      "out_dir": kw.get("out_dir"), "timeout_s": kw.get("timeout_s")})
        return fake_parse(pdf_path, **kw)

    monkeypatch.setattr(longdoc.mineru_engine, "parse", spy_parse)
    decision = {"engine": "mineru", "mode": "native"}

    # 整书路径
    monkeypatch.setattr(settings, "mineru_chunk_pages", 0)
    calls.clear()
    whole = longdoc.parse_long_pdf(pdf, {}, decision, lambda f, m: None)
    assert len(calls) == 1, "mineru_chunk_pages=0 只应调用一次整书解析"
    assert calls[0]["path"] == str(pdf) and calls[0].get("out_dir") is None
    assert calls[0]["page_offset"] == 0
    assert whole["meta"]["parse_engine"] == "mineru"
    assert whole["meta"]["bbox_transform"] == "yflip"

    # 分块路径（阈值 10 页 / 12 页 → 2 段）
    monkeypatch.setattr(settings, "mineru_chunk_pages", 10)
    calls.clear()
    seg_page_counts.clear()
    chunked = longdoc.parse_long_pdf(pdf, {}, decision, lambda f, m: None)
    assert [c["page_offset"] for c in calls] == [0, 10], "按 10 页阈值切两段并按页偏移解析"
    assert all(Path(c["path"]).name.startswith("seg_") for c in calls)
    assert [c["timeout_s"] for c in calls] == [300, 300], "段超时 = max(300, min(页数*12, 上限))"
    assert calls[0]["out_dir"] is not None and calls[0]["out_dir"].name == "out_000"
    assert calls[1]["out_dir"].name == "out_001"
    assert seg_page_counts == [10, 2], "段 PDF 页数必须与切页区间一致"
    assert chunked["meta"]["parse_engine"] == "mineru-chunked"
    assert chunked["meta"]["chunked"] == {"segments": 2, "mineru_ok": 2}
    assert not list((tmp_path / "data" / "parsing").glob("chunks_*")), "临时段目录必须清理"

    def shape(d: dict) -> list[tuple]:
        return [(b["type"], b["text"], b["page"], tuple(b["bbox"]))
                for b in d["blocks"]]

    assert shape(whole) == shape(chunked), "整书与分块两路的 DocIR 块结构必须一致"
    assert [b["id"] for b in chunked["blocks"]] == [f"b{i}" for i in range(1, 13)]
    assert [t["id"] for t in chunked["tables"]] == ["t1", "t2"]
    assert [f["id"] for f in chunked["figures"]] == ["f1", "f2"]
    assert [r["index"] for r in chunked["references"]] == [1, 2], "重复 index 的 refs 合并去重"
    assert whole["toc"] == chunked["toc"] and whole["toc"], "书签 toc 两路一致"


def test_merge_part_reassigns_ids_and_appends_by_page():
    """_merge_part：全局重排 id、按 index 去重 refs、blocks_by_page 增量归页。"""
    docir = {
        "blocks": [_block("b1", 0, "old")],
        "tables": [{"id": "t1", "page": 0}],
        "figures": [{"id": "f1", "page": 0}],
        "references": [{"index": 1, "raw": "[1] One"}],
    }
    blocks_by_page: dict[int, list[dict]] = {0: [docir["blocks"][0]]}
    part = {
        "blocks": [_block("x", 0, "new on p0", bbox=[0.2, 0.3, 0.8, 0.4]),
                   _block("y", 5, "new on p5")],
        "tables": [{"id": "xt", "page": 5}],
        "figures": [{"id": "xf", "page": 5}],
        "references": [{"index": 1, "raw": "[1] dup"}, {"index": 2, "raw": "[2] new"},
                       {"index": 3, "raw": "[3] new"}],
    }
    longdoc._merge_part(docir, part, blocks_by_page)
    assert [b["id"] for b in docir["blocks"]] == ["b1", "b2", "b3"]
    assert [b["text"] for b in docir["blocks"]] == ["old", "new on p0", "new on p5"]
    assert docir["blocks"][1]["bbox"] == [0.2, 0.3, 0.8, 0.4], "bbox 原样保留"
    assert [x["id"] for x in docir["tables"]] == ["t1", "t2"]
    assert [x["id"] for x in docir["figures"]] == ["f1", "f2"]
    assert [r["index"] for r in docir["references"]] == [1, 2, 3]
    assert docir["references"][0]["raw"] == "[1] One", "首次出现的 ref 保留旧条目"
    assert [x["text"] for x in blocks_by_page[0]] == ["old", "new on p0"]
    assert [x["text"] for x in blocks_by_page[5]] == ["new on p5"]
    # blocks_by_page=None：仅重排进主 DocIR，不建页索引
    longdoc._merge_part(docir, {"blocks": [_block("z", 9, "tail")], "tables": [],
                                "figures": [], "references": []}, None)
    assert docir["blocks"][-1]["id"] == "b4" and 9 not in blocks_by_page


# ---------- 裁图抢救 ----------

def test_rescue_chunk_figures_copies_tmp_crops_and_rewrites_paths(monkeypatch, tmp_path):
    """批切临时目录删除前：仅迁移 tmp_root 内的裁图（拷贝非移动），并清掉悬空 mineru_output。"""
    _, data = _isolate(monkeypatch, tmp_path)
    tmp_root = data / "parsing" / "chunks_book_1"
    tmp_root.mkdir(parents=True)
    src = tmp_root / "crop.jpg"
    src.write_bytes(b"img-bytes")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"keep")
    fig_dir = data / "figures"
    blocked_dest = fig_dir / "book_p4_f6.jpg"
    blocked_dest.mkdir(parents=True)   # 目标同名目录 → unlink/copy 失败

    docir = {
        "meta": {"title": "保留", "mineru_output": str(tmp_root / "out_000")},
        "figures": [
            {"id": "f1", "page": 2, "image_path": str(src)},
            {"id": "f2", "page": 2, "image_path": str(src)},          # 与 f1 共享源文件
            {"id": "f3", "page": 0, "image_path": str(outside)},      # 不在 tmp_root
            {"id": "f4", "page": 1, "image_path": ""},                # 无路径
            {"id": "f5", "page": 3, "image_path": str(tmp_root / "missing.png")},  # 不存在
            {"id": "f6", "page": 4, "image_path": str(src)},          # 迁移失败保留原路径
        ],
    }
    longdoc._rescue_chunk_figures(docir, tmp_root, "book")
    f1, f2, f3, f4, f5, f6 = docir["figures"]
    assert f1["image_path"] == str(fig_dir / "book_p2_f1.jpg")
    assert (fig_dir / "book_p2_f1.jpg").read_bytes() == b"img-bytes"
    assert f2["image_path"] == str(fig_dir / "book_p2_f2.jpg"), "共享裁图各自落一份"
    assert (fig_dir / "book_p2_f2.jpg").read_bytes() == b"img-bytes"
    assert src.exists(), "拷贝而非移动：源文件留给 rmtree 清理"
    assert f3["image_path"] == str(outside), "临时目录外的路径不许动"
    assert f4["image_path"] == ""
    assert f5["image_path"].endswith("missing.png"), "源文件不存在的条目不迁移"
    assert f6["image_path"] == str(src), "迁移失败保留原路径（诚实悬空），不阻断其余条目"
    assert "mineru_output" not in docir["meta"]
    assert docir["meta"]["title"] == "保留"

    # mineru_output 在临时目录外 → 保留
    docir2 = {"meta": {"mineru_output": str(outside)}, "figures": [{"id": "f1", "page": 0,
                                                                   "image_path": str(outside)}]}
    longdoc._rescue_chunk_figures(docir2, tmp_root, "book")
    assert docir2["meta"]["mineru_output"] == str(outside)


def test_rescue_chunk_figures_is_silent_when_nothing_to_rescue(monkeypatch, tmp_path):
    """无图 / 取图目录失败 / 全在临时目录外时静默返回，不抛错不改路径。"""
    _, data = _isolate(monkeypatch, tmp_path)
    tmp_root = data / "parsing" / "chunks_book_2"
    tmp_root.mkdir(parents=True)
    called: list[int] = []

    def boom():
        called.append(1)
        raise RuntimeError("figures dir unavailable")

    monkeypatch.setattr(longdoc.pipeline, "_figures_dir", boom)
    no_fig = {"meta": {"mineru_output": str(tmp_root / "out")}, "figures": []}
    longdoc._rescue_chunk_figures(no_fig, tmp_root, "book")
    assert called == [], "无图时直接返回，连图目录都不碰"
    assert "mineru_output" in no_fig["meta"]

    with_fig = {"meta": {}, "figures": [{"id": "f1", "page": 0, "image_path": "x.jpg"}]}
    longdoc._rescue_chunk_figures(with_fig, tmp_root, "book")
    assert with_fig["figures"][0]["image_path"] == "x.jpg", "图目录推导失败不阻断解析主链路"


# ---------- 整书 MinerU 与心跳 ----------

class _OneTickEvent:
    """第一次 wait 返回 False（触发一次心跳 tick），第二次返回 True（循环退出）。"""

    def __init__(self):
        self.waits = 0
        self.set_called = False

    def wait(self, timeout=None):
        self.waits += 1
        return self.waits >= 2

    def set(self):
        self.set_called = True


class _SyncThread:
    """同步 Thread 替身：start() 立即执行 target（心跳脉冲不依赖真实并发，也不外泄线程）。"""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self._target = target
        self._args = args or ()
        self._kwargs = kwargs or {}
        self.daemon = daemon
        self.name = name or "sync-pulse"
        self.started = False

    def start(self):
        self.started = True
        if self._target is not None:
            self._target(*self._args, **self._kwargs)

    def join(self, timeout=None):
        return None


def test_parse_whole_mineru_pulses_heartbeat_and_derives_toc(monkeypatch, tmp_path):
    """整书 MinerU：心跳线程按粗估时长上报有界进度、完成后停表；无书签时用标题块补 toc。"""
    docir_dir, _ = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "mineru_timeout_s", 500)
    pdf = _long_pdf(tmp_path, 12)
    calls, progress = _progress_collector()
    event = _OneTickEvent()
    monkeypatch.setattr(longdoc, "threading", types.SimpleNamespace(
        Event=lambda: event, Thread=_SyncThread))
    seen_timeout: dict = {}

    def fake_parse(pdf_path, progress=None, page_offset=0, out_dir=None, timeout_s=None,
                   cancel_check=None):
        assert progress is not None and progress(0.5, "engine progress") is None
        seen_timeout["value"] = timeout_s
        t0 = time.time()
        while not any("整本中" in m for _, m in calls):
            if time.time() - t0 > 3.0:
                raise AssertionError("心跳线程未上报进度")
            time.sleep(0.01)
        part = _part(list(range(12)), bbox_transform="yflip")
        part["blocks"].insert(0, _block("h", 0, "1 Introduction", type_="heading"))
        return part

    monkeypatch.setattr(longdoc.mineru_engine, "parse", fake_parse)
    doc = fitz.open(pdf)
    docir = {"paper_id": "p_whole", "meta": {"title": "stem", "authors": [], "arxiv_id": "",
                                             "pub_date": "", "venue": "", "page_count": 12,
                                             "file": pdf.name, "parse_engine": "mineru"},
             "toc": [], "blocks": [], "tables": [], "figures": [], "references": []}
    try:
        longdoc._parse_whole_mineru(doc, pdf, {"engine": "mineru", "mode": "native"}, progress,
                                    "p_whole", docir, [], None)
    finally:
        doc.close()

    heartbeats = [(f, m) for f, m in calls if "整本中" in m]
    assert len(heartbeats) == 1, "心跳 tick 只发一次（stop 事件置位后循环退出）"
    frac, msg = heartbeats[0]
    assert 0.08 <= frac <= 0.78, "心跳进度必须有界（0.08~0.78）"
    assert "已运行" in msg and "粗估" in msg
    assert calls[-1][0] == 0.8 and "MinerU 完成" in calls[-1][1]
    assert event.set_called, "解析结束必须置位 stop 事件，不得留下活线程"
    assert seen_timeout["value"] == 500, "整书超时 = max(mineru_timeout_s, min(n*12, 7200))"
    assert docir["meta"]["parse_engine"] == "mineru"
    assert docir["meta"]["bbox_transform"] == "yflip"
    assert [(t["level"], t["title"], t["page"]) for t in docir["toc"]] == [
        (1, "1 Introduction", 0)]
    assert docir["blocks"][0]["section_path"] == "1 Introduction", "backfill_sections 已回填章节"
    assert len(docir["blocks"]) == 13
    partial = docir_dir / "p_whole.json.partial"
    assert partial.exists() and json.loads(partial.read_text(encoding="utf-8"))["blocks"]


def test_parse_long_pdf_whole_mineru_error_discards_partial_and_keeps_formal(monkeypatch,
                                                                             tmp_path,
                                                                             mineru_available):
    """整书 MinerU 抛错（如超时）：异常透传、partial 丢弃、上次完整正式文件不动。"""
    docir_dir, _ = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "mineru_chunk_pages", 0)
    pdf = _long_pdf(tmp_path, 12)
    formal = docir_dir / "p_whole_err.json"
    formal.write_text(json.dumps({"old": True}), encoding="utf-8")
    event = _OneTickEvent()
    monkeypatch.setattr(longdoc, "threading", types.SimpleNamespace(
        Event=lambda: event, Thread=_SyncThread))
    calls, progress = _progress_collector()

    def boom(pdf_path, **kw):
        t0 = time.time()
        while not any("整本中" in m for _, m in calls):
            if time.time() - t0 > 3.0:
                raise AssertionError("心跳线程未上报进度")
            time.sleep(0.01)
        raise RuntimeError("MinerU 超时（>1800s）")

    monkeypatch.setattr(longdoc.mineru_engine, "parse", boom)
    with pytest.raises(RuntimeError, match="MinerU 超时"):
        longdoc.parse_long_pdf(pdf, {}, {"engine": "mineru", "mode": "native"}, progress,
                               paper_id="p_whole_err")
    assert event.set_called, "失败路径同样置位 stop 事件"
    assert json.loads(formal.read_text(encoding="utf-8")) == {"old": True}, "正式文件保持上次完整版"
    assert not (docir_dir / "p_whole_err.json.partial").exists(), "失败路径必须丢弃 partial"


# ---------- 分块 MinerU ----------

def test_chunked_mineru_falls_back_per_segment_and_records_honestly(monkeypatch, tmp_path,
                                                                    mineru_available):
    """单段 MinerU 失败只降级该段（PyMuPDF 兜底），meta 如实记 fallback_segments 与 mixed。"""
    _, data = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "mineru_chunk_pages", 10)
    pdf = _long_pdf(tmp_path, 12)
    calls, progress = _progress_collector()
    offsets: list[int] = []

    def fake_parse(seg_path, progress=None, page_offset=0, out_dir=None, timeout_s=None,
                   cancel_check=None):
        offsets.append(page_offset)
        if page_offset > 0:
            raise RuntimeError("MinerU 超时（>300s）")
        return _part(list(range(page_offset, page_offset + 10)))

    monkeypatch.setattr(longdoc.mineru_engine, "parse", fake_parse)
    docir = longdoc.parse_long_pdf(pdf, {}, {"engine": "mineru", "mode": "native"}, progress)
    assert offsets == [0, 10]
    assert docir["meta"]["fallback_segments"] == [
        {"start": 10, "end": 12, "reason": "mineru:RuntimeError"}]
    assert docir["meta"]["parse_engine"] == "mixed"
    assert docir["meta"]["chunked"] == {"segments": 2, "mineru_ok": 1}
    assert any("MinerU 失败（RuntimeError）→ PyMuPDF 兜底" in m for _, m in calls)
    batch_done = [m for _, m in calls if "MinerU 批切完成" in m]
    assert len(batch_done) == 1 and "1 段兜底" in batch_done[0]
    pages = {b["page"] for b in docir["blocks"]}
    assert {10, 11} <= pages, "兜底段必须产出 p10-p11 的真实文本块"
    assert not list((data / "parsing").glob("chunks_*"))


def test_chunked_mineru_all_segments_fallback_marks_pymupdf(monkeypatch, tmp_path,
                                                           mineru_available):
    """全部分段 MinerU 失败：全部走 PyMuPDF 兜底时 parse_engine 记 pymupdf，不冒充 mixed。"""
    _, data = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "mineru_chunk_pages", 10)
    pdf = _long_pdf(tmp_path, 12)
    _calls, progress = _progress_collector()
    fallback_pages: list[int] = []

    def fake_parse(seg_path, progress=None, page_offset=0, out_dir=None, timeout_s=None,
                   cancel_check=None):
        raise RuntimeError("MinerU 不可用")

    orig_parse_pdf = longdoc.pipeline.parse_pdf

    def spy_parse_pdf(pdf_path, progress=None, pages=None, cancel_check=None):
        fallback_pages.append(pages[0])
        return orig_parse_pdf(pdf_path, progress=progress, pages=pages,
                              cancel_check=cancel_check)

    monkeypatch.setattr(longdoc.mineru_engine, "parse", fake_parse)
    monkeypatch.setattr(longdoc.pipeline, "parse_pdf", spy_parse_pdf)
    docir = longdoc.parse_long_pdf(pdf, {}, {"engine": "mineru", "mode": "native"}, progress)
    assert fallback_pages == [0, 10], "每段都降级到 PyMuPDF"
    assert docir["meta"]["chunked"] == {"segments": 2, "mineru_ok": 0}
    assert docir["meta"]["fallback_segments"] == [
        {"start": 0, "end": 10, "reason": "mineru:RuntimeError"},
        {"start": 10, "end": 12, "reason": "mineru:RuntimeError"}]
    assert docir["meta"]["parse_engine"] == "pymupdf", "零 MinerU 产出不得记 mixed"
    assert docir["blocks"], "兜底路径仍须产出正文"
    assert not list((data / "parsing").glob("chunks_*"))


def test_chunked_mineru_cancelled_at_segment_boundary_discards_partial(monkeypatch, tmp_path,
                                                                       mineru_available):
    """段间取消：抛 ParseCancelled、partial 丢弃、正式文件保持上次完整版。"""
    docir_dir, data = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "mineru_chunk_pages", 10)
    pdf = _long_pdf(tmp_path, 12)
    formal = docir_dir / "p_chunk_cancel.json"
    formal.write_text(json.dumps({"old": True}), encoding="utf-8")
    calls_seen: list[int] = []

    def fake_parse(seg_path, **kw):
        calls_seen.append(kw["page_offset"])
        return _part(list(range(kw["page_offset"], kw["page_offset"] + 10)))

    monkeypatch.setattr(longdoc.mineru_engine, "parse", fake_parse)
    checks = {"n": 0}

    def cancel_check() -> bool:
        checks["n"] += 1
        return checks["n"] > 1   # 段 0 边界放行，段 1 边界取消

    with pytest.raises(ParseCancelled, match="批切页解析已取消"):
        longdoc.parse_long_pdf(pdf, {}, {"engine": "mineru", "mode": "native"},
                               lambda f, m: None, paper_id="p_chunk_cancel",
                               cancel_check=cancel_check)
    assert calls_seen == [0], "取消后不得再启动后续段"
    assert json.loads(formal.read_text(encoding="utf-8")) == {"old": True}
    assert not (docir_dir / "p_chunk_cancel.json.partial").exists()
    assert not list((data / "parsing").glob("chunks_*")), "取消路径同样清理临时段目录"


def test_chunked_mineru_toc_derived_from_heading_blocks_without_bookmarks(monkeypatch, tmp_path,
                                                                          mineru_available):
    """无书签 PDF：分块路径最终用 heading 块补 toc，并写 partial 侧车。"""
    docir_dir, _ = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "mineru_chunk_pages", 10)
    pdf = _paper_pdf(tmp_path)
    assert fitz.open(pdf).get_toc() == []

    def fake_parse(seg_path, progress=None, page_offset=0, out_dir=None, timeout_s=None,
                   cancel_check=None):
        part = _part([0, 1, 2], bbox_transform=None)
        part["blocks"] = [
            _block("h1", 0, "1 Introduction", type_="heading"),
            _block("p1", 0, "intro body"),
            _block("h2", 1, "2 Method", type_="heading"),
            _block("p2", 1, "method body"),
        ]
        return part

    monkeypatch.setattr(longdoc.mineru_engine, "parse", fake_parse)
    docir = longdoc.parse_long_pdf(pdf, {}, {"engine": "mineru", "mode": "native"},
                                   lambda f, m: None, paper_id="p_notoc")
    assert [(t["level"], t["title"], t["page"]) for t in docir["toc"]] == [
        (1, "1 Introduction", 0), (1, "2 Method", 1)]
    assert docir["meta"]["bbox_transform"] == "none", "part 无标定字段时回落 none"
    partial = docir_dir / "p_notoc.json.partial"
    assert not partial.exists(), "parse_long_pdf 成功后只留正式文件"
    formal = json.loads((docir_dir / "p_notoc.json").read_text(encoding="utf-8"))
    assert formal["toc"] == docir["toc"]


def test_chunked_mineru_cancel_inside_segment_is_not_fallback(monkeypatch, tmp_path,
                                                               mineru_available):
    """MinerU 段内取消（ParseCancelled）必须透传，不得被当成引擎失败走 PyMuPDF 兜底。"""
    _, data = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "mineru_chunk_pages", 10)
    pdf = _long_pdf(tmp_path, 12)
    fallback_called: list[int] = []

    def parse_raises(seg_path, **kw):
        raise ParseCancelled("MinerU 解析已取消（seg_000.pdf）")

    def parse_pdf(*a, **k):
        fallback_called.append(1)
        raise AssertionError("取消不得走 PyMuPDF 兜底")

    monkeypatch.setattr(longdoc.mineru_engine, "parse", parse_raises)
    monkeypatch.setattr(longdoc.pipeline, "parse_pdf", parse_pdf)
    with pytest.raises(ParseCancelled, match="MinerU 解析已取消"):
        longdoc.parse_long_pdf(pdf, {}, {"engine": "mineru", "mode": "native"},
                               lambda f, m: None)
    assert fallback_called == []
    assert not list((data / "parsing").glob("chunks_*"))


# ---------- PyMuPDF 批路径 / 引擎不可用 ----------

def test_parse_long_pdf_mineru_unavailable_falls_back_to_batched_pymupdf(monkeypatch, tmp_path):
    """路由选 MinerU 但引擎不可用 → 走 PyMuPDF 批解析（真实 parse_pdf），元数据首页启发式生效。"""
    docir_dir, _ = _isolate(monkeypatch, tmp_path)
    pdf = _paper_pdf(tmp_path, "Outline First Paper")
    monkeypatch.setattr(longdoc.mineru_engine, "available", lambda: False)
    mineru_calls: list[int] = []
    monkeypatch.setattr(longdoc.mineru_engine, "parse",
                        lambda *a, **k: mineru_calls.append(1) or _part([0]))
    orig_parse_pdf = longdoc.pipeline.parse_pdf
    seen_pages: list[tuple | None] = []

    def spy_parse_pdf(pdf_path, progress=None, pages=None, cancel_check=None):
        seen_pages.append(pages)
        return orig_parse_pdf(pdf_path, progress=progress, pages=pages,
                              cancel_check=cancel_check)

    monkeypatch.setattr(longdoc.pipeline, "parse_pdf", spy_parse_pdf)
    calls, progress = _progress_collector()
    docir = longdoc.parse_long_pdf(pdf, {}, {"engine": "mineru", "mode": "native"}, progress,
                                   paper_id="p_unavail")
    assert mineru_calls == [], "引擎不可用时不得调用 mineru_engine.parse"
    assert seen_pages == [(0, 3)], "3 页 = 1 个 50 页批"
    assert docir["meta"]["title"] == "Outline First Paper"
    assert docir["meta"]["arxiv_id"] == "2401.01234"
    assert docir["meta"]["page_count"] == 3
    assert docir["blocks"] and all(b["page"] in (0, 1, 2) for b in docir["blocks"])
    assert any("大纲已出" in m for _, m in calls)
    assert calls[-1][0] == 0.85
    formal = json.loads((docir_dir / "p_unavail.json").read_text(encoding="utf-8"))
    assert formal["meta"]["title"] == "Outline First Paper"
    assert not (docir_dir / "p_unavail.json.partial").exists()


def test_batched_pymupdf_multi_batch_progress_and_cancel(monkeypatch, tmp_path):
    """PyMuPDF 逐批（BATCH_PAGES 打桩成 2）：批进度逐批上报；批边界取消抛 ParseCancelled。"""
    docir_dir, _ = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(longdoc, "BATCH_PAGES", 2)
    pdf = _paper_pdf(tmp_path)
    calls, progress = _progress_collector()

    docir = longdoc.parse_long_pdf(pdf, {}, {"engine": "pymupdf", "mode": "native"}, progress)
    assert len(docir["blocks"]) > 0
    assert any("批次 1/2" in m for _, m in calls) and any("批次 2/2" in m for _, m in calls)
    assert {b["page"] for b in docir["blocks"]} == {0, 1, 2}

    # 批边界取消：第 2 批开始前取消 → 半成品丢弃、正式旧文件保留
    formal = docir_dir / "p_batch_cancel.json"
    formal.write_text(json.dumps({"old": True}), encoding="utf-8")

    def fake_parse_pdf(pdf_path, progress=None, pages=None, cancel_check=None):
        return {"paper_id": "x", "meta": {"title": "P", "page_count": 3}, "toc": [],
                "blocks": [_block(f"b{pages[0]}", pages[0], f"batch at {pages[0]}")],
                "tables": [], "figures": [], "references": []}

    monkeypatch.setattr(longdoc.pipeline, "parse_pdf", fake_parse_pdf)
    checks = {"n": 0}

    def cancel_check() -> bool:
        checks["n"] += 1
        return checks["n"] > 1

    with pytest.raises(ParseCancelled, match="批解析已取消"):
        longdoc.parse_long_pdf(pdf, {}, {"engine": "pymupdf", "mode": "native"},
                               lambda f, m: None, paper_id="p_batch_cancel",
                               cancel_check=cancel_check)
    assert checks["n"] == 2, "第 1 批边界放行，第 2 批边界取消"
    assert json.loads(formal.read_text(encoding="utf-8")) == {"old": True}
    assert not (docir_dir / "p_batch_cancel.json.partial").exists()


# ---------- 大纲先出 / 灰区救援 / 空产出 ----------

def test_parse_long_pdf_outline_partial_written_before_body_and_empty_output_marked(
        monkeypatch, tmp_path):
    """有书签+paper_id 先写 partial 大纲侧车；0 文本产出诚实标 parse_empty 并写进完成消息。"""
    docir_dir, _ = _isolate(monkeypatch, tmp_path)
    pdf = _long_pdf(tmp_path, 2)
    observed: dict = {}

    def fake_parse_pdf(pdf_path, progress=None, pages=None, cancel_check=None):
        partial = docir_dir / "p_toc_first.json.partial"
        observed["exists"] = partial.exists()
        if partial.exists():
            observed["toc"] = json.loads(partial.read_text(encoding="utf-8"))["toc"]
        return {"paper_id": "x", "meta": {"title": "Empty"}, "toc": [], "blocks": [],
                "tables": [], "figures": [], "references": []}

    monkeypatch.setattr(longdoc.pipeline, "parse_pdf", fake_parse_pdf)
    calls, progress = _progress_collector()
    docir = longdoc.parse_long_pdf(pdf, {}, {"engine": "pymupdf", "mode": "native"}, progress,
                                   paper_id="p_toc_first")
    assert observed["exists"] and observed["toc"], "正文解析前必须已落大纲 partial 侧车"
    assert observed["toc"][0]["title"].startswith("Chapter 1")
    assert docir["meta"]["parse_empty"] is True
    assert "parse_empty：无文本产出" in calls[-1][1]
    assert docir["toc"], "书签 toc 保留"
    formal = json.loads((docir_dir / "p_toc_first.json").read_text(encoding="utf-8"))
    assert formal["meta"]["parse_empty"] is True
    assert not (docir_dir / "p_toc_first.json.partial").exists()


def test_parse_long_pdf_gray_mode_vlm_rescue_marks_mixed(monkeypatch, tmp_path):
    """灰区模式且 VLM 可用：调用 rescue_blank_pages；有救援页 → parse_engine=mixed，无则保持。"""
    _isolate(monkeypatch, tmp_path)
    pdf = _paper_pdf(tmp_path)

    def fake_parse_pdf(pdf_path, progress=None, pages=None, cancel_check=None):
        return {"paper_id": "x", "meta": {"title": "Gray", "page_count": 3}, "toc": [],
                "blocks": [_block("b1", 0, "gray page text")], "tables": [], "figures": [],
                "references": []}

    monkeypatch.setattr(longdoc.pipeline, "parse_pdf", fake_parse_pdf)
    monkeypatch.setattr(longdoc.vlm_engine, "available", lambda: True)
    rescue_calls: list[dict] = []

    def rescue(pdf_path, docir, progress, cancel_check=None):
        rescue_calls.append({"pdf_path": pdf_path, "cancel_check": cancel_check})
        if len(rescue_calls) == 1:
            docir["meta"]["rescued_pages"] = [1]
        return docir

    monkeypatch.setattr(longdoc.vlm_engine, "rescue_blank_pages", rescue)
    first = longdoc.parse_long_pdf(pdf, {}, {"engine": "pymupdf", "mode": "gray"},
                                   lambda f, m: None, cancel_check=lambda: False)
    assert first["meta"]["parse_engine"] == "mixed"
    assert len(rescue_calls) == 1 and rescue_calls[0]["cancel_check"] is not None
    second = longdoc.parse_long_pdf(pdf, {}, {"engine": "pymupdf", "mode": "gray"},
                                    lambda f, m: None)
    assert second["meta"]["parse_engine"] == "pymupdf", "无救援页不得冒充 mixed"
    # 非灰区 / VLM 不可用不调用救援
    monkeypatch.setattr(longdoc.vlm_engine, "available", lambda: False)
    longdoc.parse_long_pdf(pdf, {}, {"engine": "pymupdf", "mode": "gray"}, lambda f, m: None)
    longdoc.parse_long_pdf(pdf, {}, {"engine": "pymupdf", "mode": "native"}, lambda f, m: None)
    assert len(rescue_calls) == 2


# ---------- 落盘原语 ----------

def test_write_is_atomic_overwrites_and_cleans_tmp_on_failure(monkeypatch, tmp_path):
    """_write 临时文件 + os.replace 原子替换；replace 失败清 .tmp 且正式文件不被半截覆盖。"""
    docir_dir, _ = _isolate(monkeypatch, tmp_path)
    docir = {"paper_id": "p_w", "meta": {"title": "中文标题"}, "blocks": [{"id": "b1"}]}
    longdoc._write("p_w", docir)
    path = docir_dir / "p_w.json"
    assert json.loads(path.read_text(encoding="utf-8")) == docir
    assert not (docir_dir / ".p_w.json.tmp").exists(), "成功后不得残留临时文件"

    updated = {**docir, "meta": {"title": "覆盖后的标题"}}
    longdoc._write("p_w", updated)
    assert json.loads(path.read_text(encoding="utf-8"))["meta"]["title"] == "覆盖后的标题"

    old_raw = path.read_text(encoding="utf-8")

    def fail_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(longdoc.os, "replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        longdoc._write("p_w", {**docir, "meta": {"title": "半成品"}})
    assert path.read_text(encoding="utf-8") == old_raw, "原子替换失败时正式文件保持旧内容"
    assert not (docir_dir / ".p_w.json.tmp").exists()


def test_write_partial_and_discard_partial(monkeypatch, tmp_path):
    """partial 侧车独立落盘；discard 幂等删文件且吞掉 OSError。"""
    docir_dir, _ = _isolate(monkeypatch, tmp_path)
    docir = {"paper_id": "p_side", "meta": {"title": "进行中"}, "blocks": []}
    longdoc._write_partial("p_side", docir)
    partial = docir_dir / "p_side.json.partial"
    assert json.loads(partial.read_text(encoding="utf-8")) == docir
    assert not (docir_dir / "p_side.json").exists(), "partial 绝不写正式文件"
    longdoc._discard_partial("p_side")
    assert not partial.exists()
    longdoc._discard_partial("p_side")   # 不存在时幂等

    bad = docir_dir / "p_bad.json.partial"
    bad.mkdir()
    longdoc._discard_partial("p_bad")   # 删除失败（目录）也不抛
    assert bad.exists()
