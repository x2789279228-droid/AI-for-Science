"""CSV 可视化补齐（A2b 任务 3）：app/agents/csv_viz.py 全链路边界。

覆盖：_decode 编码探测与兜底、parse_csv（空表 / 重复表头 / 日期列 / 超宽截断 / 公式清洗）、
_serialize_rows_bounded 行预算、store/load_dataset、_indicator_max、_bar_series 聚合降采样、
build_chart 各类型（table/line/bar/radar/radar3d/scatter3d）推荐与校验分支、
_column_stats、_radar_caption、make_caption 确定性模板与 LLM 失败/幻觉回退。
密闭：tmp_path 隔离库；LLM 全打桩；无后台线程/定时器。
"""
from __future__ import annotations

import json
import threading

import pytest

from app import db
from app.agents import csv_viz
from app.llm import client as llm


@pytest.fixture()
def viz_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "csv_viz_tail.db"))
    import app.db._runtime as rt
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


def _ds(columns: list[tuple[str, str]], rows: list[list[str]], *,
        name: str = "demo", ds_id: str = "ds_tail") -> dict:
    return {"id": ds_id, "name": name,
            "columns": [{"name": n, "dtype": d} for n, d in columns],
            "rows": rows, "row_count": len(rows), "truncated": 0}


# =====================================================================
# 基础：公式清洗 / 编码探测 / 方言
# =====================================================================

def test_neutralize_formula_prefixes_and_numeric_exemptions():
    assert csv_viz.neutralize_formula("  =SUM(A1)  ") == "'=SUM(A1)"
    assert csv_viz.neutralize_formula("+cmd") == "'+cmd"
    assert csv_viz.neutralize_formula("-5") == "-5"
    assert csv_viz.neutralize_formula("+3") == "+3"
    assert csv_viz.neutralize_formula("-1.5e-3") == "-1.5e-3"
    assert csv_viz.neutralize_formula("@x") == "'@x"
    assert csv_viz.neutralize_formula("plain") == "plain"
    assert csv_viz.neutralize_formula("") == ""


def test_decode_utf8_bom_gbk_latin_and_forced_fallback():
    text = "名称,数值\n甲,1\n"
    assert csv_viz._decode(text.encode("utf-8")) == text
    bom = b"\xef\xbb\xbf" + text.encode("utf-8")
    assert csv_viz._decode(bom) == text, "utf-8-sig 去 BOM"
    assert csv_viz._decode(text.encode("gbk")) == text, "GBK 回退"
    assert csv_viz._decode(b"\xff\xfe") == "\xff\xfe".encode("latin-1").decode("latin-1")

    class _Unreadable(bytes):
        def decode(self, *args, **kwargs):
            if kwargs.get("errors") == "replace":
                return "fallback-text"
            raise UnicodeDecodeError("utf-8", b"\x00", 0, 1, "no codec")

    assert csv_viz._decode(_Unreadable(b"x")) == "fallback-text", "全部编码失败最终 replace 兜底"


def test_sniff_dialect_handles_blank_and_no_delimiter():
    delim, dialect = csv_viz._sniff_dialect("")
    assert delim == "," and dialect is None
    delim2, dialect2 = csv_viz._sniff_dialect("single_column\nvalue_one\nvalue_two\n")
    assert dialect2 is None and delim2 in (",", ";")
    d_semi, _ = csv_viz._sniff_dialect("a;b;c\n1;2;3\n4;5;6\n")
    assert d_semi in (";", ",")


# =====================================================================
# parse_csv
# =====================================================================

def test_parse_csv_rejects_oversize_empty_and_header_only(monkeypatch):
    big = b"x" * (csv_viz._MAX_BYTES + 1)
    with pytest.raises(ValueError, match="file_too_large"):
        csv_viz.parse_csv(big, "big.csv")
    with pytest.raises(ValueError, match="empty_csv"):
        csv_viz.parse_csv(b"   \n\t\n", "empty.csv")
    with pytest.raises(ValueError, match="csv_needs_header_and_one_row"):
        csv_viz.parse_csv(b"a,b\n", "one.csv")


