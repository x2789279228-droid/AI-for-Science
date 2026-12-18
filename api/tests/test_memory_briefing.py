"""模块七 R4：研究简报单测（全离线——judge 路自动降级，规则/图谱边判定链本身即被测对象）。

对应清单 §三#7（verdict_source / unverified 不冒充）、§2.2（判定合法时推进 FSM，
非法转移跳过）、§2.12（简报 = extrapolation）。
"""
from __future__ import annotations

import json
from datetime import datetime

from app.llm.client import LLMResult
from app.memory import briefing, graph, store
from app.memory.timeparse import LOCAL_TZ

TZ = LOCAL_TZ
T0 = datetime(2026, 11, 1, 10, 0, tzinfo=TZ).timestamp()
T1 = datetime(2026, 11, 10, 10, 0, tzinfo=TZ).timestamp()
U = "u_brf"


def _hyp(content: str, conv: str) -> dict:
    return store.add_event("hypothesis", content, user_id=U, conversation_id=conv,
                           turn=1, thread_id=f"{conv}:1", ts=T0, source="rule")


def _item(brief: dict, hyp_id: str) -> dict:
    matches = [i for i in brief["items"] if i["hypothesis"]["id"] == hyp_id]
    assert matches, f"简报必须包含假设 {hyp_id}：{[i['hypothesis']['id'] for i in brief['items']]}"
    return matches[0]


def test_refuted_chain_with_fsm_transition():
    hyp = _hyp("我假设稀疏注意力可以降低显存占用三成", "brf1")
    ev = store.add_event("experiment_result", "新实验推翻了稀疏注意力降低显存占用的假设",
                         user_id=U, conversation_id="brf1", turn=2, ts=T1, source="rule")
    graph.link_event(ev["id"], user_id=U)          # 规则建边：refutes（新→旧）
    brief = briefing.build_brief(user_id=U)
    item = _item(brief, hyp["id"])
    assert item["verdict"] == "refuted"
    assert item["verdict_source"] == "evidence", "图谱边判定的判定源必须如实标 evidence"
    assert brief["engine"] == "rule", "无 LLM 环境必须走规则路"
    assert item["evidence"], "判定必须附证据链"
    got = store.get_event(hyp["id"])
    assert got["status"] == "refuted", "判定合法时必须推进 FSM"
    tr = got["meta"]["transitions"]
    assert [(t["from"], t["to"]) for t in tr] == [("proposed", "active"), ("active", "refuted")]


def test_supported_chain():
    hyp = _hyp("我假设混合检索可以提升召回率两成", "brf2")
    ev = store.add_event("experiment_result", "实验证实混合检索对召回率的提升明显",
                         user_id=U, conversation_id="brf2", turn=2, ts=T1, source="rule")
    store.upsert_edge(ev["id"], hyp["id"], "supports")
    item = _item(briefing.build_brief(user_id=U), hyp["id"])
    assert item["verdict"] == "supported" and item["verdict_source"] == "evidence"
    assert store.get_event(hyp["id"])["status"] == "supported"


def test_neutral_with_unjudged_evidence():
    hyp = _hyp("我假设稀疏注意力可以降低显存占用三成", "brf3")
    store.add_event("finding", "我们讨论了稀疏注意力的实现细节", user_id=U,
                    conversation_id="brf3", turn=2, ts=T1, source="rule")
    item = _item(briefing.build_brief(user_id=U), hyp["id"])
    assert item["verdict"] == "neutral", "有相关证据但无判定边 → neutral，不冒充"
    assert item["verdict_source"] == "rule"
    assert store.get_event(hyp["id"])["status"] == "proposed", "neutral 不推进 FSM"


def test_unverified_no_fabrication():
    hyp = _hyp("我假设课程学习能加速收敛", "brf4")
    item = _item(briefing.build_brief(user_id=U), hyp["id"])
    assert item["verdict"] == "unverified", "无证据必须标 unverified，绝不冒充判定"
    assert item["verdict_source"] == ""
    assert item["evidence"] == []
    assert store.get_event(hyp["id"])["status"] == "proposed"


def test_illegal_transition_skipped_but_verdict_reported():
    hyp = _hyp("我假设注意力反序列化提升速度", "brf5")
    ev = store.add_event("experiment_result", "实验证实注意力反序列化确实提升速度",
                         user_id=U, conversation_id="brf5", turn=2, ts=T1, source="rule")
    store.upsert_edge(ev["id"], hyp["id"], "supports")
    briefing.build_brief(user_id=U)                 # supported：proposed→active→supported
    ev2 = store.add_event("experiment_result", "复现实验推翻了注意力反序列化的速度结论",
                          user_id=U, conversation_id="brf5", turn=3, ts=T1 + 86400,
                          source="rule")
    store.upsert_edge(ev2["id"], hyp["id"], "refutes")
    item = _item(briefing.build_brief(user_id=U), hyp["id"])
    assert item["verdict"] == "refuted", "判定如实上报"
    assert item["transitions_applied"] == [], "supported→refuted 非法 → 转移跳过"
    assert store.get_event(hyp["id"])["status"] == "supported", "FSM 合法转移表未被破坏"


