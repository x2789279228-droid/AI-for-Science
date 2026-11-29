"""发表时间窗解析（时序生态第 2 步）：中英规则、触发边界与年份口径锁定。

固定 now=2026-11-29 12:00 UTC+8（与记忆层 timeparse 测试同法），「近 N 年」
全部按该锚点断言；边界语义（含/不含边界年）逐条锁定。
"""
import datetime

from app.rag.timewindow import (
    PubWindow,
    _paper_year_info,
    parse_pub_window,
)

_TZ8 = datetime.timezone(datetime.timedelta(hours=8))
NOW = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=_TZ8).timestamp()
assert datetime.datetime.fromtimestamp(NOW).year == 2026


def win(text: str, now: float = NOW) -> PubWindow | None:
    return parse_pub_window(text, now=now)


# ---------------- 中文：since（含边界） ----------------

def test_zh_since_inclusive_variants():
    for q in ("2019 年及以后发表的论文里哪些用了自注意力",
              "2019年以来提出的预训练方法有哪些",
              "2019 年以来有哪些工作",
              "2019 年起的高效注意力",
              "自2019年起的模型",
              "从2019年开始的方法"):
        w = win(q)
        assert w is not None, q
        assert w.mode == "since" and w.y_from == 2019 and w.y_to is None, q


# ---------------- 中文：since（严格读法，不含边界年） ----------------

def test_zh_after_strict():
    w = win("2020 年之后发表的论文里有哪些高效 Transformer")
    assert w is not None and w.mode == "since" and w.y_from == 2021
    w = win("2019 年以后的工作里哪些做了知识蒸馏")
    assert w is not None and w.mode == "since" and w.y_from == 2020


# ---------------- 中文：until ----------------

def test_zh_until_inclusive():
    for q in ("截至 2018 年库内有哪些预训练工作",
              "截止2018年的方法",
              "到 2018 年为止的模型"):
        w = win(q)
        assert w is not None and w.mode == "until" and w.y_to == 2018, q


def test_zh_until_exclusive():
    w = win("2018 年之前提出了哪些语言模型预训练方法")
    assert w is not None and w.mode == "until" and w.y_to == 2017, "「之前」不含边界年"
    w = win("2018 年以前的工作")
    assert w is not None and w.mode == "until" and w.y_to == 2017


# ---------------- 中文：range ----------------

def test_zh_range_variants():
    for q in ("2019 到 2020 年间发表的模型分别是什么",
              "2019 至 2020 年的方法",
              "2019-2020 年的工作",
              "2019–2020 年间有哪些论文"):
        w = win(q)
        assert w is not None and w.mode == "range" and w.y_from == 2019 \
            and w.y_to == 2020, q


# ---------------- 中文：recent ----------------

def test_zh_recent():
    w = win("近三年提出的视觉 Transformer 相关工作有哪些")
    assert w is not None and w.mode == "recent" and w.y_from == 2024 and w.n == 3
    w = win("最近五年有哪些高效注意力")
    assert w is not None and w.mode == "recent" and w.y_from == 2022 and w.n == 5
    w = win("过去十年里的里程碑工作")
    assert w is not None and w.mode == "recent" and w.y_from == 2017 and w.n == 10
    w = win("近两年发表的论文")
    assert w is not None and w.mode == "recent" and w.y_from == 2025 and w.n == 2


def test_zh_recent_composite_numerals():
    """评审 C1：中文复合数词完整解析（一~九十九）——此前数词表只有单字，
    「近二十年」解析出 y_from=2027 的空窗，全部证据被判窗外。"""
    cases = [("近二十年", 20, 2007), ("近十五年", 15, 2012),
             ("近一两年", 2, 2025), ("近十年", 10, 2017),
             ("近三十年", 30, 1997), ("近二十三年", 23, 2004)]
    for q, n, y_from in cases:
        w = win(f"{q}的研究进展")
        assert w is not None, q
        assert w.mode == "recent" and w.n == n and w.y_from == y_from, q