def test_parse_csv_headers_duplicates_dates_formulas_and_padding():
    raw = (b"\xef\xbb\xbfname,name,,value,when,ratio\n"
           b"=SUM(A1),x,1,-5,2024-01-01,95%\n"
           b"b,,2,3,2024-02-02,0.5\n"
           b" , , , , , \n")
    parsed = csv_viz.parse_csv(raw, "demo.csv")
    assert parsed["name"] == "demo.csv"
    names = [c["name"] for c in parsed["columns"]]
    assert names == ["name", "name_1", "col2", "value", "when", "ratio"]
    assert parsed["truncated"] == 0 and parsed["row_count"] == 2
    rows = parsed["rows"]
    assert rows[0][0] == "'=SUM(A1)", "公式注入单元格被转义"
    assert rows[0][3] == "-5", "合法负数不被转义"
    # 列 dtype：value 全数值、when 全日期、ratio 含 95% 非纯数值 → string
    dtypes = {c["name"]: c["dtype"] for c in parsed["columns"]}
    assert dtypes["value"] == "number"
    assert dtypes["when"] == "date"
    assert dtypes["ratio"] == "string"

    # 缺列补空、多列截断
    ragged = csv_viz.parse_csv(b"a,b\n1\n2,3,4\n", "ragged.csv")
    assert ragged["rows"] == [["1", ""], ["2", "3"]]
    assert ragged["columns"] == [{"name": "a", "dtype": "number"},
                                 {"name": "b", "dtype": "number"}]

    # 数值列占比 ≥0.8 判 number；空值不计
    mixed = csv_viz.parse_csv(b"x\n1\n2\n3\n4\nfoo\n", "mixed.csv")
    assert mixed["columns"][0]["dtype"] == "number"
    mostly_empty = csv_viz.parse_csv(b"x\n\n\n1\nfoo\n", "sparse.csv")
    assert mostly_empty["columns"][0]["dtype"] == "string"


def test_parse_csv_truncates_rows_over_max(monkeypatch):
    monkeypatch.setattr(csv_viz, "_MAX_ROWS", 3)
    raw = b"x,y\n1,2\n3,4\n5,6\n7,8\n9,10\n"
    parsed = csv_viz.parse_csv(raw, "long.csv")
    assert parsed["row_count"] == 3 and parsed["truncated"] == 2
    assert parsed["rows"] == [["1", "2"], ["3", "4"], ["5", "6"]]


# =====================================================================
# _serialize_rows_bounded / store_dataset / load_dataset
# =====================================================================

def test_serialize_rows_bounded_drops_whole_rows_keeping_valid_json():
    rows = [["a"], ["b"], ["c"]]
    text, n = csv_viz._serialize_rows_bounded(rows, [], budget=9)
    assert n == 1 and json.loads(text) == [["a"]]
    all_text, all_n = csv_viz._serialize_rows_bounded(rows, [], budget=10_000)
    assert all_n == 3 and json.loads(all_text) == rows
    assert csv_viz._serialize_rows_bounded([], []) == ("[]", 0)


def test_store_and_load_dataset_roundtrip(viz_db):
    raw = b"label,value\nalpha,1\nbeta,2\n"
    info = csv_viz.store_dataset(raw, "roundtrip.csv")
    assert info["id"].startswith("ds_") and info["name"] == "roundtrip.csv"
    assert info["columns"] == [{"name": "label", "dtype": "string"},
                               {"name": "value", "dtype": "number"}]
    assert info["row_count"] == 2 and info["stored_rows"] == 2
    assert info["truncated"] == 0 and info["storage_truncated"] is False
    loaded = csv_viz.load_dataset(info["id"])
    assert loaded is not None
    assert loaded["name"] == "roundtrip.csv"
    assert loaded["columns"] == info["columns"]
    assert loaded["rows"] == [["alpha", "1"], ["beta", "2"]]
    assert csv_viz.load_dataset("ds_missing") is None


# =====================================================================
# _indicator_max / _bar_series
# =====================================================================

def test_indicator_max_positive_negative_zero_and_empty():
    assert csv_viz._indicator_max([]) == 1.0
    assert csv_viz._indicator_max([None, None]) == 1.0
    assert csv_viz._indicator_max([0.0, None]) == 1.0
    assert csv_viz._indicator_max([10.0, 4.0]) == 11.0
    assert csv_viz._indicator_max([-2.0, -5.0]) == 2.2, "负值取绝对值最大 ×1.1"