def test_tracked_items_as_evidence():
    hyp = _hyp("我假设稀疏注意力可以降低显存占用三成", "brf6")
    from app import db
    with db.tx() as c:
        c.execute("INSERT OR IGNORE INTO tracked_items(id,sub_id,arxiv_id,title,status,added_at) "
                  "VALUES('ti_brf','sub_brf','2601.12345',?,'new',?)",
                  ("稀疏注意力降低显存占用的新方法", T1))
    item = _item(briefing.build_brief(user_id=U), hyp["id"])
    sources = {e["source"] for e in item["evidence"]}
    assert "tracked" in sources, "tracked_items 新条目必须进入证据链"
    assert item["verdict"] == "neutral", "追踪条目仅是相关证据，无判定边 → neutral"


def test_past_hypotheses_listed():
    _hyp("我假设已终结的旧方向", "brf7")
    h = store.get_event(store.list_events(kind="hypothesis", conversation_id="brf7")[0]["id"])
    store.supersede_event(h["id"], why="测试终态")
    brief = briefing.build_brief(user_id=U)
    assert any(p["id"] == h["id"] for p in brief["past_hypotheses"]), \
        "终态假设必须进信念演化史列表"
    assert all(i["hypothesis"]["id"] != h["id"] for i in brief["items"]), \
        "终态假设不再进入 active 简报"


# ---------- 2026-12 审查修复：同轮互证 / 文献来源 / judge 判定源与缓存 ----------

UF = "u_brf_fix"      # 本节独立用户：简报按用户取全部活跃假设，避免与上面用例的假设互相充数


def _hyp_u(content: str, conv: str) -> dict:
    return store.add_event("hypothesis", content, user_id=UF, conversation_id=conv,
                           turn=1, thread_id=f"{conv}:1", ts=T0, source="rule")


def _llm_judge(monkeypatch, verdicts: dict[str, str]) -> list[str]:
    """LLM 可用 + 假 judge：按假设内容首词返回 verdict；返回每次收到的证据文本。"""
    seen: list[str] = []

    def chat(messages, **_k):
        seen.append(messages[-1]["content"])
        v = next((v for k, v in verdicts.items() if k in messages[-1]["content"]), "neutral")
        return LLMResult({"text": json.dumps(
            {"verdict": v, "reasoning": "依据证据 1", "confidence": 0.9})})

    monkeypatch.setattr(briefing.llm, "available", lambda: True)
    monkeypatch.setattr(briefing.llm, "chat", chat)
    return seen


def test_same_turn_events_are_not_evidence():
    """回归（线上库实证）：假设与「证据」出自同一轮抽取——从一篇论文摘出的假设，被同一
    回答里的其它摘句判成已支持。同轮互证是循环论证，不算新证据。"""
    hyp = store.add_event("hypothesis", "我假设稀疏注意力模式能够提升长文档的处理效果",
                          user_id=UF, conversation_id="brf8", turn=4, thread_id="brf8:4",
                          ts=T1, source="llm")
    store.add_event("finding", "稀疏注意力模式可随序列长度线性缩放，更适配长文档处理",
                    user_id=UF, conversation_id="brf8", turn=4, thread_id="brf8:4",
                    ts=T1 + 5, source="llm", meta={"origin": "literature", "e_refs": ["E1"]})
    item = _item(briefing.build_brief(user_id=UF), hyp["id"])
    assert item["evidence"] == [] and item["verdict"] == "unverified"
    assert store.get_event(hyp["id"])["status"] == "proposed"


def test_literature_note_from_later_turn_is_labelled_external_evidence():
    """后续轮次的论文摘录可作外部证据，但必须标 literature（不是用户自己的实验）。"""
    hyp = _hyp_u("我假设稀疏注意力模式能够提升长文档的处理效果", "brf9")
    store.add_event("finding", "稀疏注意力模式可随序列长度线性缩放，更适配长文档处理",
                    user_id=UF, conversation_id="brf9", turn=2, thread_id="brf9:2",
                    ts=T1, source="llm", meta={"origin": "literature", "e_refs": ["E1"]})
    item = _item(briefing.build_brief(user_id=UF), hyp["id"])
    notes = [e for e in item["evidence"] if e["content"].startswith("稀疏注意力模式可随序列长度")]
    assert notes, "后续轮次的论文摘录应进入证据链"
    assert all(e["source"] == "literature" and e["e_refs"] == ["E1"] for e in notes), \
        "论文摘录是外部证据（literature），不得标成用户自己的实验（memory）"


