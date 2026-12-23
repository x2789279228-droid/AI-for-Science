"""实体社区摘要（GraphRAG 层 3）：
- 事实与证据（零 LLM）：成员按类型分组；证据只取社区成员的提及块、分散到不同论文、与检索命中同形
- 生成链：[E#] 强制引用 → validate_citations → ClaimTrace → verify_claims → anchors 落库；状态如实
- 缓存：成员没变的 done 社区重建后保留摘要；unavailable / failed 的会被重试
- 触发：构建成功后的回调登记；后台补生成的去重；启动补生成的条件
- 综述「方法族」小节只拿实体社区的计算事实（标签 / 规模 / 论文数 / 年份），不拿 LLM 写的句子
"""
from __future__ import annotations

import json
import sys
import threading
import time

import pytest

from app import db
from app.agents import insights as ins
from app.rag import answering, kg
from tests import fixtures_kg as fx

P1, P2, P3 = fx.PIDS
_REAL_SCHEDULE = kg.summaries.schedule           # 模块导入期取真身（conftest 的关闭桩是逐用例打的）
_REAL_STARTUP_SUMMARIES = kg.summaries.schedule_startup_summaries


def _wait_until(pred, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


@pytest.fixture()
def corpus(monkeypatch):
    fx.wipe_corpus()
    pids = fx.seed_corpus()
    real_load = kg.build._load_corpus
    monkeypatch.setattr(kg.build, "_load_corpus", lambda: fx.only_papers(real_load(), pids))
    yield pids
    fx.wipe_corpus()


@pytest.fixture()
def built(corpus):
    kg.build_all(use_llm=False, now=1000.0)
    return kg.communities.list_communities()


def _row(sig: str, cid: int) -> dict:
    return dict(db.query("SELECT * FROM kg_communities WHERE sig=? AND community_id=?", (sig, cid))[0])


def _stub_chain(monkeypatch, answer: str = "BERT 与 GLUE 常被一同评测 [E1]；另有编造的引用 [E99]。"):
    """LLM 打桩 + 校验链打桩（validate_citations / build_anchors 走真实现）。"""
    seen: dict = {}

    def chat(messages, **kw):
        seen["messages"], seen["kw"] = messages, kw
        return {"text": answer}

    monkeypatch.setattr(kg.summaries.llm, "available", lambda force=False: True)
    monkeypatch.setattr(kg.summaries.llm, "chat", chat)
    monkeypatch.setattr(kg.summaries, "llm_claims", lambda a, h: ([{"claim": "c1", "support": [1]}], {}))
    monkeypatch.setattr(kg.summaries, "verify_claims", lambda claims, m: (claims, ["stub_verified"]))
    return seen


def test_community_facts_list_members_by_type(built):
    comm = built[0]
    facts = kg.summaries.community_facts(comm)
    assert facts.startswith(f"标签：{comm['label']}；成员 {comm['member_count']} 个实体；涉及论文 ")
    types = {r["type"] for r in db.query("SELECT type FROM kg_entities WHERE community=?", (comm["community_id"],))}
    assert types and all(f"{t}：" in facts for t in types)
    assert any(m in facts for m in ("BERT", "RoBERTa", "WQX-Bench", "Transformer", "GLUE"))


def test_evidence_for_community_covers_members_and_spreads_papers(built):
    comm = built[0]
    hits = kg.summaries.evidence_for_community(comm)
    assert kg.summaries.EVIDENCE_MIN <= len(hits) <= kg.summaries.EVIDENCE_MAX
    assert all({"chunk_id", "paper_id", "text", "page", "section_path", "bbox", "score"} <= set(h) for h in hits)
    assert all(h["page"] >= 0 and h["paper_id"] in fx.PIDS for h in hits)
    assert [h["paper_id"] for h in hits] == sorted(h["paper_id"] for h in hits), "证据按论文聚拢"
    per_paper: dict = {}
    for h in hits:
        per_paper[h["paper_id"]] = per_paper.get(h["paper_id"], 0) + 1
    assert max(per_paper.values()) <= kg.summaries.PER_PAPER_CAP
    members = set(comm["members"])
    for h in hits:
        assert members & {r["entity_id"] for r in db.query(
            "SELECT entity_id FROM kg_mentions WHERE chunk_id=?", (h["chunk_id"],))}, "证据块必须提及社区成员"


def test_summarize_community_runs_anti_hallucination_chain(built, monkeypatch):
    comm = built[0]
    seen = _stub_chain(monkeypatch)
    out = kg.summaries.summarize_community(comm, ready=True, now=1234.0)
    assert out["summary_status"] == "done" and out["n_evidence"] >= kg.summaries.EVIDENCE_MIN
    user = seen["messages"][1]["content"]
    assert "<community>" in user and comm["label"] in user and "[E1]" in user and "<context>" in user
    assert seen["kw"]["module"] == "kg_community" and seen["kw"]["prompt_version"]
    row = _row(comm["sig"], comm["community_id"])
    assert row["summary_status"] == "done" and row["updated_at"] == 1234.0
    assert "[E1]" in row["summary"] and "[E99]" not in row["summary"], "证据包外的引用被剔除"
    assert "invalid_citation:E99" in json.loads(row["guardrails_json"])
    assert "stub_verified" in json.loads(row["guardrails_json"])
    assert json.loads(row["claims_json"])[0]["claim"] == "c1"
    anchors = json.loads(row["anchors_json"])
    assert anchors and all({"page", "section_path", "paper_id", "chunk_id"} <= set(a) for a in anchors.values())
    assert {a["chunk_id"] for a in anchors.values()} <= {h["chunk_id"] for h in kg.summaries.evidence_for_community(comm)}
    assert row["prompt_version"] == seen["kw"]["prompt_version"]


def test_summarize_community_records_unavailable_and_failed_honestly(built, monkeypatch):
    comm = built[0]
    key = (comm["sig"], comm["community_id"])
    out = kg.summaries.summarize_community(comm, ready=False, now=1.0)
    assert out["summary_status"] == "unavailable" and _row(*key)["summary"] == ""
    monkeypatch.setattr(kg.summaries.settings, "kg_llm_extract", False)
    out = kg.summaries.summarize_community(comm, now=2.0)
    assert out["summary_status"] == "unavailable" and out["guardrails"] == ["kg_llm_extract_off"]

    monkeypatch.setattr(kg.summaries.settings, "kg_llm_extract", True)
    monkeypatch.setattr(kg.summaries.llm, "available", lambda force=False: True)
    monkeypatch.setattr(kg.summaries.llm, "chat", lambda messages, **kw: {"text": "", "error": "rate_limited"})
    out = kg.summaries.summarize_community(comm, now=3.0)
    assert out["summary_status"] == "failed" and out["guardrails"] == ["llm_error:rate_limited"]

    monkeypatch.setattr(kg.summaries.llm, "chat", lambda messages, **kw: {"text": "有内容 [E1]。"})
    monkeypatch.setattr(kg.summaries, "EVIDENCE_MIN", 999)
    out = kg.summaries.summarize_community(comm, now=4.0)
    assert out["summary_status"] == "failed" and out["guardrails"] == ["no_evidence_chunks"]
    assert _row(*key)["updated_at"] == 4.0


def test_summarize_pending_caches_by_member_signature(built, monkeypatch):
    n = len(built)
    calls: list = []
    monkeypatch.setattr(kg.summaries.llm, "available", lambda force=False: True)
    monkeypatch.setattr(kg.summaries.llm, "chat", lambda messages, **kw: calls.append(1) or {"text": "综述 [E1]。"})
    monkeypatch.setattr(kg.summaries, "llm_claims", lambda a, h: ([], {}))
    monkeypatch.setattr(kg.summaries, "verify_claims", lambda claims, m: (claims, []))

    assert kg.summaries.summarize_pending(now=10.0) == {"done": n, "unavailable": 0, "failed": 0}
    assert len(calls) == n and kg.summaries.pending_communities() == []
    assert kg.summaries.summarize_pending(now=11.0) == {"done": 0, "unavailable": 0, "failed": 0}
    assert len(calls) == n, "全部 done → 不再调用"

    # 成员没变的社区：重建后摘要保留（按签名）
    st = kg.build_all(use_llm=False, now=12.0)
    assert st["summaries_kept"] == n
    assert all(c["summary_status"] == "done" and c["summary"] for c in kg.communities.list_communities())

    # 一个社区被标回 unavailable（模拟上次 LLM 不可用）→ 只重生成它
    with db.tx() as c:
        c.execute("UPDATE kg_communities SET summary_status='unavailable', summary='' "
                  "WHERE community_id=?", (built[0]["community_id"],))
    assert kg.summaries.summarize_pending(now=13.0) == {"done": 1, "unavailable": 0, "failed": 0}
    assert len(calls) == n + 1


def test_after_build_hook_is_registered_and_schedules(monkeypatch):
    assert kg.summaries._after_build in kg.build._post_hooks, "模块导入即登记：构建成功后补生成摘要"
    queued: list = []
    monkeypatch.setattr(kg.summaries, "schedule", lambda delay=0.0: queued.append(delay) or True)
    kg.summaries._after_build({"papers": 3})
    assert queued == [0.0]


def test_schedule_runs_once_and_stops_when_llm_unavailable(built, monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls: list = []

    def fake_pending(todo=None, now=None):
        calls.append(1)
        started.set()
        assert release.wait(5)
        return {"done": 0, "unavailable": len(built), "failed": 0}

    monkeypatch.setattr(kg.summaries, "summarize_pending", fake_pending)
    assert _REAL_SCHEDULE() is True
    try:
        assert started.wait(5)
        assert _REAL_SCHEDULE() is False, "已有在跑 → 不重复起线程"
        release.set()
        assert _wait_until(lambda: not kg.summaries._running["flag"])
    finally:
        release.set()
        _wait_until(lambda: not kg.summaries._running["flag"])
    assert len(calls) == 1, "LLM 不可用（全部 unavailable）→ 不再扫第二遍"


def test_schedule_picks_up_communities_created_during_the_run(built, monkeypatch):
    """生成途中又有新社区（并发重建）：本轮结束后再扫一遍新出现的，同一批不反复重试。"""
    calls: list = []

    def fake_pending(todo=None, now=None):
        calls.append(1)
        if len(calls) == 1:
            with db.tx() as c:        # 模拟并发重建：又落一个待生成的社区行
                c.execute("INSERT INTO kg_communities(sig,community_id,member_json,label,member_count,"
                          "summary_status,updated_at) VALUES('sig_late',77,'[]','late',2,'pending',0)")
            return {"done": 1, "unavailable": 0, "failed": 1}
        return {"done": 1, "unavailable": 0, "failed": 0}

    monkeypatch.setattr(kg.summaries, "summarize_pending", fake_pending)
    assert _REAL_SCHEDULE() is True
    assert _wait_until(lambda: not kg.summaries._running["flag"])
    assert len(calls) == 2
    assert len(calls) <= 5, "重扫有上限"


def test_startup_summaries_only_when_graph_has_unsummarized_communities(monkeypatch):
    queued: list = []
    monkeypatch.setattr(kg.summaries, "schedule", lambda delay=0.0: queued.append(delay) or True)
    cases = (({"built": True, "communities": 3, "communities_summarized": 3}, 0),
             ({"built": False, "communities": 0, "communities_summarized": 0}, 0),
             ({"built": True, "communities": 3, "communities_summarized": 1}, 1))

    def run(st: dict, expect: int) -> None:
        queued.clear()
        monkeypatch.setattr(kg.summaries.store, "stats", lambda: dict(st))
        _REAL_STARTUP_SUMMARIES(delay_s=0)
        if expect:
            assert _wait_until(lambda: len(queued) == expect)
        else:
            time.sleep(0.2)
        assert len(queued) == expect, (st, expect)

    for st, expect in cases:
        run(st, expect)


def test_survey_method_family_section_gets_computed_facts_only(built, monkeypatch):
    """综述「方法族」小节：实体社区的计算事实进 prompt；LLM 写的社区摘要正文不进。"""
    with db.tx() as c:
        c.execute("UPDATE kg_communities SET summary_status='done', summary='LLMSENTINEL 模型在数据集上取得 99 分。'")

    seen: dict = {}

    def chat(msgs, **_kw):
        seen[msgs[1]["content"].split("\n")[0]] = msgs[1]["content"]
        return {"text": "本节内容 [E1] 支撑。"}

    survey_mod = sys.modules[ins.survey.__module__]
    future_mod = sys.modules[ins.community_summary.__module__]
    monkeypatch.setattr(survey_mod.llm, "available", lambda: True)
    monkeypatch.setattr(survey_mod.llm, "chat", chat)
    monkeypatch.setattr(survey_mod, "_evidence_pack", lambda pids: (
        [{"paper_id": P1}], {"context": "ctx", "eid_map": {1: {"paper_id": P1}}, "titles": {}}))
    monkeypatch.setattr(survey_mod, "validate_citations", lambda a, m: (a, []))
    monkeypatch.setattr(survey_mod, "verify_claims", lambda c, m: (c, []))
    monkeypatch.setattr(future_mod, "llm_claims_safe", lambda a, h: ([], {}))
    monkeypatch.setattr(future_mod, "_citation_graph", lambda pids: {"nodes": [], "edges": [], "external_count": 0})
    monkeypatch.setattr(survey_mod.common, "enrich", lambda g: g)
    monkeypatch.setattr(answering, "build_anchors", lambda m: {})

    out = ins.survey(list(fx.PIDS))
    assert out["stats"]["entity_communities"] == len(built)
    method = seen["综述小节：方法族（社区）"]
    assert "<entity_communities>" in method and built[0]["label"] in method
    assert "LLMSENTINEL" not in method, "LLM 生成的句子不进综述 prompt"
    assert method.index("</evidence>") < method.index("<dynamics>") < method.index("请写出该小节内容")
    for name in ("综述小节：背景与问题", "综述小节：时间线与演进", "综述小节：基石与边缘", "综述小节：开放问题"):
        assert "<entity_communities>" not in seen[name]

    monkeypatch.setattr(survey_mod.llm, "available", lambda: False)
    skeleton = {s["title"]: s["content"] for s in ins.survey(list(fx.PIDS))["sections"]}
    assert "【实体社区" in skeleton["方法族（社区）"] and "图谱客观数据" in skeleton["方法族（社区）"]
    assert "LLMSENTINEL" not in json.dumps(skeleton, ensure_ascii=False)
    assert "【实体社区" not in skeleton["背景与问题"]


def test_facts_text_scopes_to_selected_papers(built):
    comms = kg.communities.scoped_communities(list(fx.PIDS))
    text = kg.communities.facts_text(comms)
    assert text.startswith("【实体社区") and all(c["label"] in text for c in comms)
    assert "个实体" in text and "LLM" not in text
    assert kg.communities.facts_text(kg.communities.scoped_communities(["nope"])) == ""
    assert kg.communities.facts_text([]) == ""
    limited = kg.communities.facts_text(kg.communities.scoped_communities(None, limit=1))
    assert limited.count("\n- ") == 1, "每行一个社区；limit 生效"
