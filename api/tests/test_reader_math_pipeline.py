"""阅读器公式显示链路回归：MinerU 行内公式 content 兜底/间距、分句不切碎公式、译文缓存 src_hash 过滤。"""
from __future__ import annotations

import json
import time

from app import db, translate
from app.parsing.mineru_engine import _block_text


def _span(kind: str, content: str, latex: str | None = None) -> dict:
    sp: dict = {"type": kind, "content": content}
    if latex is not None:
        sp["latex"] = latex
    return sp


def _blk(spans: list[dict]) -> dict:
    return {"type": "text", "lines": [{"spans": spans}]}


def test_mineru_inline_equation_content_fallback_and_spacing():
    # 与 JVT 真实 middle.json 一致：行在公式边界切 text span，inline_equation 只有 content，无 latex
    blk = _blk([
        _span("text", "Following this formulation, JVT predicts clean video"),
        _span("inline_equation", "\\scriptstyle { \\hat { x } } _ { 0 }"),
        _span("text", "from noisy pixels"),
        _span("inline_equation", "x _ { t }"),
        _span("text", ":"),
    ])
    text = _block_text(blk)
    assert "$\\scriptstyle { \\hat { x } } _ { 0 }$ from noisy pixels $x _ { t }$:" in text
    assert "video$" not in text and "$from" not in text and "pixels$" not in text
    assert "video\\scriptstyle" not in text and "}from" not in text

    # 公式紧跟连字符后缀（$m$-th）不插空格；标点前多余空格清理
    hyph = _block_text(_blk([
        _span("text", "denotes the"),
        _span("inline_equation", "m"),
        _span("text", "-th aligned modality"),
    ]))
    assert hyph == "denotes the $m$-th aligned modality"

    # 保护/回填往返：公式被占位符保护，恢复后逐字回到原 $...$
    protected, mapping = translate.protect(text)
    assert "$" not in protected
    restored, ok = translate.restore(protected, mapping)
    assert ok and restored == text


def test_mineru_inline_equation_adjacent_math_and_punctuation_and_latex_field():
    # 相邻两个行内公式之间必须补空格，避免 $a$$b$ 定界符粘连
    adjacent = _block_text(_blk([
        _span("inline_equation", "x _ { t }"),
        _span("inline_equation", "y _ { t }"),
    ]))
    assert adjacent == "$x _ { t }$ $y _ { t }$"
    protected, _ = translate.protect(adjacent)
    assert protected.count("⟦") == 2

    # 公式后标点前空格清理、and $c$ denotes 不粘连、中文紧邻公式不强加空格
    mixed = _block_text(_blk([
        _span("text", "where noise"),
        _span("inline_equation", "\\epsilon \\sim \\mathcal { N } (0, I)"),
        _span("text", " , level"),
        _span("inline_equation", "t \\in (0, 1]"),
        _span("text", ", and"),
        _span("inline_equation", "c"),
        _span("text", "denotes 参数"),
    ]))
    assert mixed == (
        "where noise $\\epsilon \\sim \\mathcal { N } (0, I)$, level "
        "$t \\in (0, 1]$, and $c$ denotes 参数"
    )

    # 兼容带 latex 字段的旧/其他引擎 span；已带 $ 的 content 不重复包 $$
    legacy = _block_text(_blk([
        _span("inline_equation", "", "\\alpha + \\beta"),
        _span("text", " and "),
        _span("inline_equation", "$\\gamma$"),
    ]))
    assert legacy == "$\\alpha + \\beta$ and $\\gamma$"

    # 纯文本跨粗体/样式 span 拼接保持原行为（不插入多余空格）
    pure = _block_text({"lines": [{"spans": [_span("text", "trans"), _span("text", "former")]}]})
    assert pure == "transformer"


