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


# ---- V7（修复二轮）：按主体选行 / 跳过伪表头 / 列择优 / 占位符 / 行同义词 ----
#
# 旧 find_cell 只区分列、不区分行：特征词命中表头列后固定取「该列第一个非空的行」。行是不同
# 模型 / 配置的表，只要问的不是第一行就取错（G2 行列全对 3/32）。下面每个用例对应一条机制。


def _md(chunk: str) -> tuple[list[str], list[list[str]]]:
    return parse_md_table(strip_table_prefix(chunk))


def _locate(chunk: str, aspect: str) -> tuple[int, int, str, str] | None:
    from app.agents.tools.impls import _cell_terms, _row_terms
    headers, rows = _md(chunk)
    return find_cell(headers, rows, _cell_terms(aspect), aspect=aspect, row_terms=_row_terms(aspect))


def test_find_cell_selects_row_by_subject():
    """维度里没被列用掉的词拿来选行：「Base 的 GLUE 分数」取 Base 那行，不是第一行。"""
    chunk = ("[表格 t4 · 2 · Table 4: GLUE test results · §5]\n"
             "| Model | Params | GLUE |\n|---|---|---|\n"
             "| Tiny | 14M | 71.4 |\n| Base | 110M | 79.9 |\n| Large | 340M | 81.9 |")
    loc = _locate(chunk, "Base 的 GLUE 分数")
    assert loc is not None and loc[:3] == (1, 2, "79.9"), loc
    assert loc[3] == "Base | 110M | 79.9"
    # 没给维度原文 → 仍是第一个有值的行（旧口径，只传 terms 的调用方不受影响）
    headers, rows = _md(chunk)
    assert find_cell(headers, rows, ["glue"])[:3] == (0, 2, "71.4")


def test_find_cell_skips_second_level_header_row():
    """数据区顶部的二级表头行不是数据：并入表头文本，返回的行下标仍指原始 rows。"""
    chunk = ("[表格 t5 · 3 · Table 5: QA results · §6]\n"
             "| Model | SQuAD | SQuAD | WikiHop |\n|---|---|---|---|\n"
             "| Model | EM | F1 | MCQ |\n"
             "| RoBERTa | 74.1 | 83.6 | 72.4 |\n| Longformer | 75.8 | 84.6 | 75.0 |")
    loc = _locate(chunk, "Longformer 的 SQuAD F1")
    assert loc is not None and loc[:3] == (2, 2, "84.6"), loc
    assert loc[3] == "Longformer | 75.8 | 84.6 | 75.0"


def test_find_cell_skips_duplicated_header_row():
    """表头行在数据区重复一遍（PDF 分页重复表头）→ 不是数据。"""
    chunk = ("[表格 t6 · 2 · Table 6 · §7]\n"
             "| Model | BLEU | Params |\n|---|---|---|\n| Model | BLEU | Params |\n"
             "| Base | 27.3 | 65M |\n| Big | 28.4 | 213M |")
    loc = _locate(chunk, "参数量")
    assert loc is not None and loc[:3] == (1, 2, "65M"), loc


def test_find_cell_skips_group_title_rows():
    """跨列分组标题（整行重复同一个词）与节标题（只有第一格有值）都不是数据行。"""
    chunk = ("[表格 t7 · 4 · Table 7 · §8]\n"
             "| Model | MNLI | SQuAD | RACE |\n|---|---|---|---|\n"
             "| Our implementation | Our implementation | Our implementation | Our implementation |\n"
             "| Segment enwik8 |  |  |  |\n"
             "| SEGMENT-PAIR | 84.0 | 90.4 | 64.2 |\n| SENTENCE-PAIR | 82.9 | 88.7 | 63.0 |\n"
             "| Our implementation | Our implementation | Our implementation | Our implementation |\n")
    loc = _locate(chunk, "MNLI-m 准确率")
    assert loc is not None and loc[:3] == (2, 1, "84.0"), loc
    from app.parsing.tables import _split_table_rows
    headers, rows = _md(chunk)
    assert _split_table_rows(headers, rows)[1] == [2, 3]


