"""参考文献年份解析（时序生态第 1 步）：arXiv 编号定年 + 尾部年份规则回归。

误解析根因（改造清单 §二#6）：旧正则取 raw 串第一个 19xx/20xx——arXiv 编号
`1907.11692` 被记成 1907 年；本组用例锁定新规则四类行为。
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
    """无编号：剔除 arXiv/DOI 片段后取最后一个 1990…明年 的年份。"""
    assert _year("Devlin. BERT. NAACL, 2019.") == 2019
    assert _year("A note, 1992, and something later published in 2014.") == 2014
    # DOI 片段里的数字不当年份（10.1234/2019.x 形态被剔除）
    assert _year("Some Title. https://doi.org/10.1234/2019.abc. Journal 2020.") == 2020


def test_out_of_range_years_are_ignored():
    """<1990 的历史年份（如「since 1953」）不入选；取范围内最后一个。"""
    assert _year("Classic method since 1953, modern variant 2018.") == 2018
    assert _year("Conference proceedings, 1968.") == 0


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
    assert refs[2]["year"] == 0, "1988 < 1990 下限 → 取不到可信年份，记 0"
