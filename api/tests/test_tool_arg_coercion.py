"""Function Calling 参数层补测（A1）：registry._schema_from_params / _coerce 与公开入口。

模型给的 JSON 参数不可信：数值字符串、中文逗号列表、越界整数、JSON 串对象、非法 enum
都必须在进 handler 之前按注册表 schema 矫正；本文件表驱动钉住现有行为，并走
offered_tools(agent) / validate_tool_args → call_tool 的生产链路做端到端验证。
全部离线（工具函数打桩，不触网、不调模型）。
"""
from __future__ import annotations

import dataclasses
import json

import pytest

from app.agents.nodes import react
from app.agents.tools import TOOLS, ToolSpec, call_tool, openai_tools, set_doc_mode
from app.agents.tools.registry import _coerce, _schema_from_params, validate_tool_args

# ---------- _schema_from_params：params 类型串 → JSON Schema ----------

@pytest.mark.parametrize("raw,expected", [
    ("str", {"type": "string"}),
    ("int", {"type": "integer"}),
    ("list[str]", {"type": "array", "items": {"type": "string"}}),
    ("list[hit]", {"type": "array", "items": {"type": "object"}}),
    ("dict", {"type": "object"}),
    ("graph", {"type": "object"}),
    ("table", {"type": "object"}),
    ("INT", {"type": "integer"}),                     # 大小写不敏感
    ("List[hit]", {"type": "array", "items": {"type": "object"}}),
    ("", {"type": "string"}),                         # 缺类型 → 按 str
    (None, {"type": "string"}),
    ("unknown", {"type": "string"}),                  # 未知类型回落 string
], ids=['str_type_string', 'int_type_integer', 'list_str_type_array_items_type_string', 'list_hit_type_array_items_type_object', 'dict_type_object', 'graph_type_object', 'table_type_object', 'INT_type_integer', 'List_hit_type_array_items_type_object', 'empty_type_string', 'none_type_string', 'unknown_type_string'])
def test_schema_from_params_type_mapping(raw, expected):
    """单个类型串的类型映射（object / array(items) / integer / string）。"""
    schema = _schema_from_params({"p": raw})
    assert schema == {"type": "object", "properties": {"p": expected}, "required": []}


def test_schema_from_params_registry_params_shape():
    """注册表里所有工具 params 都能推断出合法 JSON Schema 属性（required 恒空）。"""
    expected_by_type = {
        "str": {"type": "string"},
        "int": {"type": "integer"},
        "list[str]": {"type": "array", "items": {"type": "string"}},
        "list[hit]": {"type": "array", "items": {"type": "object"}},
        "graph": {"type": "object"},
        "table": {"type": "object"},
    }
    for name, spec in TOOLS.items():
        schema = _schema_from_params(spec.params)
        assert schema["type"] == "object", name
        assert schema["required"] == [], name
        assert list(schema["properties"]) == list(spec.params), name
        for key, typ in spec.params.items():
            assert schema["properties"][key] == expected_by_type[typ], f"{name}.{key}"
    kb = _schema_from_params(TOOLS["kb_search"].params)["properties"]
    assert kb["paper_id"] == {"type": "string"} and kb["top_k"] == {"type": "integer"}


def test_schema_from_params_empty_params():
    """空 params → 合法空对象 schema。"""
    assert _schema_from_params({}) == {"type": "object", "properties": {}, "required": []}


def test_openai_tools_falls_back_to_schema_from_params(monkeypatch):
    """ToolSpec 未给 input_schema 时，openai_tools 用 params 推断兜底。"""
    spec = ToolSpec(name="probe_tool", desc="探针", params={"query": "str", "n": "int"},
                    allowed_agents={"reader"}, fn=lambda **kw: kw)
    monkeypatch.setitem(TOOLS, "probe_tool", spec)
    payload = {t["function"]["name"]: t["function"] for t in openai_tools()}
    fn = payload["probe_tool"]
    assert fn["parameters"] == {
        "type": "object",
        "properties": {"query": {"type": "string"}, "n": {"type": "integer"}},
        "required": [],
    }