def test_find_cell_prefers_metric_column_over_row_label_column():
    """维度里的词两列都是表头时，取位置最靠后的指标列（「bsZ=8K 模型 MNLI-m 准确率」）。"""
    chunk = ("[表格 t8 · 2 · Table 8 · §9]\n"
             "| bsZ | steps | MNLI-m |\n|---|---|---|\n"
             "| 256 | 1M | 84.7 |\n| 2K | 125K | 85.2 |\n| 8K | 31K | 84.6 |")
    loc = _locate(chunk, "bsZ=8K 模型 MNLI-m 准确率")
    assert loc is not None and loc[:3] == (2, 2, "84.6"), loc


def test_find_cell_whole_header_wins_tie():
    """并列命中时整列名恰是特征词的列优先（'Score' 对 'WNLI Avg.*'）。"""
    chunk = ("[表格 t9 · 3 · Table 9 · §4]\n"
             "| Model | WNLI | WNLI Avg.* | Score |\n|---|---|---|---|\n"
             "| BERT | 65.1 | 79.8 | 80.5 |\n| RoBERTa | 89.0 | 88.1 | 88.1 |")
    loc = _locate(chunk, "BERT 的 GLUE 平均得分")
    assert loc is not None and loc[:3] == (0, 3, "80.5"), loc


def test_find_cell_subject_by_size_with_unit():
    """主体用带单位的数字说（「8.3B」）：格里的「8.3」算对得上；并列列里这一列是在选行，
    取值让给另一列（层数）。"""
    chunk = ("[表格 t10 · 3 · Table 10 · §2]\n"
             "| Hidden Size | Layers | Params |\n|---|---|---|\n"
             "| 1536 | 40 | 1.2 |\n| 3072 | 72 | 8.3 |")
    loc = _locate(chunk, "8.3B 参数模型的层数")
    assert loc is not None and loc[:3] == (1, 1, "72"), loc


def test_find_cell_row_synonyms_select_method_row():
    """中文说的「方法 / 部件」，表里是英文行标签：'前馈层' → Feed-Forward 行；'LM' 与
    'Language model' 是同一个东西，两处都出现的行才是（同分的取靠前的会错）。"""
    ops = ("[表格 t11 · 2 · Table 11 · §3]\n"
           "| Operation | FLOPs per Token |\n|---|---|\n"
           "| Embed | 4d |\n| Attention | 2ndl |\n| Feed-Forward | 2nd²r |")
    loc = _locate(ops, "前馈层每token FLOPs")
    assert loc is not None and loc[:3] == (2, 1, "2nd²r"), loc
    arch = ("[表格 t12 · 2 · Table 12 · §3]\n"
            "| Architecture | Objective | SQuAD |\n|---|---|---|\n"
            "| Prefix LM | Denoising | 78.94 |\n| Language model | Denoising | 61.14 |\n"
            "| Prefix LM | LM | 76.87 |\n| Language model | LM | 53.81 |")
    loc = _locate(arch, "LM语言模型的SQuAD得分")
    assert loc is not None and loc[:3] == (3, 2, "53.81"), loc


def test_find_cell_placeholder_is_not_a_value():
    """'-'、'N/A' 表示没报，不算有值：继续往下找有值的行。"""
    chunk = ("[表格 t13 · 2 · Table 13 · §5]\n"
             "| Model | SQuAD F1 | CNN/DM PPL |\n|---|---|---|\n"
             "| BERT Base | 88.5 | - |\n| Masked LM | 90.0 | 7.06 |\n| Unilm | N/A | 5.83 |")
    loc = _locate(chunk, "BERT Base 的 CNN/DM PPL")
    assert loc is not None and loc[:3] == (1, 2, "7.06"), loc


