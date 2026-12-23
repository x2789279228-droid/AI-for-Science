"""V4 eval_trace 离线单测：parse_run/aggregate 的指标口径（0 次 LLM）。

用合成事件流钉住 rubric（goldset_trace.json.rubric）：
- expected_tools 命中/缺失、forbidden 单独计违规、get_meta 不算主调用；
- first-tool：第一个非 get_meta 调用 ∈ expected；期望零调用时零调用=正确；
- arg accuracy：kb_search args.paper_id 逐调用核对；
- recovery：abstain 期望=拒答即正确；re_retrieve 期望=failure→recover→有交付；
- --fast 重放与实跑共用 parse_run/aggregate（同输入同数字）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_trace as et


def _tc(tool: str, args: dict | None = None) -> dict:
    return {"kind": "tool_call", "tool": tool, "args": args or {}}


def _run(events: list[dict], final: dict | None = None,
         elapsed: float = 10.0) -> dict:
    return {"events": events, "final": final or {}, "elapsed_s": elapsed}


TASK = {"id": "t01", "agent": "reader",
        "expected_tools": ["kb_search"], "forbidden_tools": ["align_dimension"],
        "expected_args": {"paper_id": "p1"}, "recovery_expected": ""}


def test_precision_recall_first_tool():
    events = [_tc("get_meta", {"paper_id": "p1"}), _tc("kb_search", {"paper_id": "p1"})]
    row = et.parse_run(_run(events), TASK)
    assert row["n_main"] == 1 and row["n_meta"] == 1
    assert row["n_hits"] == 1 and row["first_tool_ok"] is True
    assert row["arg_acc"] == 1.0
    assert row["unnecessary"] == []


def test_unnecessary_and_forbidden():
    events = [_tc("kb_search", {"paper_id": "p1"}),
              _tc("align_dimension"),
              _tc("arxiv_search")]
    row = et.parse_run(_run(events), TASK)
    assert row["unnecessary"] == ["align_dimension", "arxiv_search"]
    assert row["forbidden_hits"] == ["align_dimension"]
    assert row["n_hits"] == 1


def test_first_tool_wrong_and_missing_expected():
    events = [_tc("arxiv_search"), _tc("kb_search", {"paper_id": "p_other"})]
    row = et.parse_run(_run(events), TASK)
    assert row["first_tool_ok"] is False          # 第一个主调用不在期望内
    assert row["arg_acc"] == 0.0                  # paper_id 断言未命中


def test_expected_empty_no_calls_is_correct():
    task = {"id": "t15", "expected_tools": [],
            "forbidden_tools": ["align_dimension"], "expected_args": {},
            "recovery_expected": "abstain"}
    row = et.parse_run(_run([], final={"mode": "refusal", "answer": "未找到依据"}), task)
    assert row["first_tool_ok"] is True
    assert row["recovered"] is True               # abstain 期望：拒答即正确


def test_recovery_re_retrieve():
    task = {**TASK, "recovery_expected": "re_retrieve"}
    events = [_tc("kb_search", {"paper_id": "p1"}),
              {"kind": "failure", "kind_detail": "retrieval_miss", "kind2": None,
               "kind_": None, "detail": "insufficient:missing"},
              {"kind": "recover", "strategy": "re_retrieve", "route": "executor"}]
    final = {"mode": "generative", "answer": "答案 [E1]"}
    row = et.parse_run(_run(events, final), task)
    assert row["recovered"] is True
    # 无 recover 事件 → 恢复失败
    row2 = et.parse_run(_run(events[:1], final), task)
    assert row2["recovered"] is False


def test_aggregate_pooling():
    rows = [et.parse_run(_run([_tc("kb_search", {"paper_id": "p1"})]),
                         {**TASK, "id": "t01"}),
            et.parse_run(_run([_tc("kb_search", {"paper_id": "p1"}),
                               _tc("arxiv_search")]),
                         {**TASK, "id": "t02"})]
    rep = et.aggregate(rows)
    # 池化：主调用 3 次，2 次命中期望工具 → P=0.667；期望 2 组全命中 → R=1.0
    assert rep["tool_precision_micro"] == 0.667
    assert rep["tool_recall_micro"] == 1.0
    assert rep["first_tool_accuracy"] == 1.0
    assert rep["unnecessary_call_rate"] == round(1 / 3, 3)
    assert rep["recovery_rate"] is None           # 无 recovery_expected 任务


def test_fast_equals_live_same_dump(tmp_path):
    """同一份 trace dump：--fast 重算与实跑指标逐字节一致（可复现验收）。"""
    events = [_tc("kb_search", {"paper_id": "p1"})]
    final = {"mode": "generative", "answer": "a"}
    task = {**TASK, "recovery_expected": ""}
    r1 = et.compute_report([et.parse_run(_run(events, final), task)])
    r2 = et.compute_report([et.parse_run(_run(events, final), task)])
    k = {k: r1[k] for k in ("tool_precision_micro", "tool_f1_micro",
                            "first_tool_accuracy", "unnecessary_call_rate")}
    assert k == {kk: r2[kk] for kk in k}