# ---------- _coerce：integer ----------

@pytest.mark.parametrize("value,expected", [
    (5, 5),
    (0, 0),
    ("15", 15),
    (" -3 ", -3),
    ("+7", 7),
    (5.0, 5),
], ids=['5_5', '0_0', '15_15', '3_3', '7_7', '5_0_5'])
def test_coerce_integer_accepts_int_numeric_string_and_whole_float(value, expected):
    """整数：int、纯数字串（可带符号/空白）、整值 float 都接受。"""
    assert _coerce(value, {"type": "integer"}) == expected


@pytest.mark.parametrize("value", [
    True, False,          # bool 是 int 子类，必须显式拒绝
    5.5, "5.5", "1e3", "很多", "", None, [], {},
], ids=['true', 'false', '5_5', '5_5_3', '1e3', '很多', 'empty', 'none', 'case', 'case_9'])
def test_coerce_integer_rejects_bool_fractional_and_garbage(value):
    """整数：布尔 / 小数 / 非数字 / 空 / 容器一律 TypeError。"""
    with pytest.raises(TypeError, match="应为整数"):
        _coerce(value, {"type": "integer"})


def test_coerce_integer_clamps_to_minimum_and_maximum():
    """整数越界钳制：只写 maximum / 只写 minimum / 两者都写 / 都不写都正确，字符串先转 int。"""
    both = {"type": "integer", "minimum": 1, "maximum": 30}
    assert _coerce(-5, both) == 1
    assert _coerce(0, both) == 1
    assert _coerce(31, both) == 30
    assert _coerce("99", both) == 30
    assert _coerce(3, both) == 3
    # 只写 minimum
    only_min = {"type": "integer", "minimum": 0}
    assert _coerce(-1, only_min) == 0 and _coerce(10, only_min) == 10
    # 只写 maximum（回归：旧实现 minimum 缺省取 n，外层 max 把钳制结果拉回去）
    only_max = {"type": "integer", "maximum": 10}
    assert _coerce(99, only_max) == 10 and _coerce(-5, only_max) == -5
    assert _coerce(" 99 ", only_max) == 10
    # 两者都不写：不钳制
    assert _coerce(99, {"type": "integer"}) == 99
    assert _coerce(-99, {"type": "integer"}) == -99


# ---------- _coerce：number ----------

@pytest.mark.parametrize("value,expected", [
    ("1.5", 1.5),
    ("  -2.25 ", -2.25),
    ("2", 2.0),
    ("1e3", 1000.0),
    (2, 2.0),
    (3.5, 3.5),
], ids=['1_5_1_5', '2_25_2_25', '2_2_0', '1e3_1000_0', '2_2_0_4', '3_5_3_5'])
def test_coerce_number_accepts_numeric_strings_and_numbers(value, expected):
    """number：数值字符串 / int / float 统一转 float（含整数字符串与科学计数法）。"""
    out = _coerce(value, {"type": "number"})
    assert out == expected and isinstance(out, float)


@pytest.mark.parametrize("value", [
    True, False, "abc", "", "1.5.2", "inf", "nan", None, [], {},
], ids=['true', 'false', 'abc', 'empty', '1_5_2', 'inf', 'nan', 'none', 'case', 'case_9'])
def test_coerce_number_rejects_bool_and_non_numeric(value):
    """number：布尔 / 非数字文本 / 特殊值 / 空 / 容器一律 TypeError("应为数字")。"""
    with pytest.raises(TypeError, match="应为数字"):
        _coerce(value, {"type": "number"})


def test_coerce_number_clamps_minimum_and_maximum_independently():
    """number：与 integer 同样的独立钳制（min/max 单侧与双侧）。"""
    both = {"type": "number", "minimum": 0.5, "maximum": 2.5}
    assert _coerce(-1, both) == 0.5 and _coerce(9, both) == 2.5 and _coerce("1.25", both) == 1.25
    assert _coerce("9.9", {"type": "number", "maximum": 2}) == 2.0
    assert _coerce("-9.9", {"type": "number", "minimum": -2}) == -2.0
    assert _coerce(9.9, {"type": "number"}) == 9.9


