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


# ---- F2（修复一轮）：跨行表头剥离 + 中文维度特征词 + verify 共用 ----

# 真实形态：表头从 PDF 抽出跨多行，[表格 头跨行，] 在第二行
MULTILINE_TABLE = (
    "[表格 t3 · 3 · Table 3: Variations on the Transformer architecture. Unlisted\n"
    "values are identical to those of the base model · §7 Conclusion]\n"
    "上文：we compared the model on WMT 2014\n"
    "|  | dmodel N | dff | h | params ×106 | BLEU (dev) |\n"
    "|---|---|---|---|---|---|\n"
    "| base | 6 | 512 | 8 | 65 | 27.3 |\n"
    "| big | 6 | 1024 | 16 | 213 | 28.4 |\n"
)


def test_strip_multiline_table_header_and_prev_lines():
    body = strip_table_prefix(MULTILINE_TABLE)
    assert "[表格" not in body and "Table 3:" not in body
    assert "上文：" not in body
    assert body.startswith("|  | dmodel N |")


def test_strip_header_without_closing_bracket_removes_all_header():
    broken = ("[表格 t9 · 2 · Caption without close bracket\n"
              "| A | B |\n"
              "|---|---|\n"
              "| 1 | 2 |\n")
    body = strip_table_prefix(broken)
    assert "[表格" not in body and "Caption" not in body
    assert body.startswith("| A | B |")


def test_strip_keeps_text_without_synthetic_header():
    """没有 [表格 合成头的文本不是「头 + 表」形态：只删「上文：」行，其余原样保留。
    这个函数也服务证据文本（verify._support_evidence_text）——无 | 行时不能剥成空串，
    表前的说明文字也不能丢（F2 初版这两处都退化了，同旧实现保持一致）。"""
    no_table = "Table 3: caption only\nsecond line"
    assert strip_table_prefix(no_table) == no_table
    noted = "Note: values in ms.\n| a | b |\n|---|---|\n| 1 | 2 |"
    assert strip_table_prefix(noted) == noted
    assert strip_table_prefix("上文：x\n| a |\n|---|---|\n| 1 |") == "| a |\n|---|---|\n| 1 |"
    assert strip_table_prefix("") == ""


def test_strip_header_after_leading_blank_lines():
    """调用方用 lstrip().startswith("[表格") 判断是否走这里——前导空行不算「没有头」。"""
    body = strip_table_prefix("\n\n" + MULTILINE_TABLE)
    assert "[表格" not in body and "Table 3:" not in body
    assert body.startswith("|  | dmodel N |")


def test_cell_terms_chinese_dimension_matches_table_header():
    from app.agents.tools.impls import _aspect_terms, _cell_terms
    terms = _cell_terms("参数量")
    assert any(t in ("params", "parameters", "param") for t in terms), terms
    headers, rows = parse_md_table(strip_table_prefix(MULTILINE_TABLE))
    loc = find_cell(headers, rows, terms)
    assert loc is not None
    ri, ci, cell, row_text = loc
    assert ci == 4 and cell == "65" and ri == 0
    assert row_text.startswith("base | 6") and "65" in row_text
    # _aspect_terms 本身不动（_weak_match 服务；中文维度仍为空）
    assert _aspect_terms("参数量") == []


def test_align_dimension_multiline_table_quote_clean():
    ev = [{"aspect": "参数量", "paper_id": "p1", "kind": "table",
           "text": MULTILINE_TABLE, "chunk_id": "c_ml", "page": 5,
           "section_path": "Exp", "block_ids": ["t3"], "bbox": [], "score": 1.0}]
    out = _align_dimension(ev, ["p1"])
    cell = out["rows"][0]["cells"][0]
    assert cell["found"] is True
    assert "[表格" not in cell["quote"] and "上文" not in cell["quote"]
    assert cell["quote"].startswith("base | 6") and "65" in cell["quote"]
    assert cell.get("cell_anchor_fallback") is not True


def test_support_evidence_text_strips_multiline_table_prefix():
    from app.rag.verify import _support_evidence_text, quote_coverage
    eid_map = {1: {"text": MULTILINE_TABLE, "page": 4, "chunk_id": "c_ml"}}
    s = {"eid": "E1", "quote": "| base | 6 | 512 | 8 | 65 | 27.3 |"}
    txt = _support_evidence_text(s, eid_map)
    assert "[表格" not in txt and "上文：" not in txt
    assert txt.startswith("|  | dmodel N |")
    assert quote_coverage(s["quote"], txt) >= 0.85


def test_align_dimension_fallback_quote_has_no_prefix():
    """中文维度未命中 -> 回退 body[:200]，body 已无前缀（F2 验收）。"""
    ev = [{"aspect": "训练时长", "paper_id": "p1", "kind": "table",
           "text": MULTILINE_TABLE, "chunk_id": "c_ml", "page": 5,
           "section_path": "Exp", "block_ids": ["t3"], "bbox": [], "score": 1.0}]
    out = _align_dimension(ev, ["p1"])
    cell = out["rows"][0]["cells"][0]
    assert cell.get("cell_anchor_fallback") is True
    assert "[表格" not in cell["quote"] and "上文" not in cell["quote"]


def test_strip_multiline_table_head():
    """长标题跨行的合成前缀必须剥净（r4 全量轮实测：单行正则漏剥 → fallback 降级）。

    与主线 5e1a76d5 新增的同名用例逐字相同（那个会话独立修了同一个函数，合并时
    tables.py / 本文件会冲突）：在这里原样收下，解冲突时两个文件都取本分支的版本即可，
    主线那边的断言不会丢。"""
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
