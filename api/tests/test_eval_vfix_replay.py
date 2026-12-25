"""eval_vfix_replay 的输出保护：重跑重放不能冲掉 after.json 里人工登记的 known_gaps（0 次 LLM）。

修复一轮收口时发现：after.json 的数字由脚本产出，known_gaps 按计划手工登记在同一个
文件里；脚本重跑是整体覆盖写——不带上旧段，11 条缺口登记就没了。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from eval_vfix_replay import _carry_known_gaps

GAPS = [{"id": "G1-recall", "gap": "召回 0.125"}]


def test_rerun_carries_known_gaps_from_existing_file(tmp_path: Path):
    out_path = tmp_path / "after.json"
    out_path.write_text(json.dumps({"conflicts": {"pairs": 102},
                                    "known_gaps": GAPS,
                                    "known_gaps_source": "人工登记"}, ensure_ascii=False),
                        encoding="utf-8")
    out = _carry_known_gaps({"conflicts": {"pairs": 1}}, out_path)
    assert out["conflicts"] == {"pairs": 1}, "数字必须是这次重放的"
    assert out["known_gaps"] == GAPS and out["known_gaps_source"] == "人工登记"


def test_fresh_gaps_in_new_output_win(tmp_path: Path):
    out_path = tmp_path / "after.json"
    out_path.write_text(json.dumps({"known_gaps": GAPS}), encoding="utf-8")
    fresh = [{"id": "new"}]
    assert _carry_known_gaps({"known_gaps": fresh}, out_path)["known_gaps"] == fresh


def test_missing_or_corrupt_existing_file_is_ignored(tmp_path: Path):
    assert _carry_known_gaps({"a": 1}, tmp_path / "nope.json") == {"a": 1}
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert _carry_known_gaps({"a": 1}, bad) == {"a": 1}
