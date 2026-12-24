"""V6 可验证写作单测：分节校验流水 / 未支持句定向改写 / resume 幂等。

验收口径（纵向拓展方针 V6）：
- 每节走 V1 总线同一条 llm_claims→verify_claims 流水（不新增语义）；
- 定向改写只动未支持句（其余字节不变），1-2 轮；
- resume：已完成节字节不变 + 0 次 LLM；
- [R#] 白名单消毒不被 V6 流水破坏。
"""
from __future__ import annotations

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


def _stub_llm(monkeypatch, draft_text: str, rewrite_text: str):
    """桩：draft/rewrite 两类调用分开计数，验证改写只发生一次且 0 次重复扣费。"""
    import app.agents.copilot as cp
    calls = {"draft": 0, "rewrite": 0}

    def fake_chat(messages, **kwargs):
        module = kwargs.get("module", "")
        if "rewrite" in module:
            calls["rewrite"] += 1
            unsup_line = [ln for ln in messages[-1]["content"].splitlines()
                          if ln.startswith("- ")]
            out = "\n".join(rewrite_text if not unsup_line
                            else f"{rewrite_text}" for _ in unsup_line)
            return {"text": out}
        calls["draft"] += 1
        return {"text": draft_text}

    monkeypatch.setattr(cp.llm, "chat", fake_chat)
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    return calls


def _stub_verify(monkeypatch, first_claims, rewritten_claims):
    """桩：总线校验首轮回 unsupported，改写后回 supported——验证改写触发与收敛。"""
    import app.agents.copilot as cp
    state = {"n": 0}

    def fake_verify(text, hits):
        state["n"] += 1
        return list(first_claims if state["n"] == 1 else rewritten_claims)

    monkeypatch.setattr(cp, "_verify_text", fake_verify)
    return state


def test_rewrite_only_unsupported_and_converge(monkeypatch):
    """未支持句触发定向改写；改写文本进入正文；改写后收敛不再加轮。"""
    import app.agents.copilot as cp
    draft = ("The base model has 110M parameters [E1]. "
             "The moon is made of cheese [E1].")
    calls = _stub_llm(monkeypatch, draft, "The moon composition is not discussed [E1].")
    first = [{"text": "The base model has 110M parameters", "status": "supported",
              "support": [{"eid": "E1", "chunk_id": "c1", "page": 3, "quote": "110M"}]},
             {"text": "The moon is made of cheese", "status": "unsupported",
              "support": [{"eid": "E1", "chunk_id": "c1", "page": 3, "quote": "x"}]}]
    second = [{"text": "The base model has 110M parameters", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c1", "page": 3, "quote": "110M"}]},
              {"text": "The moon composition is not discussed", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c1", "page": 3, "quote": "y"}]}]
    _stub_verify(monkeypatch, first, second)

    sec = {"title": "Method", "questions": ["q"],
           "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("bert 写作", ["p_bert"], [sec],
                                     whitelist=WL)
    body = out["sections"][0]["content"]
    assert "moon is made of cheese" not in body, "未支持原句应被定向改写替换"
    assert "not discussed" in body, "改写句应进入正文"
    assert calls["rewrite"] == 1, "改写收敛后不再加轮（1-2 轮上限）"
    assert calls["draft"] == 1
    assert out["coverage"]["Method"]["unsupported_n"] == 0


def test_sanitize_still_enforced(monkeypatch):
    """V6 流水不破坏 [R#] 白名单消毒：编造 R# 必被剔除。"""
    import app.agents.copilot as cp
    draft = "Use fake method [R99] and cite [E1]."
    _stub_llm(monkeypatch, draft, "x")
    claims = [{"text": "Use fake method", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c1", "page": 3, "quote": "q"}]}]
    _stub_verify(monkeypatch, claims, claims)
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec],
                                     whitelist=WL)
    assert "R99" not in out["sections"][0]["content"]
    assert any("invalid_ref_R99_removed" in g for g in out["guardrails"])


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
    calls = _stub_llm(monkeypatch, "新节内容 [E1]。", "x")
    _stub_verify(monkeypatch, claims, claims)
    out = cp.draft_verified_sections(
        "t", ["p_bert"], plan_secs, whitelist=WL,
        done_titles={"Introduction"},
        claims_by_section={"__drafted__": prior_drafted, "Introduction": claims})
    by_title = {s["title"]: s for s in out["sections"]}
    assert by_title["Introduction"]["content"] == done_content, "已完成节字节不变"
    assert calls["draft"] == 1, "只对新节调用 1 次 LLM（已完成节 0 次）"
    assert out["claims_by_section"]["Introduction"] == claims
