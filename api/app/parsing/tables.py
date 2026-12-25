"""表格解析共享工具（pipeline / tools / vlm_engine / mineru_engine 共用）。

- parse_md_table：GFM 管道表格 → (headers, rows)（原 tools._parse_md_table）
- table_to_md：单元格矩阵 → GFM（原 pipeline._table_to_md）
- html_table_to_rows：MinerU 表格 HTML → (headers, rows)（std lib HTMLParser，零依赖）
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

_MD_SEP_RE = re.compile(r"^:?-{2,}:?$")


def parse_md_table(md: str) -> tuple[list[str], list[list[str]]]:
    """解析 Markdown 管道表格 → (headers, rows)；跳过分隔行；不足两行视为无效。"""
    lines = [l.strip() for l in (md or "").splitlines() if l.strip().startswith("|")]
    rows: list[list[str]] = []
    for l in lines:
        cells = [c.strip() for c in l.strip("|").split("|")]
        if cells and all(_MD_SEP_RE.match(c) for c in cells if c):
            continue  # |---|---| 分隔行
        rows.append(cells)
    if len(rows) < 2:
        return [], []
    return rows[0], rows[1:]


def table_to_md(rows: list[list[str | None]]) -> str:
    rows = [[("" if c is None else str(c).replace("\n", " ").strip()) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    md = "| " + " | ".join(rows[0]) + " |\n"
    md += "|" + "---|" * len(rows[0]) + "\n"
    for r in rows[1:]:
        md += "| " + " | ".join(r + [""] * (len(rows[0]) - len(r))) + " |\n"
    return md


class _HtmlTableParser(HTMLParser):
    """HTML 表格收集器：矩阵填充式（细粒度 P2）——处理 colspan/rowspan。

    rowspan 在后续行的对应列补占位值（重复原值，矩阵保持矩形）；
    colspan 向右扩展（值重复）。占位追踪用 _taken 集合，与真实空单元格区分。
    """

    def __init__(self) -> None:
        super().__init__()
        self.grid: list[list[str]] = []
        self._taken: set[tuple[int, int]] = set()
        self._row_idx = -1
        self._cell: list[str] = []
        self._span: tuple[int, int] = (1, 1)

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "tr":
            self._row_idx += 1
        elif tag in ("td", "th") and self._row_idx >= 0:
            self._cell = []
            ad = dict(attrs or [])
            self._span = (_int_clamp(ad.get("colspan")), _int_clamp(ad.get("rowspan")))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._row_idx >= 0:
            value = re.sub(r"\s+", " ", "".join(self._cell)).strip()
            c = 0
            while (self._row_idx, c) in self._taken:
                c += 1
            cs, rs = self._span
            for rr in range(self._row_idx, self._row_idx + rs):
                for cc in range(c, c + cs):
                    while len(self.grid) <= rr:
                        self.grid.append([])
                    while len(self.grid[rr]) <= cc:
                        self.grid[rr].append("")
                    self.grid[rr][cc] = value
                    self._taken.add((rr, cc))
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._row_idx >= 0:
            self._cell.append(data)


def _int_clamp(v: str | None) -> int:
    try:
        return max(1, min(50, int(str(v or 1))))
    except (TypeError, ValueError):
        return 1


def html_table_to_rows(html: str) -> tuple[list[str], list[list[str]]]:
    """HTML <table> → (headers, rows)（colspan/rowspan 已展开为矩形矩阵）；
    无表结构返回 ([], [])。"""
    if "<table" not in (html or "").lower():
        return [], []
    p = _HtmlTableParser()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: BLE001 —— 非法 HTML 退回 markdown 管道解析
        return [], []
    if len(p.grid) < 2:
        return [], []
    width = max(len(r) for r in p.grid)
    grid = [r + [""] * (width - len(r)) for r in p.grid]
    return grid[0], grid[1:]


# ---------- V7（纵向拓展方针）· cell 级溯源 ----------

_TABLE_HEAD_RE = re.compile(r"^\[表格.*?\][ \t]*\n?", re.DOTALL)   # 标题可含换行（长标题实测跨行）
_PREV_LINE_RE = re.compile(r"^上文：.*$")


def strip_table_prefix(text: str) -> str:
    """剥除表格 chunk 的合成前缀（`[表格 t…]` 头与「上文：…」行）→ 纯表格 markdown。

    前缀头**可能跨行**：表 title 长时（如 "Table 3: Variations on the Transformer
    architecture. Unlisted values are identical…"）单行正则漏剥，整段前缀残留 →
    cell 定位降级 fallback、qualifier 丢失（r4 全量轮实测）——改 DOTALL 非贪心
    剥到首个 `]`。

    compare 格引文的 `compare_cell_quote` 门禁败因：quote 带合成前缀而覆盖目标
    是原表文本——修正引文与测量口径，不放宽门禁（V7 注意事项）。"""
    t = str(text or "").lstrip()
    if t.startswith("[表格"):
        t = _TABLE_HEAD_RE.sub("", t, count=1)
    lines = [l for l in t.splitlines()
             if l.strip() and not _PREV_LINE_RE.match(l.strip())]
    return "\n".join(lines)


def find_cell(headers: list[str], rows: list[list[str]],
              terms: list[str]) -> tuple[int, int, str, str] | None:
    """表头列定位（V7 cell 级溯源）：特征词匹配**表头**列 → 命中列里第一个有值的
    数据行。返回 (row_idx, col_idx, cell_text, row_text)——row_idx 0 基不含表头；
    row_text 为原行「a | b」文本（quote 用：逐字子串，覆盖口径稳）；表头无命中时
    退数据行任意 cell 匹配；仍无命中返回 None（调用方回退表体 quote 并标
    cell_anchor_fallback，不假装精确）。"""
    norm = [t.lower() for t in (terms or []) if t]
    if not norm or not headers or not rows:
        return None
    hl = [str(h or "").lower() for h in headers]
    matched_cols = [ci for ci, h in enumerate(hl) if any(t in h for t in norm)]
    if matched_cols:
        for ri, row in enumerate(rows):
            for ci in matched_cols:
                cell = str(row[ci]) if ci < len(row) else ""
                if cell.strip():
                    return ri, ci, cell, " | ".join(str(c) for c in row)
    for ri, row in enumerate(rows):
        for ci, cell in enumerate(row):
            cl = str(cell or "").lower()
            if cl and any(t in cl for t in norm):
                return ri, ci, str(cell), " | ".join(str(c) for c in row)
    return None
