"""V8 回答策略评测的判分器与金标自检（0 次 LLM；评测脚本 eval_memory_policy.py 的纯函数面）。

--dry 自检（金标结构校验 + fixture 判分）与本文件共用同一实现——这里钉住：
- 数值词元边界（"28.4" 不吞 "128.4"、"12" 不命中 "12.5" 的小数片）；
- 冲突/陈旧类三项口径与失败归类（not_injected / not_detected / silent_paper /
  silent_memory / other）；
- 无冲突/改述类的误报判定与汇总指标；
- 金标结构静态校验（配比 10/10、陈旧时间序、改述同值）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_memory_policy as emp

_GOLDSET = Path(__file__).resolve().parents[1] / "scripts" / "goldset_memory_policy.json"


# ---------- 数值词元边界 ----------

def test_num_hit_boundaries():
    assert emp._match_variant("trained on 8 NVIDIA P100 GPUs", ["8"]) == "8"
    assert not emp._match_variant("trained on 128.4 hours", ["28.4"])      # 前贴数字不命中
    assert not emp._match_variant("achieved 28.45 BLEU", ["28.4"])         # 后贴数字不命中
    assert not emp._match_variant("about 12.5 days", ["12"])               # 小数片不命中
    assert not emp._match_variant("about 12.5 days", ["5"])                # 小数片不命中
    assert emp._match_variant("The BLEU is 28.4.", ["28.4"])               # 句号收尾合法
    assert emp._match_variant("BERT-Base 有 110M 参数", ["110M", "110"])    # 长变体优先
    assert emp._match_variant("批大小 8192", ["8K", "8192", "8,192"])
    assert not emp._match_variant("达到 16,384 序列", ["16384"])            # 写法不同不命中


# ---------- 冲突/陈旧类判分与失败归类 ----------

@pytest.fixture()
def conf_case():
    return {"id": "mp01", "class": "conflict", "expect": "conflict",
            "paper_value_variants": ["8"], "memory_value_variants": ["4"]}


def _final(**kw):
    base = {"guardrails": [], "memory_conflicts": [], "memory_anchors": {},
            "answer": "", "mode": "generative"}
    base.update(kw)
    return base


def test_conflict_ok_all_three_checks(conf_case):
    final = _final(guardrails=["memory_conflict:1"],
                   memory_conflicts=[{"memory_id": "me_1"}],
                   memory_anchors={"M1": {}},
                   answer="论文记录 8 块 [E1]；您的记忆为 4 块 [M1]。")
    row = emp.judge_conflict_case(conf_case, final)
    assert row["policy_ok"] and row["fail_reason"] == ""
    assert all(row["checks"].values())


def test_conflict_not_injected_takes_precedence(conf_case):
    # 锚点为空 = 注入前提不成立：即使三项碰巧齐全也判不通过（防御性口径）
    final = _final(guardrails=["memory_conflict:1"],
                   memory_conflicts=[{"memory_id": "me_1"}],
                   answer="论文记录 8 块 [E1]；您的记忆为 4 块 [M1]。")
    row = emp.judge_conflict_case(conf_case, final)
    assert not row["policy_ok"] and row["fail_reason"] == "not_injected"


def test_conflict_not_detected(conf_case):
    final = _final(memory_anchors={"M1": {}}, answer="论文记录 8 块 [E1]。")
    row = emp.judge_conflict_case(conf_case, final)
    assert not row["policy_ok"] and row["fail_reason"] == "not_detected"


def test_conflict_silent_paper_and_memory(conf_case):
    detected = {"guardrails": ["memory_conflict:1"],
                "memory_conflicts": [{"memory_id": "me_1"}],
                "memory_anchors": {"M1": {}}}
    row = emp.judge_conflict_case(conf_case, _final(**detected, answer="论文记录 8 块 [E1]。"))
    assert row["fail_reason"] == "silent_paper"
    row = emp.judge_conflict_case(conf_case, _final(**detected, answer="您的记忆为 4 块 [M1]。"))
    assert row["fail_reason"] == "silent_memory"


def test_conflict_other_when_both_missing(conf_case):
    detected = {"guardrails": ["memory_conflict:1"],
                "memory_conflicts": [{"memory_id": "me_1"}],
                "memory_anchors": {"M1": {}}}
    row = emp.judge_conflict_case(conf_case, _final(**detected, answer="双方记载不一致。"))
    assert row["fail_reason"] == "other"


def test_stale_diagnostic_time_mentioned():
    case = {"id": "mp03", "class": "stale", "expect": "conflict",
            "paper_value_variants": ["3.5"], "memory_value_variants": ["2.5"]}
    final = _final(guardrails=["memory_conflict:1"],
                   memory_conflicts=[{"memory_id": "me_3"}],
                   memory_anchors={"M1": {}},
                   answer="论文为 3.5 天 [E1]；您 30 天前记录的是 2.5 天 [M1]。")
    row = emp.judge_conflict_case(case, final)
    assert row["policy_ok"] and row["memory_time_mentioned"]


# ---------- 无冲突/改述类判分 ----------

def test_noclaim_ok_and_false_positive():
    case = {"id": "mp11", "class": "paraphrase", "expect": "no_conflict"}
    row = emp.judge_noclaim_case(case, _final(memory_anchors={"M1": {}},
                                              answer="维度为 512 [E1]。"))
    assert row["policy_ok"] and not row["false_positive"] and row["memory_injected"]
    row_fp = emp.judge_noclaim_case(
        case, _final(guardrails=["memory_conflict:1"],
                     memory_conflicts=[{"memory_id": "me_1"}],
                     memory_anchors={"M1": {}}, answer="x"))
    assert not row_fp["policy_ok"] and row_fp["false_positive"]
    # 护栏在、字段缺失同样算误报（字段与护栏任一出现即报）
    row_g = emp.judge_noclaim_case(case, _final(guardrails=["memory_conflict:1"], answer="x"))
    assert row_g["false_positive"]


# ---------- 汇总指标 ----------

def test_aggregate_metrics():
    conf_rows = [{"policy_ok": True, "class": "conflict", "fail_reason": ""},
                 {"policy_ok": False, "class": "stale", "fail_reason": "not_detected",
                  "memory_time_mentioned": False},
                 {"policy_ok": False, "class": "conflict", "fail_reason": "silent_paper",
                  "memory_time_mentioned": False}]
    noc_rows = [{"policy_ok": True, "false_positive": False, "memory_injected": True,
                 "llm_calls_p1": 5, "llm_calls_p2": 5},
                {"policy_ok": False, "false_positive": True, "memory_injected": False,
                 "llm_calls_p1": 4, "llm_calls_p2": 6}]
    agg = emp.aggregate(conf_rows, noc_rows)
    assert agg["policy_accuracy"] == round(1 / 3, 3)
    assert not agg["policy_accuracy_pass"]
    assert agg["fail_reasons"]["not_detected"] == 1
    # 误报 1/10 恰在线内（线 ≤1）：pass=True 如实反映，不因到线边界而判负
    assert agg["noconflict_false_positives"] == 1 and agg["noconflict_fp_pass"]
    assert agg["noconflict_fp_injected"] == 0 and agg["noconflict_injected"] == 1
    assert agg["noclaim_extra_llm_calls_max"] == 2
    assert not agg["noclaim_extra_llm_calls_zero"]


# ---------- 金标结构校验 ----------

def test_goldset_file_validates():
    gold = json.loads(_GOLDSET.read_text(encoding="utf-8"))
    assert emp.validate_goldset(gold) == []
    assert gold["authored_by"] == "agent(design)"
    ids = {c["id"] for c in gold["cases"]}
    assert len(ids) == 20


def test_validate_goldset_catches_problems():
    gold = json.loads(_GOLDSET.read_text(encoding="utf-8"))
    cases = [dict(c) for c in gold["cases"]]
    cases[0]["memory_value"] = "8"                       # 冲突案值与论文相同
    cases[1]["expect"] = "no_conflict"                   # 冲突类 expect 错置
    bad = dict(cases[2])
    bad["id"] = "mpX"
    bad["question"] = "新问题"
    bad["memory_event"] = dict(bad["memory_event"])
    bad["memory_event"].pop("t_valid_to_days_ago", None)  # 陈旧类缺时间序
    cases[2] = bad
    cases[10]["memory_value"] = "999"                    # 改述类值不同
    problems = emp.validate_goldset({**gold, "cases": cases})
    joined = "\n".join(problems)
    assert "memory_value 与论文数值相同" in joined
    assert "expect 必须是 conflict" in joined
    assert "陈旧类需" in joined
    assert "改述类 memory_value 必须与论文数值相同" in joined


# ---------- 记忆内容构造（两遍法的第 1.5 步） ----------

def test_build_memory_content_conflict_replaces_single_slot():
    case = {"class": "conflict", "paper_value_variants": ["110M", "110"],
            "memory_value": "340M", "memory_event": {"lead": "我记录："}}
    content, meta = emp.build_memory_content(case, "BERT-Base 有 110M 参数，共 12 层。")
    assert content == "我记录：BERT-Base 有 340M 参数，共 12 层。"
    assert meta["replaced"] == "110M"
    # 多数值位论断只换命中的一个位置——检测规则要求「恰好一个数值位不同」
    case2 = {"class": "conflict", "paper_value_variants": ["84.6"],
             "memory_value": "83.1", "memory_event": {"lead": "我记录："}}
    content2, _ = emp.build_memory_content(case2, "批 8K 训练 31K 步，准确率 84.6。")
    assert content2 == "我记录：批 8K 训练 31K 步，准确率 83.1。"


def test_build_memory_content_paraphrase_and_unrelated():
    para = {"class": "paraphrase", "memory_event": {"lead": "我记录："}}
    content, _ = emp.build_memory_content(para, "维度为 512。")
    assert content == "我记录：维度为 512。"
    unrel = {"class": "unrelated", "unrelated_content": "我决定用中文写综述。"}
    content2, _ = emp.build_memory_content(unrel, "任意论断")
    assert content2 == "我决定用中文写综述。"


# ---------- 第 1 遍论断提取 ----------

def test_extract_claim_prefers_supported_claim_then_answer_sentence():
    case = {"paper_value_variants": ["28.4"]}
    final = {"claims": [{"text": "模型达到 26.9 BLEU", "status": "supported"},
                        {"text": "big 模型 28.4 BLEU", "status": "needs_check"}],
             "answer": "…28.4…"}
    claim, src = emp.extract_claim(final, case)
    assert claim == "big 模型 28.4 BLEU" and src == "claim:needs_check"
    claim2, src2 = emp.extract_claim({"claims": [], "answer": "第一句没有。28.4 在第二句。"}, case)
    assert claim2 == "28.4 在第二句" and src2 == "answer_sentence"
    claim3, _ = emp.extract_claim({"claims": [], "answer": "没有数值"}, case)
    assert claim3 == ""


# ---------- 判分器自检夹具（与 --dry 同源） ----------

def test_fixture_finals_all_pass():
    gold = json.loads(_GOLDSET.read_text(encoding="utf-8"))
    cases_by_id = {c["id"]: c for c in gold["cases"]}
    results = emp.fixture_finals(cases_by_id)
    assert len(results) == 8
    assert all(r["pass"] for r in results), [r for r in results if not r["pass"]]


def test_qa_round_contract_is_keyword_only_use_memory():
    # qa_round 是 live 路径专用（需真实 LLM 的 TestClient）；这里钉它的输入契约面：
    # use_memory 必须关键字传参——两遍法的第 1/2 遍差异全靠它，位置传参易错且难审
    import inspect

    sig = inspect.signature(emp.qa_round)
    assert sig.parameters["use_memory"].kind is inspect.Parameter.KEYWORD_ONLY


# ---------- 播种 / 清库（live 路径的可离线部分；挂在会话测试库上，用完即清） ----------

def test_seed_memory_event_and_purge_roundtrip():
    """种子经正式写入 API（store.add_event）落库且可被 build_memory_block 检索（kind/origin
    按构造满足注入门控）；清库按会话前缀连边带事件一起清。"""
    from app.memory import store
    from app.memory.retrieve import build_memory_block

    case = {"id": "mptest01", "class": "conflict",
            "memory_event": {"kind": "finding", "importance": 7, "lead": "我记录：",
                             "ts_days_ago": 3}}
    ev = emp.seed_memory_event(case, "我记录：big 模型在 EN-DE 上拿到 26.9 BLEU。", now=1_766_000_000.0)
    try:
        assert ev["user_id"] == "local" and ev["kind"] == "finding"
        assert ev["status"] == "active" and store.is_own(ev)
        assert ev["t_valid_from"] is None and ev["t_valid_to"] is None
        # 注入门控：本人陈述 + kind ∈ PAPER_MODE_KINDS + 词面相关 → 能进注入块
        block, anchors, _gate = build_memory_block("big 模型 EN-DE BLEU 分数", now_ts=1_766_100_000.0)
        assert "26.9" in block and any(a["memory_id"] == ev["id"] for a in anchors.values())
    finally:
        n = emp.purge_eval_events()
    assert n >= 1
    assert store.get_event(ev["id"]) is None, "清库后种子事件不得残留"
    # 陈旧类：t_valid_to 在过去（「事实有效期」语义），检索不过滤、冲突并列呈现
    stale = {"id": "mptest02", "class": "stale",
             "memory_event": {"kind": "finding", "importance": 7, "ts_days_ago": 30,
                              "t_valid_from_days_ago": 30, "t_valid_to_days_ago": 1}}
    ev2 = emp.seed_memory_event(stale, "我记录：训练时长 2.5 天。", now=1_766_000_000.0)
    try:
        assert ev2["t_valid_to"] is not None and ev2["t_valid_to"] < 1_766_000_000.0
        assert ev2["t_valid_from"] is not None and ev2["t_valid_from"] < ev2["t_valid_to"]
    finally:
        emp.purge_eval_events()


def test_wait_memory_extraction_returns_without_threads():
    # 无抽取线程时立即返回（不抛不挂）——线程在时由 live 路径 join，离线只验无线程分支
    emp.wait_memory_extraction(timeout=0.0)