def test_cell_terms_second_round_synonyms():
    from app.agents.tools.impls import _cell_terms, _row_terms
    assert any(t.startswith("pretrain") for t in _cell_terms("Longformer 是否预训练"))
    assert {"learning rate", "lr"} <= set(_cell_terms("GPT-3 XL 学习率"))
    assert "epoch" in _cell_terms("ViT-B/16 训练轮数")
    assert "score" in _cell_terms("GLUE 平均得分")
    assert _cell_terms("层数") == ["layers", "#l", "layer"]      # 没提到的概念不带入
    assert _row_terms("前馈层每token FLOPs") == ["feed-forward", "feedforward", "ffn"]
    assert _row_terms("参数量") == []


def test_align_dimension_passes_aspect_to_cell_anchor():
    """生产路径：_align_dimension 的 quote 是主体那一行的原文，不是第一行。"""
    ev = [{"aspect": "Big 的 BLEU 分数", "paper_id": "p1", "kind": "table",
           "text": TABLE_CHUNK, "chunk_id": "c_t", "page": 5,
           "section_path": "Exp", "block_ids": ["t3"], "bbox": [], "score": 1.0}]
    cell = _align_dimension(ev, ["p1"])["rows"][0]["cells"][0]
    assert cell.get("cell_anchor_fallback") is not True
    assert cell["cell_row"] == 1 and cell["cell_col"] == 1 and cell["cell_text"] == "28.4"
    assert cell["quote"] == "Big | 28.4"


# ---- V7（修复二轮·留出集之后）：转置表 / 分节表 / 叶子表头 / 表头对齐 / 缩写二级表头 ----
#
# 第一批留出集（同批论文里没进金标的其它表）上 27/32 的开发集数字掉到 13/32，暴露出五类
# 通用缺口。这里每个机制一个合成表（不是照抄留出集的表）。


def test_find_cell_transposed_table_selects_row_by_concept():
    """超参数表是转置的：行是参数、列是模型。命中列的全是维度里的 token（模型名）时，中文
    概念的同义词说的是行标签。"""
    hp = ("[表格 t14 · 3 · Table 14: Hyper-parameters · §B]\n"
          "| Hyper-parameter | Small | Base |\n|---|---|---|\n"
          "| Number of layers | 12 | 12 |\n| Learning Rates | 5e-5 | 3e-5 |\n| Batch Size | 32 | 64 |")
    loc = _locate(hp, "Base 的学习率")
    assert loc is not None and loc[:3] == (1, 2, "3e-5"), loc
    loc = _locate(hp, "Base 的层数")
    assert loc is not None and loc[:3] == (0, 2, "12"), loc


def test_find_cell_section_title_selects_row():
    """分节表：同一个模型名出现两次，靠上面的节标题（跨列分组行）区分「集成」那一段。"""
    sec = ("[表格 t15 · 2 · Table 15 · §5]\n"
           "| Model | MNLI | RTE |\n|---|---|---|\n"
           "| Single-task single-model on the dev set | Single-task single-model on the dev set | "
           "Single-task single-model on the dev set |\n"
           "| BERT | 86.6 | 70.4 |\n| RoBERTa | 90.2 | 86.6 |\n"
           "| Ensembles on the test set | Ensembles on the test set | Ensembles on the test set |\n"
           "| ALICE | 88.2 | 83.5 |\n| RoBERTa | 90.8 | 88.2 |")
    loc = _locate(sec, "集成 RoBERTa 的 RTE 准确率")
    assert loc is not None and loc[:3] == (5, 2, "88.2"), loc
    # 不提节：两行同分，取靠前的那行（不瞎猜）
    loc = _locate(sec, "RoBERTa 的 RTE 准确率")
    assert loc is not None and loc[0] == 2, loc


def test_find_cell_span_header_takes_leaf_column():
    """表头是「跨列格 + 叶子格」：命中跨列格还不算到位，紧跟的叶子格恰是维度里更靠后的词。"""
    span = ("[表格 t16 · 2 · Table 16 · §4]\n"
            "| SQuAD2.0 | EM | F1 |\n|---|---|---|\n"
            "| BERT | 78.98 | 81.77 |\n| RoBERTa | 86.5 | 89.4 |")
    loc = _locate(span, "BERT 的 SQuAD2.0 EM")
    assert loc is not None and loc[:3] == (0, 1, "78.98"), loc


