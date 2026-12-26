"""V7 · LLM 选格层（app/rag/cell_pick.py）单测。

纪律：**0 次真实 LLM 调用**——_call_llm / _llm_available 全部 monkeypatch 换桩，
只验证触发条件（规则不确定性信号）、开关、缓存、越界回退这些本层自己的行为。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from app.config import settings
from app.parsing.tables import find_cell, parse_md_table, strip_table_prefix
from app.rag import cell_pick

# 确定路径：BLEU 列唯一命中，主体行（Big）唯一同分
T_CONFIDENT = "| Model | BLEU |\n|---|---|\n| Base | 27.3 |\n| Big | 28.4 |"
# 列平票：两列 BLEU 同分（同量值占比、同字面命中），find_cell 只按下标取第一列
T_COL_TIE = ("| Model | BLEU (dev) | BLEU (test) |\n|---|---|---|\n"
             "| Base | 27.3 | 31.2 |\n| Big | 28.4 | 33.9 |")
# 行回退：维度主体（ERNIE）不在任何行里 → 行主体分 0，退第一个有值的行
T_ROW_FALLBACK = "| Model | pretrain |\n|---|---|\n| Base | yes |\n| Big | yes |"
# 表头无命中：训练时长同义词（hours/days/time…）打不到 Model/BLEU 任何一列
T_NO_MATCH = T_CONFIDENT


def _parse(md: str) -> tuple[list[str], list[list[str]]]:
    return parse_md_table(md)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    """每例：清签名缓存、关开关、桩掉 LLM（0 真实调用）。"""
    cell_pick.cache_clear()
    monkeypatch.setattr(settings, "cell_pick_llm", False)
    monkeypatch.setattr(cell_pick, "_llm_available", lambda: True)


def _stub_llm(monkeypatch, pick=None, calls=None):
    """桩掉 _call_llm：pick(messages, cands) -> (row, col)；calls 记调用次数（可传入共享计数）。"""
    calls = [0] if calls is None else calls

    def fake(messages):
        calls[0] += 1
        content = str(messages[-1].get("content", ""))
        cands = [(int(m.group(1)), int(m.group(2)))
                 for m in re.finditer(r"row=(\d+) col=(\d+) cell=", content)]
        assert cands, "提示词里必须给出行列候选"
        r, c = pick(messages, cands) if pick else cands[-1]
        return {"row": r, "col": c}

    monkeypatch.setattr(cell_pick, "_call_llm", fake)
    return calls


# ---------------- 规则不确定性信号（零 LLM） ----------------

def test_confident_path_not_uncertain():
    """唯一列命中 + 主体行唯一最高分 → 规则层确定，不触发 LLM。"""
    headers, rows = _parse(T_CONFIDENT)
    ana = cell_pick.analyze_rule(headers, rows, "BIG 的 BLEU")
    assert ana["rule"] is not None and ana["rule"][0] == 1 and ana["rule"][1] == 1
    assert ana["uncertain"] is False and ana["reasons"] == []


def test_col_tie_signal():
    headers, rows = _parse(T_COL_TIE)
    ana = cell_pick.analyze_rule(headers, rows, "BIG 的 BLEU")
    assert "col_tie" in ana["reasons"] and ana["uncertain"] is True
    # 候选必须覆盖两列（find_cell 只会取下标在前的第一列）
    assert {c["col"] for c in ana["candidates"]} == {1, 2}


def test_row_fallback_signal():
    headers, rows = _parse(T_ROW_FALLBACK)
    ana = cell_pick.analyze_rule(headers, rows, "ERNIE 的 pretrain")
    assert "row_fallback" in ana["reasons"]
    assert ana["rule"] is not None   # 规则仍给出结果（第一个有值的行），但层内自知不确定


def test_row_tie_signal():
    """两行主体词同分（都能对上 'Base'）→ 行平票。"""
    t = "| Model | BLEU |\n|---|---|\n| Base v1 | 27.3 |\n| Base v2 | 28.4 |"
    headers, rows = _parse(t)
    ana = cell_pick.analyze_rule(headers, rows, "Base 的 BLEU")
    assert "row_tie" in ana["reasons"], ana["reasons"]


def test_no_match_signal():
    headers, rows = _parse(T_NO_MATCH)
    ana = cell_pick.analyze_rule(headers, rows, "训练时长")
    assert "no_match" in ana["reasons"]
    assert ana["rule"] is None       # 数据行逐格也打不到 → find_cell 原样返回 None


# ---------------- 开关与触发纪律 ----------------

def test_switch_off_no_llm_call_even_when_uncertain(monkeypatch):
    """开关（默认）关：不确定也不调 LLM，final 恒等于规则结果。"""
    calls = _stub_llm(monkeypatch)
    headers, rows = _parse(T_COL_TIE)
    out = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU")
    assert calls[0] == 0 and out["llm"] is None
    assert out["final"]["source"] == "rule"
    assert (out["final"]["row"], out["final"]["col"]) == (out["rule"][0], out["rule"][1])


def test_confident_path_no_call_even_when_enabled(monkeypatch):
    """开关开但规则确定：零新增调用（不在无不确定性的路径上加调用）。"""
    monkeypatch.setattr(settings, "cell_pick_llm", True)
    calls = _stub_llm(monkeypatch)
    headers, rows = _parse(T_CONFIDENT)
    out = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU", use_llm=None)
    assert calls[0] == 0 and out["final"]["source"] == "rule"


# ---------------- LLM 层行为（桩） ----------------

def test_llm_pick_overrides_and_caches(monkeypatch):
    """开关开 + 不确定：一次调用选中候选 → source=llm；同输入再问命中缓存（桩仍只 1 次）。"""
    monkeypatch.setattr(settings, "cell_pick_llm", True)
    calls = _stub_llm(monkeypatch)          # 桩默认取最后一个候选（BLEU (test) 列）
    headers, rows = _parse(T_COL_TIE)
    out1 = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU")
    assert out1["final"]["source"] == "llm"
    # 桩取候选清单里最后一个（次高分档的 BLEU (test) 格）——只要在候选里就算有效覆盖
    last = out1["candidates"][-1]
    assert out1["final"]["col"] == last["col"] and out1["final"]["cell_text"] == last["cell_text"]
    assert calls[0] == 1 and out1["llm"]["fallback"] == ""
    out2 = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU")
    assert calls[0] == 1                     # 签名命中：不重复扣费
    assert out2["llm"]["cached"] is True and out2["final"]["source"] == "llm"


def test_llm_out_of_range_falls_back(monkeypatch):
    """输出越界（行列不在候选里）→ 回退规则结果，fallback 如实记录。"""
    monkeypatch.setattr(settings, "cell_pick_llm", True)
    calls = _stub_llm(monkeypatch, pick=lambda _m, cands: (99, 99))
    headers, rows = _parse(T_COL_TIE)
    out = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU")
    assert out["final"]["source"] == "rule"
    assert out["llm"]["fallback"] == "out_of_range"
    assert calls[0] == 1


def test_llm_none_picked_falls_back(monkeypatch):
    """LLM 答「都不像」(-1,-1) → 回退规则结果，不硬凑。"""
    monkeypatch.setattr(settings, "cell_pick_llm", True)
    _stub_llm(monkeypatch, pick=lambda _m, _c: (-1, -1))
    headers, rows = _parse(T_COL_TIE)
    out = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU")
    assert out["final"]["source"] == "rule" and out["llm"]["fallback"] == "none_picked"


def test_llm_unavailable_falls_back_without_call(monkeypatch):
    monkeypatch.setattr(settings, "cell_pick_llm", True)
    monkeypatch.setattr(cell_pick, "_llm_available", lambda: False)
    calls = _stub_llm(monkeypatch)           # 若被调到即失败
    headers, rows = _parse(T_COL_TIE)
    out = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU")
    assert calls[0] == 0 and out["final"]["source"] == "rule"
    assert out["llm"]["fallback"] == "llm_unavailable"


def test_llm_call_failure_falls_back(monkeypatch):
    """调用抛错（网络 / 超时的桩）→ 回退规则结果，异常不外抛。"""
    monkeypatch.setattr(settings, "cell_pick_llm", True)

    def boom(_messages):
        raise TimeoutError("stub timeout")

    monkeypatch.setattr(cell_pick, "_call_llm", boom)
    headers, rows = _parse(T_COL_TIE)
    out = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU")
    assert out["final"]["source"] == "rule" and out["llm"]["fallback"] == "llm_failed"


def test_explicit_use_llm_overrides_switch(monkeypatch):
    """评测显式 use_llm=True：开关关着也走 LLM 层（仅评测路径，产品路径仍看开关）。"""
    monkeypatch.setattr(settings, "cell_pick_llm", False)
    calls = _stub_llm(monkeypatch)
    headers, rows = _parse(T_COL_TIE)
    out = cell_pick.pick_from_table(headers, rows, "BIG 的 BLEU", use_llm=True)
    assert calls[0] == 1 and out["final"]["source"] == "llm"


# ---------------- 文本入口与接线口径 ----------------

TABLE_CHUNK = ("[表格 t3 · 2 Results · §Exp]\n上文：We compare on WMT.\n"
               "| Model | BLEU |\n|---|---|\n| Base | 27.3 |\n| Big | 28.4 |")


def test_pick_cell_text_entry_matches_find_cell():
    """pick_cell（文本入口）的规则结果与 impls 接线口径（剥前缀 → find_cell）逐字一致。"""
    out = cell_pick.pick_cell(TABLE_CHUNK, "BIG 的 BLEU")
    body = strip_table_prefix(TABLE_CHUNK)
    headers, rows = parse_md_table(body)
    assert out["rule"] == find_cell(headers, rows, ["big", "bleu"], aspect="BIG 的 BLEU")
    assert out["final"]["cell_text"] == "28.4"


def test_pick_cell_non_table_text_is_safe(monkeypatch):
    """非表格文本：规则无格可取、无候选可挑 → 不调 LLM、fallback 如实。"""
    monkeypatch.setattr(settings, "cell_pick_llm", True)
    calls = _stub_llm(monkeypatch)
    out = cell_pick.pick_cell("This is plain prose, no table here.", "BLEU")
    assert out["rule"] is None and out["candidates"] == []
    assert out["final"]["cell_anchor_fallback"] is True
    assert calls[0] == 0