# ---------- _coerce：boolean ----------

@pytest.mark.parametrize("value,expected", [
    (True, True),
    (False, False),
    (1, True),
    (0, False),
    ("true", True),
    ("false", False),
    (" True ", True),
    ("FALSE", False),
    ("1", True),
    ("0", False),
], ids=['true_true', 'false_false', '1_true', '0_false', 'true_true_4', 'false_false_5', 'True_true', 'FALSE_false', '1_true_8', '0_false_9'])
def test_coerce_boolean_accepts_bool_int_and_string_forms(value, expected):
    """boolean：true/false（大小写/空白不敏感）与 1/0（数字或字符串）→ bool。"""
    out = _coerce(value, {"type": "boolean"})
    assert out is expected and isinstance(out, bool)


@pytest.mark.parametrize("value", [
    2, -1, 1.0, 0.0, 2.5, "yes", "no", "2", "", None, [], {},
], ids=['2', '1', '1_0', '0_0', '2_5', 'yes', 'no', '2_7', 'empty', 'none', 'case', 'case_11'])
def test_coerce_boolean_rejects_non_boolean_values(value):
    """boolean：其它整数/浮点 / yes/no / 空 / 容器一律 TypeError("应为布尔值")。"""
    with pytest.raises(TypeError, match="应为布尔值"):
        _coerce(value, {"type": "boolean"})


# ---------- _coerce：array ----------

def test_coerce_array_from_chinese_and_ascii_separated_string():
    """逗号串（英文/中文/顿号/换行）→ list，逐项 strip，空项丢弃。"""
    assert _coerce("a, b、c，d\ne", {"type": "array"}) == ["a", "b", "c", "d", "e"]
    assert _coerce(" 甲 , 乙、丙 ", {"type": "array"}) == ["甲", "乙", "丙"]
    assert _coerce(" ,, ", {"type": "array"}) == []
    assert _coerce("", {"type": "array"}) == []


def test_coerce_array_from_list_and_tuple_and_item_stringification():
    """list/tuple 直通为 list；items=string 时逐项按字符串规则转换。"""
    assert _coerce(["a", "b"], {"type": "array"}) == ["a", "b"]
    assert _coerce(("x", "y"), {"type": "array"}) == ["x", "y"]
    assert _coerce([1, 2.5, " x "], {"type": "array"}) == ["1", "2.5", "x"]
    assert _coerce([1, 2], {"type": "array", "items": {"type": "string"}}) == ["1", "2"]


def test_coerce_array_object_items_pass_through_unchanged():
    """items=object 时不做元素级矫正：原样返回 list 元素（由工具/下游消费）。"""
    items = [{"headers": ["a"], "rows": [[1]]}, "keep-me"]
    assert _coerce(items, {"type": "array", "items": {"type": "object"}}) == items


@pytest.mark.parametrize("value", [123, 1.5, None, {"a": 1}, True], ids=['123', '1_5', 'none', 'a_1', 'true'])
def test_coerce_array_rejects_non_collection(value):
    """array：非字符串/列表/元组一律 TypeError。"""
    with pytest.raises(TypeError, match="应为数组"):
        _coerce(value, {"type": "array"})


def test_coerce_array_string_items_reject_nested_bool_and_none():
    """items=string 时元素走字符串规则：bool / None 元素不可矫正 → TypeError。"""
    with pytest.raises(TypeError, match="应为字符串"):
        _coerce([True], {"type": "array"})
    with pytest.raises(TypeError, match="应为字符串"):
        _coerce(["a", None], {"type": "array", "items": {"type": "string"}})


# ---------- _coerce：object ----------

def test_coerce_object_accepts_dict_and_json_object_string():
    """字典直通（同一对象）；JSON 对象串解析为 dict。"""
    d = {"headers": ["a"], "rows": [[1]]}
    assert _coerce(d, {"type": "object"}) is d
    parsed = _coerce(json.dumps({"表格": [1, 2]}, ensure_ascii=False), {"type": "object"})
    assert parsed == {"表格": [1, 2]}


