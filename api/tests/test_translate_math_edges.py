"""翻译链路公式边界补测（A1）：_split_sentences_spans 的 $/$$ 遮蔽与 src_hash 口径。

覆盖：跨行 $$...$$、转义 \\$（不是定界符）、货币 $5…$10（不跨句配对）、闭合 $ 后紧跟数字、
未闭合/奇数 $、CJK 句读落在公式内、_mask_math 两个分支、区间属性检查；
以及 current_src_hashes 与 _block_text 的写入口径一致、cached_translations 的过期过滤。
全部离线；DB 用例用唯一 paper_id 并在 finally 清理。
"""
from __future__ import annotations

import itertools
import re
import time
import uuid

import pytest

from app import db, translate

_UNESCAPED_DOLLAR = re.compile(r"(?<!\\)\$")


class _SpyRx:
    """替换分句正则：记录被 finditer 的 masked 串后原样委托（验证 _mask_math 输出）。"""

    def __init__(self, real):
        self.real = real
        self.seen: list[str] = []

    def finditer(self, s):
        self.seen.append(s)
        return self.real.finditer(s)


# ---------- 公式遮蔽 ----------

def test_display_math_multiline_periods_do_not_split_sentences():
    """$$…$$ 跨换行：内部的换行与句点都不触发分句，公式后的句点正常切。"""
    text = "Before $$a = 1.\n b = 2.$$ After. Next one."
    spans = translate._split_sentences_spans(text)
    assert [text[s:e] for s, e in spans] == [
        "Before $$a = 1.\n b = 2.$$ After.",
        "Next one.",
    ]
    # 区间逐字回切原文，且首尾覆盖（只跳过句间空白）
    assert spans[0][0] == 0 and spans[-1][1] == len(text)
    assert text[spans[0][1]:spans[1][0]] == " "


def test_mask_math_replaces_non_dollar_chars_in_both_branches_and_keeps_length(monkeypatch):
    """_mask_math 两个分支：$$…$$ 与 $…$ 内的非 $ 字符全替换为 §、$ 保留、长度不变。"""
    text = "A $$x.\ny$$ B $z$ C."
    spy = _SpyRx(translate._SENT_SPLIT_LATIN)
    monkeypatch.setattr(translate, "_SENT_SPLIT_LATIN", spy)
    spans = translate._split_sentences_spans(text)
    assert len(spy.seen) == 1, "英文分句路径应把 masked 串交给拉丁分句正则"
    masked = spy.seen[0]
    assert masked == "A $$§§§§$$ B $§$ C.", "$$ 分支内 4 字符、$ 分支内 1 字符被遮蔽"
    assert len(masked) == len(text), "等长遮蔽：逐字符长度严格等于原文"
    assert [i for i, c in enumerate(masked) if c == "$"] == \
        [i for i, c in enumerate(text) if c == "$"], "$ 的位置与数量必须原样保留"
    assert all(m == c or (c not in "$" and m == "§") for m, c in zip(masked, text))
    assert spans == [(0, len(text))], "遮蔽后句点不触发分句，整段仍是一句"


def test_escaped_single_dollar_does_not_start_math_span():
    """转义 \\$ 单个出现（后面无配对 $）：不产生遮蔽，句点照常切分。"""
    text = r"It costs \$5. Next."
    spans = translate._split_sentences_spans(text)
    assert [text[s:e] for s, e in spans] == [r"It costs \$5.", "Next."]


def test_escaped_dollar_pair_keeps_inner_sentence_boundary():
    """D1：转义 \\$ 不是公式定界符，两个 \\$ 之间的句点正常切分（三句各自成段）。"""
    text = r"It costs \$5. Then \$10. Done."
    spans = translate._split_sentences_spans(text)
    assert [text[s:e] for s, e in spans] == [r"It costs \$5.", r"Then \$10.", "Done."]


def test_currency_dollar_pair_does_not_mask_inner_sentence_period():
    """D2：货币 $5 … $10 不跨句配对（闭合 $ 后紧跟数字），切出三句、金额原样保留。"""
    text = "It costs $5. The other costs $10. Done."
    spans = translate._split_sentences_spans(text)
    assert [text[s:e] for s, e in spans] == [
        "It costs $5.",
        "The other costs $10.",
        "Done.",
    ]


def test_closing_dollar_followed_by_digit_is_not_math_delimiter(monkeypatch):
    """D2 边界：闭合 $ 后紧跟数字（$x$2）不构成公式 → 不遮蔽，句点按普通规则切。"""
    spy = _SpyRx(translate._SENT_SPLIT_LATIN)
    monkeypatch.setattr(translate, "_SENT_SPLIT_LATIN", spy)
    text = "A $x$2 B."
    assert translate._split_sentences_spans(text) == [(0, len(text))]
    assert spy.seen[-1] == text, "闭合 $ 后紧跟数字不得当作闭合符（$x$2 原样不遮蔽）"
    text2 = "Value $x. Then$2 end. Next."
    spans = translate._split_sentences_spans(text2)
    assert spy.seen[-1] == text2, "闭合候选后跟数字时整段不构成公式"
    assert [text2[s:e] for s, e in spans] == ["Value $x.", "Then$2 end.", "Next."]


