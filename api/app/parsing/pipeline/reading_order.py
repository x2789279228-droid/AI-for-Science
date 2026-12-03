"""双栏阅读顺序重排（R8 自 pipeline.py 逐字迁出）。"""
from __future__ import annotations

import fitz  # PyMuPDF

# ---------- 阅读顺序（双栏重排） ----------

def _pymupdf_page_blocks(page: fitz.Page) -> list[dict]:
    """PyMuPDF 页 → 内部块列表（归一化 bbox/lines/text/size）。
    parse_pdf 主循环与标题/作者首页启发式共用（longdoc 初始化复用）。"""
    pw, ph = page.rect.width, page.rect.height
    out: list[dict] = []
    for blk in page.get_text("dict").get("blocks", []):
        if blk["type"] != 0:  # 0=text, 1=image
            continue
        x0, y0, x1, y1 = blk["bbox"]
        lines = blk.get("lines", [])
        text = "\n".join("".join(s["text"] for s in ln["spans"]) for ln in lines).strip()
        if not text:
            continue
        out.append({"bbox": [round(x0 / pw, 4), round(y0 / ph, 4),
                             round(x1 / pw, 4), round(y1 / ph, 4)],
                    "lines": lines, "text": text,
                    "size": max((s["size"] for ln in lines for s in ln["spans"]), default=10.0)})
    return out

def _raw_order_perm(orig: list[dict], reordered: list[dict]) -> list[int] | None:
    """原始序 → 重排序的置换（perm[k] = 原始序第 k 块在重排后数组中的索引）。

    恒等（未发生重排）或块数不足时返回 None——meta.raw_orders 只记真实重排页。
    """
    if len(orig) != len(reordered) or len(orig) < 2:
        return None
    pos = {id(b): i for i, b in enumerate(reordered)}
    perm = [pos[id(b)] for b in orig]
    return perm if perm != list(range(len(perm))) else None


def _reading_order(blocks: list[dict]) -> list[dict]:
    """阅读顺序重排 v2（归一化 bbox，页宽=1）。

    规则：跨中线的宽块视为分隔符（标题/通栏摘要/表格），flush 已积攒的
    左右栏队列后插入；非跨栏块按中心 x 分入左/右队列，flush 时左列全出
    再出右列（双栏先左后右）。竖排页边横幅（arXiv 侧边条）为 furniture 置底。
    """
    if not blocks:
        return blocks
    mid = 0.5
    def crosses(b: dict) -> bool:
        x0, _, x1, _ = b["bbox"]
        return x0 < mid - 0.04 and x1 > mid + 0.04
    furniture = [b for b in blocks if (b["bbox"][2] - b["bbox"][0]) < 0.08
                 and (b["bbox"][3] - b["bbox"][1]) > 0.25]
    body = [b for b in blocks if b not in furniture]

    left: list[dict] = []
    right: list[dict] = []
    out: list[dict] = []
    for b in sorted(body, key=lambda b: b["bbox"][1]):
        if crosses(b):
            out += sorted(left, key=lambda x: (x["bbox"][1], x["bbox"][0]))
            out += sorted(right, key=lambda x: (x["bbox"][1], x["bbox"][0]))
            left, right = [], []
            out.append(b)
        elif (b["bbox"][0] + b["bbox"][2]) / 2 < mid:
            left.append(b)
        else:
            right.append(b)
    out += sorted(left, key=lambda x: (x["bbox"][1], x["bbox"][0]))
    out += sorted(right, key=lambda x: (x["bbox"][1], x["bbox"][0]))
    out += sorted(furniture, key=lambda x: (x["bbox"][1], x["bbox"][0]))
    return out