@pytest.mark.parametrize("value", [
    "[1, 2]", '"just a string"', "not json", "", None, [], 5, True,
], ids=['1_2', 'just_a_string', 'not_json', 'empty', 'none', 'case', '5', 'true'])
def test_coerce_object_rejects_non_object_and_bad_json(value):
    """object：非 dict、JSON 非对象、坏 JSON、None/容器/标量 → TypeError。"""
    with pytest.raises(TypeError, match="应为对象"):
        _coerce(value, {"type": "object"})


# ---------- _coerce：string（默认类型） ----------

@pytest.mark.parametrize("value,expected", [
    (" 注意力 机制 ", "注意力 机制"),
    ("", ""),
    (42, "42"),
    (3.5, "3.5"),
    (0, "0"),
    (["a", 2], "a, 2"),
    (("x", "y"), "x, y"),
], ids=['注意力_机制_注意力_机制', 'empty_empty', '42_42', '3_5_3_5', '0_0', 'a_2_a_2', 'x_y_x_y'])
def test_coerce_string_strips_and_stringifies_scalars_and_lists(value, expected):
    """字符串：strip；数字转字符串；list/tuple 逗号拼接；中文字符串原样保留。"""
    assert _coerce(value, {"type": "string"}) == expected
    assert _coerce(value, {}) == expected            # 缺 type 默认 string


@pytest.mark.parametrize("value", [None, True, False, {"a": 1}], ids=['none', 'true', 'false', 'a_1'])
def test_coerce_string_rejects_none_bool_and_dict(value):
    """字符串：None / 布尔 / 字典不可隐式转字符串 → TypeError。"""
    with pytest.raises(TypeError, match="应为字符串"):
        _coerce(value, {"type": "string"})


def test_coerce_string_enum_after_strip_and_chinese_values():
    """enum 校验发生在 strip 之后；不在枚举内抛 ValueError（错误信息列出可选值）。"""
    p = {"type": "string", "enum": ["bar", "line", "pie"]}
    assert _coerce(" bar ", p) == "bar"
    with pytest.raises(ValueError, match="bar/line/pie"):
        _coerce("radar", p)
    zh = {"type": "string", "enum": ["柱状图", "折线图"]}
    assert _coerce(" 柱状图 ", zh) == "柱状图"
    with pytest.raises(ValueError, match="取值须为"):
        _coerce("饼图", zh)


def test_coerce_unknown_schema_type_falls_back_to_string_rules():
    """未声明的其它 type（如 date/自定义标记）保持字符串回落，不抛未知类型错误。"""
    assert _coerce(" 2026-12-27 ", {"type": "date"}) == "2026-12-27"
    assert _coerce(42, {"type": "timestamp"}) == "42"
    with pytest.raises(TypeError, match="应为字符串"):
        _coerce(None, {"type": "date"})


# ---------- 公开入口端到端 ----------

def test_offered_tools_payload_conforms_to_openai_protocol(monkeypatch):
    """offered_tools(agent) → OpenAI tools 协议；每个参数 schema 来自注册表且可序列化。"""
    monkeypatch.setenv("SCHOLAR_REACT_EXTERNAL", "0")
    set_doc_mode("paper")
    try:
        offered = react.offered_tools("reader")
        assert [t["function"]["name"] for t in offered] == ["kb_search", "get_meta"]
        assert offered == openai_tools("reader", external=False)
        json.dumps(offered)
        for item in offered:
            assert set(item) == {"type", "function"}
            assert item["type"] == "function"
            fn = item["function"]
            assert set(fn) == {"name", "description", "parameters"}
            assert fn["description"]
            params = fn["parameters"]
            assert params["type"] == "object"
            assert set(params["required"]) <= set(params["properties"])
        kb = offered[0]["function"]["parameters"]
        assert kb == TOOLS["kb_search"].input_schema
        assert kb["required"] == ["paper_id", "query"]
        assert kb["properties"]["top_k"] == {
            "type": "integer", "description": kb["properties"]["top_k"]["description"],
            "default": 10, "minimum": 1, "maximum": 30}
        # 外部工具开关打开后 reader 能拿到外部工具（含 max_results 整数参数）
        monkeypatch.setenv("SCHOLAR_REACT_EXTERNAL", "1")
        names = [t["function"]["name"] for t in react.offered_tools("reader")]
        assert names == ["kb_search", "get_meta", "arxiv_search", "github_repro"]
    finally:
        set_doc_mode("paper")


