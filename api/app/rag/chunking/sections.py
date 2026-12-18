"""层级章节路径与表格上下文（R7 自 chunking.py 逐字迁出）。"""
from __future__ import annotations

import re
from typing import Any

from .. import chunking as _pkg

TARGET = 900

_SENT = re.compile(r"(?<=[.!?。！？；;])\s+")


def _chunk_section_hier(docir: dict[str, Any], blocks: list[dict], fallback: str) -> str:
    """块组的层级章节路径：取首个带 section_id 的块上溯；否则回退 section_path。"""
    for b in blocks:
        if b.get("section_id"):
            hp = _pkg.hierarchical_path(docir, b)
            if hp:
                return " › ".join(hp)
    return (fallback or "").strip()


def _table_section_hier(docir: dict[str, Any], table: dict[str, Any]) -> str:
    """表格的层级章节路径：取阅读顺序中最后一个页码不晚于表格的带 section_id 块。"""
    page = table.get("page", 0)
    last = None
    for blk in docir.get("blocks", []):
        if blk.get("page", 0) > page:
            break
        if blk.get("section_id"):
            last = blk
    if last:
        hp = _pkg.hierarchical_path(docir, last)
        if hp:
            return " › ".join(hp)
    return ""


def _table_section(docir: dict[str, Any], table: dict[str, Any]) -> str:
    """表格归属章节：取阅读顺序中最后一个页码不晚于表格所在页的 block 的 section_path。"""
    page = table.get("page", 0)
    sec = ""
    for blk in docir.get("blocks", []):
        if blk.get("page", 0) > page:
            break
        if blk.get("section_path"):
            sec = blk["section_path"]
    return sec or "前言"


def _table_prev_text(docir: dict[str, Any], table: dict[str, Any], limit: int = 120) -> str:
    """表格上文（v2.3.0）：阅读顺序中表格前最后一个正文块的尾部（≤120 字）。

    给表格块补"它在讲什么"的叙述语境——配方表/超参表的上文常是操作说明或
    实验设置，语义检索与 rerank 据此才能把表与"作用/场景"类问题正确关联或排除。
    """
    page = table.get("page", 0)
    prev = ""
    for blk in docir.get("blocks", []):
        if blk.get("page", 0) > page:
            break
        if blk.get("type") not in ("heading", "table"):
            t = (blk.get("text") or "").strip()
            if len(t) >= 4:
                prev = t
    return prev[-limit:].strip()


def _split_long(text: str, max_len: int = TARGET) -> list[str]:
    if len(text) <= max_len:
        return [text]
    parts, cur = [], ""
    for sent in _SENT.split(text):
        while len(sent) > max_len:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(sent[:max_len])
            sent = sent[max_len:]
        if len(cur) + len(sent) > max_len and cur:
            parts.append(cur)
            cur = sent
        else:
            cur = (cur + " " + sent).strip()
    if cur:
        parts.append(cur)
    return parts


# ---------- 深挖工程 2.2：层级章节路径 ----------

# 噪声 toc 条目（作者行 / arXiv 横幅 / 邮箱 / 页眉脚残片）——23 份 DocIR 里
# 平铺 toc 的实测噪声形态
_NOISE_TOC_RE = re.compile(r"arxiv|@|https?://|correspondence", re.IGNORECASE)


def _is_noise_toc(title: str) -> bool:
    from ...rag.citation_match import looks_like_authors
    t = (title or "").strip()
    if not t or len(t) < 3:
        return True
    if _NOISE_TOC_RE.search(t):
        return True
    return looks_like_authors(t)


def hierarchical_path(docir: dict, block: dict | None) -> list[str]:
    """2.2 层级章节路径（纯函数）：block.section_id 沿 toc 的 parent_id 上溯。

    - 噪声条目（作者行/arXiv 横幅/邮箱）跳过；
    - 没有任何块归属、且无在链后代的 toc 条目跳过；
    - 缺 section_id 或 toc 无命中 → 回退现有 section_path（单元素列表）。
    结果按「根 → 叶」排序；调用方用 " › " 连接。
    """
    toc_list = docir.get("toc") or []
    toc = {t.get("id"): t for t in toc_list if t.get("id")}
    used = {b.get("section_id") for b in (docir.get("blocks") or []) if b.get("section_id")}
    children: dict[str, list[str]] = {}
    for t in toc_list:
        children.setdefault(t.get("parent_id") or "", []).append(t.get("id"))

    def _descendants(tid: str) -> set[str]:
        out: set[str] = set()
        stack = [tid]
        while stack:
            cur = stack.pop()
            for ch in children.get(cur, []):
                if ch not in out:
                    out.add(ch)
                    stack.append(ch)
        return out

    sid = (block or {}).get("section_id") or ""
    chain: list[str] = []
    seen: set[str] = set()
    cur = toc.get(sid)
    while cur and cur.get("id") not in seen:
        tid = cur.get("id")
        seen.add(tid)
        title = (cur.get("title") or "").strip()
        owns = tid in used or (used & _descendants(tid))
        if title and not _is_noise_toc(title) and owns:
            chain.append(title)
        cur = toc.get(cur.get("parent_id") or "")
    chain.reverse()
    if chain:
        return chain
    sp = ((block or {}).get("section_path") or "").strip()
    return [sp] if sp else []