def test_bar_series_small_and_downsampled_with_aggregate():
    labels = ["a", "b"]
    series = {"y1": [1.0, 2.0], "y2": [None, 3.0]}
    out_labels, out_series, info = csv_viz._bar_series(labels, series, ["y1", "y2"])
    assert out_labels == ["a", "b"] and info is None
    assert out_series == [{"name": "y1", "data": [1.0, 2.0]},
                          {"name": "y2", "data": [None, 3.0]}]

    labels5 = ["a", "b", "c", "d", "e"]
    values = {"y1": [1.0, None, 5.0, 2.0, 0.0],
              "y2": [None, None, None, None, None]}
    dl, ds_, dinfo = csv_viz._bar_series(labels5, values, ["y1", "y2"], top_n=2)
    assert dl == ["c", "d", "其他（聚合）"]
    assert ds_[0] == {"name": "y1", "data": [5.0, 2.0, 1.0]}
    assert ds_[1] == {"name": "y2", "data": [None, None, None]}
    assert dinfo == {"total_rows": 5, "shown_rows": 2, "others_rows": 3,
                     "method": "top60+others_aggregate"}

    # 全空列聚合仍为 null
    dl2, ds2, _ = csv_viz._bar_series(
        ["a", "b", "c"], {"y": [None, 1.0, 2.0]}, ["y"], top_n=1)
    assert dl2 == ["c", "其他（聚合）"] and ds2[0]["data"] == [2.0, 1.0]


# =====================================================================
# build_chart：各图表类型分支
# =====================================================================

def test_build_chart_rejects_bad_type_and_bad_y_and_no_numeric():
    ds = _ds([("label", "string"), ("v", "number")], [["a", "1"]])
    with pytest.raises(ValueError, match="chart_type"):
        csv_viz.build_chart(ds, "pie", None, None)
    with pytest.raises(ValueError, match="y 列必须为数值列"):
        csv_viz.build_chart(ds, "bar", "label", ["label"])
    no_num = _ds([("label", "string")], [["a"], ["b"]])
    with pytest.raises(ValueError, match="no_numeric_columns"):
        csv_viz.build_chart(no_num, "bar", "label", None)


def test_build_chart_table_and_line_autoselect_and_downsample():
    ds = _ds([("label", "string"), ("v1", "number"), ("v2", "number"),
              ("v3", "number"), ("v4", "number")],
             [["a", "1", "2", "3", "4"], ["b", "2", "3", "4", "5"]])
    table = csv_viz.build_chart(ds, "table", None, None)["spec"]
    assert table["type"] == "table" and table["title"] == "demo 预览"
    assert table["columns"] == ["label", "v1", "v2", "v3", "v4"]
    assert table["row_count"] == 2 and table["stored_rows"] == 2

    line = csv_viz.build_chart(ds, "line", "label", None)["spec"]
    assert line["type"] == "line" and line["title"] == "demo · label"
    assert [s["name"] for s in line["series"]] == ["v1", "v2", "v3"], "y 缺省取前 3 个数值列"
    assert line["x"] == {"name": "label", "data": ["a", "b"]}
    assert line["provenance"] == {"dataset_id": "ds_tail", "dataset_name": "demo"}

    rows = [[f"r{i}", str(i), str(i * 2), str(i * 3), str(i * 4)]
            for i in range(2005)]
    big = _ds([("label", "string"), ("v1", "number"), ("v2", "number"),
               ("v3", "number"), ("v4", "number")], rows)
    line_big = csv_viz.build_chart(big, "line", "label", ["v1", "v2"])["spec"]
    assert len(line_big["x"]["data"]) == 1003, "2005 行等距抽样 step=2"
    assert len(line_big["series"][0]["data"]) == 1003
    assert line_big["x"]["data"][1] == "r2"


def test_build_chart_bar_normal_and_downsampled():
    ds = _ds([("label", "string"), ("v1", "number"), ("v2", "number")],
             [["a", "1", "2"], ["b", None, "3"]])
    bar = csv_viz.build_chart(ds, "bar", None, None)["spec"]
    assert bar["type"] == "bar" and bar["title"] == "demo · label"
    assert bar["series"] == [{"name": "v1", "data": [1.0, None]},
                             {"name": "v2", "data": [2.0, 3.0]}]
    assert "downsampled" not in bar

    rows = [[f"c{i}", str(i), str(100 - i)] for i in range(65)]
    big = _ds([("label", "string"), ("v1", "number"), ("v2", "number")], rows)
    bar_big = csv_viz.build_chart(big, "bar", "label", ["v1"])["spec"]
    assert len(bar_big["x"]["data"]) == 61
    assert bar_big["x"]["data"][-1] == "其他（聚合）"
    assert bar_big["downsampled"] == {"total_rows": 65, "shown_rows": 60,
                                      "others_rows": 5,
                                      "method": "top60+others_aggregate"}