def test_model_string_args_coerced_then_passed_to_tool_fn(monkeypatch):
    """模型输出全是字符串的真实链路：validate_tool_args 矫正 → call_tool 把矫正后的
    Python 实参传给工具函数（未知键丢弃，避免 handler **args TypeError）。"""
    captured = {}

    def fake_arxiv_search(**kw):
        captured.update(kw)
        return {"ok": True, "entries": [], "source": "stub"}

    probe = dataclasses.replace(TOOLS["arxiv_search"], fn=fake_arxiv_search)
    monkeypatch.setitem(TOOLS, "arxiv_search", probe)

    raw_model_args = {"query": "attention", "max_results": "5", "include": "true"}
    args, err = validate_tool_args("arxiv_search", raw_model_args)
    assert err == ""
    assert args == {"query": "attention", "max_results": 5}, "字符串整数矫正、未知键丢弃"

    res = call_tool("explore", "arxiv_search", None, emit_events=False, **args)
    assert res["ok"] is True and res["tool"] == "arxiv_search"
    assert captured == {"query": "attention", "max_results": 5}
    assert isinstance(captured["max_results"], int), "工具函数收到的是 int 而非 str"


def test_validate_tool_args_end_to_end_number_and_boolean_tool(monkeypatch):
    """number / boolean schema 经公开链路（validate_tool_args → call_tool）传到工具函数。"""
    captured = {}

    def fake_fn(**kw):
        captured.update(kw)
        return {"ok": True}

    schema = {"type": "object", "required": ["alpha"], "properties": {
        "alpha": {"type": "number", "minimum": 0, "maximum": 1},
        "verbose": {"type": "boolean"},
    }}
    probe = ToolSpec(name="probe_num_bool", desc="探针", params={}, allowed_agents={"reader"},
                     fn=fake_fn, input_schema=schema)
    monkeypatch.setitem(TOOLS, "probe_num_bool", probe)
    args, err = validate_tool_args("probe_num_bool",
                                   {"alpha": "0.6", "verbose": "true", "junk": 1})
    assert err == "" and args == {"alpha": 0.6, "verbose": True}
    res = call_tool("reader", "probe_num_bool", None, emit_events=False, **args)
    assert res["ok"] is True
    assert captured == {"alpha": 0.6, "verbose": True}
    assert isinstance(captured["alpha"], float) and captured["verbose"] is True
    # 非数字 / 非布尔 → validate_tool_args 返回错误信息而非抛异常
    assert "应为数字" in validate_tool_args("probe_num_bool", {"alpha": "nan?"})[1]
    assert "应为布尔值" in validate_tool_args(
        "probe_num_bool", {"alpha": 0.5, "verbose": "maybe"})[1]


def test_validate_tool_args_json_string_object_and_none_handling():
    """公开校验入口：JSON 串表格 → dict；None 视同未传（缺必填则报错）。"""
    args, err = validate_tool_args(
        "chart_spec_builder",
        {"table": '{"headers": ["m", "bleu"], "rows": [["A", 41.0]]}', "x_col": "0",
         "chart_type": " line "})
    assert err == ""
    assert args["table"] == {"headers": ["m", "bleu"], "rows": [["A", 41.0]]}
    assert args["x_col"] == 0 and args["chart_type"] == "line"

    clean, err2 = validate_tool_args("kb_search", {"paper_id": "p1", "query": "q",
                                                   "top_k": None})
    assert err2 == "" and clean == {"paper_id": "p1", "query": "q"}
    assert validate_tool_args("kb_search", {"paper_id": "p1", "query": None})[1] \
        .startswith("缺少必填参数")
