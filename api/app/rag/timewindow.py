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
- 含「几」的数量未知表达（近几年/近十几年）不触发——绝不猜（评审 C1）。

边界语义（测试锁定）：「及以后/以来/起/since/from/until/by/截至」含边界年；
「之后/以后/after/之前/以前/before」不含边界年（严格读法）。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .. import cache, db

# ---------- 数词解析（评审 C1：中文完整数词 一~九十九；约数绝不猜） ----------
_CN_DIGIT = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}
_EN_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
           "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
           "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
           "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
           "seventy": 70, "eighty": 80, "ninety": 90}
# 长词优先（防 "two" 抢先匹配 "twenty" 的前缀位置——交替按长度降序排列）
_EN_NUM_ALT = "|".join(sorted(_EN_NUM, key=len, reverse=True))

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


def _cn_to_int(s: str) -> int | None:
    """中文数词 → 整数（一~九十九，含 十/十五/二十/二十三 等组合）。

    约数口径（评审 C1，绝不猜）：
    - 含「几」→ None（数量未知：近几年/近十几年不触发时间窗）；
    - 「一两」→ 2（近一两年 = 2 年窗，测试锁定）。
    """
    if s.isdigit():
        return int(s)
    if "几" in s:
        return None
    if s == "一两":
        return 2
    if "十" in s:
        head, _, tail = s.partition("十")
        tens = 1 if not head else _CN_DIGIT.get(head)
        ones = 0 if not tail else _CN_DIGIT.get(tail)
        if tens is None or ones is None:
            return None
        return tens * 10 + ones
    return _CN_DIGIT.get(s)


def _en_to_int(s: str) -> int | None:
    """英文数词（one~ninety 及 twenty-one 型组合）→ 整数；未知词 → None。"""
    total = 0
    for part in s.lower().replace("-", " ").split():
        v = _EN_NUM.get(part)
        if v is None:
            return None
        total += v
    return total or None


def _num(s: str) -> int | None:
    """数词统一入口：阿拉伯数字 / 中文 / 英文；无法确定 → None（绝不猜）。"""
    if s.isdigit():
        return int(s)
    if re.search(r"[\u4e00-\u9fff]", s):
        return _cn_to_int(s)
    return _en_to_int(s)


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


def _recent(m: re.Match, now_year: int) -> PubWindow | None:
    """近 N 年 → [now−N+1, ∞)。N 未知（含「几」）→ None：不触发时间窗（评审 C1）。"""
    n = _num(m.group("n"))
    if not n or n <= 0:
        return None
    return PubWindow(m.group(0), "recent", now_year - n + 1, None, n=n)


class _NowYear:
    """规则构造器只需要 now 的年份（最小契约）。"""
    __slots__ = ("year",)

    def __init__(self, year: int) -> None:
        self.year = year


