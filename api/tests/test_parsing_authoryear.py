"""References author-year 切分单测（T3-4）：_authoryear_cuts 四通道 + 守卫 + 兜底切分。

背景：该函数 69 行里 59 行没有覆盖——而它直接决定 Scaling Laws/BERT/Reformer/UDL
四类真实形态的条目切分质量（README 的 refs 健康度基线都建立在它之上）。样例按
真实实测形态冻结（函数 docstring 里的四条实证），不是凭空构造。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.parsing.pipeline.references import _authoryear_cuts, _split_ref_items

# ---------- 字面字母键通道（Scaling Laws 形态）----------

def test_alpha_key_literal_cuts():
    seg = ("[ABW+14] Jimmy Ba and others. 2014. First entry text. "
           "[KM14] Yoon Kim. 2014. Second entry text about convolution.")
    cuts = _authoryear_cuts(seg)
    assert 0 in cuts or cuts, "至少键起点参与切分"
    items = _split_ref_items(seg)
    assert len(items) == 2
    assert items[0][1].startswith("[ABW+14]") or "Jimmy Ba" in items[0][1]
    assert "Yoon Kim" in items[1][1]


# ---------- 作者-年份头通道（UDL/APA 形态：句点后大写人名 + 年份）----------

def test_authoryear_head_after_period():
    # 真实形态：MinerU 输出里作者头与上一条目**粘连**（句点后无空格）。
    # 首段 "First entry ends here."（22 字符）小于 25 字符碎片线，会被过滤——
    # 这是文档化的行为，切点数与条目数不必一致。
    seg = ("First entry ends here.Vaswani, A. 2017. Attention is all you need."
           "Devlin, J. 2019. BERT pre-training of deep bidirectional encoders.")
    cuts = _authoryear_cuts(seg)
    assert len(cuts) >= 2, cuts
    items = _split_ref_items(seg)
    assert len(items) == 2
    assert any("Vaswani" in t for _, t in items)
    assert any("Devlin" in t for _, t in items)


def test_authoryear_head_guard_venue_opener():
    # 人名首词是 venue 词（Proceedings）→ 不切
    seg = "Entry one. 2019. Proceedings of the conference. 2020. Next publisher."
    items = _split_ref_items(seg)
    assert len(items) == 1, "venue 开头不得被当作者头切开"


def test_authoryear_head_guard_requires_period_or_bracket_prefix():
    # 作者头前面是空格（人名在句中，上一条目没结束）→ 不切（BERT 73>58 过切根因）
    seg = "cited by Jakob Uszkoreit 2017. and this continues here"
    assert _authoryear_cuts(seg) == []


def test_authoryear_head_guard_long_name():
    long_name = "A" * 95
    seg = f"End of one. {long_name} 2018. tail"
    assert _authoryear_cuts(seg) == []


# ---------- LaTeX 化键闭合通道（ACM 键被 MinerU 转写后整节粘连）----------

def test_latex_key_closure_channel():
    seg = (r"[A. B. 2019. first glued entry] ]Cohen et al. 2018 second entry "
           "with comma, and period here. longer tail text to pass guards")
    cuts = _authoryear_cuts(seg)
    assert cuts, "`]` 后跟大写人名应有切点"


# ---------- 尾年份通道（Reformer/ICLR 列表式：URL 签名门）----------

def test_tail_year_channel_with_url_signature():
    # Reformer 实证形态（docstring 口径）：条目尾 "…venue, year. URL http…"，
    # 年份在条目尾、URL 紧随年份，下一条以逗号人名串开头。
    # 条目须 ≥120 字符：切点最小间距守卫（短条目测试数据会被合理丢弃）。
    seg = (
        "Karan Malhotra, Shrimai Prabhumoye, Edward Hu. Fast and accurate entry title "
        "with a fairly long description of the contribution. In ICLR, 2020. "
        "URL https://arxiv.org/abs/1 "
        "Noam Shazeer, Youlong Cheng, Niki Parmar. Second entry about fast decoding "
        "for autoregressive models with long additional commentary text. In ICLR, 2020. "
        "URL https://arxiv.org/abs/2 "
        "Jacob Austin, Albert Gu, Jonathan Ragan Kelly. Third entry structured matrices "
        "with another sufficiently long tail of description to clear the spacing guard. "
        "In ICML, 2021. URL https://arxiv.org/abs/3")
    cuts = _authoryear_cuts(seg)
    assert len(cuts) >= 2, f"URL 签名门开启后应按尾年份切出多条：{cuts}"
    items = _split_ref_items(seg)
    assert len(items) >= 3


def test_tail_year_channel_apa_signature():
    # 无 URL 但 "(2016b). Surname, I." APA 头 ≥2 → 门开启（UDL 教材书目形态）
    seg = ("The very first book entry starts here with a reasonably long opening segment. "
           "(2016a). Smith, J. first book title. Publisher here. "
           "(2016b). Doe, J. second book title. Another press.")
    items = _split_ref_items(seg)
    assert len(items) >= 2, items
    assert any("Doe" in t for _, t in items)


def test_tail_year_channel_needs_signature_gate():
    # 无 URL/CoRR/APA 签名 → 第四通道关闭（UDL 序言散文过切教训）
    seg = ("Text without any signature. 2019. Next title here. 2020. More text. 2021.")
    items = _split_ref_items(seg)
    assert len(items) == 1, "无签名门不得启用尾年份切分"


# ---------- _split_ref_items 的 [n] 通道 ----------

def test_split_ref_items_numbered_with_rollback_merge():
    text = ("[1] Alpha entry text here. [2] Beta entry. [3] A cited [2] within text "
            "merges back. [4] Gamma entry.")
    items = _split_ref_items(text)
    assert [i for i, _ in items] == [1, 2, 3, 4]
    assert "A cited [2]" in items[2][1], "编号回退并入当前条目"


def test_split_ref_items_paragraph_merge_before_cut():
    # 小写续段并入上一条（UDL：断行碎片不丢）+ 碎片过滤（<25 字符）
    text = ("Vaswani, A. 2017. Attention entry.\n\nand continued lowercase fragment "
            "that is long enough to be merged into the previous entry rather than dropped\n\n"
            "Devlin, J. 2019. BERT entry.")
    items = _split_ref_items(text)
    assert len(items) == 2
    assert "continued lowercase" in items[0][1], "小写续段应并回上一条"
