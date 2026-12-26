r"""protect() 拆分数字保护的单测（V9 收口；0 次 LLM）。

背景：PDF 抽出的正文里，数字常被换行 / 空格 / 软连字符拆开（"1,\n755"、"3.\n5"、
"10 ^ { - 4 }"、"1 3 . 6 \%"）。此前 protect() 不认识这些形态，LLM 翻译时会把
"1 5 \%" 写成 "5%"（二轮真实译文复核里的「真丢数字」案例）。修复后这几类整体占位，
翻译改写不了；同时参考文献页码（"…932–938.\n275"）、引用号（"92,\n411"）、度数
（"5 ^ { \circ }"）与正常小数（"16.4%"）**不能**被误占——语料实测它们的同形态
条目几乎全是参考文献 / 列表，误占会把页码粘进上一句。
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_spl_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_BASE_URL"] = ""
os.environ["LLM_PROVIDER"] = ""
os.environ["MINERU_ENABLED"] = "off"
os.environ["EMBEDDING_BACKEND"] = "off"

from app import db, translate

db.init_db()


def _protect(text: str):
    """protect + 原样回填（模拟 LLM 完整保留占位符的理想情形）；protected 仅用于还原。"""
    protected, mapping = translate.protect(text)
    restored, ok = translate.restore(protected, mapping)
    return mapping, restored, ok


# ---- 应被整体占位的拆分数字 ----

def test_thousands_comma_split_by_newline():
    text = "Revenue grew by 1,\n755 units last year."
    protected, mapping = translate.protect(text)
    restored, ok = translate.restore(protected, mapping)
    assert ok and restored == text                     # 回填逐字还原
    assert mapping == {1: "1,\n755"}                   # 千分位整段占位，数字改写不了
    assert "1,\n755" not in protected and "⟦1⟧" in protected


def test_decimal_split_by_newline():
    text = "The loss fell to 3.\n5 points per step."
    mapping, restored, ok = _protect(text)
    assert ok and restored == text
    assert mapping == {1: "3.\n5"}


def test_caret_exponent_remnant():
    text = "the concentration of about1 0 ^ { - 4 } M per liter"
    mapping, restored, ok = _protect(text)
    assert ok and restored == text
    assert mapping == {1: "1 0 ^ { - 4 }"}             # 语料实测形态（386f44 等篇）


def test_spaced_digits_with_latex_percent():
    r"""二轮真实译文复核的「真丢数字」回归样例：源 15%（PDF 拆成 '1 5 \%'）必须整体占位。"""
    text = "documents in this dataset are short, about\n1 5 \\%of them are larger"
    mapping, restored, ok = _protect(text)
    assert ok and restored == text
    assert mapping == {1: "1 5 \\%"}


def test_spaced_digits_with_spaced_decimal_point_and_percent():
    text = "his dataset are short, about\n1 3 . 6 \\%of them are larger than others"
    mapping, restored, ok = _protect(text)
    assert ok and restored == text
    assert mapping == {1: "1 3 . 6 \\%"}


def test_soft_hyphen_inside_number():
    text = "the budget is 17\u00ad55 dollars"
    mapping, restored, ok = _protect(text)
    assert ok and restored == text
    assert mapping == {1: "17\u00ad55"}


def test_split_number_survives_llm_that_keeps_placeholder():
    """LLM 只回译占位符：拆分数字原样出现在译文里，保真检查不再报数字告警。"""
    src = "documents in this dataset are short, about\n1 3 . 6 \\%of them are larger"
    _protected, mapping = translate.protect(src)
    reply = f"该数据集的文档偏短，约 ⟦{next(iter(mapping))}⟧ 的文档更长。"   # 模拟守规矩的 LLM
    restored, ok = translate.restore(reply, mapping)
    assert ok and "1 3 . 6 \\%" in restored
    out = translate.check_fidelity(src, restored)
    assert not [w for w in out["warnings"] if w["code"].startswith("number")], out["warnings"]


def test_mangled_reply_still_falls_back():
    """模拟二轮事故：LLM 把 '1 5 \\%' 自己写成 '5%'。占位符被吃 → restore 失败 →
    回退原文、format_ok=False，不再静默交付改写过的数字。"""
    src = "about\n1 5 \\%of them"
    _protected, mapping = translate.protect(src)
    restored, ok = translate.restore("其中 5% 的文档更短。", mapping)
    assert not ok and restored == ""


# ---- 不应被占位的同形态（参考文献页码 / 引用号 / 度数 / 正常小数 / 列表）----

def test_bibliography_page_refs_not_protected():
    """语料实测：'…932–938.\n275'、'vol. 107,\n233–257'、'arXiv:1606.08415,\n2016'
    都是参考文献页码 / 年份，不是拆开的数字。"""
    for text in ["Journal of Stuff, 13, 932–938.\n275",
                 "PMLR, vol. 107,\n233–257. 425",
                 "arXiv preprint arXiv:1606.08415,\n2016.",
                 "Conference on Learning Representations. 264,\n265"]:
        mapping, restored, ok = _protect(text)
        assert mapping == {}, (text, mapping)
        assert ok and restored == text


def test_degree_caret_not_protected():
    """'5 ^ { \\circ }' 花括号内没有数字（度数）——译成「5°」是合法改写，不占。"""
    text = "thresholds of5 ^ { \\circ }and3 0 ^ { \\circ }."
    mapping, restored, ok = _protect(text)
    assert mapping == {}, (text, mapping)
    assert ok and restored == text


def test_plain_decimal_and_list_not_protected():
    for text in ["Also 16.4% top-5 error.", "values 5, 10 and 15.", "batch of 64.",
                 "We remove 12% of the corpus."]:
        mapping, restored, ok = _protect(text)
        assert mapping == {}, (text, mapping)
        assert ok and restored == text


def test_caret_not_glued_across_newline():
    """幂占位的前导数字不跨换行：上一行的 '64' 不能被粘进 '2 ^ { 1 8 }' 的占位符。"""
    text = "batch size 64\n2 ^ { 1 8 }tokens"
    mapping, restored, ok = _protect(text)
    assert ok and restored == text
    assert mapping == {1: "2 ^ { 1 8 }"}, mapping


def test_placeholders_do_not_leak_into_patterns():
    """先占的公式 / 引用占位符不会被数字模式二次吞并。"""
    text = "loss $\\alpha$ with [12,\n755] and 3.\n5 points"
    protected, mapping = translate.protect(text)
    # 引用 [12,\n755] 已整体占位；'3.\n5' 另占；公式 $α$ 占位——三个占位符互不嵌套
    assert len(mapping) == 3
    restored, ok = translate.restore(protected, mapping)
    assert ok and restored == text


def test_fidelity_ok_format_unchanged_after_protection():
    """占位符保护不改变 format_ok 口径：占位符完整 → 交付译文；缺失 → 回退原文。"""
    src = "costs 1,\n755 dollars [3]."
    _protected, mapping = translate.protect(src)
    n = len(mapping)
    good, ok1 = translate.restore(f"花费 ⟦{n}⟧ 美元 ⟦{n - 1}⟧。", mapping) if n == 2 else (None, False)
    assert n == 2 and ok1 and "1,\n755" in good
    bad, ok2 = translate.restore("花费 1755 美元。", mapping)
    assert not ok2 and bad == ""