@pytest.mark.parametrize("formula", [
    "$E=mc^2$",
    "$x_1$",
    r"$\alpha$",
    "$公式$",
], ids=["E_mc2", "x_1", "alpha", "cjk_formula"])
def test_pandoc_inline_math_forms_remain_masked(formula, monkeypatch):
    """Pandoc 规则收紧后真公式形态仍被等长遮蔽（不被分句切开）。"""
    text = f"A {formula} B."
    spy = _SpyRx(translate._SENT_SPLIT_LATIN)
    monkeypatch.setattr(translate, "_SENT_SPLIT_LATIN", spy)
    monkeypatch.setattr(translate, "_SENT_SPLIT_CJK", spy)
    spans = translate._split_sentences_spans(text)
    masked_formula = formula[0] + "§" * (len(formula) - 2) + formula[-1]
    assert spy.seen[0] == f"A {masked_formula} B."
    assert spans == [(0, len(text))]


def test_unclosed_and_odd_dollar_count_fall_back_to_plain_split():
    """未闭合单个 $ / 一行奇数个 $：无配对的 $ 不遮蔽，句点仍按普通规则切。"""
    unclosed = "This is $x + 1. Next sentence."
    assert [unclosed[s:e] for s, e in translate._split_sentences_spans(unclosed)] == [
        "This is $x + 1.", "Next sentence."]
    odd_one = "One $ here. Two."
    assert [odd_one[s:e] for s, e in translate._split_sentences_spans(odd_one)] == [
        "One $ here.", "Two."]
    # 3 个 $：前两个配成一对遮蔽（内部句点不切），第 3 个落单 → 只切最后一个句点前
    odd_three = "Mixed $a. $ b. $c. End."
    assert [odd_three[s:e] for s, e in translate._split_sentences_spans(odd_three)] == [
        "Mixed $a. $ b. $c.", "End."]


def test_cjk_sentence_punctuation_inside_math_not_split():
    """CJK 路径：公式内的 。！？ 不切句；公式外的句读正常切。"""
    zh = "第一式 $\\alpha 。 \\beta$ 保持不变。第二句独立。"
    assert [zh[s:e] for s, e in translate._split_sentences_spans(zh)] == [
        "第一式 $\\alpha 。 \\beta$ 保持不变。", "第二句独立。"]
    zh_punct = "公式 $a！b？c。d$ 结束。下一句！"
    assert [zh_punct[s:e] for s, e in translate._split_sentences_spans(zh_punct)] == [
        "公式 $a！b？c。d$ 结束。", "下一句！"]
    zh_display = "前文$$甲。\n乙。$$后文。第二句。"
    assert [zh_display[s:e] for s, e in translate._split_sentences_spans(zh_display)] == [
        "前文$$甲。\n乙。$$后文。", "第二句。"]


@pytest.mark.parametrize("text", [
    "First sentence. Second sentence with $x + y$. Third one.",
    "Before $$a = 1.\n b = 2.$$ After. Next one.",
    r"It costs \$5. Then \$10. Done.",
    "第一式 $\\alpha 。 \\beta$ 保持不变。第二句独立。",
    "公式 $a！b？c。d$ 结束。下一句！",
], ids=['First_sentence_Second_sentence_with_x_y_', 'Before_a_1_b_2_After_Next_one', 'It_costs_escaped_dollars_Done', '第一式_alpha_beta_保持不变_第二句独立', '公式_a_b_c_d_结束_下一句'])
def test_split_sentences_spans_intervals_slice_verbatim_and_boundaries_balanced(text):
    """属性检查：区间可逐字切片、非空白内容全覆盖、每个边界前未转义 $ 个数为偶数。"""
    spans = translate._split_sentences_spans(text)
    assert len(spans) >= 1, f"非空文本应至少切出一句: {text!r}"
    assert spans[0][0] == 0, "首句必须从原文起点开始"
    assert spans[-1][1] == len(text), "末句必须覆盖到原文末尾"
    for s, e in spans:
        assert 0 <= s < e <= len(text)
        seg = text[s:e]
        assert seg == text[s:e] and seg.strip() == seg and seg.strip()
        assert len(_UNESCAPED_DOLLAR.findall(text[:s])) % 2 == 0
        assert len(_UNESCAPED_DOLLAR.findall(text[:e])) % 2 == 0
    for (_, prev_end), (next_start, _) in itertools.pairwise(spans):
        assert prev_end <= next_start, "区间不得重叠且按序"
    covered = "".join(text[s:e] for s, e in spans)
    assert re.sub(r"\s+", "", covered) == re.sub(r"\s+", "", text), "非空白内容不得丢字"


# ---------- current_src_hashes 与写入口径一致 ----------