def test_literature_relabelled_hypothesis_is_not_a_hypothesis():
    """存量里从论文摘出来、被审计改标 literature 的「假设」不再进简报、不进演化史。"""
    store.add_event("hypothesis", "我之前假设课程学习能加速小模型收敛", user_id=UF,
                    conversation_id="brf10", turn=1, ts=T0, source="llm",
                    meta={"origin": "literature"})
    brief = briefing.build_brief(user_id=UF)
    assert all(i["hypothesis"]["conversation_id"] != "brf10" for i in brief["items"])
    assert all(p["content"] != "我之前假设课程学习能加速小模型收敛"
               for p in brief["past_hypotheses"])


def test_judge_verdict_source_recorded_and_memoized(monkeypatch):
    """LLM 复核的判定源如实记 judge（此前一律记 evidence）；同一假设在同一批证据上只调
    一次 LLM（此前每 10 分钟重判一遍：审计表 briefing 模块约 940 次/天）。"""
    hyp_a = _hyp_u("我假设稀疏注意力可以降低显存占用三成", "brf11")
    hyp_b = _hyp_u("我假设混合检索可以提升召回率两成", "brf11")
    store.add_event("experiment_result", "新实验显示稀疏注意力显存占用只降了 12%",
                    user_id=UF, conversation_id="brf11", turn=2, thread_id="brf11:2",
                    ts=T1, source="rule")
    store.add_event("finding", "我们讨论了混合检索召回率的实现细节", user_id=UF,
                    conversation_id="brf11", turn=2, thread_id="brf11:2", ts=T1, source="rule")
    seen = _llm_judge(monkeypatch, {"显存占用": "refuted", "召回率": "neutral"})

    b1 = briefing.build_brief(user_id=UF)
    assert b1["engine"] == "judge"
    ia = _item(b1, hyp_a["id"])
    assert ia["verdict"] == "refuted" and ia["verdict_source"] == "judge"
    assert ia["reasoning"] == "依据证据 1" and ia["transitions_applied"] == \
        ["proposed→active", "active→refuted"]
    got = store.get_event(hyp_a["id"])
    assert got["status"] == "refuted"
    assert got["meta"]["transitions"][-1]["verdict_source"] == "judge", \
        "LLM 复核不是图谱边证据，判定源不得错标"
    ib = _item(b1, hyp_b["id"])
    assert ib["verdict"] == "neutral" and store.get_event(hyp_b["id"])["status"] == "proposed"

    def calls_b() -> int:                         # 只数 hyp_b 的判定调用（其余假设各算各的）
        return sum("召回率两成" in s for s in seen)

    assert calls_b() == 1 and any("[memory/experiment_result]" in s for s in seen), \
        "证据带来源标签送进 judge"

    briefing.build_brief(user_id=UF)              # hyp_b 证据未变 → 缓存命中，不再调 LLM
    assert calls_b() == 1, "证据没变不再调 LLM"
    ib2 = _item(briefing.build_brief(user_id=UF), hyp_b["id"])
    assert ib2["verdict"] == "neutral" and ib2["verdict_source"] == "judge"
    assert store.get_event(hyp_b["id"])["meta"]["judge"]["verdict"] == "neutral"
    assert len(store.get_event(hyp_b["id"])["meta"]["judge_history"]) == 1

    store.add_event("finding", "我们讨论了混合检索召回率提升幅度的实现细节", user_id=UF,
                    conversation_id="brf11", turn=3, thread_id="brf11:3", ts=T1 + 3600,
                    source="rule")
    briefing.build_brief(user_id=UF)              # 证据集变了 → 重判一次
    assert calls_b() == 2


def test_judge_failure_falls_back_to_rule(monkeypatch):
    hyp = _hyp_u("我假设稀疏注意力可以降低显存占用三成", "brf12")
    store.add_event("experiment_result", "新实验显示稀疏注意力显存占用只降了 12%",
                    user_id=UF, conversation_id="brf12", turn=2, ts=T1, source="rule")
    monkeypatch.setattr(briefing.llm, "available", lambda: True)
    monkeypatch.setattr(briefing.llm, "chat",
                        lambda *a, **k: LLMResult({"text": "不是 JSON"}))
    b = briefing.build_brief(user_id=UF)
    item = _item(b, hyp["id"])
    assert item["verdict"] == "neutral" and item["verdict_source"] == "rule", \
        "judge 失败 → 本条回落规则路（其余假设若有缓存判定仍标 judge，故只断言本条）"
    assert "judge" not in store.get_event(hyp["id"])["meta"], "失败的判定不留缓存"