# 规则表：(正则, 构造器(match, now_year))。顺序即优先级：range 最具体最先；
# 含边界（及以后/以来/起/截至）先于严格读法（之后/以前），防「及以后」被「以后」抢匹配。
_RULES: list[tuple[re.Pattern, Callable[..., PubWindow | None]]] = [
    # ---------- 中文 ----------
    (re.compile(rf"(?<!\d)({_Y})\s*年?\s*(?:到|至|—|–|~|～|〜|－|-)\s*({_Y})\s*年?"),
     lambda m, ny: _range(m)),
    # 「从 X 年起到 Y 年」：全角「起」+ 到 至（评审 C2 补），保留上界成 range
    (re.compile(rf"(?:从|自)\s*({_Y})\s*年\s*起\s*(?:到|至|—|–|~|～|〜|－|-)?\s*({_Y})\s*年?"),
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
    # 「2020 年前」= 不含 2020 的截至窗（评审 C2：仅限四位年份——「三年前」这类
    # 相对表达因 {_Y} 限定不触发，与「X 年之前」同语义）
    (re.compile(rf"({_Y})\s*年前"),
     lambda m, ny: _until_g(m, inclusive=False)),
    (re.compile(rf"({_Y})\s*年\s*(?:之后|以后)"),
     lambda m, ny: _since_g(m, inclusive=False)),
    # 数词含「几」→ _recent 返回 None（数量未知不触发）；「一两」按 2（评审 C1）
    (re.compile(r"(?:近|最近|过去)\s*(?P<n>[一二两三四五六七八九十几\d]+)\s*个?年"),
     lambda m, ny: _recent(m, ny.year)),
    # ---------- 英文 ----------
    (re.compile(rf"\bbetween\s+({_Y})\s+and\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _range(m)),
    (re.compile(rf"(?<!\d)({_Y})\s*(?:-|–|—|~|～|〜|to|through)\s*({_Y})(?!\d)", re.IGNORECASE),
     lambda m, ny: _range(m)),
    (re.compile(rf"\b(?:since|from)\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _since_g(m, inclusive=True)),
    (re.compile(rf"\bafter\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _since_g(m, inclusive=False)),
    (re.compile(rf"\b(?:until|till|by|through|up\s+to)\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _until_g(m, inclusive=True)),
    (re.compile(rf"\bbefore\s+({_Y})\b", re.IGNORECASE),
     lambda m, ny: _until_g(m, inclusive=False)),
    # 英文数词（评审 C2）：last/past/recent + one~ninety（含 twenty-one 型组合）
    (re.compile(rf"\b(?:last|past|recent)\s+(?P<n>\d+|(?:{_EN_NUM_ALT})(?:[\s\-](?:{_EN_NUM_ALT}))?)\s+years?\b",
                re.IGNORECASE),
     lambda m, ny: _recent(m, ny.year)),
]


def parse_pub_window(text: str, now: float | None = None) -> PubWindow | None:
    """问题文本 → 发表时间窗；无命中返回 None（裸年份/模糊表达不触发，绝不猜）。

    now：可注入当前时刻（epoch 秒；缺省取真实当天），供测试固定「近 N 年」。
    不变量守卫（评审 C1）：返回窗必须满足 y_from ≤ 当年，且同时有上下界时
    y_from ≤ y_to——违例说明解析器自身出错（如数词解析错），记日志放弃该窗。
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
            if w is None or (w.y_from is None and w.y_to is None):
                continue   # 数量未知（含「几」）等：该规则放弃，继续尝试后续规则
            bad = ((w.y_from is not None and w.y_from > now_year)
                   or (w.y_from is not None and w.y_to is not None and w.y_from > w.y_to))
            if bad:
                from ..log import logger
                logger.warning(f"parse_pub_window 不变量违例 → 放弃该窗: "
                               f"{w.to_dict()} (now={now_year})", module="timewindow")
                continue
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


# id → (year, year_source)，键 = data_revision（写路径 bump 自然失效）。
# 用注册型 TTLCache（而非裸 dict）：conftest 的 autouse 缓存隔离 fixture 走
# cache.clear_all() 清注册缓存——裸 dict 跨测试存活会把上一个用例的年份漏给
# 后续用例（评审 C3 实测复现：共享测试库逐用例补种论文 → 陈旧年份/陈旧边）。
_years_cache = cache.TTLCache(maxsize=8, ttl=300.0)


def library_years() -> dict[str, tuple[int | None, str]]:
    """全库 active 论文 id → (year, year_source)。按数据版本缓存。

    读库失败（评审 C4）：返回空且**不写缓存**——数据库恢复后的下一次调用立即
    拿到真实年份，不会把失败结果钉在缓存里直到数据版本变化。
    """
    rev = cache.get_revision()
    hit = _years_cache.get(rev)
    if hit is not None:
        return hit[0]
    out: dict[str, tuple[int | None, str]] = {}
    try:
        rows = db.query("SELECT id, arxiv_id, pub_year FROM papers WHERE status='active'")
        for r in rows:
            out[r["id"]] = _paper_year_info(r)
    except Exception as e:  # noqa: BLE001 —— 读库失败按全未知处理，不阻断问答
        from ..log import logger
        logger.warning(f"library_years 读库失败 → 全未知（不写缓存）: {type(e).__name__}",
                       module="timewindow")
        return {}
    _years_cache.set(rev, out)
    return out


# 库内引用边缓存（评审 C3）：键 = data_revision，写路径 bump 自然失效
_cg_cache = cache.TTLCache(maxsize=8, ttl=300.0)


def _library_citation_edges() -> list[dict]:
    """全库引用边（source=引用方, target=被引方）。惰性复用引用图谱的匹配逻辑
    （agents.tools._citation_graph：arXiv id / 标题小写两侧同口径 / 版本族 canonical
    合并），按数据版本缓存——cited_by_newer 与 /api/graph 的边口径一致。

    此前 freshness_for 自带一套匹配（一侧用 references.title_norm 去标点、另一侧用
    papers.title 原文小写），口径不一致漏计 4 条边（27 vs 31，评审 C3）。
    """
    rev = cache.get_revision()
    hit = _cg_cache.get(rev)
    if hit is not None:
        return hit[0]
    from ..citation_graph import (
        citation_graph as _citation_graph,  # 根级领域模块（R2 迁出 agents.tools）
    )
    ids = [r["id"] for r in db.query("SELECT id FROM papers WHERE status='active'")]
    graph = _citation_graph(ids) if ids else {"edges": []}
    _cg_cache.set(rev, graph["edges"])
    return graph["edges"]


def freshness_for(paper_ids: list[str]) -> dict[str, dict]:
    """论文批次时效画像（回答锚点/简报时效共用）：id → 时效字段。

    - year / version / superseded_by：papers 表现值（year 口径同 library_years）；
    - cited_by_newer：库内发表年份**更晚**的论文引用它的边数（沿引用图谱的库内
      边匹配，见 _library_citation_edges；引用方年份未知不计入——不猜更晚）。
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
    newer: dict[str, set[str]] = {}
    for e in _library_citation_edges():
        citing_pid, target = e["source"], e["target"]
        if target not in info or target == citing_pid:
            continue
        ty = years.get(citing_pid, (None, ""))[0]
        t_year = info[target]["year"]
        if ty and t_year and ty > t_year:
            newer.setdefault(target, set()).add(citing_pid)
    for pid, citers in newer.items():
        info[pid]["cited_by_newer"] = len(citers)
    return info
