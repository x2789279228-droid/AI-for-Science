"""fixparse #6 回归：CSV 负数不得被公式注入清洗破坏（数值列必须可出图）。

缺陷形态：单元格以 =+-@ 开头即前置单引号转义，合法负数 "-5" 变成 "'-5"——
不再匹配数值正则，负数占比 ≥20% 的列被推断成 string（出图 400），<20% 时负数格变空值。
"""
from __future__ import annotations

import pytest

from app.agents import csv_viz


def _ds(raw: bytes, name: str = "t.csv") -> dict:
    return {**csv_viz.parse_csv(raw, name), "id": "ds_fixparse"}


def _dtype(ds: dict, col: str) -> str:
    return next(c["dtype"] for c in ds["columns"] if c["name"] == col)


def test_negative_majority_column_stays_numeric_and_plottable():
    """3 值 2 负 → 旧实现 score 列推断为 string，build_chart 抛「y 列必须为数值列」。"""
    ds = _ds(b"model,score\nA,-5\nB,-3\nC,4\n")
    assert [r[1] for r in ds["rows"]] == ["-5", "-3", "4"], "合法负数不得被加单引号"
    assert _dtype(ds, "score") == "number"
    spec = csv_viz.build_chart(ds, "bar", "model", ["score"])["spec"]
    assert spec["series"][0]["data"] == [-5.0, -3.0, 4.0]
    assert csv_viz.build_chart(ds, "table", None, None)["spec"]["rows"][0][1] == "-5"   # 预览表也不再显示 '-5


def test_negative_minority_cell_not_blank():
    """负数占比 <20%：列原本就是数值列，但负数格此前变成 None（图上断点）。"""
    ds = _ds(b"model,score\nA,-5\nB,3\nC,4\nD,6\nE,7\n")
    assert _dtype(ds, "score") == "number"
    spec = csv_viz.build_chart(ds, "line", "model", ["score"])["spec"]
    assert spec["series"][0]["data"] == [-5.0, 3.0, 4.0, 6.0, 7.0]


def test_signed_numeric_variants_kept():
    """正负号 + 小数 + 科学计数：只要整体是合法数值就原样保留。"""
    ds = _ds(b"x,y\n+5,-1.5\n-2e-3,.5\n")
    assert ds["rows"] == [["+5", "-1.5"], ["-2e-3", ".5"]]
    assert [_dtype(ds, c) for c in ("x", "y")] == ["number", "number"]


@pytest.mark.parametrize("cell", ["=CMD()", "=1+1", "+cmd|' /C calc'!A0", "@SUM(1+1)",
                                  "-2+3", "-cmd", "-", "+", "\t=1+1"])
def test_formula_injection_still_escaped(cell):
    """注入防护不变：非纯数值的 =+-@ 前缀单元格仍前置单引号。"""
    ds = _ds(("name\nok\n" + cell + "\n").encode(), "inj.csv")
    assert ds["rows"][1][0] == "'" + cell.strip()


def test_chart_endpoint_accepts_negative_column():
    """端点口径：上传含负数的 CSV 后 /chart 必须 200（此前 400「y 列必须为数值列」）。"""
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    raw = b"model,score\nA,-5\nB,-3\nC,4\n"
    up = client.post("/api/copilot/datasets",
                     files={"file": ("neg.csv", raw, "text/csv")})
    assert up.status_code == 200, up.text
    r = client.post("/api/copilot/chart", json={
        "dataset_id": up.json()["id"], "chart_type": "bar", "x": "model", "y": ["score"],
        "with_caption": False})
    assert r.status_code == 200, r.text
    assert r.json()["spec"]["series"][0]["data"] == [-5.0, -3.0, 4.0]
