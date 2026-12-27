"""DocIR 行内公式回填纯函数测试：bbox 配对、仅改 text、匹配率阈值保护。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_mineru_inline_math.py"
_spec = importlib.util.spec_from_file_location("backfill_mineru_inline_math", _SCRIPT)
_mod = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
_spec.loader.exec_module(_mod)


def _b(bid: str, btype: str, page: int, bbox: list[float], text: str, latex: str | None = None) -> dict:
    return {"id": bid, "type": btype, "page": page, "bbox": bbox, "text": text, "latex": latex}


def test_pair_blocks_by_bbox_ignores_order_and_reassigns_no_ids():
    old = [_b("b1", "paragraph", 0, [0.1, 0.1, 0.5, 0.2], "old1"),
           _b("b2", "paragraph", 0, [0.1, 0.3, 0.5, 0.4], "old2")]
    new = [_b("b2", "paragraph", 0, [0.101, 0.301, 0.501, 0.401], "new2 $x$"),
           _b("b1", "paragraph", 0, [0.101, 0.101, 0.501, 0.201], "new1 $y$")]
    pairs = _mod.pair_blocks(old, new)
    assert pairs["b1"]["text"] == "new1 $y$"
    assert pairs["b2"]["text"] == "new2 $x$"


def test_build_backfill_plan_only_updates_text_and_preserves_ids_and_meta():
    docir = {
        "meta": {"title": "T", "custom": {"k": 1}},
        "outline": [{"title": "1 Intro"}],
        "blocks": [
            _b("b1", "heading", 0, [0.1, 0.05, 0.6, 0.1], "Intro"),
            _b("b2", "paragraph", 0, [0.1, 0.12, 0.6, 0.25], "lossL(x)bonds", None),
            _b("f1", "formula", 0, [0.1, 0.3, 0.6, 0.4], "E=mc^2", "E=mc^2"),
        ],
        "tables": [{"id": "t1", "markdown": "| a |"}],
    }
    fresh_blocks = [
        _b("b2", "heading", 0, [0.1, 0.05, 0.6, 0.1], "Intro"),          # 故意交换新块 id
        _b("b1", "paragraph", 0, [0.1, 0.12, 0.6, 0.25], "loss $L(x)$ bonds"),
        _b("f9", "formula", 0, [0.1, 0.3, 0.6, 0.4], "E=mc^2", "E=mc^2"),
    ]
    plan = _mod.build_backfill_plan(docir, {"blocks": fresh_blocks})
    assert plan["ok"] and plan["changed"] == 1
    out = plan["docir"]
    assert [b["id"] for b in out["blocks"]] == ["b1", "b2", "f1"]
    assert out["blocks"][1]["text"] == "loss $L(x)$ bonds"
    assert out["blocks"][1]["bbox"] == [0.1, 0.12, 0.6, 0.25]
    assert out["blocks"][2] == docir["blocks"][2]
    assert out["meta"] == docir["meta"] and out["outline"] == docir["outline"]
    # 原 dict 不被原地修改
    assert docir["blocks"][1]["text"] == "lossL(x)bonds"


def test_build_backfill_plan_rejects_low_match_rate():
    docir = {"blocks": [_b(f"b{i}", "paragraph", 0, [0.1, 0.05 * i, 0.5, 0.05 * i + 0.02], f"t{i}")
                        for i in range(1, 21)]}
    # 只给出 15/20 可匹配块（75% < 0.98），其余 bbox 放到很远页或位置
    fresh = {"blocks": [_b(f"x{i}", "paragraph", 0, [0.1, 0.05 * i, 0.5, 0.05 * i + 0.02], f"new{i}")
                        for i in range(1, 16)]}
    plan = _mod.build_backfill_plan(docir, fresh)
    assert not plan["ok"] and "docir" not in plan
    assert "匹配率" in plan["reason"]


def test_build_backfill_plan_updates_figure_caption_by_bbox():
    docir = {
        "blocks": [_b("b1", "paragraph", 0, [0.1, 0.12, 0.6, 0.25], "body")],
        "figures": [{"id": "f1", "page": 0, "bbox": [0.1, 0.3, 0.6, 0.5],
                     "caption": r"Fig. 1: clean video \scriptstyle x", "image_path": "a.png"}],
    }
    fresh = {
        "blocks": [_b("b9", "paragraph", 0, [0.1, 0.12, 0.6, 0.25], "body")],
        "figures": [{"id": "f1", "page": 0, "bbox": [0.1, 0.3, 0.6, 0.5],
                     "caption": r"Fig. 1: clean video $\scriptstyle x$", "image_path": "a.png"}],
    }
    plan = _mod.build_backfill_plan(docir, fresh)
    assert plan["ok"] and plan["changed"] == 0 and plan["cap_changed"] == 1
    fig = plan["docir"]["figures"][0]
    assert fig["caption"] == r"Fig. 1: clean video $\scriptstyle x$"
    assert fig["image_path"] == "a.png" and fig["id"] == "f1"
    # 幂等：再次回填零变更
    plan2 = _mod.build_backfill_plan(plan["docir"], fresh)
    assert plan2["changed"] == 0 and plan2["cap_changed"] == 0
