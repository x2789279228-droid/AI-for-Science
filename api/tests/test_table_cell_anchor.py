"""V7 多模态证据校验单测：cell 级溯源 / 表格引文修正 / 读数护栏（0 次 LLM）。

验收口径（纵向拓展方针 V7）：
- 表格 chunk 引文剥合成前缀（compare_cell_quote 败因），quote=原行文本（逐字）；
- cell_row/cell_col/cell_text 随格与锚点下发，失败回退如实标 cell_anchor_fallback；
- 读数护栏：图说明读数的数字未经佐证进入答案 → readout_guardrail + 降 needs_check；
  图注/正文有同样的数 → 不触发（不误杀合法引用）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.tools.impls import _align_dimension
from app.parsing.tables import find_cell, parse_md_table, strip_table_prefix
from app.rag.verify import figure_readout_guard

TABLE_CHUNK = ("[表格 t3 · 2 Results · §Exp]\n上文：We compare on WMT.\n"
               "| Model | BLEU |\n|---|---|\n| Base | 27.3 |\n| Big | 28.4 |")


def test_strip_table_prefix():
    body = strip_table_prefix(TABLE_CHUNK)
    assert body.startswith("| Model |") and "[表格" not in body and "上文" not in body


def test_find_cell_by_header_column():
    headers, rows = parse_md_table(strip_table_prefix(TABLE_CHUNK))
    loc = find_cell(headers, rows, ["bleu"])
    assert loc is not None
    _ri, ci, cell, row_text = loc
    assert ci == 1 and cell == "27.3" and row_text == "Base | 27.3"
    assert find_cell(headers, rows, ["不存在的词"]) is None


def test_align_dimension_cell_quote():
    """表格命中的格引文=原行文本（无合成前缀），cell_row/cell_col 落格。"""
    ev = [{"aspect": "BLEU", "paper_id": "p1", "kind": "table",
           "text": TABLE_CHUNK, "chunk_id": "c_t", "page": 5,
           "section_path": "Exp", "block_ids": ["t3"], "bbox": [0.1, 0.1, 0.9, 0.9],
           "score": 1.0}]
    out = _align_dimension(ev, ["p1"])
    cell = out["rows"][0]["cells"][0]
    assert cell["found"] is True
    assert cell["quote"].startswith("Base | 27.3"), f"引文应为原行文本，实得 {cell['quote']}"
    assert "[表格" not in cell["quote"]
    assert cell["cell_row"] == 0 and cell["cell_col"] == 1 and cell["cell_text"] == "27.3"
    assert "cell_anchor_fallback" not in cell


def test_align_dimension_fallback_marked():
    """表头无特征词命中 → 回退表体 quote 并如实标 cell_anchor_fallback。"""
    ev = [{"aspect": "训练时长", "paper_id": "p1", "kind": "table",
           "text": TABLE_CHUNK, "chunk_id": "c_t", "page": 5,
           "section_path": "Exp", "block_ids": ["t3"], "bbox": [], "score": 1.0}]
    out = _align_dimension(ev, ["p1"])
    cell = out["rows"][0]["cells"][0]
    assert cell["cell_anchor_fallback"] is True
    assert "[表格" not in cell["quote"] and "上文" not in cell["quote"]


# ---------------- 读数护栏 ----------------

FIG_CHUNK = ("[图 3 · p5 · §Exp] Figure 3: results.\n"
             "图说明（模型生成）：the bar reaches 31.7 on the y-axis")
CORPUS_CHUNK = "The big model reaches 28.4 BLEU (WMT 2014)."


def _eid_map() -> dict[int, dict]:
    return {1: {"text": FIG_CHUNK, "page": 4, "chunk_id": "c_fig",
                "paper_id": "p1", "kind": "figure", "figure_id": "f3"},
            2: {"text": CORPUS_CHUNK, "page": 6, "chunk_id": "c_body",
                "paper_id": "p1"}}


def test_readout_guard_triggers_on_unverified_readout():
    answer = "该方法达到 31.7 的峰值 [E1]。"
    claims = [{"text": "该方法达到 31.7 的峰值", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c_fig", "page": 5,
                            "quote": "31.7"}]}]
    out, guards = figure_readout_guard(answer, claims, _eid_map())
    assert any(g.startswith("readout_guardrail:") for g in guards)
    assert out[0]["status"] == "needs_check"
    assert out[0]["unverified_readout"] == ["31.7"]


def test_readout_guard_not_triggered_when_corroborated():
    """数字在正文证据里同样出现 → 合法引用，不触发。"""
    answer = "The big model reaches 28.4 BLEU [E2]。"
    claims = [{"text": "The big model reaches 28.4 BLEU", "status": "supported",
               "support": [{"eid": "E2", "chunk_id": "c_body", "page": 6,
                            "quote": "28.4"}]}]
    out, guards = figure_readout_guard(answer, claims, _eid_map())
    assert guards == []
    assert out[0]["status"] == "supported"


def test_readout_guard_corroborated_by_caption():
    """数字在被引图的图注（head 部分，非读数）里 → 不触发。"""
    fig = "[图 4 · p7 · §Exp] Figure 4: accuracy 92.1%.\n图说明（模型生成）：bar at 92.1"
    em = {1: {"text": fig, "page": 6, "chunk_id": "c_f2", "paper_id": "p1",
              "kind": "figure", "figure_id": "f4"}}
    answer = "准确率为 92.1% [E1]。"
    claims = [{"text": "准确率为 92.1%", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c_f2", "page": 7, "quote": "92.1"}]}]
    out, guards = figure_readout_guard(answer, claims, em)
    assert guards == []
    assert out[0]["status"] == "supported"


def test_strip_multiline_table_head():
    """长标题跨行的合成前缀必须剥净（r4 全量轮实测：单行正则漏剥 → fallback 降级）。"""
    raw = ("[表格 t3 · 3 · Table 3: Variations on the Transformer architecture. "
           "Unlisted values are identical to those of the base\nmodel. All metrics on dev.]\n"
           "上文：We compare on WMT.\n| Model | BLEU |\n|---|---|\n| Big | 28.4 |")
    body = strip_table_prefix(raw)
    assert body.startswith("| Model |"), repr(body[:60])
    assert "[表格" not in body and "上文" not in body and "Variations" not in body
    # 端到端：剥净后表头列定位恢复
    headers, rows = parse_md_table(body)
    loc = find_cell(headers, rows, ["bleu"])
    assert loc is not None and loc[2] == "28.4"