def test_build_chart_radar_validation_normal_downsample_and_radar3d():
    ds2 = _ds([("label", "string"), ("a", "number"), ("b", "number")],
              [["x", "1", "2"]])
    with pytest.raises(ValueError, match="radar 需要至少 3 个数值指标列"):
        csv_viz.build_chart(ds2, "radar", "label", ["a", "b"])
    empty_rows = _ds([("label", "string"), ("a", "number"), ("b", "number"),
                      ("c", "number")], [])
    with pytest.raises(ValueError, match="no_rows"):
        csv_viz.build_chart(empty_rows, "radar", "label", ["a", "b", "c"])

    ds = _ds([("label", "string"), ("a", "number"), ("b", "number"), ("c", "number")],
             [["row1", "1", "4", "2"], ["row2", "3", "2", "5"]])
    radar = csv_viz.build_chart(ds, "radar", "label", ["a", "b", "c"])["spec"]
    assert radar["type"] == "radar" and radar["title"] == "demo · 多维雷达"
    assert radar["indicators"] == [{"name": "a", "max": 3.3},
                                   {"name": "b", "max": 4.4},
                                   {"name": "c", "max": 5.5}]
    assert radar["x"] == {"name": "label", "data": ["row1", "row2"]}
    assert radar["series"] == [
        {"name": "row1", "data": [1.0, 4.0, 2.0]},
        {"name": "row2", "data": [3.0, 2.0, 5.0]}]
    assert "variant" not in radar and "downsampled" not in radar

    rows35 = [[f"s{i}", str(i), str(35 - i), "" if i == 0 else str(i % 5)]
              for i in range(35)]
    big = _ds([("label", "string"), ("a", "number"), ("b", "number"),
               ("c", "number")], rows35)
    r_big = csv_viz.build_chart(big, "radar", "label", ["a", "b", "c"])["spec"]
    assert len(r_big["series"]) == 30
    assert r_big["downsampled"] == {"total_rows": 35, "shown_rows": 30,
                                    "method": "topN-by-indicator-sum"}
    sums = [(i, i + (35 - i) + (0 if i == 0 else i % 5)) for i in range(35)]
    best_i = min(sums, key=lambda t: (-t[1], t[0]))[0]
    assert r_big["series"][0]["name"] == f"s{best_i}"

    r3d = csv_viz.build_chart(ds, "radar3d", "label", ["a", "b", "c"])["spec"]
    assert r3d["type"] == "radar" and r3d["variant"] == "radar3d"
    assert "3D" in r3d["render_note"]


def test_build_chart_scatter3d_validation_and_downsample():
    one = _ds([("n1", "number"), ("txt", "string")], [["1", "a"]])
    with pytest.raises(ValueError, match="至少 3 个数值维度"):
        csv_viz.build_chart(one, "scatter3d", "n1", ["n1"])
    two = _ds([("n1", "number"), ("n2", "number"), ("txt", "string")],
              [["1", "2", "a"]])
    with pytest.raises(ValueError, match="至少 3 个数值维度"):
        csv_viz.build_chart(two, "scatter3d", "n1", ["n2"])

    cols = [("x", "number"), ("y", "number"), ("z", "number"), ("w", "number")]
    rows = [[str(i), str(i * 2), str(i * 3), str(i * 4)] for i in range(6000)]
    big = _ds(cols, rows, name="cloud")
    spec = csv_viz.build_chart(big, "scatter3d", "x", None)["spec"]
    assert spec["type"] == "scatter3d" and spec["title"] == "cloud · 3D"
    assert spec["axes"] == ["x", "y", "z"]
    assert spec["visual_dim"] == "w"
    assert len(spec["points"]) == 3000, ">5000 点云等距降采样 step=2"
    assert spec["points"][0] == [0.0, 0.0, 0.0, 0.0]
    assert spec["points"][1] == [2.0, 4.0, 6.0, 8.0]
    assert spec["provenance"] == {"dataset_id": "ds_tail", "dataset_name": "cloud",
                                  "stored_rows": 6000}

    # 非数值 x 列 + 3 个数值列：仅用数值列作 axes，visual_dim=None
    ds_label = _ds([("label", "string"), ("a", "number"), ("b", "number"),
                    ("c", "number")],
                   [["row1", "1", "2", "3"], ["row2", "4", "5", "6"]])
    s2 = csv_viz.build_chart(ds_label, "scatter3d", "label", None)["spec"]
    assert s2["axes"] == ["a", "b", "c"] and s2["visual_dim"] is None
    assert s2["points"] == [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]


# =====================================================================
# _column_stats / _radar_caption / make_caption
# =====================================================================