def test_zh_recent_ji_unknown_no_window():
    """评审 C1：「几」= 数量未知 → 不触发时间窗，绝不猜（近几年/近十几年）。"""
    for q in ("近几年有哪些重要进展", "近几十年的变化", "近十几年提出的方法"):
        assert win(q) is None, q


def test_zh_recent_random_invariant():
    """评审 C1 验收 4：随机数词表达（固定种子 ≥100 条）——凡返回窗口，
    必包含当年（y_from ≤ 当年且上界无界），y_from ≤ y_to。"""
    import random
    rng = random.Random(20261129)
    digits = "一二两三四五六七八九十"

    def numeral() -> str:
        form = rng.random()
        if form < 0.4:
            return rng.choice(digits)                      # 一~九
        if form < 0.6:
            return "十" + (rng.choice(digits) if rng.random() < 0.5 else "")   # 十/十几
        tens = rng.choice("二三四五六七八九")
        return tens + "十" + (rng.choice(digits) if rng.random() < 0.5 else "")  # 二十~九十九

    texts = [f"近{numeral()}年" for _ in range(120)]
    assert any(win(t) is not None for t in texts), "随机池里应有可解析表达"
    for t in texts:
        w = win(t)
        if w is None:
            continue
        assert w.y_from is not None and w.y_from <= 2026, f"{t} → {w.to_dict()}"
        assert w.y_to is None or w.y_from <= w.y_to, f"{t} → {w.to_dict()}"
        assert w.contains(2026) is not False, f"近 N 年窗口必包含当年: {t}"


def test_zh_recent_injected_now_changes_anchor():
    # 可注入 now：2024 年问「近三年」→ 2022 起
    w = win("近三年有哪些进展", now=datetime.datetime(2024, 5, 1, tzinfo=_TZ8).timestamp())
    assert w is not None and w.y_from == 2022


# ---------------- 英文 ----------------

def test_en_since_until():
    w = win("Which papers published since 2019 use sparse attention?")
    assert w is not None and w.mode == "since" and w.y_from == 2019
    w = win("Summarize models from 2019")
    assert w is not None and w.mode == "since" and w.y_from == 2019
    w = win("Papers after 2020 on long-context modeling")
    assert w is not None and w.mode == "since" and w.y_from == 2021
    w = win("Works until 2018 on pre-training")
    assert w is not None and w.mode == "until" and w.y_to == 2018
    w = win("Methods before 2018 for language models")
    assert w is not None and w.mode == "until" and w.y_to == 2017


def test_en_range():
    w = win("Summarize the pre-training methods published between 2018 and 2019.")
    assert w is not None and w.mode == "range" and w.y_from == 2018 and w.y_to == 2019
    w = win("models from 2019 to 2021")
    assert w is not None and w.mode == "range" and w.y_from == 2019 and w.y_to == 2021
    w = win("papers 2020-2021 on efficiency")
    assert w is not None and w.mode == "range" and w.y_from == 2020 and w.y_to == 2021


def test_en_recent():
    w = win("What changed in the last 3 years?")
    assert w is not None and w.mode == "recent" and w.y_from == 2024 and w.n == 3
    w = win("progress in past 5 years")
    assert w is not None and w.mode == "recent" and w.y_from == 2022 and w.n == 5


# ---------------- 评审 C2：其余解析缺口 ----------------

def test_zh_qi_range():
    """「从 X 年起到 Y 年」保留上界成 range（此前「起」截断后到不了第二条规则）。"""
    w = win("从 2019 年起到 2021 年的研究都有哪些")
    assert w is not None and w.mode == "range" and w.y_from == 2019 and w.y_to == 2021
    w = win("自 2019 年起至 2021 年的工作")
    assert w is not None and w.mode == "range" and w.y_from == 2019 and w.y_to == 2021


def test_zh_fullwidth_tilde_range():
    """全角「～」「〜」作为范围分隔符。"""
    for q in ("2019～2021 年的论文", "2019〜2021 年的论文"):
        w = win(q)
        assert w is not None and w.mode == "range" and w.y_from == 2019 and w.y_to == 2021, q


