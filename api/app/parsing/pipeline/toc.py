"""标题树构建与 section 锚点（R8 自 pipeline.py 逐字迁出）。"""
from __future__ import annotations

import fitz  # PyMuPDF

from .tools import _norm_title, _title_match

# ---------- 标题层级 ----------

def _build_toc(doc: fitz.Document, blocks_by_page: dict[int, list[dict]]) -> list[dict]:
    """优先 PDF 书签；否则按字号层级推断标题块。toc.page 与 blocks 一致为 0 基。"""
    toc = []
    try:
        for lvl, title, page in doc.get_toc():   # get_toc 页码 1 基 → 统一转 0 基
            toc.append({"level": min(int(lvl), 3), "title": title.strip(),
                        "page": max(int(page), 1) - 1})
    except Exception:  # noqa: BLE001, S110 —— 书签解析失败由字号树兜底
        pass
    if toc:
        return toc
    sizes: list[float] = []
    for pageno, blocks in blocks_by_page.items():
        for b in blocks:
            for line in b.get("lines", []):
                for span in line["spans"]:
                    if len(span["text"].strip()) > 2:
                        sizes.append(round(span["size"], 1))
    # 分位下标固定取到 sizes[2]：span 不足 3 个时越界（一两行文字的 PDF 解析必崩）——
    # 样本太少字号分位无统计意义，按无书签可建处理
    if len(sizes) < 3:
        return []
    sizes.sort(reverse=True)
    big = sizes[max(int(len(sizes) * 0.03), 0)]     # 前 3% 字号 → level1
    mid = sizes[max(int(len(sizes) * 0.10), 1)]     # 前 10% → level2
    small = sizes[max(int(len(sizes) * 0.22), 2)]   # 前 22% → level3（细粒度 P1：三级标题树）
    seen: set[str] = set()
    for pageno in sorted(blocks_by_page):
        for b in blocks_by_page[pageno]:
            bsize = max((s["size"] for ln in b.get("lines", []) for s in ln["spans"]), default=0)
            text = b.get("text", "").strip()
            if not text or len(text) > 120:
                continue
            lvl = 1 if bsize >= big else 2 if bsize >= mid else 3 if bsize >= small else 0
            if lvl and _norm_title(text) not in seen and not text.endswith((".", "。", ";", "；")):
                seen.add(_norm_title(text))
                toc.append({"level": lvl, "title": text, "page": pageno})
    return toc


# ---------- References 解析 ----------

def _page_y_of_title(blocks_by_page: dict[int, list[dict]], title: str, page: int) -> float | None:
    """标题块在页内的 y 坐标（归一化 + 剥编号降级匹配）；未命中返回 None——调用方
    不得当 0 处理（旧实现返回 0.0 使推进条件恒真，整页被标成页末章节，v7 实证根因）。"""
    for b in blocks_by_page.get(page, []):
        if _title_match(b.get("text", ""), title):
            return b["bbox"][1]
    return None


def _ensure_toc_ids(toc: list[dict]) -> None:
    """toc 稳定 id（s1…）与 parent_id（level 栈推导）：三引擎共享，幂等。"""
    stack: list[str] = []
    for i, t in enumerate(toc):
        if not t.get("id"):
            t["id"] = f"s{i + 1}"
        lvl = max(1, min(int(t.get("level", 1)), 6))
        del stack[lvl - 1:]
        t["parent_id"] = stack[-1] if stack else ""
        stack.append(t["id"])


def backfill_sections(blocks: list[dict], toc: list[dict],
                      blocks_by_page: dict[int, list[dict]]) -> None:
    """按 toc（页面+标题序）为每个 block 推断所属章节（各解析引擎共用）。

    同页推进必须以"标题块实际命中 y"为准——未命中不推进（宁可保持上一节，
    不可猛进到页末章节）。顺带：type=heading 归一化回填、section_id 落块。
    """
    _ensure_toc_ids(toc)
    sections = sorted(toc, key=lambda t: (t["page"], -t.get("level", 1)))
    si = -1
    for blk in blocks:
        while si + 1 < len(sections) and (
            sections[si + 1]["page"] < blk["page"]
            or (sections[si + 1]["page"] == blk["page"]
                and (y := _page_y_of_title(blocks_by_page, sections[si + 1]["title"],
                                           blk["page"])) is not None
                and y <= blk["bbox"][1])
        ):
            si += 1
        if si >= 0:
            sec = sections[si]
            if _title_match(blk.get("text", ""), sec["title"]):
                blk["type"] = "heading"
            blk["section_path"] = sec["title"]
            blk["section_id"] = sec.get("id", "")
