"""V6 可验证写作单测：分节校验流水 / 未支持句定向改写 / resume 幂等 / 节级 seal。

F4 修复一轮：测试桩下移到 llm.chat（按 module 分派），让真实的
llm_claims → verify_claims 流水跑起来；不再桩掉 _verify_text。
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WL = [{"ref_id": 1, "title": "Attention Is All You Need (fake)", "year": 2017},
      {"ref_id": 2, "title": "BERT (fake)", "year": 2019},
      {"ref_id": 3, "title": "GPT-3 (fake)", "year": 2020},
      {"ref_id": 4, "title": "ViT (fake)", "year": 2021},
      {"ref_id": 5, "title": "RoBERTa (fake)", "year": 2019}]

HITS = [{"text": "BERT base has 110M parameters.", "page": 3,
         "section_path": "Model", "chunk_id": "c1", "paper_id": "p_bert"},
        {"text": "The model was trained on 8 NVIDIA P100 GPUs.", "page": 6,
         "section_path": "Training", "chunk_id": "c2", "paper_id": "p_attn"},
        {"text": "Pre-training uses masked language model.", "page": 4,
         "section_path": "Pretraining", "chunk_id": "c3", "paper_id": "p_bert"}]


@pytest.fixture()
def fresh_db(monkeypatch):
    from app import db
    target = Path(tempfile.mkdtemp()) / "wd.db"
    monkeypatch.setattr(db, "DB_PATH", str(target))
    import app.db._runtime as _rt
    _rt._local = threading.local()
    db.init_db()
    yield target
    import app.db._runtime as _rt
    _rt._local = threading.local()


def _stub_llm(monkeypatch, draft_text: str, rewrite_text: str,
              claim_specs: list[dict] | None = None):
    """按 module 分派桩：起草(copilot_writing_v6) / 抽取(claims) / 判卷(judge) /
    改写(copilot_writing_rewrite)。返回调用计数。"""
    import app.agents.copilot as cp
    calls = {"draft": 0, "rewrite": 0, "claims": 0, "judge": 0}

    def fake_chat(messages, **kwargs):
        module = kwargs.get("module", "")
        if module == "copilot_writing_v6":
            calls["draft"] += 1
            return {"text": draft_text}
        if module == "copilot_writing_rewrite":
            calls["rewrite"] += 1
            unsup_line = [ln for ln in messages[-1]["content"].splitlines()
                          if ln.startswith("- ")]
            out = "\n".join(f"- {rewrite_text}" for _ in unsup_line)
            return {"text": out}
        if module == "claims":
            calls["claims"] += 1
            user = messages[-1]["content"]
            if claim_specs is not None:
                specs = claim_specs
            elif "not discussed" in user:
                specs = [
                    {"text": "The base model has 110M parameters",
                     "evidence_ids": [1], "quote": "110M"},
                    {"text": "The moon composition is not discussed",
                     "evidence_ids": [1], "quote": "not discussed"},
                ]
            else:
                specs = [
                    {"text": "The base model has 110M parameters",
                     "evidence_ids": [1], "quote": "110M"},
                    {"text": "The moon is made of cheese", "evidence_ids": [1],
                     "quote": "cheese"},
                ]
            return {"text": json.dumps({"claims": specs}, ensure_ascii=False)}
        if module == "judge":
            calls["judge"] += 1
            # 候选逐行判：含 "moon"/"unrelated"/"cheese" 判 no（未支持），其余 yes
            import re as _re
            out = []
            for m in _re.finditer(r'\{"id":(\d+),"claim":(.*?),"cited"', messages[-1]["content"]):
                bad = any(k in m.group(2) for k in ("made of cheese", "unrelated"))
                out.append({"id": int(m.group(1)),
                            "verdict": "no" if bad else "yes"})
            return {"text": json.dumps({"verdicts": out})}
        return {"text": ""}

    monkeypatch.setattr(cp.llm, "chat", fake_chat)
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    return calls


def test_rewrite_only_unsupported_and_converge(monkeypatch):
    """未支持句触发定向改写；改写文本进入正文；改写后收敛不再加轮。"""
    import app.agents.copilot as cp
    draft = ("The base model has 110M parameters [E1]. "
             "The moon is made of cheese [E1].")
    calls = _stub_llm(monkeypatch, draft, "The moon composition is not discussed [E1].")
    sec = {"title": "Method", "questions": ["q"],
           "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("bert 写作", ["p_bert"], [sec], whitelist=WL)
    body = out["sections"][0]["content"]
    assert "moon is made of cheese" not in body, "未支持原句应被定向改写替换"
    assert "not discussed" in body, "改写句应进入正文"
    assert "此句已按证据保守化改写" not in body, "改写不得追加标记污染正文"
    assert calls["draft"] == 1
    assert out["coverage"]["Method"]["unsupported_n"] == 0


def test_rewrite_target_missing_guardrail_not_marker(monkeypatch):
    """原句不在正文（改写目标找不到）→ rewrite_target_missing，绝不拼标记。"""
    import app.agents.copilot as cp
    draft = "The base model has 110M parameters [E1]."
    specs = [
        {"text": "The base model has 110M parameters", "evidence_ids": [1],
         "quote": "110M"},
        {"text": "Completely unrelated claim text", "evidence_ids": [1],
         "quote": "unrelated"},
    ]
    calls = _stub_llm(monkeypatch, draft, "Rewritten text [E1].", claim_specs=specs)
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS,
           "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    body = out["sections"][0]["content"]
    assert "此句已按证据保守化改写" not in body
    assert any("rewrite_target_missing" in g for g in out["guardrails"])
    assert calls["rewrite"] >= 1


def test_sanitize_still_enforced(monkeypatch):
    """V6 流水不破坏 [R#] 白名单消毒：编造 R# 必被剔除。"""
    import app.agents.copilot as cp
    draft = "Use fake method [R99] and cite [E1]."
    calls = _stub_llm(monkeypatch, draft, "x", claim_specs=[
        {"text": "Use fake method", "evidence_ids": [1], "quote": "fake method"},
    ])
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    assert "R99" not in out["sections"][0]["content"]
    assert any("invalid_ref_R99_removed" in g for g in out["guardrails"])
    assert calls["claims"] >= 1, "真实 llm_claims 跑起来（不再桩掉 _verify_text）"


def test_resume_byte_identical_and_zero_llm(monkeypatch):
    """续跑：已完成节字节不变 + 0 次 LLM；只补未完成节。"""
    import app.agents.copilot as cp
    done_content = "已完成节的内容 [E1]。绝不因续跑而改变一字。"
    plan_secs = [
        {"title": "Introduction", "questions": ["q"], "evidence": HITS,
         "evidence_count": 3},
        {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3},
    ]
    prior_drafted = [{"title": "Introduction", "content": done_content,
                      "cited_refs": [1], "evidence_count": 3, "status": "done"}]
    claims = [{"text": "已完成节的内容", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c1", "page": 3, "quote": "q"}]}]
    calls = _stub_llm(monkeypatch, "新节内容 [E1]。", "x", claim_specs=[
        {"text": "新节内容", "evidence_ids": [1], "quote": "content"},
    ])
    out = cp.draft_verified_sections(
        "t", ["p_bert"], plan_secs, whitelist=WL,
        done_titles={"Introduction"},
        claims_by_section={"__drafted__": prior_drafted, "Introduction": claims})
    by_title = {s["title"]: s for s in out["sections"]}
    assert by_title["Introduction"]["content"] == done_content, "已完成节字节不变"
    assert calls["draft"] == 1, "只对新节调用 1 次 LLM（已完成节 0 次）"
    assert out["claims_by_section"]["Introduction"] == claims


def test_per_section_seal_artifact_type_writing_section(monkeypatch, fresh_db):
    """F4 验收：真实总线路径上每节一行 artifacts、type=writing_section；写作节不入 claims 图。"""
    import app.agents.copilot as cp
    from app import db
    from app.config import settings
    monkeypatch.setattr(settings, "verification_manifest", True)
    monkeypatch.setattr(settings, "claims_graph", True)
    draft = "The base model has 110M parameters [E1]."
    _stub_llm(monkeypatch, draft, "x", claim_specs=[
        {"text": "The base model has 110M parameters", "evidence_ids": [1],
         "quote": "110M"},
    ])
    plan_secs = [
        {"title": "Introduction", "questions": ["q"], "evidence": HITS,
         "evidence_count": 3},
        {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3},
    ]
    cp.draft_verified_sections("t", ["p_bert"], plan_secs, whitelist=WL,
                               draft_id="wd_seal1")
    rows = db.query("SELECT type, thread_id FROM artifacts")
    assert len(rows) == 2, f"每节一行 artifacts，实得 {len(rows)}"
    assert {r["type"] for r in rows} == {"writing_section"}
    assert {r["thread_id"] for r in rows} == {"writing:wd_seal1"}
    assert db.query("SELECT COUNT(*) n FROM claims")[0]["n"] == 0, \
        "写作节 persist_claims 只接 answer 类型 → 不入论断图谱"


def test_switch_off_no_seal(monkeypatch, fresh_db):
    import app.agents.copilot as cp
    from app import db
    from app.config import settings
    monkeypatch.setattr(settings, "verification_manifest", False)
    _stub_llm(monkeypatch, "The base model has 110M parameters [E1].", "x",
              claim_specs=[{"text": "The base model has 110M parameters",
                            "evidence_ids": [1], "quote": "110M"}])
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL, draft_id="wd_off")
    assert db.query("SELECT COUNT(*) n FROM artifacts")[0]["n"] == 0
