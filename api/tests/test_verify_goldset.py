r"""深挖工程 0.5：verify_goldset 的变异测试——改坏一条引文必须报错；
key_points 未覆盖必须报错；正常题库全过。只读 data-real DocIR，不联网。"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_goldset as vg

DOCIR = Path(__file__).resolve().parents[2] / "data-real" / "docir"
GOLD = Path(__file__).resolve().parents[1] / "scripts" / "goldset_core.json"

# 语料 data-real/ 不入库（.gitignore: data-*/）：干净检出 / CI 必然缺席，此时整模块跳过，
# 不能让变异用例在「解析不到任何论文」的空语料上空转通过。
pytestmark = pytest.mark.skipif(
    not DOCIR.exists(),
    reason="需要未入库的本地语料 data-real/docir；金标体检由 make 的官方门禁单独跑")


def _load() -> list[dict]:
    data = json.loads(GOLD.read_text(encoding="utf-8"))
    return data.get("questions", data) if isinstance(data, dict) else data


def test_goldset_real_passes():
    assert vg.verify(_load(), DOCIR) == []


def test_mutation_bad_quote_detected():
    """变异测试：故意改坏一条引文的一个词 → 必须报错。"""
    entries = copy.deepcopy(_load())
    victim = next(e for e in entries if e.get("evidence"))
    victim["evidence"][0]["quote"] = victim["evidence"][0]["quote"] + "（变异注入的假引文）"
    errors = vg.verify(entries, DOCIR)
    assert any("引文未逐字命中" in e for e in errors), errors


def test_mutation_bad_keypoint_detected():
    entries = copy.deepcopy(_load())
    victim = next(e for e in entries
                  if (e.get("expect") or {}).get("kind") == "answer"
                  and (e.get("expect") or {}).get("key_points"))
    victim["expect"]["key_points"] = ["绝不存在的要点XYZ"]
    errors = vg.verify(entries, DOCIR)
    assert any("key_point 未被引文/参考答案覆盖" in e for e in errors), errors


def test_duplicate_id_detected():
    entries = copy.deepcopy(_load())
    entries[1]["id"] = entries[0]["id"]
    errors = vg.verify(entries, DOCIR)
    assert any("id 重复" in e for e in errors), errors


def test_missing_expect_kind_detected():
    """twin_09 教训：expect.kind 缺失必须报错（否则被当普通问答题判卷）。"""
    entries = copy.deepcopy(_load())
    victim = next(e for e in entries if e["id"] == "twin_09")
    victim["expect"].pop("kind", None)
    errors = vg.verify(entries, DOCIR)
    assert any("expect.kind 缺失" in e for e in errors), errors


def test_temporal_and_compare_kind_enforced():
    entries = copy.deepcopy(_load())
    t = next(e for e in entries if e["category"] == "temporal")
    t["expect"]["kind"] = "answer"
    c = next(e for e in entries if e["category"] == "compare")
    c["expect"]["kind"] = "answer"
    errors = vg.verify(entries, DOCIR)
    assert any("temporal 的 expect.kind 必须是 time_window" in e for e in errors), errors
    assert any("compare 的 expect.kind 必须是 compare" in e for e in errors), errors


def test_category_minimum_enforced():
    entries = [e for e in _load() if e["category"] != "table"]
    errors = vg.verify(entries, DOCIR)
    assert any("类别 table" in e for e in errors), errors


def test_norm_verify_merges_hyphen_artifacts():
    assert vg.norm_verify("im- age") == vg.norm_verify("image") == "image"
    assert vg.norm_verify("A  B\nC") == "a b c"
    assert vg.norm_verify("self-supervised") == "self-supervised"   # 真连字符保留