def test_split_table_rows_drops_header_placeholders_to_align():
    """表头比数据行宽、空表头格去掉后恰好等宽：空格是合并单元格的占位，去掉才对得齐。"""
    from app.parsing.tables import _split_table_rows
    hp = ("[表格 t17 · 3 · Table 17 · §B]\n"
          "| Hyper-parameter |  | Small | Base |\n|---|---|---|---|\n"
          "| Learning Rates | 5e-5 | 3e-5 |\n| Batch Size | 32 | 64 |")
    headers, rows = _md(hp)
    texts, data, sections = _split_table_rows(headers, rows)
    assert texts == ["Hyper-parameter", "Small", "Base"] and data == [0, 1]
    assert sections == {0: "", 1: ""}      # 没有分组标题行 → 没有节
    loc = _locate(hp, "Base 的学习率")
    assert loc is not None and loc[:3] == (0, 2, "3e-5"), loc
    # 空表头格与数据行一一对应（行同样宽）时不能动：那是没写列名的真实列
    same = ("[表格 t18 · 2 · Table 18 · §B]\n"
            "| Model |  | GLUE |\n|---|---|---|\n| Base | 110M | 79.9 |")
    texts, _, _ = _split_table_rows(*_md(same))
    assert texts == ["Model", "", "GLUE"]


def test_find_cell_sub_header_with_abbrev_labels():
    """二级表头行是指标缩写（'R1'、'RL' 只有一个字母）：标签压数字的信号照样成立。"""
    ab = ("[表格 t19 · 3 · Table 19 · §6]\n"
          "| ELI5 | ELI5 | ELI5 |\n|---|---|---|\n"
          "|  | R1 | RL |\n"
          "| Seq2Seq | 28.3 | 22.8 |\n| BART | 30.6 | 24.3 |")
    loc = _locate(ab, "BART 的 ELI5 RL 得分")
    assert loc is not None and loc[:3] == (2, 2, "24.3"), loc


def test_tok_eq_rules():
    from app.parsing.tables import _tok_eq
    assert _tok_eq("ensembles", "ensemble")          # 单复数
    assert _tok_eq("jft300m", "jft") and _tok_eq("robertalarge", "roberta")   # 格内 token 以主体词开头
    assert _tok_eq("bert", "bert")
    assert not _tok_eq("albert", "bert")              # 不是后缀
    assert not _tok_eq("electra", "electra175m")      # 只认「格内 token 更长」一个方向
    assert not _tok_eq("ab", "a")                     # 主体词太短


def test_find_cell_subject_prefix_match_and_exact_beats_prefix():
    """主体词是行标签的前缀（'JFT' 对 'JFT-300M'）；前缀对上但整格不相等的那行不能赢过整格相等
    的行（'CIFAR100' 对 'CIFAR10'）。"""
    pre = ("[表格 t20 · 3 · Table 20 · §4]\n"
           "| Pre-train | ViT-B/16 | ViT-L/16 |\n|---|---|---|\n"
           "| ImageNet | 97.8 | 98.1 |\n| JFT-300M | 99.0 | 99.4 |")
    loc = _locate(pre, "JFT 的 ViT-B/16 准确率")
    assert loc is not None and loc[:3] == (1, 1, "99.0"), loc
    ds = ("[表格 t21 · 2 · Table 21 · §3]\n"
          "| Dataset | Steps | Base LR |\n|---|---|---|\n"
          "| CIFAR100 | 10000 | 0.001 |\n| CIFAR10 | 10000 | 0.01 |")
    loc = _locate(ds, "CIFAR10 训练步数")
    assert loc is not None and loc[:3] == (1, 1, "10000"), loc


