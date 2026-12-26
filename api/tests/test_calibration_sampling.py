"""校准集抽样与 κ 报告防伪单测（V5 重做标注集）。

三件事：
- build_calibration_set.sample_answers：负例分层（含未支持论断的回答优先入选），
  否则重建的集子在门禁全绿的全量轮上仍会抽出一批「全 correct」的回答——退化复发；
- build_calibration_set.sample_claims：分层内打散（不再 pool[:target] 连续取头部，
  避免同一对话同一题的论断占满一层）；
- eval_kappa：模型预标行不得与判卷器自身对拍（自己 vs 自己恒 κ=1 的假数字）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_calibration_set as bcs
import eval_kappa as ek

# ---------------------------------------------------------------- answers

def _mk_answer(qid: str, tag: str = "gen") -> dict:
    return {"tag": tag, "question": qid, "answer": "ans-" + qid,
            "mode": "auto", "conversation_id": qid}


def test_answers_risky_first():
    """含未支持论断的回答必须优先进入样本（负例从管线真实失败抽）。"""
    answers = [_mk_answer(f"clean{i:02d}") for i in range(30)]
    answers += [_mk_answer(f"risky{i:02d}") for i in range(10)]
    risky_ids = {f"risky{i:02d}" for i in range(10)}
    picked = bcs.sample_answers(answers, risky_ids, target=40)
    texts = {a["question"] for a in picked}
    assert risky_ids <= texts, "含未支持论断的回答应全部入选"
    assert len(picked) == 40


def test_answers_risky_shortfall_falls_back():
    """风险组不足额时从干净组补齐；池子不够大时如实全取，不造数。"""
    answers = [_mk_answer(f"q{i:02d}") for i in range(25)]
    picked = bcs.sample_answers(answers, set(), target=40)
    assert len(picked) == 25  # 只有 25 条时全取（池子就这么大）
    picked2 = bcs.sample_answers(answers * 2, set(), target=40)
    assert len(picked2) == 40


# ---------------------------------------------------------------- claims

def test_claims_strata_filled():
    # 三层池子都足够大（30/25/25），各层精确抽到 20/20/20
    claims = ([{"tag": "gen", "question": f"q{i}", "text": f"s{i}", "quote": "e",
               "status": "supported", "quote_status": "ok", "conversation_id": f"cv{i}"}
              for i in range(30)]
              + [{"tag": "gen", "question": f"n{i}", "text": f"n{i}", "quote": "e",
                  "status": "needs_check", "quote_status": "truncated",
                  "conversation_id": f"cn{i}"}
                 for i in range(25)]
              + [{"tag": "gen", "question": f"u{i}", "text": f"u{i}", "quote": "e",
                  "status": "unsupported", "quote_status": "missing",
                  "conversation_id": f"cu{i}"}
                 for i in range(25)])
    picked, meta = bcs.sample_claims(claims)
    assert len(picked) == 60
    assert meta["actual"]["supported"] == 20
    assert meta["actual"]["needs_check"] == 20
    assert meta["actual"]["absent_or_unsupported"] == 20


def test_claims_diversified_within_stratum():
    """同层打散：不再从同一对话连取，保证 20 条来自不同来源。"""
    claims = [{"tag": "gen", "question": f"q{i}", "text": f"s{i}", "quote": "e",
               "status": "supported", "quote_status": "ok",
               "conversation_id": "same-conversation"}
              for i in range(30)]
    claims += [{"tag": "gen", "question": f"o{i}", "text": f"o{i}", "quote": "e",
                "status": "supported", "quote_status": "ok",
                "conversation_id": f"other{i}"}
               for i in range(30)]
    picked, _ = bcs.sample_claims(claims)
    cvs = {c["conversation_id"] for c in picked if c["status"] == "supported"}
    assert len(cvs) >= 5, f"supported 层应跨对话打散，实得 {len(cvs)} 个来源"


# ---------------------------------------------------------------- kappa

def test_prelabel_rows_not_self_compared():
    """全部标注来自模型预标时，判卷对拍必须为空——自己 vs 自己恒 κ=1 是假数字。"""
    rows = [{"id": f"c{i:03d}", "label": "supported", "source": "model_prelabel"}
            for i in range(1, 21)]
    pre = {r["id"]: r["label"] for r in rows}
    pairs = ek.judge_pairs_from(rows, pre)
    assert pairs == [], "预标行与判卷自身对拍必须剔除"
    # 人工行正常对拍
    rows_h = [{"id": f"c{i:03d}", "label": "supported", "source": "human"}
              for i in range(1, 21)]
    pairs_h = ek.judge_pairs_from(rows_h, pre)
    assert len(pairs_h) == 20


def test_kappa_report_has_prevalence():
    pairs = [("supported", "supported")] * 15 + [("partial", "unsupported")] * 5
    rep = ek.kappa_report(pairs, {"supported", "partial"}, {})
    assert "prevalence" in rep
    assert rep["prevalence"]["truth"]["supported"] == 15
    assert rep["prevalence"]["truth"]["partial"] == 5


def test_cross_family_pairs():
    """跨家族对拍：取 annotator2 与判卷交集，逐 id 对齐（排序稳定）。"""
    a2 = {"c001": "supported", "c002": "unsupported", "a001": "correct"}
    pre = {"c001": "supported", "c002": "partial", "c003": "unsupported", "a001": "partial"}
    pairs = ek.cross_family_pairs(a2, pre)
    assert pairs == [("a001", "correct", "partial"), ("c001", "supported", "supported"),
                     ("c002", "unsupported", "partial")]


def test_load_annotator2_missing(tmp_path):
    assert ek.load_annotator2(tmp_path) == ({}, {})


# ---------------------------------------------------------------- activation / 标注表

def test_write_activation_never_opens_gate_without_human_labels(tmp_path, monkeypatch):
    """--write-activation 把判定落盘；无人工标注时 judge_in_gates 必须是 False
    （模型预标不构成授权）——写了文件不等于开了门禁。--write-sheet 出并排标注表。"""
    import csv
    import json

    calib = tmp_path / "calib"
    calib.mkdir()
    (calib / "key.json").write_text(json.dumps(
        {"keys": [{"id": "c001", "type": "claim", "pipeline_status": "supported"}]}), encoding="utf-8")
    (calib / "prelabels.json").write_text(json.dumps(
        {"prelabels": [{"id": "c001", "label": "supported"}]}), encoding="utf-8")
    (calib / "labels.csv").write_text("id,human_label,notes,annotator,annotated_at,label_source\n",
                                      encoding="utf-8")
    (calib / "items.csv").write_text("id,type,tag,question,text,evidence\nc001,claim,gen,q,t,e\n",
                                     encoding="utf-8-sig")
    monkeypatch.setattr(sys, "argv", ["eval_kappa.py", "--calib", str(calib),
                                      "--write-activation", "--write-sheet"])
    assert ek.main() == 0
    act = json.loads((calib / "activation.json").read_text(encoding="utf-8"))
    assert act["judge_in_gates"] is False and act["n_human"] == 0 and act["annotators"] == 0
    with (calib / "labeling_sheet.csv").open(encoding="utf-8-sig") as f:
        sheet = list(csv.DictReader(f))
    assert len(sheet) == 1 and sheet[0]["text"] == "t"
    assert sheet[0]["label_options"] == "supported / partial / unsupported"
