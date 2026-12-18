"""S1-2/S1-3 分块锚点与同名章节回归（分级索引前置缺陷修复）。

场景取自真实损伤（docs/acceptance/tiered-index-s0/）：
  ① 重叠尾巴伪块继承页码——UDL 现网 88 处偏差>3 页、全书视图 Summary 143 块
     标 p50 正文 p125+；
  ② 同名 section_path 跨书拼块——导言 1.2 小节与第 12 章同名（p20 vs p282），
     全书视图 8 处块页跨 200+ 页拼接；
  ③ 概览块页码错位——标 p282 的概览引用 p20 正文（2 处）。
"""
from __future__ import annotations

from app.rag.chunking import SECTION_GAP_PAGES, chunk_docir

BBOX = [0.1, 0.1, 0.9, 0.2]


def _blk(bid: str, text: str, page: int, sp: str, type_: str = "paragraph") -> dict:
    return {"id": bid, "type": type_, "text": text, "page": page,
            "section_path": sp, "bbox": BBOX}


def _docir(blocks: list[dict], toc: list[dict] | None = None) -> dict:
    return {"meta": {"title": "T"}, "blocks": blocks, "tables": [],
            "figures": [], "toc": toc or []}


def test_overlap_tail_does_not_inherit_previous_page():
    """S1-2：换块后新块的真实正文全在新页时，页锚取真实正文（p11），不再继承
    重叠尾巴伪块的 p10；block_ids 仍含上一块 id（尾巴溯源）。"""
    b1 = _blk("b1", "alpha body sentence. " * 23, 10, "S")    # ~500 字
    b2 = _blk("b2", "padding tail sentence. " * 16, 10, "S")  # ~350 字，与 b1 同批
    b3 = _blk("b3", "beta body sentence. " * 10, 11, "S")     # ~210 字，推过 TARGET 触发换块
    chunks = [c for c in chunk_docir(_docir([b1, b2, b3])) if c["kind"] == "detail"]
    assert len(chunks) == 2, f"应恰好切出 2 块，实际 {len(chunks)}"
    first, second = chunks
    assert first["page"] == 10 and first["pages"] == [10]
    assert second["page"] == 11, f"第二块页锚必须是真实正文页 11，实际 {second['page']}"
    assert second["pages"] == [11], "pages 不得含继承的 p10"
    assert "b2" in second["block_ids"], "重叠尾巴的溯源 id 必须保留"
    assert "beta body" in second["text"]


def test_same_name_section_splits_by_page_gap():
    """S1-3：同名 section 页断档超阈另起一组——p20 与 p282 的块不得拼进同一 chunk。"""
    blocks = [
        _blk("i1", "intro unsupervised text. " * 10, 20, "Unsupervised learning"),
        _blk("i2", "intro more text. " * 10, 21, "Unsupervised learning"),
        _blk("c1", "chapter twelve body text. " * 10, 282, "Unsupervised learning"),
        _blk("c2", "chapter twelve more. " * 10, 283, "Unsupervised learning"),
    ]
    chunks = [c for c in chunk_docir(_docir(blocks)) if c["kind"] == "detail"]
    assert chunks, "应有 chunk 产出"
    for c in chunks:
        span = max(c["pages"]) - min(c["pages"])
        assert span <= SECTION_GAP_PAGES, f"拼块回归：{c['block_ids']} 页跨 {span}"
    early = [c for c in chunks if min(c["pages"]) < 100]
    late = [c for c in chunks if min(c["pages"]) >= 100]
    assert early and late, "前后两组都必须有独立 chunk"


def test_summary_binds_to_toc_nearest_group():
    """S1-3：level-1 toc 在 p282 的「Unsupervised learning」概览必须绑定 p282 组，
    引用第 12 章正文，而不是导言小节（旧行为引用 p20）。"""
    blocks = [
        _blk("i1", "intro generative preview words here. " * 10, 20, "Unsupervised learning"),
        _blk("c1", "chapter twelve clustering content. " * 10, 282, "Unsupervised learning"),
        _blk("c2", "chapter twelve representatives. " * 10, 283, "Unsupervised learning"),
    ]
    toc = [{"level": 1, "title": "Unsupervised learning", "page": 282}]
    chunks = chunk_docir(_docir(blocks, toc))
    summaries = [c for c in chunks if c["kind"] == "summary"]
    assert len(summaries) == 1, "同名两组只应产出一处概览"
    s = summaries[0]
    assert s["page"] == 282
    assert "chapter twelve" in s["text"], "概览正文必须来自 p282 组"
    assert "intro generative" not in s["text"], "不得引用导言小节文本"
    assert all(b.startswith("c") for b in s["block_ids"]), "回填块 id 必须全部来自 p282 组"


def test_summary_skipped_when_no_group_near_toc():
    """S1-3：组页距 toc 超容差 → 不产概览（宁缺毋错）。"""
    blocks = [_blk("b1", "distant body text here. " * 10, 5, "Odd Chapter")]
    toc = [{"level": 1, "title": "Odd Chapter", "page": 300}]
    chunks = chunk_docir(_docir(blocks, toc))
    assert not [c for c in chunks if c["kind"] == "summary"]


def test_normal_single_section_summary_unchanged():
    """回归：单组常规场景的概览产出与旧行为一致（页距容差内）。"""
    blocks = [_blk("b1", "regular chapter body. " * 10, 54, "Deep neural networks")]
    toc = [{"level": 1, "title": "Deep neural networks", "page": 54}]
    chunks = chunk_docir(_docir(blocks, toc))
    s = [c for c in chunks if c["kind"] == "summary"]
    assert len(s) == 1 and s[0]["page"] == 54 and "regular chapter" in s[0]["text"]
