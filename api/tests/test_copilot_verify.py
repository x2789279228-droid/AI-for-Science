"""V6 可验证写作单测：合并校验（抽取+判定一次调用）/ 一轮批量改写+本地复核 /
待核对迁移 / resume 幂等 / 节级 seal。

V6 收口：流水省调用——每节「抽取论断」与「判定支撑」合并为一次
copilot_writing_check 调用（不再 llm_claims + judge 两段）；改写只做一轮批量
+ 本地复核（不再循环）。测试桩下移到 llm.chat（按 module 分派），
0 次真实调用，且用计数器证明旧的两段调用路径不再被触发。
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
              check_specs: list[dict] | None = None,
              check_fail: bool = False):
    """按 module 分派桩：起草(copilot_writing_v6) / 合并校验(copilot_writing_check) /
    改写(copilot_writing_rewrite)。claims/judge 计数恒 0——证明合并调用后
    旧的两段路径不再被触发。返回调用计数。"""
    import app.agents.copilot as cp
    calls = {"draft": 0, "rewrite": 0, "check": 0, "claims": 0, "judge": 0}

    def fake_chat(messages, **kwargs):
        module = kwargs.get("module", "")
        if module == "copilot_writing_v6":
            calls["draft"] += 1
            return {"text": draft_text}
        if module == "copilot_writing_check":
            calls["check"] += 1
            if check_fail:
                return {"text": ""}   # 输出不可解析 → chat_json_validated 走 None 分支
            if check_specs is not None:
                specs = check_specs
            else:
                specs = [
                    {"text": "The base model has 110M parameters",
                     "evidence_ids": [1], "quote": "110M", "support": "yes"},
                    {"text": "The moon is made of cheese", "evidence_ids": [1],
                     "quote": "cheese", "support": "no"},
                ]
            return {"text": json.dumps({"claims": specs}, ensure_ascii=False)}
        if module == "copilot_writing_rewrite":
            calls["rewrite"] += 1
            unsup_line = [ln for ln in messages[-1]["content"].splitlines()
                          if ln.startswith("- ")]
            out = "\n".join(f"- {rewrite_text}" for _ in unsup_line)
            return {"text": out}
        if module in ("claims", "judge"):
            calls["claims" if module == "claims" else "judge"] += 1
            return {"text": ""}
        return {"text": ""}

    monkeypatch.setattr(cp.llm, "chat", fake_chat)
    monkeypatch.setattr(cp.llm, "available", lambda: True)
    return calls


def test_merged_check_single_call(monkeypatch):
    """省调用验收：每节校验只 1 次合并调用，旧 llm_claims/judge 两段路径 0 次。"""
    import app.agents.copilot as cp
    draft = "The base model has 110M parameters [E1]."
    calls = _stub_llm(monkeypatch, draft, "x", check_specs=[
        {"text": "The base model has 110M parameters", "evidence_ids": [1],
         "quote": "110M", "support": "yes"},
    ])
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    assert calls["check"] == 1, "每节校验只 1 次合并调用"
    assert calls["claims"] == 0 and calls["judge"] == 0, "旧两段路径不再触发"
    assert calls["rewrite"] == 0, "全部支撑时不触发改写"
    assert out["coverage"]["Method"]["supported_n"] == 1
    claim = out["claims_by_section"]["Method"][0]
    assert claim["status"] == "supported"


def test_rewrite_only_unsupported_and_converge(monkeypatch):
    """未支持句触发**一轮**批量改写；改写文本进入正文并通过本地复核；不再加轮。"""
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
    assert calls["draft"] == 1 and calls["check"] == 1 and calls["rewrite"] == 1
    assert calls["claims"] == 0 and calls["judge"] == 0
    assert out["coverage"]["Method"]["unsupported_n"] == 0, "改写句本地复核通过 → 不计未支持"
    assert out["coverage"]["Method"]["rewritten_n"] == 1
    claim = next(c for c in out["claims_by_section"]["Method"] if c.get("rewritten"))
    assert claim["status"] == "supported" and claim["semantic_status"] == "unchecked", \
        "本地复核口径：机械校验过、语义未复判 → supported + unchecked"


def test_rewrite_single_round_then_pending(monkeypatch):
    """D1：改写句仍无有效 [E#] 锚点 → 移出正文进待核对；改写**只调一次**不循环。"""
    import app.agents.copilot as cp
    draft = ("The base model has 110M parameters [E1]. "
             "The moon is made of cheese [E1].")
    # 改写句不带任何 [E#] → 本地复核不过 → 待核对
    calls = _stub_llm(monkeypatch, draft, "The moon composition remains unclear.")
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    assert calls["rewrite"] == 1, "改写只做一轮，不循环"
    body = out["sections"][0]["content"]
    assert "moon" not in body, "仍不支撑的句子应移出正文"
    pend = out["sections"][0]["pending_review"]
    assert len(pend) == 1 and pend[0]["removed"] is True
    assert pend[0]["reason"] == "rewrite_local_check_failed"
    assert pend[0]["rewritten"] == "The moon composition remains unclear."
    assert out["coverage"]["Method"]["pending_review_n"] == 1
    claim = out["claims_by_section"]["Method"][1]
    assert claim["status"] == "unsupported" and claim.get("pending_review") is True


def test_pending_entry_lists_nearest_evidence(monkeypatch):
    """无证据锚点的论断：待核对条目带「最近的证据编号」（本地相似度就近取）。"""
    import app.agents.copilot as cp
    draft = "Quantum tunneling dynamics explain the anomaly."   # 句内无 [E#] → 无锚点
    calls = _stub_llm(monkeypatch, draft, "x", check_specs=[
        {"text": "Quantum tunneling dynamics explain the anomaly",
         "evidence_ids": [],  # 无锚点，无法改写
         "quote": "", "support": "no"},
    ])
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    assert calls["rewrite"] == 0, "无支撑锚点的论断不进改写（没有可依托的证据）"
    pend = out["sections"][0]["pending_review"]
    assert len(pend) == 1
    assert pend[0]["reason"] == "no_evidence_anchor"
    assert pend[0]["evidence"], "应带最近的证据编号（就近查证）"


def test_pending_listed_in_export_md(monkeypatch):
    """导出 MD：待核对清单附在节后并标注「待核对」，正文不再含该句。"""
    import app.agents.copilot as cp
    draft = ("The base model has 110M parameters [E1]. "
             "The moon is made of cheese [E1].")
    _stub_llm(monkeypatch, draft, "The moon composition remains unclear.")
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    md = out["content_md"]
    assert "### 待核对（未获证据支撑，已移出正文）" in md
    assert "remains unclear" in md, "改写尝试应在待核对清单里留痕"
    assert "最近证据：E" in md
    body_part = md.split("### 待核对")[0]
    assert "moon" not in body_part, "正文部分不含已移出句"


def test_rewrite_target_missing_guardrail_not_marker(monkeypatch):
    """原句不在正文（改写目标找不到）→ rewrite_target_missing，绝不拼标记；
    句子进待核对且 removed=false 如实标注（不静默丢弃）。"""
    import app.agents.copilot as cp
    draft = "The base model has 110M parameters [E1]."
    specs = [
        {"text": "The base model has 110M parameters", "evidence_ids": [1],
         "quote": "110M", "support": "yes"},
        {"text": "Completely unrelated claim text", "evidence_ids": [1],
         "quote": "unrelated", "support": "no"},
    ]
    calls = _stub_llm(monkeypatch, draft, "Rewritten text [E1].", check_specs=specs)
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS,
           "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    body = out["sections"][0]["content"]
    assert "此句已按证据保守化改写" not in body
    assert any("rewrite_target_missing" in g for g in out["guardrails"])
    assert calls["rewrite"] == 1
    pend = out["sections"][0]["pending_review"]
    assert len(pend) == 1 and pend[0]["removed"] is False, "定位不到原句不强删，如实标注"
    assert out["guardrails"].count("pending_remove_missing:1") == 1


def test_check_failure_is_honest(monkeypatch):
    """合并校验调用失败 → section_check_failed，该节无 coverage、不触发改写，
    不假装绿色。"""
    import app.agents.copilot as cp
    calls = _stub_llm(monkeypatch, "Some draft [E1].", "x", check_fail=True)
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    s = out["sections"][0]
    assert any("section_check_failed" in g for g in out["guardrails"])
    assert "coverage" not in s, "校验失败不产 coverage（不假装已校验）"
    assert calls["rewrite"] == 0
    assert s["content"] == "Some draft [E1].", "校验失败正文原样保留"


def test_absence_claim_not_pending(monkeypatch):
    """诚实缺失声明（判 no 但文本是「X 未被报告」）→ absent，留在正文，不进待核对。"""
    import app.agents.copilot as cp
    draft = ("The base model has 110M parameters [E1]. "
             "The moon composition is not mentioned in these papers.")
    calls = _stub_llm(monkeypatch, draft, "x", check_specs=[
        {"text": "The base model has 110M parameters", "evidence_ids": [1],
         "quote": "110M", "support": "yes"},
        {"text": "The moon composition is not mentioned in these papers",
         "evidence_ids": [], "quote": "", "support": "no"},
    ])
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    claims = out["claims_by_section"]["Method"]
    assert claims[1]["status"] == "absent", "缺失声明归类 absent（诚实负向发现）"
    assert out["sections"][0]["pending_review"] == [], "缺失声明不进待核对"
    assert "not mentioned" in out["sections"][0]["content"], "缺失声明留在正文"
    assert out["coverage"]["Method"]["unsupported_n"] == 0
    assert calls["rewrite"] == 0


def test_sanitize_still_enforced(monkeypatch):
    """V6 流水不破坏 [R#] 白名单消毒：编造 R# 必被剔除。"""
    import app.agents.copilot as cp
    draft = "Use fake method [R99] and cite [E1]."
    calls = _stub_llm(monkeypatch, draft, "x", check_specs=[
        {"text": "Use fake method", "evidence_ids": [1], "quote": "fake method",
         "support": "yes"},
    ])
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    assert "R99" not in out["sections"][0]["content"]
    assert any("invalid_ref_R99_removed" in g for g in out["guardrails"])
    assert calls["check"] == 1, "真实合并校验跑起来"


def test_number_mismatch_stays_body_as_needs_check(monkeypatch):
    """改写句数值不在证据内 → needs_check 黄标留在正文（黄标不进待核对：有锚点、
    只是机械疑点——状态机不越级）。"""
    import app.agents.copilot as cp
    draft = ("The base model has 110M parameters [E1]. "
             "The moon is made of cheese [E1].")
    _stub_llm(monkeypatch, draft, "The model has 999B parameters [E1].")
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    out = cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL)
    claim = next(c for c in out["claims_by_section"]["Method"] if c.get("rewritten"))
    assert claim["status"] == "needs_check" and claim.get("unverified_numbers")
    assert out["sections"][0]["pending_review"] == []
    assert "999B" in out["sections"][0]["content"]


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
    calls = _stub_llm(monkeypatch, "新节内容 [E1]。", "x", check_specs=[
        {"text": "新节内容", "evidence_ids": [1], "quote": "content", "support": "yes"},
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
    """F4 验收：真实合并校验路径上每节一行 artifacts、type=writing_section；写作节不入 claims 图。"""
    import app.agents.copilot as cp
    from app import db
    from app.config import settings
    monkeypatch.setattr(settings, "verification_manifest", True)
    monkeypatch.setattr(settings, "claims_graph", True)
    draft = "The base model has 110M parameters [E1]."
    _stub_llm(monkeypatch, draft, "x", check_specs=[
        {"text": "The base model has 110M parameters", "evidence_ids": [1],
         "quote": "110M", "support": "yes"},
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
              check_specs=[{"text": "The base model has 110M parameters",
                            "evidence_ids": [1], "quote": "110M", "support": "yes"}])
    sec = {"title": "Method", "questions": ["q"], "evidence": HITS, "evidence_count": 3}
    cp.draft_verified_sections("t", ["p_bert"], [sec], whitelist=WL, draft_id="wd_off")
    assert db.query("SELECT COUNT(*) n FROM artifacts")[0]["n"] == 0


def test_prompt_version_pinned(monkeypatch):
    """提示词钉版：合并校验槽位走 copilot.yaml 1.1.0（不再 builtin）。"""
    from app.llm.prompts import get_prompt
    p = get_prompt("copilot", "system_copilot_section_check")
    assert p is not None and p.version == "1.1.0"
    assert "yes|partial|no" in p.text