def test_en_number_word_recent():
    """英文数词：last five years → since 2022；组合数词 twenty years。"""
    w = win("What changed in the last five years?")
    assert w is not None and w.mode == "recent" and w.y_from == 2022 and w.n == 5
    w = win("progress over the past twenty years")
    assert w is not None and w.mode == "recent" and w.y_from == 2007 and w.n == 20


def test_year_before_exclusive_and_relative_no_window():
    """「2020 年前」= 不含 2020 的截至窗（仅四位年份）；「三年前」相对表达不触发。"""
    w = win("2020 年前的论文里有哪些方法")
    assert w is not None and w.mode == "until" and w.y_to == 2019
    assert win("三年前的实验是怎么做的") is None
    assert win("三年前的方法") is None


# ---------------- 触发边界：不触发 ----------------

def test_bare_year_no_window():
    """裸年份不触发（金标反例语义）。"""
    for q in ("BERT 是 2018 年提出的吗",
              "2018 年的 BERT 和 2019 年的 RoBERTa 有什么本质区别",
              "这篇论文 2017 年发表时引起了什么反响",
              "What happened in 2017",
              "论文是哪一年发表的"):
        assert win(q) is None, q


def test_fuzzy_recency_no_window():
    """「最新/近期」类无明确边界表达不触发（清单 §六）。"""
    for q in ("最新的高效注意力有哪些", "近期有什么进展",
              "the latest efficient attention methods"):
        assert win(q) is None, q


def test_no_time_expression_no_window():
    for q in ("注意力机制是怎么计算的", "how does self-attention work", ""):
        assert win(q) is None, q


# ---------------- contains：年份判定语义 ----------------

def test_contains_semantics():
    w = win("2019 年及以后的方法")
    assert w.contains(2019) is True
    assert w.contains(2018) is False
    assert w.contains(None) is None, "未知年份中性"
    assert w.contains(0) is None
    w = win("2018 年之前的工作")
    assert w.contains(2017) is True and w.contains(2018) is False
    w = win("2019 到 2020 年间的论文")
    assert w.contains(2019) is True and w.contains(2020) is True
    assert w.contains(2021) is False and w.contains(2018) is False


def test_from_dict_roundtrip():
    w = win("2019 年及以后的方法")
    d = w.to_dict()
    assert d["label"] == "2019→"
    w2 = PubWindow.from_dict(d)
    assert w2 == w and w2.contains(2020) is True
    assert PubWindow.from_dict(None) is None
    assert PubWindow.from_dict({}) is None


def test_label_forms():
    assert win("截至 2018 年的工作").label() == "→2018"
    assert win("2019 到 2020 年间").label() == "2019–2020"
    assert win("近三年进展").label() == "近3年 2024→"


# ---------------- 年份口径：_paper_year_info ----------------

def test_paper_year_info_arxiv():
    class R(dict):
        def __init__(self, arxiv, pub=0):
            super().__init__(arxiv_id=arxiv, pub_year=pub)
    y, src = _paper_year_info(R("1907.11692"))
    assert (y, src) == (2019, "arxiv")
    y, src = _paper_year_info(R("1706.03762"))
    assert (y, src) == (2017, "arxiv")
    # 老式编号（无点）不匹配 → 落 pub_year
    y, src = _paper_year_info(R("cs/0211159", pub=2002))
    assert (y, src) == (2002, "pub_year")


def test_paper_year_info_unknown_on_ingest_year():
    """入库年绝不充当发表年：无 arXiv、无 pub_year → (None, unknown)。"""
    class R(dict):
        def __init__(self):
            super().__init__(arxiv_id="", pub_year=0)
    y, src = _paper_year_info(R())
    assert y is None and src == "unknown"


def test_paper_year_info_pub_year_bounds():
    class R(dict):
        def __init__(self, pub):
            super().__init__(arxiv_id="", pub_year=pub)
    y, src = _paper_year_info(R(2023))
    assert (y, src) == (2023, "pub_year")
    y, src = _paper_year_info(R(1800))
    assert y is None and src == "unknown", "合理区间外的 pub_year 不采信"
    y, src = _paper_year_info(R("not-a-number"))
    assert y is None and src == "unknown"
