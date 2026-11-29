"""发表时间窗解析与论文年份口径（时序生态第 2 步；记忆层 timeparse 的姊妹解析器）。

设计约定（与 memory/timeparse.py 同契约精神）：
- 同一契约：可注入 now、解析失败返回 None 绝不猜；年份粒度闭区间
  [y_from, y_to]（None 表示该侧无界）。
- 三层防线共用一个解析结果：检索降权（retrieve_task）→ 重排后划分（fuse）→
  回答模型看得到年份（qa.yaml time_window_note + 证据标签）。
- 入库年（created_at）在时间语义里按「未知」处理——无元数据的论文被当成
  今年发表是时序判断的系统性偏差（改造清单 §二#5），绝不猜。

触发边界：
- 裸年份不触发（"BERT 是 2018 年提出的吗" 无窗）；
- 「最新/近期」这类无明确边界的表达不触发（需单独的近因排序策略，见清单 §六）；
- 「近几年」的「几」按 3 处理（代码内注释的约定值，测试锁定）。

边界语义（测试锁定）：「及以后/以来/起/since/from/until/by/截至」含边界年；
「之后/以后/after/之前/以前/before」不含边界年（严格读法）。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .. import cache, db

# 中文数字（「近 N 年」支持 一~十/两/几；几=3 为约定值）
_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "几": 3}

_Y = r"(?:19|20)\d{2}"

# arXiv 新制编号 YYMM.NNNNN 的年份口径（与 agents/insights._YEAR_RE 同形——
# rag 层不反向依赖 agents，正则就地定义，一致性由测试锁定）
_ARXIV_YY_RE = re.compile(r"^(\d{2})(\d{2})\.")


@dataclass(frozen=True)
class PubWindow:
    """一次发表时间窗命中：原文片段、模式与闭区间边界（None=该侧无界）。"""
    expr: str
    mode: str                    # since | until | range | recent
    y_from: int | None
    y_to: int | None
    n: int | None = None         # 仅 recent：近 N 年（展示口径用）

    def contains(self, year: int | None) -> bool | None:
        """年份是否落在窗内：True/False；None=未知年份（中性，不判内外）。"""
        if not year:
            return None
        if self.y_from is not None and year < self.y_from:
            return False
        return not (self.y_to is not None and year > self.y_to)

    def label(self) -> str:
        """展示口径（规划卡片/回答提示/前端摘要共用）。"""
        if self.mode == "since":
            return f"{self.y_from}→"
        if self.mode == "until":
            return f"→{self.y_to}"
        if self.mode == "range":
            return f"{self.y_from}–{self.y_to}"
        return f"近{self.n}年 {self.y_from}→"

    def to_dict(self) -> dict:
        """进 plan/state/SSE 的 JSON 安全投影。"""
        return {"expr": self.expr, "mode": self.mode, "y_from": self.y_from,
                "y_to": self.y_to, "n": self.n, "label": self.label()}

    @classmethod
    def from_dict(cls, d: dict | None) -> PubWindow | None:
        if not d:
            return None
        try:
            return cls(str(d.get("expr", "")), str(d.get("mode", "")),
                       d.get("y_from"), d.get("y_to"), d.get("n"))
        except (TypeError, ValueError):
            return None


def _num(m: re.Match) -> int:
    s = m.group("n")
    if s.isdigit():
        return int(s)
    return _CN_NUM.get(s, 0)


def _since(y: int, expr: str, inclusive: bool = True) -> PubWindow:
    return PubWindow(expr, "since", y if inclusive else y + 1, None)


def _until(y: int, expr: str, inclusive: bool = True) -> PubWindow:
    return PubWindow(expr, "until", None, y if inclusive else y - 1)


def _range(m: re.Match) -> PubWindow:
    y1, y2 = int(m.group(1)), int(m.group(2))
    if y1 > y2:
        y1, y2 = y2, y1
    return PubWindow(m.group(0), "range", y1, y2)


def _since_g(m: re.Match, inclusive: bool = True) -> PubWindow:
    return _since(int(m.group(1)), m.group(0), inclusive)


def _until_g(m: re.Match, inclusive: bool = True) -> PubWindow:
    return _until(int(m.group(1)), m.group(0), inclusive)


def _recent(m: re.Match, now_year: int) -> PubWindow:
    n = _num(m)
    return PubWindow(m.group(0), "recent", now_year - n + 1, None, n=n)


class _NowYear:
    """规则构造器只需要 now 的年份（最小契约）。"""
    __slots__ = ("year",)

    def __init__(self, year: int) -> None:
        self.year = year


# 规则表：(正则, 构造器(match, now_year))。顺序即优先级：range 最具体最先；
# 含边界（及以后/以来/起/截至）先于严格读法（之后/以前），防「及以后」被「以后」抢匹配。
_RULES: list[tuple[re.Pattern, Callable[..., PubWindow]]] = [
    # ---------- 中文 ----------
    (re.compile(rf"(?<!\d)({_Y})\s*年?\s*(?:到|至|—|–|~|－|-)\s*({_Y})\s*年?"),
     lambda m, ny: _range(m)),
    (re.compile(rf"(?:自|从)?\s*({_Y})\s*年\s*(?:及以后|及之后|及其后|以来|起)"),
     lambda m, ny: _since_g(m, inclusive=True)),
    (re.compile(rf"(?:截至|截止|截止到|不晚于)\s*({_Y})\s*年?"),
     lambda m, ny: _until_g(m, inclusive=True)),
    (re.compile(rf"到\s*({_Y})\s*年?为止"),
     lambda m, ny: _until_g(m, inclusive=True)),
    (re.compile(rf"(?:自|从)\s*({_Y})\s*年\s*开始"),
     lambda m, ny: _since_g(m, inclusive=True)),
    (re.compile(rf"({_Y})\s*年\s*(?:之前|以前)"),
     lambda m, ny: _until_g(m, inclusive=False)),
    (re.compile(rf"({_Y})\s*年\s*(?:之后|以后)"),
     lambda m, ny: _since_g(m, inclusive=False)),
    (re.compile(r"(?:近|最近|过去)\s*(?P<n>[一二两三四五六七八九十\d]+)\s*个?年"),
     lambda m, ny: _recent(m, ny.year)),
    # ---------- 英文 ----------
    (re.compile(rf"\bbetween\s+({_Y})\s+and\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _range(m)),
    (re.compile(rf"(?<!\d)({_Y})\s*(?:-|–|—|~|to|through)\s*({_Y})(?!\d)", re.IGNORECASE),
     lambda m, ny: _range(m)),
    (re.compile(rf"\b(?:since|from)\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _since_g(m, inclusive=True)),
    (re.compile(rf"\bafter\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _since_g(m, inclusive=False)),
    (re.compile(rf"\b(?:until|till|by|through|up\s+to)\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _until_g(m, inclusive=True)),
    (re.compile(rf"\bbefore\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _until_g(m, inclusive=False)),
    (re.compile(r"\b(?:last|past|recent)\s+(?P<n>\d+)\s+years?\b", re.IGNORECASE),
     lambda m, ny: _recent(m, ny.year)),
]


def parse_pub_window(text: str, now: float | None = None) -> PubWindow | None:
    """问题文本 → 发表时间窗；无命中返回 None（裸年份/模糊表达不触发，绝不猜）。

    now：可注入当前时刻（epoch 秒；缺省取真实当天），供测试固定「近 N 年」。
    """
    import datetime
    if now is not None:
        now_year = datetime.datetime.fromtimestamp(now).year
    else:
        now_year = datetime.date.today().year
    ny = _NowYear(now_year)
    for pat, build in _RULES:
        m = pat.search(text or "")
        if m:
            w = build(m, ny)
            if w.y_from is not None or w.y_to is not None:
                return w
    return None


def _paper_year_info(row) -> tuple[int | None, str]:
    """单篇 → (year, year_source)。year_source ∈ arxiv | pub_year | unknown。

    与 agents/insights._year_of 同口径，差异仅在终点：created_at（入库年）
    返回 (None, "unknown")——入库年在时间语义里按未知处理（清单 §二#5）。
    """
    m = _ARXIV_YY_RE.match(row["arxiv_id"] or "") if row["arxiv_id"] else None
    if m:
        return 2000 + int(m.group(1)), "arxiv"
    try:
        pub = int(row["pub_year"] or 0)
    except (TypeError, ValueError, KeyError):
        pub = 0
    if 1900 <= pub <= 2099:
        return pub, "pub_year"
    return None, "unknown"


# id → (year, year_source)，键 = data_revision（写路径 bump 自然失效）
_years_cache: dict[int, dict[str, tuple[int | None, str]]] = {}


def library_years() -> dict[str, tuple[int | None, str]]:
    """全库 active 论文 id → (year, year_source)。按数据版本缓存。"""
    rev = cache.get_revision()
    hit = _years_cache.get(rev)
    if hit is not None:
        return hit
    out: dict[str, tuple[int | None, str]] = {}
    try:
        rows = db.query("SELECT id, arxiv_id, pub_year FROM papers WHERE status='active'")
        for r in rows:
            out[r["id"]] = _paper_year_info(r)
    except Exception as e:  # noqa: BLE001 —— 读库失败按全未知处理，不阻断问答
        from ..log import logger
        logger.warning(f"library_years 读库失败 → 全未知: {type(e).__name__}", module="timewindow")
    _years_cache.clear()
    _years_cache[rev] = out
    return out


def freshness_for(paper_ids: list[str]) -> dict[str, dict]:
    """论文批次时效画像（回答锚点/简报时效共用）：id → 时效字段。

    - year / version / superseded_by：papers 表现值（year 口径同 library_years）；
    - cited_by_newer：库内发表年份**更晚**的论文引用它的边数（沿库内引用匹配：
      arXiv id / 归一标题；引用方年份未知不计入——不猜更晚）。
    """
    ids = [p for p in dict.fromkeys(paper_ids or []) if p]
    if not ids:
        return {}
    years = library_years()
    info: dict[str, dict] = {}
    ph = ",".join("?" * len(ids))
    rows = db.query(f"SELECT id, version, superseded_by FROM papers WHERE id IN ({ph})",
                    tuple(ids))
    for r in rows:
        y, _src = years.get(r["id"], (None, "unknown"))
        info[r["id"]] = {"year": y, "version": r["version"] or "",
                         "superseded_by": r["superseded_by"] or "",
                         "cited_by_newer": 0}
    # 库内引用边 → cited_by_newer（仅当被引方年份可信时才计数）
    rows_all = db.query("SELECT id, arxiv_id, title FROM papers WHERE status='active'")
    by_arxiv: dict[str, str] = {}
    by_title: dict[str, str] = {}
    for r in rows_all:
        if r["arxiv_id"]:
            by_arxiv[r["arxiv_id"]] = r["id"]
        if r["title"]:
            by_title[r["title"].strip().lower()] = r["id"]
    citing_years = {r["id"]: years.get(r["id"], (None, ""))[0] for r in rows_all}
    refs = db.query('SELECT paper_id, title_norm, arxiv_id FROM "references"')
    newer: dict[str, set[str]] = {}
    for ref in refs:
        citing_pid = ref["paper_id"]
        target = None
        if ref["arxiv_id"] and ref["arxiv_id"] in by_arxiv:
            target = by_arxiv[ref["arxiv_id"]]
        elif ref["title_norm"] and ref["title_norm"] in by_title:
            target = by_title[ref["title_norm"]]
        if target is None or target not in info or target == citing_pid:
            continue
        ty = citing_years.get(citing_pid)
        t_year = info[target]["year"]
        if ty and t_year and ty > t_year:
            newer.setdefault(target, set()).add(citing_pid)
    for pid, citers in newer.items():
        info[pid]["cited_by_newer"] = len(citers)
    return info
