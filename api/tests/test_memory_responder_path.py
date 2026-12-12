"""记忆问答分流在 responder 里的落地（2026-12 审查修复）。

① 文献问题不再误入记忆问答——分流门 = 问题在问用户自己的历史 + 与本人记忆的相关度
   （线上 trace：2435 轮里 19 轮走了记忆问答，几乎全是文献问题：「训练用了多少块 GPU」
   被答成 48 条记忆罗列，「这篇论文的核心方法是什么」被答成「记忆中没有相关记录」）；
② final.memory_anchors 覆盖回答引用到的每一个 [M#]——此前并入时间线的假设不下发锚点
   （线上复现：锚点 1–5 条，回答引用到 [M14]/[M48]/[M55]），芯片点开没有回放；
③ 时间线按发生时间排序后统一编号；文献摘录不进时间线。"""
from __future__ import annotations

import re
from datetime import datetime

import pytest

from app.agents.nodes import responder_node  # 与 test_agents 同一导入面（入口导入面契约金样）
from app.memory import store
from app.memory.timeparse import LOCAL_TZ

TZ = LOCAL_TZ
T0 = datetime(2026, 11, 1, 10, 0, tzinfo=TZ).timestamp()
DAY = 86400.0
# responder / retrieve 的用户口径是默认的 local
U = "local"


@pytest.fixture(autouse=True)
def _llm_off(monkeypatch):
    from app.llm import client as llm

    monkeypatch.setattr(llm, "available", lambda *a, **k: False)


@pytest.fixture(autouse=True)
def _cleanup():
    """本文件的种子挂在默认用户 local 上（responder / retrieve 的口径）——用完即清，
    不往共享测试库的 local 用户留假设（其余用例依赖「local 无活跃假设」的简报空态）。"""
    yield
    from app import db

    with db.tx() as c:
        ids = [r["id"] for r in c.execute(
            "SELECT id FROM memory_events WHERE conversation_id LIKE 'mqr%'")]
        for i in ids:
            c.execute("DELETE FROM memory_edges WHERE src=? OR dst=?", (i, i))
        c.execute("DELETE FROM memory_events WHERE conversation_id LIKE 'mqr%'")


def _ev(kind: str, content: str, day: float, conv: str, origin: str = "user") -> dict:
    return store.add_event(kind, content, user_id=U, conversation_id=conv, turn=1,
                           thread_id=f"{conv}:1", ts=T0 + int(day * DAY),
                           source="rule", meta={"origin": origin})


def _state(question: str) -> dict:
    return {"question": question, "intent": {"type": "qa_single", "language": "zh"},
            "agent": "reader", "doc_mode": "paper", "use_memory": True,
            "evidence": [], "retries": 0}


def test_literature_question_with_lexical_overlap_never_takes_memory_path():
    """回归：库里的记忆与问题字面重叠再高，只要不是在问自己的历史，就不走记忆问答。"""
    _ev("hypothesis", "我假设稀疏注意力能降低长文本推理的显存占用", 1, "mqr1")
    _ev("finding", "训练用了 8 块 GPU，稀疏注意力显存占用下降 38%", 2, "mqr1")
    out = responder_node(_state("稀疏注意力显存占用训练用了多少块 GPU？"))
    assert "memory_qa_path" not in out["guardrails"]
    assert "记忆时间线" not in out["answer"], "文献问题不得被答成记忆时间线罗列"
    assert out["mode"] == "none", "没有证据就如实拒答，而不是从记忆里编"


def test_memory_path_anchors_cover_every_cited_number():
    recent = _ev("hypothesis", "我假设稀疏注意力能降低长文本推理的显存占用", 3, "mqr2a")
    olds = [_ev("hypothesis", f"我假设编号mqr2_{i}的方案能加快课程学习收敛", -i, "mqr2b")
            for i in range(7)]
    out = responder_node(_state("我之前提出过哪些假设？稀疏注意力那条现在怎么样了？"))
    assert "memory_qa_path" in out["guardrails"]
    anchors = out["memory_anchors"]
    cited = {int(n) for n in re.findall(r"\[M(\d+)\]", out["answer"])}
    assert len(cited) > 5, "并入全部本人假设后，回答引用的编号应超过检索 top-k"
    assert all(f"M{n}" in anchors for n in cited), "回答引用到的每个 [M#] 都必须能回放"
    ids = {a["memory_id"] for a in anchors.values()}
    assert recent["id"] in ids and {o["id"] for o in olds} <= ids
    # 「时间线」按发生时间升序编号
    ts = [anchors[f"M{i}"]["ts"] for i in range(1, len(anchors) + 1)]
    assert len(anchors) == len(cited) and ts == sorted(ts)
    assert anchors["M1"]["memory_id"] == olds[-1]["id"], "最早提出的假设排第一"
    assert out["anchors"] == {} and out["mode"] == "extractive"


def test_memory_timeline_only_contains_own_statements():
    _ev("hypothesis", "我之前假设稀疏注意力能降低长文本推理的显存占用", 3, "mqr3a")
    _ev("finding", "我之前讨论过的 Longformer 稀疏注意力可随序列长度线性扩展", 4, "mqr3b",
        origin="literature")
    bogus = _ev("hypothesis", "我之前假设高效注意力方法更适合长文档场景", 5, "mqr3c",
                origin="literature")
    out = responder_node(_state("我之前的假设现在怎么样了？"))
    assert "memory_qa_path" in out["guardrails"]
    ids = {a["memory_id"] for a in out["memory_anchors"].values()}
    assert bogus["id"] not in ids, "文献摘录（含被改标的「假设」）不进记忆问答时间线"
    assert "线性扩展" not in out["answer"]
    assert all(a["kind"] == "hypothesis" for a in out["memory_anchors"].values()
               if a["memory_id"] == bogus["id"]) is True


def test_memory_path_invalid_citations_go_to_guardrails(monkeypatch):
    from app.llm.client import LLMResult
    from app.memory import memory_qa

    _ev("hypothesis", "我之前假设编号mqr4的方案可行", 3, "mqr4")
    monkeypatch.setattr(memory_qa.llm, "available", lambda *a, **k: True)
    monkeypatch.setattr(memory_qa.llm, "chat", lambda *a, **k: LLMResult(
        {"text": "你之前提出过一条假设 [M1]，另一条 [M999] 不存在。"}))
    out = responder_node(_state("我之前的假设现在怎么样了？编号mqr4"))
    assert "memory_qa_path" in out["guardrails"]
    assert "invalid_memory_citation:M999" in out["guardrails"]
    assert "[M999]" not in out["answer"] and "[M1]" in out["answer"]
    assert out["mode"] == "generative"
