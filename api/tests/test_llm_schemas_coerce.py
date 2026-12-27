"""结构化输出宽松矫正补测（A1-b）：app/llm/schemas.py 的坏输入回落分支。

覆盖 _coerce_eid / _coerce_ids / _coerce_bool（JudgeAbstention 与 DedupVerdict）/
_coerce_intent / _coerce_conf / _coerce_name / _coerce_aliases（含类型归一与截断）；
通过 pydantic model_validate 走公开校验入口，不触网、不调 LLM。
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.llm import schemas

# ---------- _coerce_eid / Claim.evidence_ids ----------

@pytest.mark.parametrize("value,expected", [
    (1, 1),
    (12, 12),
    (1.0, 1),
    (3.0, 3),
    ("1", 1),
    ("E1", 1),
    ("E12 extra", 12),
    ("  E7", 7),
    (True, None),
    (False, None),
    (1.5, None),
    ("abc", None),
    ("", None),
    (None, None),
    ([1], None),
    ({"eid": 1}, None),
], ids=['1_1', '12_12', '1_0_1', '3_0_3', '1_1_4', 'E1_1', 'E12_extra_12', 'E7_7', 'true_none', 'false_none', '1_5_none', 'abc_none', 'empty_none', 'none_none', '1_none', 'eid_1_none'])
def test_coerce_eid_accepts_int_float_numeric_strings_and_drops_others(value, expected):
    """_coerce_eid：1/1.0/'1'/'E1' → int；bool/小数/无数字/容器 → None（静默丢弃）。"""
    assert schemas._coerce_eid(value) is expected


def test_claim_evidence_ids_non_list_falls_back_to_empty():
    """Claim.evidence_ids 非列表（字符串/字典/None）→ []（不抛校验错误）。"""
    for bad in ("E1, E2", {"eid": 1}, None, 5):
        claim = schemas.Claim.model_validate({"text": "论断", "evidence_ids": bad})
        assert claim.evidence_ids == [], bad


def test_claim_evidence_ids_coerces_dedupes_and_drops_invalid_items():
    """Claim.evidence_ids 列表项混合类型：归一为 int、去重、丢弃 bool/无效项。"""
    claim = schemas.Claim.model_validate({
        "text": "论断",
        "evidence_ids": [1, "2", "E3", 1.0, True, False, "abc", None, 2, "E03"],
    })
    assert claim.evidence_ids == [1, 2, 3], "去重且保留首次出现顺序；bool/无效项丢弃"


def test_claim_quotes_still_accepts_dict_and_list_forms():
    """既有 quotes 宽松口径不回归：E 键/列表形式 → {int: str}，空引文丢弃。"""
    from_dict = schemas.Claim.model_validate(
        {"text": "t", "quotes": {"E1": "  引文一  ", "2": "", "bad": "x"}})
    assert from_dict.quotes == {1: "引文一"}
    from_list = schemas.Claim.model_validate(
        {"text": "t", "quotes": [{"eid": "E2", "quote": " 引文二 "},
                                 {"evidence_id": 3, "quote": "三"},
                                 {"id": 4, "quote": "   "}, "junk"]})
    assert from_list.quotes == {2: "引文二", 3: "三"}


# ---------- JudgeAbstention._coerce_bool / DedupVerdict._coerce_bool ----------

@pytest.mark.parametrize("value,expected", [
    (True, True),
    (False, False),                       # bool 原样返回（L116）
    ("true", True),
    ("TRUE", True),
    (" yes ", True),
    ("1", True),
    ("是", True),
    ("真", True),
    ("false", False),
    ("no", False),
    ("0", False),
    ("否", False),
    ("", False),
    (1, True),
    (0, False),
], ids=['true_true', 'false_false', 'true_true_2', 'TRUE_true', 'yes_true', '1_true', '是_true', '真_true', 'false_false_8', 'no_false', '0_false', '否_false', 'empty_false', '1_true_13', '0_false_14'])
def test_judge_abstention_coerces_bool_from_bool_string_and_truthy(value, expected):
    """JudgeAbstention 的 honestly_abstained / fabricated：布尔/字符串/数字宽松转换。"""
    m = schemas.JudgeAbstention.model_validate(
        {"honestly_abstained": value, "fabricated": value, "reason": "r"})
    assert m.honestly_abstained is expected and m.fabricated is expected


def test_judge_abstention_bool_defaults_false_when_omitted():
    """缺省字段走默认 False（不报错）。"""
    m = schemas.JudgeAbstention.model_validate({})
    assert m.honestly_abstained is False and m.fabricated is False


@pytest.mark.parametrize("value,expected", [
    (True, True),
    (False, False),
    ("true", True),
    (" yes ", True),
    ("1", True),
    ("是", True),
    ("同族", True),
    ("same", True),
    ("false", False),
    ("no", False),
    ("0", False),
    ("不同", False),
    ("", False),
    (1, True),
    (0, False),
], ids=['true_true', 'false_false', 'true_true_2', 'yes_true', '1_true', '是_true', '同族_true', 'same_true', 'false_false_8', 'no_false', '0_false', '不同_false', 'empty_false', '1_true_13', '0_false_14'])
def test_dedup_verdict_coerces_same_family_variants(value, expected):
    """DedupVerdict.same_family：含中文『是/同族』与 same 的宽松布尔；无效串 → False。"""
    m = schemas.DedupVerdict.model_validate({"same_family": value, "confidence": 0.5})
    assert m.same_family is expected


# ---------- CitationIntent._coerce_intent ----------

@pytest.mark.parametrize("value,expected", [
    ("background", "background"),
    ("BG", "background"),
    (" Uses ", "uses"),
    ("use", "uses"),
    ("adopts", "uses"),
    ("builds on", "uses"),
    ("compares", "compares"),
    ("compare", "compares"),
    ("contrast", "compares"),
    ("critiques", "critiques"),
    ("critique", "critiques"),
    ("criticizes", "critiques"),
    ("limitation", "critiques"),
    ("perfunctory", "perfunctory"),
    ("perfunct", "perfunctory"),
    ("perfun ctory", "perfunctory"),
    (None, None),                          # None → str(None or "") = "" → 不在映射
    ("", None),
    ("unknown-intent", None),
], ids=['background_background', 'BG_background', 'Uses_uses', 'use_uses', 'adopts_uses', 'builds_on_uses', 'compares_compares', 'compare_compares', 'contrast_compares', 'critiques_critiques', 'critique_critiques', 'criticizes_critiques', 'limitation_critiques', 'perfunctory_perfunctory', 'perfunct_perfunctory', 'perfun_ctory_perfunctory', 'none_none', 'empty_none', 'unknown_intent_none'])
def test_citation_intent_coerces_aliases_and_rejects_unknown(value, expected):
    """CitationIntent.intent：大小写/空白不敏感的别名归一；未知/空 → 校验错误。"""
    if expected is None:
        with pytest.raises(ValidationError, match="intent 必须是"):
            schemas.CitationIntent.model_validate({"idx": 1, "intent": value})
    else:
        m = schemas.CitationIntent.model_validate({"idx": 1, "intent": value})
        assert m.intent == expected


def test_citation_intent_list_validates_mixed_entries():
    """CitationIntentList：合法别名归一、非法项整批校验失败（pydantic 行为）。"""
    ok = schemas.CitationIntentList.model_validate(
        {"intents": [{"idx": 1, "intent": "bg"}, {"idx": 2, "intent": "critique"}]})
    assert [i.intent for i in ok.intents] == ["background", "critiques"]
    with pytest.raises(ValidationError):
        schemas.CitationIntentList.model_validate(
            {"intents": [{"idx": 1, "intent": "bg"}, {"idx": 2, "intent": "nonsense"}]})


# ---------- DedupVerdict._coerce_conf ----------

@pytest.mark.parametrize("value,expected", [
    (0.7, 0.7),
    ("0.7", 0.7),
    (1, 1.0),
    ("1.5", 1.0),      # 上越界钳到 1.0
    (-0.2, 0.0),       # 下越界钳到 0.0
    ("abc", 0.5),      # 非数字回落 0.5
    ("", 0.5),
    (None, 0.5),
    ([], 0.5),
    ({}, 0.5),
], ids=['0_7_0_7', '0_7_0_7_1', '1_1_0', '1_5_1_0', '0_2_0_0', 'abc_0_5', 'empty_0_5', 'none_0_5', '0_5', '0_5_9'])
def test_dedup_verdict_confidence_clamps_or_falls_back(value, expected):
    """DedupVerdict.confidence：可转 float 则钳到 [0,1]，否则回落默认 0.5。"""
    m = schemas.DedupVerdict.model_validate({"same_family": True, "confidence": value})
    assert m.confidence == pytest.approx(expected)


def test_dedup_verdict_confidence_bool_is_numeric_existing_behavior():
    """现有行为：bool 可 float() → True=1.0 / False=0.0（宽松转换，非 bug 阻断）。"""
    assert schemas.DedupVerdict.model_validate({"confidence": True}).confidence == 1.0
    assert schemas.DedupVerdict.model_validate({"confidence": False}).confidence == 0.0


# ---------- KGEntity: name / type / aliases ----------

def test_kg_entity_name_is_stripped_and_empty_rejected():
    """KGEntity.name：去空白；空串/纯空白/None 抛校验错误（_coerce_name L263）。"""
    assert schemas.KGEntity.model_validate({"name": "  BERT  "}).name == "BERT"
    assert schemas.KGEntity.model_validate({"name": 123}).name == "123"
    for bad in ("", "   ", None):
        with pytest.raises(ValidationError, match="实体 name 不能为空"):
            schemas.KGEntity.model_validate({"name": bad})


@pytest.mark.parametrize("value,expected", [
    ("Method", "method"),
    ("model", "model"),
    ("DATA", "dataset"),
    ("task", "task"),
    ("metric", "metric"),
    ("other", "other"),
    ("unknown-type", "other"),
    ("", "other"),
    (None, "other"),
], ids=['Method_method', 'model_model', 'DATA_dataset', 'task_task', 'metric_metric', 'other_other', 'unknown_type_other', 'empty_other', 'none_other'])
def test_kg_entity_type_maps_known_and_falls_back_to_other(value, expected):
    """KGEntity.type：已知类型大小写不敏感归一，未知/空归 other。"""
    assert schemas.KGEntity.model_validate({"name": "X", "type": value}).type == expected


def test_kg_entity_aliases_string_list_dedupe_strip_and_truncate():
    """KGEntity.aliases：单字符串包列表；去空白去重保序；非列表 → []；最多保留 12 个。"""
    as_str = schemas.KGEntity.model_validate({"name": "X", "aliases": " 别名 "})
    assert as_str.aliases == ["别名"]

    mixed = schemas.KGEntity.model_validate(
        {"name": "X", "aliases": [" a ", "a", "", None, "b", 1, "1", "  b  "]})
    assert mixed.aliases == ["a", "b", "1"], "去空白、去重、去空项、非字符串转字符串"

    for bad in (None, 5, {"a": 1}, True):
        assert schemas.KGEntity.model_validate({"name": "X", "aliases": bad}).aliases == []

    many = [f"alias{i}" for i in range(15)] + ["a", "alias0"]
    truncated = schemas.KGEntity.model_validate(
        {"name": "X", "aliases": ["a"] + many}).aliases
    assert len(truncated) == 12 and truncated[0] == "a", "最多保留前 12 个（保序）"


def test_kg_extract_validates_entities_and_relations_loosely():
    """KGExtract 集成：实体别名清洗 + 未知关系归 cooccur + 空端点名称拒绝。"""
    out = schemas.KGExtract.model_validate({
        "entities": [{"name": " BERT ", "type": "Model", "aliases": ["bert", "BERT"]}],
        "relations": [{"source": "BERT", "target": "MLM", "relation": "evaluated on"}],
    })
    assert out.entities[0].name == "BERT" and out.entities[0].type == "model"
    assert out.entities[0].aliases == ["bert", "BERT"]
    assert out.relations[0].relation == "evaluated_on"
    unknown = schemas.KGExtract.model_validate({
        "relations": [{"source": "A", "target": "B", "relation": "custom rel"}],
    })
    assert unknown.relations[0].relation == "cooccur"
    with pytest.raises(ValidationError):
        schemas.KGEntity.model_validate({"name": "   "})
