"""扫描件 VLM 引擎：Qwen-VL 整页结构化 → DocIR（方案 docs/01 §4.2 扫描件通道）。

- parse_scanned：扫描件路由引擎。有文本层的页走 PyMuPDF 同口径解析（复用
  pipeline.parse_pdf 逐页抽取，不调 VLM 省调用），无文本层的页逐页 VLM，按页序并入
- rescue_blank_pages：灰区文档的空白页逐页救援（评分表口径"只对失败页调用"；
  上限 _MAX_RESCUE_PAGES 页防账单失控，截断如实记 meta.rescue_capped）
- 诚实标注：VLM 页块 bbox 为全页占位（无版面坐标），meta.scanned_pages /
  text_layer_pages / vlm_failed_pages 留痕，前端显示"扫描件 · 识别结果可能不准"
  徽章；调用失败该页退回空层不冒充。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF

from ..llm import vision
from ._types import CancelCheck, ParseCancelled, ProgressCb
from .pipeline import (
    _mark_appendix,
    _parse_references,
    backfill_sections,
    parse_pdf,
)
from .tables import parse_md_table

PAGE_PROMPT = (
    "识别这张学术文档页面图，输出 Markdown（禁止编造页面中不存在的内容）：\n"
    "1. 标题行用 #/##/### 标注层级；\n"
    "2. 数学公式用 LaTeX：独立公式块用 $$...$$ 单独成行，行内公式用 $...$；\n"
    "3. 表格用 GFM 管道表格输出；图片只写一行图注：`[图] 图注文字`；\n"
    "4. 正文段落逐字保持原文，不要总结、不要翻译、不要添加页眉页脚水印；\n"
    "5. 每个标题/段落/公式块的第一行行首输出版面框标记 <<bbox:x0,y0,x1,y1>>，"
    "四个 0-1000 整数（页面归一化坐标，左上为原点）；推不出时省略该标记，禁止编造坐标。\n"
    "只输出 Markdown 本身，不要解释。"
)
PROMPT_VERSION = "v2-grounding"   # v1：无坐标；v2：块级 bbox 标记（尽力而为，解析侧诚实回退）

_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_FORMULA_LINE = re.compile(r"^\$\$(.+?)\$\$\s*$")
_FIG_CAPTION = re.compile(r"^\[图\]\s*(.+)$")
_BBOX_TAG = re.compile(r"^<<bbox:(\d{1,4}),(\d{1,4}),(\d{1,4}),(\d{1,4})>>\s*")
_RENDER_DPI = 150
_RENDER_MAX_PX = 2200    # 渲染位图最长边像素上限（巨型 MediaBox 防数百 MB 内存分配）
_MAX_RESCUE_PAGES = 30   # 灰区救援单次调用页数上限（防整本空白页 × VLM 账单失控）


def _parse_bbox_prefix(line: str) -> tuple[str, list[float] | None]:
    """块首行 `<<bbox:x0,y0,x1,y1>>` 标记 → (清理后文本, 归一化 bbox 或 None)。
    数值 clamp 到 0-1；x1<=x0 / y1<=y0 等非法形状回退 None（诚实占位）。"""
    m = _BBOX_TAG.match(line.strip())
    if not m:
        return line, None
    clean = _BBOX_TAG.sub("", line.strip(), count=1)
    try:
        x0, y0, x1, y1 = (max(0, min(1000, int(g))) / 1000 for g in m.groups())
    except ValueError:
        return clean, None
    if x1 <= x0 or y1 <= y0:
        return clean, None
    return clean, [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def available() -> bool:
    return vision.available()


def render_page_png(doc: fitz.Document, pageno: int) -> bytes:
    """页 → PNG 字节。DPI 目标 _RENDER_DPI；最长边超 _RENDER_MAX_PX 时按页面实际
    矩形收缩缩放矩阵 clamp（巨型 MediaBox 按裸 DPI 渲染会产生数百 MB 位图）。
    未触线的普通页走原 dpi 路径，渲染结果与历史逐字节一致。"""
    page = doc[pageno]
    longest = max(abs(page.rect.width), abs(page.rect.height)) * _RENDER_DPI / 72.0
    if longest > _RENDER_MAX_PX:
        scale = _RENDER_DPI / 72.0 * (_RENDER_MAX_PX / longest)
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
    else:
        pix = page.get_pixmap(dpi=_RENDER_DPI)
    return pix.tobytes("png")


def markdown_to_docir(md: str, pageno: int, *, bid_start: int = 0,
                      t_start: int = 0, f_start: int = 0) -> dict:
    """VLM 输出的整页 Markdown → 该页 DocIR 片段 {blocks, tables, figures}。

    公式块：$$...$$ → type=formula（text=latex 源码，供 RAG 与 KaTeX 渲染）。
    bbox：PROMPT v2 要求块首行 <<bbox:x0,y0,x1,y1>>（0-1000 归一化）——解析成功即用
    实值；缺失/非法 → 全页占位 [0,0,1,1] + bbox_estimated=True（诚实降级，页级高亮仍可用）。
    """
    blocks: list[dict] = []
    tables: list[dict] = []
    figures: list[dict] = []
    bid, tid, fid = bid_start, t_start, f_start
    lines = (md or "").splitlines()
    i = 0
    para: list[str] = []
    para_bbox: list[float] | None = None

    def flush_para() -> None:
        nonlocal bid, para, para_bbox
        text = "\n".join(para).strip()
        bbox = para_bbox
        para, para_bbox = [], None
        if not text:
            return
        bid += 1
        entry = {"id": f"b{bid}", "type": "paragraph", "text": text,
                 "latex": None, "page": pageno,
                 "bbox": bbox or [0.0, 0.0, 1.0, 1.0], "section_path": ""}
        if bbox is None:
            entry["bbox_estimated"] = True
        blocks.append(entry)

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        first_clean, first_bbox = _parse_bbox_prefix(stripped)
        # GFM 表格：| 开头，或 <<bbox>> 前缀后跟 |（表块首行定位标记，v2-grounding）
        if stripped.startswith("|") or (first_bbox is not None
                                        and first_clean.strip().startswith("|")):
            flush_para()
            tbl: list[str] = [first_clean if first_bbox is not None else stripped]
            i += 1
            while i < len(lines) and lines[i].strip().startswith("|"):
                tbl.append(lines[i].strip())
                i += 1
            # 表块 bbox：仅来自首行前缀且剥离后仍是表头行；缺失 → 整页占位+诚实标记
            tbl_bbox = first_bbox
            md_tbl = "\n".join(tbl)
            headers, rows = parse_md_table(md_tbl)
            tid += 1
            t_entry = {"id": f"t{tid}", "page": pageno,
                       "bbox": tbl_bbox or [0.0, 0.0, 1.0, 1.0],
                       "markdown": md_tbl,
                       **({"headers": headers, "rows": rows} if headers else {})}
            if tbl_bbox is None:
                t_entry["bbox_estimated"] = True
            tables.append(t_entry)
            continue
        clean, bbox = first_clean, first_bbox
        fm = _HEADING.match(clean)
        if fm:
            flush_para()
            bid += 1
            entry = {"id": f"b{bid}", "type": "heading",
                     "text": fm.group(2).strip(), "latex": None, "page": pageno,
                     "bbox": bbox or [0.0, 0.0, 1.0, 1.0], "section_path": "",
                     "level": min(len(fm.group(1)), 3)}
            if bbox is None:
                entry["bbox_estimated"] = True
            blocks.append(entry)
            i += 1
            continue
        fe = _FORMULA_LINE.match(clean.strip())
        if fe:
            flush_para()
            bid += 1
            latex = fe.group(1).strip()
            entry = {"id": f"b{bid}", "type": "formula", "text": latex,
                     "latex": latex, "page": pageno,
                     "bbox": bbox or [0.0, 0.0, 1.0, 1.0], "section_path": ""}
            if bbox is None:
                entry["bbox_estimated"] = True
            blocks.append(entry)
            i += 1
            continue
        fc = _FIG_CAPTION.match(clean.strip())
        if fc:
            flush_para()
            fid += 1
            f_entry = {"id": f"f{fid}", "page": pageno,
                       "caption": fc.group(1)[:200],
                       "bbox": bbox or [0.0, 0.0, 1.0, 1.0]}
            if bbox is None:
                f_entry["bbox_estimated"] = True
            figures.append(f_entry)
            i += 1
            continue
        if clean.strip():
            if not para and bbox is not None:   # bbox 标记只在块首行生效
                para_bbox = bbox
            para.append(clean.rstrip())
        else:
            flush_para()
        i += 1
    flush_para()
    return {"page": pageno, "blocks": blocks, "tables": tables, "figures": figures}


def bbox_stats(items: list[dict]) -> dict:
    """条目 bbox 定位统计（grounded=有版面坐标 / estimated=整页占位诚实降级）。"""
    est = sum(1 for x in items if x.get("bbox_estimated"))
    return {"grounded": len(items) - est, "estimated": est}


def _assemble(docir: dict, parts: list[dict], pdf_path: Path, page_count: int) -> dict:
    """页面片段 → 完整 DocIR（id 重排、toc/sections 回填、references 解析、meta）。"""
    blocks: list[dict] = []
    tables: list[dict] = []
    figures: list[dict] = []
    for part in sorted(parts, key=lambda p: p["page"]):
        for b in part["blocks"]:
            b["id"] = f"b{len(blocks) + 1}"
            blocks.append(b)
        for t in part["tables"]:
            t["id"] = f"t{len(tables) + 1}"
            tables.append(t)
        for f in part["figures"]:
            f["id"] = f"f{len(figures) + 1}"
            figures.append(f)

    toc: list[dict] = []
    seen: set[str] = set()
    for b in blocks:
        if b["type"] == "heading" and b["text"] not in seen:
            seen.add(b["text"])
            toc.append({"level": b.get("level", 2), "title": b["text"], "page": b["page"]})

    blocks_by_page: dict[int, list[dict]] = {}
    for b in blocks:
        blocks_by_page.setdefault(b["page"], []).append(b)
    backfill_sections(blocks, toc, blocks_by_page)

    # References：_find_refs_start 定位（防标题与首条目粘连的形态）→ _ref_block_texts
    # （Appendix 边界截断 + 空行拼接：author-year 风格块边界=条目边界）
    from .pipeline import _find_refs_start, _ref_block_texts
    ri = _find_refs_start(blocks)
    ref_parts: list[str] = _ref_block_texts(blocks, ri) if ri >= 0 else []

    title = next((t["title"] for t in toc if t["level"] == 1), "") \
        or next((b["text"] for b in blocks if b["type"] == "heading"), "") or pdf_path.stem
    docir.update({
        "paper_id": pdf_path.stem,
        "meta": {"title": title, "authors": [], "arxiv_id": "", "pub_date": "",
                 "venue": "", "page_count": page_count, "file": pdf_path.name},
        "toc": toc,
        "blocks": blocks,
        "tables": tables,
        "figures": figures,
        "references": _parse_references("\n\n".join(ref_parts)) if ref_parts else [],
    })
    _mark_appendix(toc, docir["meta"], blocks=blocks)
    # bbox 定位统计：文本块（段落/标题/公式）与表格/图分别计数——扫描件证据口径
    docir["meta"]["vlm_bbox_stats"] = {
        "text": bbox_stats([b for b in blocks
                            if b.get("type") in ("paragraph", "heading", "formula")]),
        "table": bbox_stats(tables),
        "figure": bbox_stats(figures),
    }
    return docir


def _text_page_runs(pages: list[int]) -> list[tuple[int, int]]:
    """升序页号列表 → 连续段 (首页, 末页) 闭区间（每段一次 PyMuPDF 解析调用）。"""
    runs: list[tuple[int, int]] = []
    for p in pages:
        if runs and p == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], p)
        else:
            runs.append((p, p))
    return runs


def parse_scanned(pdf_path: str | Path, progress: ProgressCb | None = None,
                  cancel_check: CancelCheck | None = None) -> dict:
    """扫描件路由引擎：有文本层的页走 PyMuPDF 同口径解析（不调 VLM，省调用），
    无文本层的页逐页 VLM，全部按页序并入同一 DocIR。

    此前有文本层的页被整体跳过：OCR 文本层扫描件解析成 0 块、混合文档文本页
    整页丢失。现复用 pipeline.parse_pdf 的逐页抽取（阅读顺序/表格/裁图与
    PyMuPDF 通道逐块同口径），meta 如实区分三类页：
    text_layer_pages（PyMuPDF 解析）/ scanned_pages（VLM 识别）/
    vlm_failed_pages（VLM 调用无产出，诚实留痕不冒充）。
    """
    pdf_path = Path(pdf_path)
    doc = fitz.open(pdf_path)
    n = doc.page_count
    char_counts = [len(p.get_text("text").strip()) for p in doc]
    doc.close()
    text_layer_pages = [i for i, c in enumerate(char_counts) if c >= 50]
    scanned_pages = [i for i, c in enumerate(char_counts) if c < 50]

    parts: list[dict] = []
    vlm_pages: list[int] = []
    vlm_failed_pages: list[int] = []
    # 有文本层的页：连续段一次 pipeline.parse_pdf（块形态/类型归一/裁图与主通道一致）
    for a, b in _text_page_runs(text_layer_pages):
        if cancel_check is not None and cancel_check():
            raise ParseCancelled(f"扫描件解析已取消（第 {a} 页边界）")
        part = parse_pdf(pdf_path, pages=(a, b + 1), cancel_check=cancel_check)
        parts.append({"page": a, "blocks": part["blocks"], "tables": part["tables"],
                      "figures": part["figures"]})
    doc = fitz.open(pdf_path)
    done = 0
    try:
        for pageno in scanned_pages:
            if cancel_check is not None and cancel_check():
                raise ParseCancelled(f"VLM 逐页识别已取消（第 {pageno} 页边界）")
            md = vision.vlm_chat(PAGE_PROMPT, [render_page_png(doc, pageno)],
                                 module="vlm_parse", audit_prompt=f"scanned p{pageno + 1}"
                                 f" prompt={PROMPT_VERSION}", max_tokens=3600)
            part = markdown_to_docir(md, pageno) if md else \
                {"blocks": [], "tables": [], "figures": [], "page": pageno}
            parts.append(part)
            if part["blocks"] or part["tables"] or part["figures"]:
                vlm_pages.append(pageno)
            else:
                vlm_failed_pages.append(pageno)
            done += 1
            if progress:
                progress(0.05 + 0.75 * done / max(len(scanned_pages), 1),
                         f"VLM 识别第 {pageno + 1}/{n} 页")
    finally:
        doc.close()
    docir: dict[str, Any] = {}
    _assemble(docir, parts, pdf_path, n)   # 按页序合并 + id 重排 + 章节/文献回填
    docir["meta"]["text_layer_pages"] = text_layer_pages
    docir["meta"]["scanned_pages"] = scanned_pages
    docir["meta"]["vlm_pages"] = vlm_pages
    docir["meta"]["vlm_failed_pages"] = vlm_failed_pages
    docir["meta"]["vlm_prompt"] = PROMPT_VERSION
    docir["meta"]["vlm_bbox_mode"] = "grounding" if any(
        not b.get("bbox_estimated") for b in docir.get("blocks", [])) else "placeholder"
    if not docir.get("blocks") and not docir.get("tables"):
        docir["meta"]["parse_empty"] = True   # 全部页无产出：诚实标注，功能上无产出
    return docir


def rescue_blank_pages(pdf_path: str | Path, docir: dict,
                       progress: ProgressCb | None = None,
                       cancel_check: CancelCheck | None = None) -> dict:
    """灰区文档救援：对 PyMuPDF 解析后仍近乎空白的页逐页 VLM，块并入 DocIR。

    上限 _MAX_RESCUE_PAGES 页：超出部分不调 VLM（账单防线），截断如实记
    meta.rescue_capped=True + rescue_skipped_pages（页号列表）。
    救援块按页序并入（此前甩在末尾）、id 全局重排（此前从 b1 重排与正文撞号）、
    与正文一起重跑章节回填（此前救援块无 section_path）。
    """
    pdf_path = Path(pdf_path)
    doc = fitz.open(pdf_path)
    try:
        char_counts = [len(p.get_text("text").strip()) for p in doc]
    finally:
        doc.close()
    have = {b["page"] for b in docir.get("blocks", [])}
    blank = [p for p, c in enumerate(char_counts) if c < 50 and p not in have
             and p < docir["meta"]["page_count"]]
    if not blank:
        return docir
    if len(blank) > _MAX_RESCUE_PAGES:
        docir["meta"]["rescue_capped"] = True
        docir["meta"]["rescue_skipped_pages"] = blank[_MAX_RESCUE_PAGES:]
        blank = blank[:_MAX_RESCUE_PAGES]

    rescued: list[dict] = []
    for i, pageno in enumerate(blank):
        if cancel_check is not None and cancel_check():
            raise ParseCancelled(f"VLM 逐页救援已取消（第 {pageno} 页边界）")
        d = fitz.open(pdf_path)
        try:
            png = render_page_png(d, pageno)
        finally:
            d.close()
        md = vision.vlm_chat(PAGE_PROMPT, [png], module="vlm_rescue",
                             audit_prompt=f"rescue p{pageno + 1}")
        if md:
            rescued.append(markdown_to_docir(md, pageno))
        if progress:
            progress(0.75 + 0.08 * (i + 1) / len(blank),
                     f"VLM 救援第 {pageno + 1} 页（{i + 1}/{len(blank)}）")
    if not rescued:
        return docir

    # 救援块并入：页序稳定排序（救援页原为空白页，同页无既有块）→ id 全局重排
    docir["blocks"] = sorted(docir["blocks"] + [b for part in rescued for b in part["blocks"]],
                             key=lambda b: b["page"])
    docir["tables"] = sorted(docir["tables"] + [t for part in rescued for t in part["tables"]],
                             key=lambda t: t["page"])
    docir["figures"] = sorted(docir["figures"] + [f for part in rescued for f in part["figures"]],
                              key=lambda f: f["page"])
    for i, b in enumerate(docir["blocks"], 1):
        b["id"] = f"b{i}"
    for i, t in enumerate(docir["tables"], 1):
        t["id"] = f"t{i}"
    for i, f in enumerate(docir["figures"], 1):
        f["id"] = f"f{i}"
    docir["meta"]["rescued_pages"] = sorted(p["page"] for p in rescued)
    sp = docir["meta"].setdefault("scanned_pages", [])
    sp.extend(p for p in docir["meta"]["rescued_pages"] if p not in sp)
    # 救援块随正文重跑章节回填（补 section_path/section_id；正文块幂等不变）
    blocks_by_page: dict[int, list[dict]] = {}
    for b in docir["blocks"]:
        blocks_by_page.setdefault(b["page"], []).append(b)
    backfill_sections(docir["blocks"], docir.get("toc", []), blocks_by_page)
    # 救援页并入后重新累计 bbox 统计
    docir["meta"]["vlm_bbox_stats"] = {
        "text": bbox_stats([b for b in docir["blocks"]
                            if b.get("type") in ("paragraph", "heading", "formula")]),
        "table": bbox_stats(docir["tables"]),
        "figure": bbox_stats(docir["figures"]),
    }
    return docir
