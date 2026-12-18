"""结构感知分块主流程（R7 自 chunking.py 逐字迁出）：标题树/表格/图块/枚举项/长段切分 → chunks（chunk_docir）。"""
from __future__ import annotations

import re
from typing import Any

from .. import chunking as _pkg
from .sections import (
    _chunk_section_hier,
    _table_prev_text,
    _table_section,
    _table_section_hier,
)

TARGET = 900
OVERLAP = 100
MIN_LEN = 40
ENUM_MIN = 8     # v2.3.0 枚举项成块下限（低于此与相邻项合并）

# v2.3.0 枚举/SOP 拆项：完整【】注记（残缺首尾括号留在 core）
_BRACKET = re.compile(r"【[^】]{2,80}】")
# 步骤边界：句界（全角标点/换行）后跟 1-2 位编号 + [.、)）]——英文半角句号不在
# 句界集内，英文正文（"model. 2. We…"）不误切；1400W/（1-2）/版本号无编号标点不触发
_STEP_BOUND = re.compile(r"(?<=[。；！？\n])[ \t]*(?=\d{1,2}[.、)）])")


def _enum_items(text: str) -> list[str]:
    """枚举/SOP 块拆项（v2.3.0）：①≥2 条完整【】注记逐条抽出；②"句界+编号"步骤逐条切。

    背景：茶饮 SOP 类文档的"底放冰块隔冰打奶盖"这类关键句原先被并进 ~900 字大块，
    与反复出现列名的配方表竞争 BM25 时词面重合被稀释——逐项成块后短句自身即
    高密度检索单元。<2 项视为普通段落（返回空，走原缓冲合并路径）。
    """
    items: list[str] = []
    core = text
    brackets = _BRACKET.findall(text)
    if len(brackets) >= 2:
        core = _BRACKET.sub(" ", text)
        items.extend(b.strip() for b in brackets)
    core = core.strip()
    if _STEP_BOUND.search(core):
        items.extend(s.strip(" \t；;") for s in _STEP_BOUND.split(core) if s.strip(" \t；;"))
    elif len(core) >= 4:
        items.append(core)   # 残缺括号的首尾片段常是关键句（解析丢括号），保留
    # 过短项并入相邻项（<ENUM_MIN 的孤立短语与邻项合并，保检索词面密度）
    merged: list[str] = []
    for it in items:
        it = it.strip()
        if not it:
            continue
        if merged and (len(it) < ENUM_MIN or len(merged[-1]) < ENUM_MIN):
            merged[-1] = f"{merged[-1]} {it}"
        else:
            merged.append(it)
    return merged if len(merged) >= 2 else []


FIGURE_CAP = 150        # 3.1：每篇图块上限（UDL 403 张图的规模护栏）
FIGURE_MIN_PX = 200     # 3.1：短边 <200px 的图不索引
SECTION_GAP_PAGES = 15      # S1-3：同名 section 页断档超阈 → 另起一组（导言小节 vs 后文整章；
                            # UDL 实测 15 即全书拼块归零且 cap 视图与基线逐类一致）
SUMMARY_TOC_TOL_PAGES = 35  # S1-3：概览组与 toc 条目页距容差，超出不产概览（宁缺毋错）

