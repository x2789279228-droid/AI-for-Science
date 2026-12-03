"""解析主流程 parse_pdf 与装配辅助（R8 自 pipeline.py 逐字迁出）。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF

from .. import pipeline as _pkg
from .._types import CancelCheck, ParseCancelled
from ..tables import table_to_md as _table_to_md
from .tools import (
    _ARXIV_ID,
    _REF_HEAD,
    _REF_ITEM_LINE,
    _TABLE_CAPTION,
)

# ---------- 主流程 ----------

def parse_pdf(pdf_path: str | Path, progress=None,
              pages: tuple[int, int] | None = None,
              cancel_check: CancelCheck | None = None) -> dict:
    """PDF → DocIR JSON。progress: 可选回调 (frac 0~1, msg)。

    pages: (start, end) 0 基页码范围（长文档分批解析用）；None = 全文。
    块的 page/bbox 始终为文档绝对坐标。
    cancel_check: 协作式取消，逐页边界轮询，命中抛 ParseCancelled。
    """
    pdf_path = Path(pdf_path)
    doc = fitz.open(pdf_path)
    p_start, p_end = (pages or (0, doc.page_count))
    p_end = min(p_end, doc.page_count)

    def report(frac: float, msg: str) -> None:
        if progress:
            progress(frac, msg)

    if not _pkg._has_text_layer(doc):
        report(0.0, "no_text_layer")   # 扫描件标记：后续由 Qwen-VL 困难路径接管（MVP 暂降级提示）

    meta: dict[str, Any] = {}
    blocks: list[dict] = []
    tables: list[dict] = []
    figures: list[dict] = []
    blocks_by_page: dict[int, list[dict]] = {}
    demo_raw_x0: list[float] = []   # 第 2 页原始块序（4.3 阅读顺序红绿开关素材）
    raw_orders: dict[str, list[int]] = {}   # 模块三 E：按页重排置换（仅记发生重排的页）

    n = doc.page_count
    bid = 0
    for pageno in range(p_start, p_end):
        if cancel_check is not None and cancel_check():
            raise ParseCancelled(f"PyMuPDF 解析已取消（第 {pageno} 页边界）")
        page = doc[pageno]
        pw, ph = page.rect.width, page.rect.height
        raw = page.get_text("dict")
        pblocks = _pkg._pymupdf_page_blocks(page)
        if pageno == 1:   # demo 素材（4.3 阅读顺序红绿开关）：第 2 页重排前的原始 x0 序
            demo_raw_x0 = [b["bbox"][0] for b in pblocks]
        reordered = _pkg._reading_order(pblocks)
        # 模块三 E：记录真实重排置换——raw_orders["<页>"][k] = 原始序第 k 块在重排后
        # 数组中的索引；仅记 perm ≠ 恒等（真正发生重排）的页，前端据此还原「原始序
        # （解析记录）」，无记录页由前端 x0 启发模拟并如实标「模拟」
        perm = _pkg._raw_order_perm(pblocks, reordered)
        if perm is not None:
            raw_orders[str(pageno)] = perm
        pblocks = reordered
        blocks_by_page[pageno] = pblocks

        for b in pblocks:
            bid += 1
            # type 统一由 backfill_sections 归一化回填（旧行内 heading 集合推导是恒空死代码）
            blocks.append({"id": f"b{bid}", "type": "paragraph", "text": b["text"],
                           "latex": None, "page": pageno, "bbox": b["bbox"],
                           "section_path": ""})

        # 表格：GFM markdown + headers/rows 拆分（P1：三线表渲染需要结构化字段）
        try:
            for t in (page.find_tables() or []):
                cells = t.extract()
                md = _table_to_md(cells)
                if not md:
                    continue
                entry: dict = {"id": f"t{len(tables)+1}", "page": pageno,
                               "bbox": [round(v / pw, 4) if i % 2 == 0 else round(v / ph, 4)
                                        for i, v in enumerate(t.bbox)],
                               "markdown": md}
                try:   # 表头识别：header.external=False 时 extract() 首行即表头
                    hdr = t.header
                    names = list(getattr(hdr, "names", None) or [])
                    if names and not getattr(hdr, "external", False):
                        entry["headers"] = [str(h).strip() if h is not None else ""
                                            for h in names]
                        entry["rows"] = [["" if c is None else str(c).strip() for c in r]
                                         for r in cells[1:]]
                except Exception:  # noqa: BLE001, S110 —— 表头探测失败仅少结构化字段
                    pass
                # 表标题/编号（细粒度 P1）：表上方 0.06 页高内含 "Table N/表 N" 的最近块
                for pb in pblocks:
                    gap = (t.bbox[1] / ph) - pb["bbox"][3]
                    mcap = _TABLE_CAPTION.search(pb["text"])
                    if 0 <= gap < 0.06 and mcap:
                        entry["title"] = pb["text"][:200]
                        entry["number"] = int(mcap.group(1))
                        break
                tables.append(entry)
        except Exception:  # noqa: BLE001, S110 —— 单表 HTML 解析失败跳过该表
            pass

        # 图片 + caption 关联（图块下方最近文本块）；P1：裁剪图落盘（快速通道也有真图）
        for blk in raw.get("blocks", []):
            if blk["type"] != 1:
                continue
            x0, y0, x1, y1 = blk["bbox"]
            if (x1 - x0) * (y1 - y0) < pw * ph * 0.005:
                continue
            cap = ""
            for b in pblocks:
                if b["bbox"][1] >= y1 / ph and b["bbox"][1] - y1 / ph < 0.06:
                    cap = b["text"][:200]
                    break
            entry = {"id": f"f{len(figures)+1}", "page": pageno, "caption": cap,
                     "bbox": [round(x0 / pw, 4), round(y0 / ph, 4),
                              round(x1 / pw, 4), round(y1 / ph, 4)]}
            try:   # 裁剪渲染（150 DPI，与 VLM 通道一致）；落 data/figures（figure 端点可达）
                fig_dir = _pkg._figures_dir()
                fname = f"{pdf_path.stem}_p{pageno}_{entry['id']}.png"
                fpath = fig_dir / fname
                if not fpath.exists():   # 重解析幂等：同名覆盖语义，存在即跳过
                    page.get_pixmap(clip=fitz.Rect(x0, y0, x1, y1),
                                    dpi=150).save(str(fpath))
                entry["image_path"] = str(fpath)
            except Exception:  # noqa: BLE001, S110 —— 裁图失败保留 caption（不阻断）
                pass
            figures.append(entry)
        span = max(p_end - p_start, 1)
        report(0.05 + 0.75 * (pageno + 1 - p_start) / span, f"解析第 {pageno+1}/{n} 页")

    toc = _pkg._build_toc(doc, blocks_by_page)
    _pkg.backfill_sections(blocks, toc, blocks_by_page)

    meta = _pkg._extract_meta(doc, blocks, blocks_by_page.get(0, []))
    _pkg._mark_appendix(toc, meta, blocks)
    if demo_raw_x0:
        meta["demo_raw_order"] = {"page": 2, "x0_order": demo_raw_x0}
    if raw_orders:
        meta["raw_orders"] = raw_orders
    _pkg._merge_cross_page_tables(tables)
    ri = _pkg._find_refs_start(blocks)
    docir: dict[str, Any] = {
        "paper_id": meta.get("arxiv_id") or pdf_path.stem,
        "meta": {**meta, "page_count": n, "file": pdf_path.name},
        "toc": toc,
        "blocks": blocks,
        "tables": tables,
        "figures": figures,
        "references": _pkg._parse_references(
            "\n\n".join(_pkg._ref_block_texts(blocks, ri))) if ri >= 0 else [],
    }
    report(0.85, f"解析完成：{len(blocks)} blocks / {len(tables)} tables / {len(figures)} figures")
    return docir

def _find_refs_start(blocks: list[dict]) -> int:
    """定位参考文献起始块下标；无参考文献返回 -1。

    候选 = References/Bibliography/参考文献 类独立标题块（块首行匹配）；
    后验密度校验 = 其后 3 块中 ≥2 块以 [n] 开头；无后验通过时取最后候选
    （宁多勿漏，解析器自带兜底）。替代旧 `pageno > n*0.5`——2 页短论文不再漏判。
    """
    cands = [i for i, b in enumerate(blocks)
             if _REF_HEAD.match(b.get("text", "").split("\n", 1)[0].strip())]
    if not cands:
        return -1
    best = -1
    for i in cands:
        nxt = [blocks[j].get("text", "") for j in range(i + 1, min(i + 4, len(blocks)))]
        if sum(1 for t in nxt if _REF_ITEM_LINE.match(t.strip())) >= 2:
            best = i
    if best >= 0:
        return best
    if len(cands) == 1:
        return cands[0]
    # Round6：多候选且密度校验全不中——书目跑页头形态（MinerU 给书目每页发
    # "Bibliography|页码" 标题块；UDL 541 页书实测 13 候选）。取最大簇首个
    # （连续跑页头=书末真目起始）；旧 cands[-1] 从书目中段起割漏首段
    clusters = [[cands[0]]]
    for i in cands[1:]:
        if i - clusters[-1][-1] <= 300:
            clusters[-1].append(i)
        else:
            clusters.append([i])
    biggest = max(clusters, key=len)
    return biggest[0] if len(biggest) > 1 else cands[-1]


def _merge_cross_page_tables(tables: list[dict]) -> None:
    """跨页续表合并（细粒度 P2）：相邻页 + 同列数 + 归一表头相同 + 前表近页底/
    后表近页顶，四条件才合并（续页重复表头丢弃）；就地修改并重排 id。"""
    i = 0
    while i < len(tables) - 1:
        a, b = tables[i], tables[i + 1]
        same_shape = (a.get("headers") and b.get("headers")
                      and len(a["headers"]) == len(b["headers"])
                      and [_pkg._norm_title(x) for x in a["headers"]] == [_pkg._norm_title(x) for x in b["headers"]])
        contiguous = b["page"] == a["page"] + 1
        positional = bool(a.get("bbox")) and bool(b.get("bbox")) \
            and a["bbox"][3] > 0.85 and b["bbox"][1] < 0.15
        if same_shape and contiguous and positional:
            # 续页首行若仍是表头（归一相同）则丢弃
            b_rows = b.get("rows", [])
            if b_rows and [_pkg._norm_title(x) for x in b_rows[0]] == [_pkg._norm_title(x) for x in a["headers"]]:
                b_rows = b_rows[1:]
            a["rows"] = a.get("rows", []) + b_rows
            if a.get("headers"):
                a["markdown"] = _table_to_md([a["headers"]] + a["rows"])
            tables.pop(i + 1)
            continue   # 第三页可能仍是续表
        i += 1
    for k, t in enumerate(tables, 1):
        t["id"] = f"t{k}"


def page_char_counts(doc: fitz.Document) -> list[int]:
    """每页文本字符数（VLM 逐页救援的空白页探测用）。"""
    return [len(p.get_text("text").strip()) for p in doc]


def _figures_dir():
    """裁剪图落盘目录 data/figures（figure 端点守卫：必须在数据目录内）。"""
    from ...config import DOCIR_DIR

    d = DOCIR_DIR.parent / "figures"
    d.mkdir(parents=True, exist_ok=True)
    return d


_ARXIV_BANNER = re.compile(r"arxiv:\d{4}\.\d{4,5}", re.IGNORECASE)


def _extract_meta(doc: fitz.Document, blocks: list[dict], first_page_internal: list[dict]) -> dict:
    # arXiv id 可能在任意块（含被排到尾部的侧边横幅），全首页搜
    text = " ".join(b["text"] for b in blocks[:10]) + " " + \
           " ".join(b["text"] for b in first_page_internal)
    m = _ARXIV_ID.search(text)
    # 标题 = 首页上部（y<0.45）字号最大的非横幅块
    cands = [b for b in first_page_internal
             if b["bbox"][1] < 0.45 and not _ARXIV_BANNER.search(b["text"])
             and (b["bbox"][2] - b["bbox"][0]) > 0.15]
    title = ""
    if cands:
        best = max(cands, key=lambda b: b["size"])
        t = re.sub(r"\s+", " ", best["text"]).strip()
        if 8 <= len(t) <= 200 and not t[0].islower() and t.count("@") < 2:
            title = t
    authors = _pkg._author_candidates(first_page_internal)
    return {"title": title or (doc.metadata.get("title") or ""),
            "authors": authors, "arxiv_id": m.group(1) if m else "",
            "pub_date": "", "venue": ""}


def _author_candidates(first_page_internal: list[dict]) -> list[dict]:
    """作者启发式（细粒度 P1，离线兜底）：标题块与 Abstract/Introduction 之间的
    姓名行（逗号/and 分隔、无数字、无邮箱）。精度有限——arXiv/LLM 权威层存在时
    会被 _merge_authors 整体覆盖，仅作离线预填。"""
    if not first_page_internal:
        return []
    cands = [b for b in first_page_internal
             if b["bbox"][1] < 0.45 and not _ARXIV_BANNER.search(b["text"])
             and (b["bbox"][2] - b["bbox"][0]) > 0.15]
    title_y = max(cands, key=lambda b: b["size"])["bbox"][1] if cands else 0.0
    stop_y = None
    for b in first_page_internal:
        if b["bbox"][1] > title_y and \
                re.match(r"^(abstract|摘要|introduction)", _pkg._norm_title(b["text"][:40])):
            stop_y = b["bbox"][1]
            break
    out: list[dict] = []
    for b in first_page_internal:
        y = b["bbox"][1]
        if y <= title_y or y >= (stop_y if stop_y is not None else title_y + 0.22):
            continue
        line = re.sub(r"\s+", " ", b["text"]).strip()
        if not line or len(line) > 200 or "@" in line or line.count(",") > 8:
            continue
        names = [n.strip(" *†‡§¶•·-–—.\u2217\u204e") for n in re.split(r",|;| and ", line) if n.strip()]
        names = [n for n in names if 1 <= len(n.split()) <= 5 and not re.search(r"\d", n)]
        for n in names:
            out.append({"name": n.title() if n.islower() else n, "affiliation": ""})
        if len(out) >= 20:
            break
    return out
