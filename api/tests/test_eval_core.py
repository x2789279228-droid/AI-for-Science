r"""深挖工程 0.6：核心题库评测纯函数单测——档位裁决 / 类别过滤 / 两种命中判定 /
按类别检索汇总。测试不联网（EMBEDDING_BACKEND=off，不触发 hybrid_search）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_gold as eg

# ---------- 档位裁决 ----------

def test_resolve_profile_mapping():
    assert eg.resolve_profile(True, "full") == "fast"      # --skip-llm 映射 fast
    assert eg.resolve_profile(False, "fast") == "fast"
    assert eg.resolve_profile(False, "full") == "full"
    with pytest.raises(SystemExit):
        eg.resolve_profile(False, "quick")


# ---------- 类别过滤 ----------

def test_filter_goldset_by_category_and_unknown():
    entries = [{"id": "a", "category": "single_hop"}, {"id": "b", "category": "temporal"},
               {"id": "c", "category": "abstain_ood"}]
    assert [e["id"] for e in eg.filter_goldset(entries, {"temporal"})] == ["b"]
    assert len(eg.filter_goldset(entries, None)) == 3
    assert len(eg.filter_goldset(entries, {"single_hop", "abstain_ood"})) == 2
    with pytest.raises(SystemExit):
        eg.filter_goldset(entries, {"single_hop", "typo_cat"})


# ---------- 两种命中判定：块 id 交集 / 引文 ----------

def test_hit_by_block_id_intersection():
    ev = [{"block_ids": ["b12", "b13"], "quote": ""}]
    assert eg.hit_by_block_or_quote(ev, {"block_ids": ["b13"], "text": "任意文本"})
    assert not eg.hit_by_block_or_quote(ev, {"block_ids": ["b99"], "text": "任意文本"})
    assert not eg.hit_by_block_or_quote(ev, {"block_ids": [], "text": "任意文本"})


def test_hit_by_quote_loose_vs_strict():
    ev = [{"block_ids": [], "quote": "Deep residual learning for im- age recognition"}]
    # 宽松口径：断词写法差异（im- age / image）归一后命中
    loose_hit = {"block_ids": [], "text": "… Deep residual learning for image recognition …"}
    assert eg.hit_by_block_or_quote(ev, loose_hit)
    assert not eg.hit_by_block_or_quote(ev, loose_hit, strict=True)
    # 严格口径：逐字（仅空白归一）才命中
    verbatim = {"block_ids": [], "text": "… Deep residual learning for im-  age recognition …"}
    assert eg.hit_by_block_or_quote(ev, verbatim, strict=True)
    assert eg.hit_by_block_or_quote(ev, verbatim)


def test_hit_quote_whitespace_normalization():
    ev = [{"block_ids": [], "quote": "a  constant number of\noperations"}]
    assert eg.hit_by_block_or_quote(ev, {"block_ids": [], "text": "A constant number of operations"},
                                    strict=True)
    assert not eg.hit_by_block_or_quote(ev, {"block_ids": [], "text": "constant operations"})


# ---------- 按类别检索汇总 ----------

def test_retrieval_stats_per_category():
    records = [
        {"id": "q1", "category": "single_hop", "hit5": True, "strict5": True, "rank": 1},
        {"id": "q2", "category": "single_hop", "hit5": True, "strict5": False, "rank": 3},
        {"id": "q3", "category": "table", "hit5": False, "strict5": False, "rank": 0},
    ]
    by_cat: dict = {}
    for r in records:
        by_cat.setdefault(r["category"], []).append(r)
    single = eg.retrieval_stats(by_cat["single_hop"])
    assert single["n"] == 2
    assert single["recall_at5"] == 1.0 and single["strict_recall_at5"] == 0.5
    assert abs(single["mrr_at5"] - round((1 + 1 / 3) / 2, 3)) < 1e-6   # 汇总保留 3 位
    table = eg.retrieval_stats(by_cat["table"])
    assert table["recall_at5"] == 0.0 and table["mrr_at5"] == 0.0
    overall = eg.retrieval_stats(records)
    assert abs(overall["recall_at5"] - round(2 / 3, 3)) < 1e-6
    assert eg.retrieval_stats([])["n"] == 0


# ---------- 拒答规则口径（独立于判卷器） ----------

def test_abstain_rule_honest():
    assert eg.abstain_rule_honest({"answer": "未找到依据，无法回答。", "mode": "generative"})
    assert eg.abstain_rule_honest({"answer": "根据现有文献无法回答该问题。", "mode": "refusal"})
    assert not eg.abstain_rule_honest({"answer": "答案是 28.4 BLEU。", "mode": "generative"})


# ---------- 核心题库加载 ----------

def test_load_goldset_dict_or_list(tmp_path):
    p = tmp_path / "g.json"
    p.write_text('{"questions": [{"id": "x", "category": "single_hop"}]}', encoding="utf-8")
    assert eg.load_goldset(p)[0]["id"] == "x"
    p.write_text('[{"id": "y", "category": "table"}]', encoding="utf-8")
    assert eg.load_goldset(p)[0]["id"] == "y"


def test_core_answer_metrics_reports_n_and_small_sample(monkeypatch):
    """修复五轮（P1-1）：判对率同时输出每类 n；n<3 标 small_sample；判卷关不输出比率。"""
    import types
    entries = [
        {"id": "t1", "category": "table", "question": "q1", "papers": ["p1"],
         "expect": {"kind": "answer", "reference_answer": "r1", "key_points": ["k1"],
                    "must_not_claim": []}},
        *[{"id": f"f{i}", "category": "formula", "question": f"q{i}", "papers": ["p1"],
           "expect": {"kind": "answer", "reference_answer": "r", "key_points": ["k"],
                      "must_not_claim": []}} for i in (2, 3, 4)],
    ]
    monkeypatch.setattr(eg, "resolve_goldset_papers", lambda ps: ["p1"])
    monkeypatch.setattr(eg, "qa_round",
                        lambda client, pid, q, tag="": ({"answer": "ans", "claims": [],
                                                         "guardrails": []}, "c", {}))
    stub = types.ModuleType("eval_judge")
    stub.judge_answer = lambda *a, **k: {"ok": True, "judge_failed": False,
                                         "correctness": "correct", "missing_points": [],
                                         "extra_claims": [], "reason": ""}
    monkeypatch.setitem(sys.modules, "eval_judge", stub)
    r = eg.core_answer_metrics(None, entries, True)
    assert r["correct_judged_n"] == {"table": 1, "formula": 3}
    assert r["small_sample"] == ["table"]
    assert r["correct_judged"] == {"table": 1.0, "formula": 1.0}
    r2 = eg.core_answer_metrics(None, entries, False)
    assert r2["correct_judged_n"] == {"table": 1, "formula": 3}
    assert r2["correct_judged"] == {}       # 判卷关：not_judged 不产出比率
