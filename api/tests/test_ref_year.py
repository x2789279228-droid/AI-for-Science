"""参考文献年份解析（时序生态第 1 步 + 评审 E1）：arXiv 编号定年 + 尾部年份规则回归。

误解析根因（改造清单 §二#6）：旧正则取 raw 串第一个 19xx/20xx——arXiv 编号
`1907.11692` 被记成 1907 年；本组用例锁定新规则行为。评审 E1 增补：
① 编号形态全剥（含 "ArXiv, abs/2004.04012" 无前缀冒号形态与裸编号）；
② 年份下界 1990 → 1900（1953 Taylor Cloze 等真实老年份不再丢弃）。
"""
from app.parsing.pipeline import _ARXIV_ID, _parse_references, _ref_year


def _year(raw: str) -> int:
    return _ref_year(raw, _ARXIV_ID.search(raw))


def test_arxiv_id_prefix_is_year():
    """arXiv 新制编号前两位 = 年份后两位（误解析主根因）。"""
    assert _year("Vaswani et al. Attention Is All You Need. arXiv:2006.11477.") == 2020
    assert _year("RoBERTa: A Robustly Optimized BERT Pretraining Approach. arXiv:1907.11692.") == 2019
    assert _year("Pre-training of Deep Bidirectional Transformers. arXiv:1810.04805.") == 2018
    assert _year("arXiv preprint arXiv:1706.03762 (2017)") == 2017


def test_arxiv_id_wins_over_trailing_year():
    """编号与尾部年份并存：编号优先（两者本应一致，编号可机读）。"""
    assert _year("Dai et al. Transformer-XL. arXiv:1901.02860. In ACL 2019.") == 2019


def test_plain_text_takes_last_year_in_range():
    """无编号：剔除全部编号形态/DOI 片段后取最后一个 1900…明年 的年份。"""
    assert _year("Devlin. BERT. NAACL, 2019.") == 2019
    assert _year("A note, 1992, and something later published in 2014.") == 2014
    # DOI 片段里的数字不当年份（10.1234/2019.x 形态被剔除）
    assert _year("Some Title. https://doi.org/10.1234/2019.abc. Journal 2020.") == 2020


def test_arxiv_id_forms_stripped_before_year_scan():
    """评审 E1 验收 1：`ArXiv, abs/2004.04012` 形态的编号被剔除——真实年份 2020 胜出
    （此前编号前四位 2004 被当成年份残留）。"""
    assert _year("Image2StyleGAN. 2020. ArXiv, abs/2004.04012") == 2020
    # arxiv.org/abs 与裸编号形态同样被剔除
    assert _year("Denoising paper. arxiv.org/abs/2106.09685. In proceedings, 2018.") == 2018
    assert _year("A title, 2004.04012v2, and a real year 2017.") == 2017


def test_old_style_id_does_not_block_year():
    """评审 E1 验收 3：老式编号 cs/0703100（无点号）不误伤——条目内显式年份胜出。"""
    assert _year("Semi-supervised learning. cs/0703100, 2007.") == 2007


def test_url_split_id_and_page_range():
    """开发库实证的两个残留形态（评审 E2 门禁 1901–1912=0）：
    ① URL 断行残片 "arxiv.org/abs/1905. 11946" 落在真实年份之后；
    ② 起点非年份的页码区间 "33, 1877– 1901"（1900 下界放宽后的新污染面）。"""
    assert _year("EfficientNet. CoRR, abs/1905.11946, 2019, 1905.11946. "
                 "URL http://arxiv.org/abs/1905. 11946. 18") == 2019
    assert _year("Kaplan et al. (2020). Language models are few-shot learners. "
                 "Neural Information Processing Systems, 33, 1877– 1901.") == 2020, "页码区间尾不当年份"
    # 起点是年份形态的区间（2019–2021）不受影响
    assert _year("Annual report 2019–2021 of the program.") == 2021


def test_pre1990_real_years_counted():
    """评审 E1 验收 4：下界放宽到 1900——1953 年 Taylor Cloze 是真实年份；
    <1900 仍不入选。"""
    assert _year("Wilson L Taylor. 1953. Cloze procedure: A new tool for measuring readability.") == 1953
    assert _year("Conference proceedings, 1968.") == 1968
    assert _year("An 1898 monograph on electricity.") == 0, "低于 1900 不入选"


def test_no_year_records_zero():
    """无任何可信年份 → 0（未知；时序语义按未知处理，不猜入库年）。"""
    assert _year("No year information at all in this entry.") == 0
    assert _year("") == 0


def test_future_year_beyond_next_is_ignored():
    """超明年份（OCR 噪声如 2084）不算。"""
    assert _year("Shazeer et al. Fast Transformer Decoding. page 2084. 2019.") == 2019


def test_parse_references_uses_ref_year():
    """端到端：_parse_references 的 year 字段走新规则。"""
    text = (
        "[1] Dai, Z. Transformer-XL. arXiv:1901.02860.\n"
        "[2] Some Author. A Fine Title of Substance. Venue, 2019.\n"
        "[3] Other Author. Another Title of Substance Here. 1988.")
    refs = _parse_references(text)
    assert refs[0]["year"] == 2019, "arXiv 1901 → 2019（旧规则误记 1901）"
    assert refs[1]["year"] == 2019
    assert refs[2]["year"] == 1988, "下界 1900 → 1988 是真实年份（评审 E1）"