def test_column_stats_trends_ratio_and_empty():
    ds = _ds([("x", "string"), ("y", "number")],
             [["a", "1"], ["b", "3"], ["c", "2"]])
    st = csv_viz._column_stats(ds, "x", "y")
    assert st == {"n": 3, "min": {"label": "a", "value": 1.0},
                  "max": {"label": "b", "value": 3.0},
                  "first": ("a", 1.0), "last": ("c", 2.0),
                  "trend": "上升", "ratio": 3.0}
    down = _ds([("x", "string"), ("y", "number")],
               [["a", "3"], ["b", "1"], ["c", "2"]])
    assert csv_viz._column_stats(down, "x", "y")["trend"] == "下降"
    flat = _ds([("x", "string"), ("y", "number")], [["a", "2"], ["b", "2"]])
    st_flat = csv_viz._column_stats(flat, "x", "y")
    assert st_flat["trend"] == "持平" and st_flat["ratio"] == 1.0
    zeros = _ds([("x", "string"), ("y", "number")], [["a", "0"], ["b", "0"]])
    assert csv_viz._column_stats(zeros, "x", "y")["ratio"] is None
    assert csv_viz._column_stats(_ds([("x", "string"), ("y", "number")],
                                     [["a", ""]]), "x", "y") == {}


def test_radar_caption_empty_normal_and_downsampled():
    title = "多维图"
    empty = csv_viz._radar_caption({"title": title, "indicators": [], "series": [{}]})
    assert empty == f"{title}（多维雷达；无可用指标或类别）"
    no_series = csv_viz._radar_caption({"title": title,
                                        "indicators": [{"name": "a"}], "series": []})
    assert no_series == f"{title}（多维雷达；无可用指标或类别）"
    spec = {"title": title, "indicators": [{"name": "a"}, {"name": "b"}],
            "series": [{"name": "r1"}, {"name": "r2"}],
            "x": {"name": "类别列"}}
    cap = csv_viz._radar_caption(spec)
    assert f"{title}（n=2）：2 维指标雷达（a、b）" in cap
    assert "每维半径上限 = 该指标全量最大值 ×1.1" in cap
    assert "每个多边形对应 类别列 的一个类别" in cap
    assert "类别数" not in cap
    spec_down = {**spec, "downsampled": {"total_rows": 100, "shown_rows": 30}}
    cap2 = csv_viz._radar_caption(spec_down)
    assert "；类别数 100 → 展示 Top30（按指标值聚合排序）" in cap2


def test_make_caption_radar_and_no_stats_fallbacks(monkeypatch):
    radar_spec = {"type": "radar", "title": "R", "indicators": [{"name": "a"}],
                  "series": [{"name": "s1"}]}
    assert csv_viz.make_caption(_ds([], []), radar_spec, "x", "y") == \
        csv_viz._radar_caption(radar_spec)

    empty = _ds([("x", "string"), ("y", "number")], [["a", ""]])
    spec = {"type": "bar", "title": "空图"}
    cap = csv_viz.make_caption(empty, spec, "x", "y")
    assert cap == "Figure: 空图（数据集中该列无数值，无法统计）"


def test_make_caption_template_llm_failure_and_hallucinated_numbers(monkeypatch):
    ds = _ds([("x", "string"), ("y", "number")],
             [["a", "1"], ["b", "3"], ["c", "2"]])
    spec = {"type": "bar", "title": "趋势图"}
    monkeypatch.setattr(llm, "available", lambda force=False: False)
    template = csv_viz.make_caption(ds, spec, "x", "y")
    assert template.startswith("趋势图（n=3）")
    assert "整体上升" in template and "首值 1.0 → 末值 2.0" in template
    assert "峰值出现在 b（3.0）" in template and "谷值在 a（1.0）" in template
    assert "最高/最低约 3.0 倍" in template

    monkeypatch.setattr(llm, "available", lambda force=False: True)
    replies = iter([{"text": "润色后的图注"}, {"text": "峰值达到 999 倍"},
                    {"text": ""}])

    def fake_chat(msgs, **kw):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(llm, "chat", fake_chat)
    assert csv_viz.make_caption(ds, spec, "x", "y") == "润色后的图注"
    assert csv_viz.make_caption(ds, spec, "x", "y") == template, "统计外数字回退模板"
    assert csv_viz.make_caption(ds, spec, "x", "y") == template, "空文本回退模板"
    monkeypatch.setattr(llm, "chat",
                        lambda msgs, **kw: (_ for _ in ()).throw(RuntimeError("down")))
    assert csv_viz.make_caption(ds, spec, "x", "y") == template, "LLM 异常回退模板"
