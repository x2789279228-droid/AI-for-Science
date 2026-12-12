"""校准标注退化检查单测（T2-1）：eval_kappa.degenerate_warnings。

背景：上一轮 labels.csv 是 60 supported + 40 correct 全单值——κ 恒 0 的根因是
标注没有信息量，不是判卷器。这个检查必须在报告/合并两个入口都拦得住。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_kappa as ek


def _rows(claim_labels: list[str], answer_labels: list[str]) -> list[dict]:
    rows = [{"id": f"c{i:03d}", "label": lab, "source": "human"}
            for i, lab in enumerate(claim_labels, 1)]
    rows += [{"id": f"a{i:03d}", "label": lab, "source": "human"}
             for i, lab in enumerate(answer_labels, 1)]
    return rows


def test_single_value_labels_flagged():
    # 历史事故复现：论断全 supported、回答全 correct
    rows = _rows(["supported"] * 60, ["correct"] * 40)
    msgs = ek.degenerate_warnings(rows)
    assert len(msgs) == 2, msgs
    assert any("论断" in m and "supported" in m for m in msgs)
    assert any("回答" in m and "correct" in m for m in msgs)


def test_informative_labels_pass():
    rows = _rows(
        ["supported"] * 40 + ["partial"] * 12 + ["unsupported"] * 8,
        ["correct"] * 30 + ["partial"] * 8 + ["incorrect"] * 7)
    assert ek.degenerate_warnings(rows) == []


def test_small_samples_not_flagged():
    # 不足 10 条不判退化（样本太少本身会反映在 n 上，不在这拦）
    rows = _rows(["supported"] * 8, ["correct"] * 8)
    assert ek.degenerate_warnings(rows) == []


def test_threshold_80pct_boundary():
    # 恰好 80% 触发；79% 不触发。回答类刻意给低占比（20/50），隔离论断类的边界
    rows = _rows(["supported"] * 48 + ["partial"] * 12,
                 ["correct"] * 20 + ["partial"] * 30)
    msgs = ek.degenerate_warnings(rows)
    assert any("论断" in m for m in msgs) and not any("回答" in m for m in msgs)
    rows = _rows(["supported"] * 47 + ["partial"] * 13,
                 ["correct"] * 20 + ["partial"] * 30)
    assert ek.degenerate_warnings(rows) == []