def test_split_sentences_spans_never_cuts_inside_math():
    text = (
        "First loss $\\mathcal{L}(x) = \\mathrm{argmin}_{i} \\; a_{i}.\\; b$ drops to 0.5. "
        "Second sentence uses $e^{i\\pi} + 1 = 0$ cleanly."
    )
    spans = translate._split_sentences_spans(text)
    pieces = [text[s:e] for s, e in spans]
    assert len(pieces) == 2, pieces
    # 具体切分结果：公式内的句点不切，公式外的句点正常切（逐字保留原文）
    assert pieces == [
        "First loss $\\mathcal{L}(x) = \\mathrm{argmin}_{i} \\; a_{i}.\\; b$ drops to 0.5.",
        "Second sentence uses $e^{i\\pi} + 1 = 0$ cleanly.",
    ]
    for p in pieces:
        assert p.count("$") % 2 == 0
    for s, e in spans:
        # 边界不在一对 $ 内：边界前未闭合 $ 数为偶数
        before = text[:s]
        assert before.count("$") % 2 == 0
        assert text[:e].count("$") % 2 == 0
    # 区间覆盖全文：首区间从 0 起、末区间到文末，相邻区间之间只隔空白（不丢句）
    assert spans[0][0] == 0 and spans[-1][1] == len(text)
    assert all(not text[spans[i][1]:spans[i + 1][0]].strip() for i in range(len(spans) - 1))

    # 中文分句符号落在公式内也不切
    zh = "第一式 $\\alpha 。 \\beta$ 保持不变。第二句独立。"
    zspans = translate._split_sentences_spans(zh)
    assert len(zspans) == 2
    assert all(zh[:e].count("$") % 2 == 0 for _, e in zspans)


def _insert_tr(paper: str, bid: str, text: str, src_hash: str, tr_text: str) -> None:
    align = {"pairs": [{"src": text, "dst": tr_text, "confidence": 0.9,
                        "src_span": [0, len(text)], "dst_span": [0, len(tr_text)],
                        "n_src": 1, "n_dst": 1}],
             "unmatched_src": [], "unmatched_dst": [],
             "unmatched_src_spans": [], "unmatched_dst_spans": [],
             "n_src": 1, "n_dst": 1, "method": "dp"}
    with db.tx() as c:
        c.execute(
            "INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
            "alignment_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (paper, bid, "zh|academic", tr_text, src_hash, 1,
             json.dumps(align, ensure_ascii=False), time.time()))


def test_cached_translations_src_hash_filter_and_endpoint(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    db.init_db()
    pid = f"p_srccheck_{int(time.time() * 1000)}"
    old_src = "Old source text $x$"
    new_src = "New longer source text with $x _ { t }$ fixed."
    other_src = "Other block remains."
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id=?", (pid,))
    try:
        _insert_tr(pid, "b1", old_src, translate.src_hash(old_src), "旧译文 $x$")
        _insert_tr(pid, "b2", other_src, translate.src_hash(other_src), "不变的译文")
        docir = {"blocks": [
            {"id": "b1", "type": "paragraph", "text": new_src},
            {"id": "b2", "type": "paragraph", "text": other_src},
        ]}
        hashes = translate.current_src_hashes(docir)

        # 不带过滤参数保持原 DB 直读语义；带过滤后 b1 旧译文（含旧 alignment）被滤掉
        assert set(translate.cached_translations(pid)) == {"b1", "b2"}
        filtered = translate.cached_translations(pid, current_src_hashes=hashes)
        assert "b1" not in filtered and filtered["b2"]["text"] == "不变的译文"

        monkeypatch.setattr(translate, "load_blocks", lambda p: docir)
        r = TestClient(app).get(f"/api/papers/{pid}/translation")
        assert r.status_code == 200
        blocks = r.json()["blocks"]
        assert "b1" not in blocks and blocks["b2"]["alignment"]["n_src"] == 1
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM translations WHERE paper_id=?", (pid,))


def test_caption_inline_math_and_safe_truncation():
    from app.parsing import mineru_engine

    blk = {"type": "image_caption", "lines": [{"spans": [
        {"type": "text", "content": "Figure 2: clean video "},
        {"type": "inline_equation", "content": r"\scriptstyle \hat{x}_{0}"},
        {"type": "text", "content": " and noise "},
        {"type": "inline_equation", "content": r"x_{t}"},
    ]}]}
    t = mineru_engine._block_text(blk)
    assert t == r"Figure 2: clean video $\scriptstyle \hat{x}_{0}$ and noise $x_{t}$"
    assert mineru_engine._cap_caption("短图注", 200) == "短图注"
    capped = mineru_engine._cap_caption("a" * 195 + " " + r"$x_{t}$ tail", 200)
    assert "$" not in capped and capped.count("$") % 2 == 0