def test_cell_terms_after_holdout_additions():
    from app.agents.tools.impls import _cell_terms, _row_terms
    assert "steps" in _cell_terms("CIFAR10 训练步数")
    assert "efficiency" in _cell_terms("缩放效率")
    assert "mask" in _cell_terms("Large 模型掩码比例")
    assert "ensemble" in _row_terms("集成 RoBERTa 的 RTE 准确率")
    assert "batch" in _cell_terms("SQuAD 批次大小")
    assert [t.lower() for t in _cell_terms("RoBERTa 的 RTE 准确率")] == ["roberta", "rte", "accuracy", "acc"]


# ---- V7（修复二轮·第二批留出集之后，最后一轮）：单个数字的列 / 行标签的内部部分 / 相邻两词拼接 ----


def test_find_cell_single_digit_column_token():
    """维度里单个数字（'r=8'）只认表头里整个 token 是它的列，不做子串（'r = 64' 里没有 8）。"""
    lr = ("[表格 t22 · 2 · Table 22 · §C]\n"
          "|  | Weight Type | r = 1 | r = 8 | r = 64 |\n|---|---|---|---|---|\n"
          "| WikiSQL | Wq | 68.8 | 70.4 | 70.0 |\n| MultiNLI | Wq | 90.7 | 90.7 | 90.7 |")
    loc = _locate(lr, "MultiNLI 的 r=8 得分")
    assert loc is not None and loc[:3] == (1, 3, "90.7"), loc


def test_find_cell_subject_matches_label_parts_and_word_pairs():
    """主体词是行标签里连字符后的部分（'ETC' 对 'BIGBIRD-ETC'，不能误中 BIGBIRD-ITC）；
    多词主体词对相邻两词的拼接（'learning rate' 对 'Peak Learning Rate'）。"""
    big = ("[表格 t23 · 2 · Table 23 · §D]\n"
           "| Model | Base | Large |\n|---|---|---|\n"
           "| RoBERTa | 1.846 | 1.496 |\n| BIGBIRD-ITC | 1.678 | 1.456 |\n| BIGBIRD-ETC | 1.611 | 1.274 |")
    loc = _locate(big, "ETC Large MLM 得分")
    assert loc is not None and loc[:3] == (2, 2, "1.274"), loc
    hp = ("[表格 t24 · 2 · Table 24 · §E]\n"
          "| Hyper-param | Base | Large |\n|---|---|---|\n"
          "| Warmup Steps | 24k | 30k |\n| Peak Learning Rate | 6e-4 | 4e-4 |\n"
          "| Learning Rate Decay | Linear | Linear |")
    loc = _locate(hp, "Large 的学习率")
    assert loc is not None and loc[:3] == (1, 2, "4e-4"), loc


# ---- V7（修复三轮）：强词优先列打分 / 数据列择优 / 词形去重 / 主体词总长破平 / 单数字主体 ----


def test_find_cell_column_strength_exact_beats_substring():
    """列打分：整列名恰是特征词（'RACE'）强于维度里只在别处当子串的词（'XLNet 的 RACE 准确率'
    里 RACE 列是模型名列、Acc 列才是数值 → 数据更像量值的那列赢；'5D-' 对 '5D+' 归一后同形，
    逐字相同的那列赢）。"""
    race = ("[表格 t25 · 2 · Table 25 · §A]\n"
            "| Model | RACE | Acc |\n|---|---|---|\n"
            "| XLNet | RACE | 85.4 |\n| BERT | RACE | 72.0 |")
    loc = _locate(race, "XLNet 的 RACE 准确率")
    assert loc is not None and loc[:3] == (0, 2, "85.4"), loc
    shot = ("[表格 t26 · 2 · Table 26 · §B]\n"
            "| Setting | 3D+ | 3D- | 5D+ | 5D- |\n|---|---|---|---|---|\n"
            "| GPT-3 Few-shot | 80.4 | 94.2 | 9.3 | 9.9 |")
    loc = _locate(shot, "Few-shot 5D- 准确率")
    assert loc is not None and loc[:3] == (0, 4, "9.9"), loc


