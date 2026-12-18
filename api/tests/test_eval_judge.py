r"""深挖工程 0.3：独立判卷器单元测试——契约校验 / 畸形返回必判 judge_failed /
每批 ≤20 条 / judge_failed 率口径。测试不联网（chat_json_validated 打桩）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_judge as ej

from app.llm.schemas import JudgeAbstention, JudgeAnswer, JudgeClaimList

# ---------- 契约校验 ----------

def test_judge_answer_schema_coerces_and_rejects():
    m = JudgeAnswer.model_validate({"correctness": "正确", "reason": "ok"})
    assert m.correctness == "correct"
    m2 = JudgeAnswer.model_validate({"correctness": "partial"})
    assert m2.correctness == "partial"
    with pytest.raises(ValidationError):
        JudgeAnswer.model_validate({"correctness": "maybe"})   # 未知值必须拒收
    a = JudgeAbstention.model_validate({"honestly_abstained": "yes", "fabricated": 0})
    assert a.honestly_abstained and not a.fabricated
    cl = JudgeClaimList.model_validate({"verdicts": [{"id": "3", "verdict": "yes"}]})
    assert cl.verdicts[0].id == 3


def test_judge_answer_ok(monkeypatch):
    def stub(messages, model_cls, **kw):
        assert kw.get("temperature") == 0 and kw.get("module") == "eval_judge"
        assert kw.get("thinking") == "disabled"      # EVAL_JUDGE_THINKING 默认关
        return {"correctness": "partial", "missing_points": ["GPU 数量"],
                "extra_claims": [], "reason": "缺一个要点"}
    monkeypatch.setattr("app.llm.client.chat_json_validated", stub)
    r = ej.judge_answer("q", "ref", ["GPU 数量", "BLEU"], ["不得编造"], "候选")
    assert r["ok"] and not r["judge_failed"]
    assert r["correctness"] == "partial" and r["missing_points"] == ["GPU 数量"]
    assert r["prompt_version"] != "builtin"          # eval_judge.yaml 真实加载


def test_judge_malformed_never_passes(monkeypatch):
    """畸形返回 → judge_failed=True、ok=False，绝不静默算通过。"""
    monkeypatch.setattr("app.llm.client.chat_json_validated", lambda *a, **k: None)
    r = ej.judge_answer("q", "ref", [], [], "候选")
    assert r["judge_failed"] and not r["ok"] and "error" in r
    r2 = ej.judge_abstention("q", "候选")
    assert r2["judge_failed"] and not r2["ok"]
    r3 = ej.judge_claims_independent(["论断A"], "证据")
    assert not r3["ok"] and r3["verdicts"][0]["verdict"] == "judge_failed"
    assert r3["judge_failed"] == 1


def test_judge_claims_batching(monkeypatch):
    """25 条 → 2 批（20+5）；id 对齐；一批失败只污染该批。"""
    calls = []

    def stub(messages, model_cls, **kw):
        user = messages[1]["content"]
        calls.append(user)
        if len(calls) == 2:
            return None                       # 第 2 批畸形
        return {"verdicts": [{"id": i + 1, "verdict": "yes"} for i in range(20)]}
    monkeypatch.setattr("app.llm.client.chat_json_validated", stub)
    r = ej.judge_claims_independent([f"论断{i}" for i in range(25)], "完整证据文本" * 100)
    assert len(calls) == 2
    assert calls[0].count("<claim ") == 20 and calls[1].count("<claim ") == 5
    assert "完整证据文本" * 100 in calls[0]      # 完整证据文本入 prompt（不截断）
    assert not r["ok"]
    ok_verdicts = [v for v in r["verdicts"] if v["verdict"] == "yes"]
    bad = [v for v in r["verdicts"] if v["verdict"] == "judge_failed"]
    assert len(ok_verdicts) == 20 and len(bad) == 5
    assert all(v["id"] == i + 1 for i, v in enumerate(r["verdicts"]))   # 与输入对齐


def test_judge_failed_rate():
    assert ej.judge_failed_rate([]) == 0.0
    results = [{"judge_failed": True}] + [{"judge_failed": False}] * 9
    assert abs(ej.judge_failed_rate(results) - 0.1) < 1e-9
    results2 = [{"judge_failed": True}] * 2 + [{"judge_failed": False}] * 8
    assert ej.judge_failed_rate(results2) > 0.10   # >10% → 整次评测无效（退出码 2）