@pytest.mark.parametrize("docir,key,expected_text", [
    ({"blocks": [{"id": "b1", "text": "Body text $x$"}]}, "b1", "Body text $x$"),
    ({"blocks": [{"id": "b_empty", "text": ""}]}, "b_empty", None),
    ({"blocks": [{"id": "b_missing"}]}, "b_missing", None),
    ({"tables": [{"id": "t1", "markdown": "| a | b |"}]}, "t1", "| a | b |"),
    ({"tables": [{"id": "t_empty", "markdown": ""}]}, "t_empty", None),
    ({"figures": [{"id": "f1", "caption": "  Figure 1: 图注  "}]}, "f1", "Figure 1: 图注"),
    ({"figures": [{"id": "f_ws", "caption": "   "}]}, "f_ws", None),
], ids=['blocks_id_b1_text_Body_text_x_b1_Body_te', 'blocks_id_b_empty_text_b_empty_none', 'blocks_id_b_missing_b_missing_none', 'tables_id_t1_markdown_a_b_t1_a_b', 'tables_id_t_empty_markdown_t_empty_none', 'figures_id_f1_caption_Figure_1_图注_f1_Fig', 'figures_id_f_ws_caption_f_ws_none'])
def test_current_src_hashes_matches_block_text_writer_hash(docir, key, expected_text):
    """current_src_hashes 每个值 == src_hash(_block_text(id))；空/缺失文本不入表。"""
    hashes = translate.current_src_hashes(docir)
    if expected_text is None:
        assert key not in hashes
        return
    assert hashes[key] == translate.src_hash(expected_text)
    assert hashes[key] == translate.src_hash(translate._block_text(docir, key))


def test_current_src_hashes_mixed_docir_covers_all_kinds():
    """同一份 DocIR 混排正文/表格/图注：三者都与写入侧 _block_text 同口径。"""
    docir = {
        "blocks": [{"id": "b1", "text": "Paragraph with $x$"},
                   {"id": "b_empty", "text": ""}],
        "tables": [{"id": "t1", "markdown": "|a|b|\n|-|-|\n|1|2|"}],
        "figures": [{"id": "f1", "caption": "  Figure 1: caption  "}],
    }
    hashes = translate.current_src_hashes(docir)
    assert set(hashes) == {"b1", "t1", "f1"}
    for bid, digest in hashes.items():
        assert digest == translate.src_hash(translate._block_text(docir, bid)), bid
    assert hashes["f1"] == translate.src_hash("Figure 1: caption"), "图注需 strip 后取哈希"


# ---------- cached_translations 的 current_src_hashes 过滤 ----------

def _insert_translation(pid: str, bid: str, lang: str, tr_text: str, src_hash: str) -> None:
    with db.tx() as c:
        c.execute(
            "INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
            "created_at) VALUES(?,?,?,?,?,?,?)",
            (pid, bid, lang, tr_text, src_hash, 1, time.time()))


def test_cached_translations_filters_legacy_and_composite_rows_by_src_hash():
    """legacy zh 行与复合键 zh|academic 行并存：过期行被滤掉、新鲜复合键行保留。"""
    pid = f"p_math_filter_{uuid.uuid4().hex[:8]}"
    hashes = {
        "b1": translate.src_hash("b1 新源文"),
        "b2": translate.src_hash("b2 源文"),
        "b3": translate.src_hash("b3 新源文"),
        "b4": translate.src_hash("b4 源文"),
    }
    try:
        # b1：legacy 过期 + 复合键新鲜 → 过滤后保留新鲜复合键译文
        _insert_translation(pid, "b1", "zh", "旧译文 b1", translate.src_hash("b1 旧源文"))
        _insert_translation(pid, "b1", "zh|academic", "新译文 b1", hashes["b1"])
        # b2：仅 legacy 新鲜 → 保留
        _insert_translation(pid, "b2", "zh", "legacy 译文 b2", hashes["b2"])
        # b3：仅复合键过期 → 滤掉
        _insert_translation(pid, "b3", "zh|academic", "过期译文 b3", translate.src_hash("b3 旧源文"))
        # b4：legacy 新鲜 + 复合键过期 → 过滤后回落到 legacy 新鲜行
        _insert_translation(pid, "b4", "zh", "legacy 新译文 b4", hashes["b4"])
        _insert_translation(pid, "b4", "zh|academic", "过期复合键 b4",
                            translate.src_hash("b4 旧源文"))

        filtered = translate.cached_translations(pid, current_src_hashes=hashes)
        assert set(filtered) == {"b1", "b2", "b4"}
        assert filtered["b1"]["text"] == "新译文 b1"
        assert filtered["b2"]["text"] == "legacy 译文 b2"
        assert filtered["b4"]["text"] == "legacy 新译文 b4"

        # 不传过滤参数：保持原 DB 直读语义（复合键覆盖 legacy，过期行也返回）
        unfiltered = translate.cached_translations(pid)
        assert set(unfiltered) == {"b1", "b2", "b3", "b4"}
        assert unfiltered["b1"]["text"] == "新译文 b1"
        assert unfiltered["b3"]["text"] == "过期译文 b3"
        assert unfiltered["b4"]["text"] == "过期复合键 b4"

        # 传空 dict：任何行都对不上当前源哈希 → 结果为空
        assert translate.cached_translations(pid, current_src_hashes={}) == {}
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM translations WHERE paper_id=?", (pid,))