def test_find_cell_header_token_exact_match_for_prefixed_header():
    """列名是「# Trainable」时，特征词 trainable 对得上列名 token（逐字相同）——
    「BitFit 可训练参数量」应取 # Trainable 列，不是旁边的 Parameters 列。"""
    cap = ("[表格 t27 · 2 · Table 27 · §C]\n"
           "| Model & Method | # Trainable | Parameters |\n|---|---|---|\n"
           "| RoBbase (FT)* | 125.0M | 110M |\n| RoBbase (BitFit)* | 0.1M | 0.1M |")
    loc = _locate(cap, "BitFit 可训练参数量")
    assert loc is not None and loc[:3] == (1, 1, "0.1M"), loc


def test_find_cell_same_word_forms_deduped():
    """同一列里同词的形态变化（param / params / parameters）只算强的那一个，不重复计分：
    左列是「Parameters (params)」三个词形都命中，右列是整列名恰好 'Param'——去重后右列赢。"""
    from app.parsing.tables import _match_columns, _split_table_rows
    headers, rows = _md(
        "[表格 t28 · 2 · Table 28 · §D]\n"
        "| Method | Parameters (params) | Param |\n|---|---|---|\n"
        "| A | 1M | 2 |")
    ht, data, _ = _split_table_rows(headers, rows)
    terms = ["params", "parameters", "param"]
    pos = {t: "params".find(t) for t in terms}
    matched = _match_columns(ht, terms, pos, rows, data)
    assert matched and matched[0][0] == 2, matched


def test_find_cell_subheader_candidate_dropped_when_nested():
    """两级表头 ['ELI5', 'ELI5 R1', 'ELI5 RL']：命中词是别的候选的真子集且列名被包住 →
    不参加评选，问 RL 取最后那列。"""
    ab = ("[表格 t29 · 3 · Table 29 · §E]\n"
          "| ELI5 | ELI5 R1 | ELI5 RL |\n|---|---|---|\n"
          "| Seq2Seq | 28.3 | 22.8 |\n| BART | 30.6 | 24.3 |")
    loc = _locate(ab, "BART 的 ELI5 RL 得分")
    assert loc is not None and loc[:3] == (1, 2, "24.3"), loc


def test_find_cell_row_subject_longest_hit_breaks_tie():
    """「LR Schedule」对「Learning Rate」都含维度说的学习率同义词（lr / learning rate），
    命中主体词总长更长（整词覆盖更全）的那行赢——同分时不能先到先得。"""
    hp = ("[表格 t30 · 2 · Table 30 · §F]\n"
          "| Hyper-param | Base | Large |\n|---|---|---|\n"
          "| Warmup Steps | 24k | 30k |\n| LR Schedule | Linear | Linear |\n"
          "| Learning Rate | 6e-4 | 4e-4 |")
    loc = _locate(hp, "Large 的学习率")
    assert loc is not None and loc[:3] == (2, 2, "4e-4"), loc


def test_find_cell_single_digit_as_subject_token():
    """维度里的单个数字（'Rank r=4' 的 4）可作为行主体词匹配（行标签就是 '4'）。"""
    rank = ("[表格 t31 · 2 · Table 31 · §G]\n"
            "| Rank r | val_loss | BLEU |\n|---|---|---|\n"
            "| 2 | 3.1 | 60.1 |\n| 4 | 2.8 | 70.4 |")
    loc = _locate(rank, "Rank r=4 的 BLEU 分数")
    assert loc is not None and loc[:3] == (1, 2, "70.4"), loc


def test_cell_terms_third_round_synonyms():
    from app.agents.tools.impls import _cell_terms, _row_terms
    assert "train" in _cell_terms("训练集长度")
    assert "trainable" in _cell_terms("BitFit 可训练参数量")
    assert "additional" in _row_terms("额外数据预训练")
    assert "replaced" in _row_terms("替换词预测")
    assert "corrupted" in _row_terms("破坏片段恢复")