_FIG_NUM = re.compile(r"^(?:Figure|Fig\.?|图)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


def _figure_pixel_size(path: str) -> tuple[int, int] | None:
    """图片像素尺寸（PIL 惰性）；文件/库不可用返回 None（不跳过，如实索引）。"""
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001 —— 尺寸未知不构成跳过理由
        return None


def _caption_block_ids(docir: dict, caption: str) -> list[str]:
    """图注 → 块 id（图注前 40 字归一子串匹配；找不到留空）。"""
    key = re.sub(r"\s+", "", (caption or "")[:40]).lower()
    if not key:
        return []
    for b in docir.get("blocks") or []:
        txt = re.sub(r"\s+", "", (b.get("text") or "")).lower()
        if key and key in txt and b.get("id"):
            return [b["id"]]
    return []


def chunk_docir(docir: dict[str, Any], figure_descs: dict[str, str] | None = None,
                formula_reads: dict[str, str] | None = None) -> list[dict]:
    """DocIR blocks → chunks。摘要级（level-1 标题下的首段）标记 kind=summary 供章节概览。

    深挖工程 3.1/3.4：figures → kind="figure" 图块（展示文本带图注与模型描述；
    描述缺失只出图注行）；含公式块的 chunk 标 has_formula 并把「读法」行注入
    index_extra（只进索引，展示不变）。figure_descs/formula_reads 由调用方从
    figure_descs / formula_reads 表取（键：figure_id / block_id）。"""
    blocks = docir.get("blocks", [])
    # 无 blocks 也继续：图块/表块/公式段各自独立（3.1 纯图版面也应出图块）
    # 按 section 分组，保持阅读顺序。组键与展示名分离（S1-3）：section_path 以标题
    # 字符串为键，同名小节与后文整章会并成一组（UDL 导言 1.2 "Unsupervised
    # learning" p20 vs 第 12 章 p282）——页断档超阈即另起一组，展示 section_path
    # 保持原名；块页码按各引擎阅读序单调不减。
    sections: dict[str, list[dict]] = {}   # 组键 -> 块列表
    order: list[str] = []                  # 组键出现序
    display: dict[str, str] = {}           # 组键 -> 展示用 section_path
    group_span: dict[str, list[int]] = {}  # 组键 -> [min_page, max_page]
    current_gk: dict[str, str] = {}        # 展示名 -> 当前接块的组键
    for blk in blocks:
        sp = blk.get("section_path") or "_front"
        gk = current_gk.get(sp, sp)
        page = int(blk.get("page", 0) or 0)
        span = group_span.get(gk)
        if span and page - span[1] > SECTION_GAP_PAGES:
            n = 1
            while f"{sp}@@{n}" in sections:
                n += 1
            gk = f"{sp}@@{n}"
            current_gk[sp] = gk
        if gk not in sections:
            sections[gk] = []
            order.append(gk)
            display[gk] = sp
        sections[gk].append(blk)
        span = group_span.setdefault(gk, [page, page])
        span[0] = min(span[0], page)
        span[1] = max(span[1], page)

    chunks: list[dict] = []
    group_chunks: dict[str, list[dict]] = {}   # 组键 -> 该组产出的 detail chunks（概览绑定用）
    last_real_id = ""   # Round6：上一 flush 的最后真实块 id（重叠尾巴的锚）
    for gk in order:
        sec_blocks = sections[gk]
        disp = display[gk]
        buf: list[dict] = []
        buf_len = 0

        def flush(section: str = disp, _gk: str = gk) -> None:
            nonlocal buf, buf_len, last_real_id
            if not buf:
                return
            text = "\n".join(b["text"] for b in buf).strip()
            if len(text) >= MIN_LEN:
                # S1-2：页锚/bbox 只取真实正文块——重叠尾巴伪块（无 type，id 指上一
                # chunk 尾块）此前把上一块的页码一路继承下去（UDL 现网 88 处偏差>
                # 3 页、全书视图 Summary 143 块标 p50 正文 p125+ 的实证根因）。
                # block_ids 保留伪块 id：尾巴文本确实出自该块，溯源不少锚。
                anchor = [b for b in buf if b.get("type")] or buf
                pages = sorted({b["page"] for b in anchor})
                ch = {
                    "text": text,
                    "page": pages[0],
                    "pages": pages,
                    "bbox": anchor[0]["bbox"],
                    "section_path": section,
                    "section_hier": _chunk_section_hier(docir, buf, section),
                    "block_ids": list(dict.fromkeys(b["id"] for b in buf if b.get("id"))),
                    "kind": "detail",
                }
                chunks.append(ch)
                group_chunks.setdefault(_gk, []).append(ch)
                # Round6：记最后真实块 id——下一块的重叠尾巴文本出自它。取上一
                # chunk 的 block_ids[-1] 会漏锚（其 ids 可能为空，如标题后首块）
                last_real_id = next((b["id"] for b in reversed(buf) if b.get("id")),
                                    last_real_id)
            buf, buf_len = [], 0

        for blk in sec_blocks:
            if blk["type"] == "heading":
                continue
            text = blk["text"]
            # v2.3.0 枚举/SOP 拆项：步骤/【】注记逐条成块（先清缓冲，不与散文混并）
            items = _enum_items(text)
            if items:
                flush()
                for it in items:
                    chunks.append({
                        "text": it,
                        "page": blk["page"],
                        "pages": [blk["page"]],
                        "bbox": blk["bbox"],
                        "section_path": sp,
                        "section_hier": _chunk_section_hier(docir, [blk], sp),
                        "block_ids": [blk["id"]] if blk.get("id") else [],
                        "kind": "detail",
                    })
                continue
            # 超长段内切（句子边界）
            for piece in _pkg._split_long(text):
                if buf_len + len(piece) > TARGET and buf_len > MIN_LEN:
                    n_before = len(chunks)
                    flush()
                    # 重叠：把上一块尾部 100 字符带入（挂 last_real_id——重叠文本
                    # 出自该块）。Round6 守卫：仅当本次 flush **真正产出**才带重叠
                    # （短文本被丢弃时 chunks[-1] 指向旧块，尾巴来源错位使该 chunk
                    # 的块锚覆盖系统性 <0.85——Attention 5/73 实证）
                    if len(chunks) > n_before:
                        tail = chunks[-1]["text"][-OVERLAP:]
                        buf.append({"id": last_real_id,
                                    "text": tail, "page": chunks[-1]["page"],
                                    "bbox": chunks[-1]["bbox"]})
                        buf_len = len(tail)
                buf.append(blk if piece is text else {**blk, "text": piece})
                buf_len += len(piece)
        flush()

    # 表格块：每表一个 chunk（markdown 原文），数值/超参类问题靠它被 BM25 精确命中
    # v2.3.0：表头行带编号/标题/所属章节 + 同页上文——纯表格块反复出现列名（如
    # "冰块/g"）会抢占 BM25 却回答不了"作用/场景"类问题；带上下文让"该表在讲什么"
    # 可被语义检索命中，也帮助 rerank/judge 正确判其可答范围
    for t in docir.get("tables", []):
        md = (t.get("markdown") or "").strip()
        if len(md) < MIN_LEN:
            continue
        sec = _table_section(docir, t)
        cap = " · ".join(x for x in [str(t["number"]) if t.get("number") else "",
                                     (t.get("title") or "").strip()] if x)
        head = f"[表格 {t.get('id', '')}" + (f" · {cap}" if cap else "") + f" · §{sec}]"
        prev = _table_prev_text(docir, t)
        body = head + (f"\n上文：{prev}" if prev else "") + f"\n{md[:4000]}"
        chunks.append({
            "text": body,
            "page": t.get("page", 0),
            "pages": [t.get("page", 0)],
            "bbox": t.get("bbox") or [],
            "section_path": sec,
            "section_hier": _table_section_hier(docir, t) or sec,
            "block_ids": [t.get("id", "")] if t.get("id") else [],
            "kind": "table",
        })

    # 章节摘要块：每个 level-1 章节生成一条概览（页范围）。同名多组时绑定到
    # 起始页距 toc 条目最近的组（±容差），导言小节的块不再冒充后文整章的概览
    # （UDL：标 p282 的概览引用 p20 正文，S1-3 实证）；超容差不产概览——宁缺毋错。
    for t in docir.get("toc", []):
        if t.get("level") != 1:
            continue
        best: tuple[int, str, list[dict]] | None = None
        for gk, gc in group_chunks.items():
            if display[gk] != t.get("title") or not gc:
                continue
            d = abs(group_span[gk][0] - int(t.get("page", 0) or 0))
            if best is None or d < best[0]:
                best = (d, gk, gc)
        if best is None or best[0] > SUMMARY_TOC_TOL_PAGES:
            continue
        sec_chunks = best[2]
        if sec_chunks:
            # Round6：概览块回填该章块 id 并集（cap 8）——概览 text 取自首块正文，
            # 空 block_ids 使其命中时溯源无锚（round5 cell_quote 残余之一）
            _ids: list[str] = []
            for c0 in sec_chunks:
                for b0 in c0["block_ids"]:
                    if b0 not in _ids:
                        _ids.append(b0)
                    if len(_ids) >= 8:
                        break
                if len(_ids) >= 8:
                    break
            chunks.append({"text": f"[章节概览] {t['title']}（pp.{sec_chunks[0]['page']}-{sec_chunks[-1]['page']}）："
                                   + sec_chunks[0]["text"][:300],
                           "page": t["page"], "pages": [t["page"]],
                           "bbox": sec_chunks[0]["bbox"], "section_path": t["title"],
                           "section_hier": (t.get("title") or ""),
                           "block_ids": _ids, "kind": "summary"})

    # ---- 3.4 公式：含公式块的 chunk 标 has_formula，读法行只进索引（index_extra）----
    reads = formula_reads or {}
    blocks_by_id = {b.get("id"): b for b in docir.get("blocks") or []}

    def _formula_reads_of(block_ids: list[str]) -> list[str]:
        out = []
        for bid in block_ids:
            b = blocks_by_id.get(bid) or {}
            latex = (b.get("latex") or "").strip()
            if latex and latex.lower() != "none" and reads.get(bid):
                out.append(f"读法: {reads[bid]}")
        return out

    for ch in chunks:
        freads = _formula_reads_of(ch.get("block_ids") or [])
        has_f = any(((blocks_by_id.get(bid) or {}).get("latex") or "").strip().lower()
                    not in ("", "none") for bid in (ch.get("block_ids") or []))
        ch["has_formula"] = bool(has_f)
        if freads:
            ch["index_extra"] = "\n".join(freads)

    # ---- 3.1 图块：figures → kind="figure"（短边 <200px 不索引；上限随页数放大）----
    # S2：固定 150 张的护栏在全量索引下把后段图整体挡在索引外（UDL 403 张图的
    # 150 张名额被前 360 页用完，p360+ 的 84 张一张不进）——改为每 120 页放宽一档。
    _meta = docir.get("meta") or {}
    _pages = int(_meta.get("page_count", 0) or 0)
    fig_cap = FIGURE_CAP * max(1, -(-_pages // 120))
    descs = figure_descs or {}
    figs = sorted(docir.get("figures") or [], key=lambda f: (f.get("page", 0), str(f.get("id"))))
    added = 0
    for f in figs:
        if added >= fig_cap:
            break
        path = f.get("image_path") or ""
        size = _figure_pixel_size(path) if path else None
        caption_txt = (f.get("caption") or "").strip()
        # 短边 <200px 的**无图注**小图不索引（图标噪声）；带图注的小线图要索引——
        # UDL 实测 297 张小图中 139 张带图注（3.7 金标正是它们；图注即文本价值）
        if size and min(size) < FIGURE_MIN_PX and not caption_txt:
            continue
        fid = f.get("id") or ""
        caption = (f.get("caption") or "").strip()
        m = _FIG_NUM.match(caption)
        num = m.group(1) if m else ""
        sec = _table_section(docir, {"page": f.get("page", 0)}) or "前言"
        head = f"[图 {num or fid} · p{f.get('page', 0)} · §{sec}]"
        body = head + (" " + caption if caption else " （无图注）")
        desc = descs.get(fid)
        if desc:
            body += f"\n图说明（模型生成）：{desc}"
        prev = _table_prev_text(docir, {"page": f.get("page", 0)})
        bids = _caption_block_ids(docir, caption)
        chunks.append({
            "text": body,
            "page": f.get("page", 0),
            "pages": [f.get("page", 0)],
            "bbox": f.get("bbox") or [],
            "section_path": sec,
            "section_hier": _table_section_hier(docir, {"page": f.get("page", 0)}) or sec,
            "block_ids": bids,
            "kind": "figure",
            "figure_id": fid,
            "image_path": path,
            "has_formula": False,
            "index_extra": (f"上文：{prev}" if prev else ""),
        })
        added += 1
    return chunks


def toc_layer_chunks(docir: dict[str, Any], covered_max_page: int) -> list[dict]:
    """目录层（分级索引 S2）：正文索引未覆盖的 toc 条目 → kind="toc" 定位块。

    官方 3.2「长上下文分级加载」的索引侧落地之一：后段章节没有正文/概览块，
    但每条 toc 锚定 DocIR 中该页的标题块（±1 页，标题前缀匹配）+ 其后首个正文块
    ——页码/bbox/块 id 齐全，命中可跳转、可溯源（verifier 有真锚可验）。无锚命中
    如实降级为仅页码（block_ids 空）。level-2 条目一并入层（UDL 541 页：cap 外
    113 条二级 + 21 条一级 ≈ 134 条，全书目录可按小节检索）。
    """
    blocks = docir.get("blocks", [])
    out: list[dict] = []
    for t in docir.get("toc", []):
        page = int(t.get("page", 0) or 0)
        if page < covered_max_page:
            continue
        title = (t.get("title") or "").strip()
        if not title:
            continue
        # 锚定：±1 页内标题块优先，其次该页任意含标题的块（PyMuPDF 兜底段的
        # 章首页 opener 常被标为 paragraph，heading-only 匹配在 UDL 上只有 ~70%）；
        # 书签页与解析页常有 ±1 偏差，标题带编号前缀（"8.2\nSGD"）须子串匹配
        probe = title.lower()[:24].strip()

        def _norm(b: dict) -> str:
            return " ".join((b.get("text") or "").lower().split())

        anchor: dict | None = None
        for p in (page, page + 1, page - 1):
            cands = [b for b in blocks if b.get("page") == p]
            for b in cands:
                if b.get("type") == "heading" and probe and probe in _norm(b):
                    anchor = b
                    break
            if anchor is None:
                for b in cands:
                    if probe and probe in _norm(b):
                        anchor = b
                        break
            if anchor:
                break
        ids: list[str] = []
        bbox: list = []
        if anchor and anchor.get("id"):
            ids.append(anchor["id"])
            bbox = anchor.get("bbox") or []
            # 追加标题块后的首个正文块（同块 id 去重由下游 dict.fromkeys 兜底）
            try:
                start = blocks.index(anchor)
            except ValueError:
                start = -1
            for b in blocks[start + 1:]:
                if b.get("type") != "heading" and b.get("id"):
                    ids.append(b["id"])
                    break
        lvl = int(t.get("level", 1) or 1)
        out.append({
            "text": f"[目录] {title}（p{page}）",
            "page": page,
            "pages": [page],
            "bbox": bbox,
            "section_path": title,
            "section_hier": ("› " * max(lvl - 1, 0)) + title,
            "block_ids": ids,
            "kind": "toc",
        })
    return out


def build_index_chunks(docir: dict[str, Any], cap: int | None = None,
                       figure_descs: dict[str, str] | None = None,
                       formula_reads: dict[str, str] | None = None) -> list[dict]:
    """分级索引入口（S2）：四个调用点（parse / figure_desc / 重建脚本 ×2）的
    唯一视图与切块口径。

    cap=None 不截（短文档全量）；cap=N：正文/表/图截到前 N 页（同步段），toc
    全量参与——章内概览块因正文在视图内自然受限，cap 外章节由 toc_layer_chunks
    出目录层块兜底（不再用「截 toc」制造缺口，旧 P0-3 口径作废）。
    """
    if cap is None:
        return chunk_docir(docir, figure_descs=figure_descs, formula_reads=formula_reads)
    view = {**docir,
            "blocks": [b for b in docir.get("blocks", []) if b.get("page", 0) < cap],
            "tables": [t for t in docir.get("tables", []) if t.get("page", 0) < cap],
            "figures": [f for f in docir.get("figures", []) if f.get("page", 0) < cap]}
    chunks = chunk_docir(view, figure_descs=figure_descs, formula_reads=formula_reads)
    chunks.extend(toc_layer_chunks(docir, cap))
    return chunks
