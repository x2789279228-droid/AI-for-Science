"""记忆图谱补齐（A2b 任务 2）：memory/graph.py 的相似度、LLM 关系判定、时间线路径。

重点覆盖基线缺口：_similarity 向量/词面/故障回退、_judge_relation_llm 失败/非法 JSON/
非法关系回落、timeline_path 的不可达种子/环/相邻无边。用 tmp_path 隔离库 + 打桩
schedule_warm（零后台线程/定时器）；LLM 全部打桩。
"""
from __future__ import annotations

import json
import threading

import pytest

from app import db
from app.config import settings
from app.llm.client import LLMResult
from app.memory import graph, store


@pytest.fixture(autouse=True)
def _no_warm(monkeypatch):
    """记忆写入触发的简报预热排队用桩替换（不产生真实定时器/线程）。"""
    from app import cache
    from app.memory import worker
    monkeypatch.setattr(worker, "schedule_warm", lambda *a, **k: False)
    monkeypatch.setattr(settings, "memory_event_warm_enabled", False)
    monkeypatch.setattr(cache, "bump_memory_revision", lambda: None)
    yield


@pytest.fixture()
def mem_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "memory_graph_tail.db"))
    import app.db._runtime as rt
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


def _event(kind: str, content: str, *, ts: float, user: str = "u_tail",
           conv: str = "c_tail") -> dict:
    return store.add_event(kind, content, conversation_id=conv, ts=ts,
                           user_id=user, source="manual")


# =====================================================================
# _similarity / 语义标记
# =====================================================================

def test_similarity_dense_paths_and_zero_vector_fallback():
    from app.rag.indexing import pack_vec
    a = {"content": "x", "vec": pack_vec([1.0, 0.0])}
    b = {"content": "y", "vec": pack_vec([1.0, 0.0])}
    sim, engine = graph._similarity(a, b)
    assert engine == "dense" and sim == pytest.approx(1.0)
    opp = {"content": "z", "vec": pack_vec([-1.0, 0.0])}
    sim2, engine2 = graph._similarity(a, opp)
    assert engine2 == "dense" and sim2 == 0.0, "负余弦夹到 0"
    zero = {"content": "同一段中文内容", "vec": pack_vec([0.0, 0.0])}
    sim3, engine3 = graph._similarity(zero, zero)
    assert engine3 == "lexical" and sim3 == 1.0, "零向量 _cos=None → 转词面"


def test_similarity_lexical_and_corrupt_vector_fallback():
    same = {"content": "模型 训练 数据", "subject": ""}
    assert graph._similarity(same, dict(same)) == (1.0, "lexical")
    diff = {"content": "完全不同主题", "subject": ""}
    assert graph._similarity(same, diff)[0] == 0.0
    empty = {"content": "", "subject": ""}
    assert graph._similarity(empty, empty) == (0.0, "lexical"), "并集为空不除零"
    # 损坏向量 → 捕获异常转词面（seed 内容有重合）
    bad = {"content": "模型 训练", "vec": b"\x00\x00", "subject": ""}
    good = {"content": "模型 训练", "subject": ""}
    sim, engine = graph._similarity(bad, good)
    assert engine == "lexical" and sim > 0.0
    # 只有一侧有向量 → 走词面
    one_vec = {"content": "模型 训练", "vec": object(), "subject": ""}
    sim2, engine2 = graph._similarity(one_vec, good)
    assert engine2 == "lexical" and sim2 == 1.0


def test_similarity_vector_decode_exception_falls_back_to_lexical(monkeypatch):
    from app.rag import indexing
    monkeypatch.setattr(indexing, "unpack_vec",
                        lambda v: (_ for _ in ()).throw(RuntimeError("bad vec")))
    a = {"content": "模型 训练", "vec": b"xx", "subject": ""}
    b = {"content": "模型 训练", "vec": b"yy", "subject": ""}
    sim, engine = graph._similarity(a, b)
    assert engine == "lexical" and sim == 1.0


def test_relation_mark_helpers():
    assert graph._has_refutes_mark("新实验推翻了旧假设") is True
    assert graph._has_refutes_mark("该结论与已有结果矛盾") is True
    assert graph._has_refutes_mark("该结论与已有结果一致") is False
    assert graph._has_refutes_mark("仅有矛盾没有连接词") is False
    assert graph._has_refutes_mark("This contradicts prior work") is True
    assert graph._has_supersede_mark("新方法取代旧方法") is True
    assert graph._has_supersede_mark("新数据修正假设") is True
    assert graph._has_supersede_mark("ordinary finding") is False


def test_judge_relation_llm_unavailable_failures_and_valid_json(monkeypatch):
    monkeypatch.setattr(graph.llm, "available", lambda: False)
    assert graph._judge_relation_llm("new", "old") is None

    monkeypatch.setattr(graph.llm, "available", lambda: True)
    monkeypatch.setattr(graph.prompts, "resolve",
                        lambda *a, **k: ("REL_PROMPT", "v1"))
    calls: list[dict] = []

    def set_chat(fn):
        monkeypatch.setattr(graph.llm, "chat", fn)

    # chat 抛异常 → None
    set_chat(lambda msgs, **kw: (_ for _ in ()).throw(RuntimeError("llm down")))
    assert graph._judge_relation_llm("new text", "old text") is None

    # 空响应（ok=False）→ None
    set_chat(lambda msgs, **kw: LLMResult({"text": ""}))
    assert graph._judge_relation_llm("new", "old") is None

    # 非 JSON / 坏 JSON / 非法关系 → None；合法关系返回
    responses = ["no json here", "{broken json}", json.dumps({"relation": "bogus"}),
                 json.dumps({"relation": "supports"}),
                 "前缀 " + json.dumps({"relation": "refutes"})]
    it = iter(responses)

    def chat_seq(msgs, **kw):
        calls.append({"msgs": msgs, **kw})
        return LLMResult({"text": next(it)})

    set_chat(chat_seq)
    assert graph._judge_relation_llm("new", "old") is None
    assert graph._judge_relation_llm("new", "old") is None
    assert graph._judge_relation_llm("new", "old") is None
    assert graph._judge_relation_llm("new", "old") == "supports"
    assert graph._judge_relation_llm("new", "old") == "refutes"
    assert calls and calls[0]["module"] == "memory_relations"
    assert calls[0]["msgs"][1]["content"].startswith("<newer>")


# =====================================================================
# link_event / build_for_conversation / _supersede_pair_edges
# =====================================================================

def test_link_event_refutes_and_supersedes_rule_markers(mem_db):
    hyp = _event("hypothesis", "模型在 ImageNet 上准确率为 88.55%", ts=100.0)
    ref = _event("finding", "新实验推翻了模型在 ImageNet 上准确率为 88.55% 的结论",
                 ts=200.0)
    edges = graph.link_event(ref["id"], user_id="u_tail")
    assert len(edges) == 1
    assert edges[0]["relation"] == "refutes"
    assert (edges[0]["src"], edges[0]["dst"]) == (ref["id"], hyp["id"]), "新→旧"
    assert edges[0]["kind"] == "rule"
    assert edges[0]["evidence"]["evidence"][0]["engine"] == "lexical"

    hyp2 = _event("hypothesis", "模型使用 dropout 正则化", ts=300.0)
    newer = _event("finding", "新结果取代了模型使用 dropout 正则化的旧假设", ts=400.0)
    edges2 = graph.link_event(newer["id"], user_id="u_tail")
    rel_by_dst = {e["dst"]: e["relation"] for e in edges2}
    assert rel_by_dst.get(hyp2["id"]) == "supersedes"
    assert all(e["src"] == newer["id"] for e in edges2 if e["relation"] == "supersedes")


def test_link_event_same_topic_weak_skip_and_guards(mem_db):
    old = _event("finding", "稀疏注意力降低长文档显存占用", ts=100.0)
    new = _event("finding", "稀疏注意力降低长文档显存占用", ts=200.0)
    edges = graph.link_event(new["id"], user_id="u_tail")
    assert len(edges) == 1
    assert edges[0]["relation"] == "same_topic"
    assert (edges[0]["src"], edges[0]["dst"]) == (old["id"], new["id"]), "旧→新"

    weak = _event("finding", "今天午餐吃了面条", ts=300.0)
    assert graph.link_event(weak["id"], user_id="u_tail") == [], "弱相关无语义标记不建边"
    assert graph.link_event("missing-event-id") == []
    assert graph.link_event(old["id"], user_id="someone-else") == []

    # 更晚时间的候选不参与（只连更早事件）
    _event("finding", "完全独立的句子", ts=400.0)
    later = _event("finding", "完全独立的句子", ts=50.0)
    assert graph.link_event(later["id"], user_id="u_tail") == []


def test_link_event_llm_relation_supersedes_old_rule_edge(mem_db, monkeypatch):
    old = _event("finding", "稀疏注意力可以降低显存", ts=100.0)
    # 预置一条该事件对上的规则边（旧→新方向）
    new = _event("finding", "稀疏注意力显著降低显存占用", ts=200.0)
    prior_edge = store.upsert_edge(old["id"], new["id"], "same_topic", kind="rule")
    assert prior_edge["status"] == "active"
    monkeypatch.setattr(graph.llm, "available", lambda: True)
    monkeypatch.setattr(graph.prompts, "resolve", lambda *a, **k: ("P", "v1"))
    monkeypatch.setattr(graph.llm, "chat", lambda msgs, **kw: LLMResult(
        {"text": json.dumps({"relation": "supersedes"})}))
    created = graph.link_event(new["id"], user_id="u_tail", use_llm=True)
    assert created and any(e["relation"] == "supersedes" and e["kind"] == "llm"
                           for e in created)
    llm_edge = next(e for e in created if e["relation"] == "supersedes")
    assert (llm_edge["src"], llm_edge["dst"]) == (new["id"], old["id"]), "LLM 新→旧"
    actives = {(e["src"], e["dst"], e["relation"])
               for e in store.list_edges(status="active")}
    assert (old["id"], new["id"], "same_topic") not in actives, "旧规则边标 superseded"
    sup = store.list_edges(status="superseded")
    assert any(e["id"] == prior_edge["id"] and
               e["evidence"].get("superseded_by_relation") == "supersedes" for e in sup)
    assert prior_edge["id"] != llm_edge["id"]


def test_link_event_llm_fails_falls_back_to_rule(mem_db, monkeypatch):
    _event("finding", "稀疏注意力降低长文档显存占用", ts=100.0)
    new = _event("finding", "稀疏注意力降低长文档显存占用", ts=200.0)
    monkeypatch.setattr(graph.llm, "available", lambda: True)
    monkeypatch.setattr(graph.prompts, "resolve", lambda *a, **k: ("P", "v1"))
    monkeypatch.setattr(graph.llm, "chat",
                        lambda msgs, **kw: (_ for _ in ()).throw(RuntimeError("down")))
    created = graph.link_event(new["id"], user_id="u_tail", use_llm=True)
    assert len(created) == 1 and created[0]["kind"] == "rule"
    assert created[0]["relation"] == "same_topic"


def test_build_for_conversation_links_in_time_order(mem_db):
    e1 = _event("finding", "稀疏注意力降低长文档显存占用", ts=100.0, conv="c_build")
    e2 = _event("finding", "稀疏注意力降低长文档显存占用", ts=200.0, conv="c_build")
    other = _event("finding", "稀疏注意力降低长文档显存占用", ts=300.0,
                   conv="c_build", user="other_user")
    created = graph.build_for_conversation("c_build", user_id="u_tail")
    assert len(created) == 1
    assert (created[0]["src"], created[0]["dst"]) == (e1["id"], e2["id"])
    assert all(e["dst"] != other["id"] and e["src"] != other["id"] for e in created)


def test_supersede_pair_edges_marks_only_matching_pair_and_other_relation(mem_db):
    e1 = _event("finding", "事件一", ts=100.0)
    e2 = _event("finding", "事件二", ts=200.0)
    keep = store.upsert_edge(e1["id"], e2["id"], "supports", kind="rule",
                             evidence={"sim": 0.9})
    old = store.upsert_edge(e1["id"], e2["id"], "same_topic", kind="rule",
                            evidence={"sim": 0.5})
    other = store.upsert_edge(e1["id"], "other_id", "same_topic", kind="rule")
    n = graph._supersede_pair_edges(e1["id"], e2["id"], "supports")
    assert n == 1
    assert store.list_edges(src=e1["id"], dst=e2["id"], status="active")[0]["id"] == keep["id"]
    superseded = {e["id"]: e for e in store.list_edges(status="superseded")}
    assert old["id"] in superseded
    assert superseded[old["id"]]["evidence"]["superseded_by_relation"] == "supports"
    assert other["id"] not in superseded


# =====================================================================
# timeline_conflicts / timeline_path
# =====================================================================

def test_timeline_conflicts_filters_active_refutes_and_supersedes(mem_db):
    e1 = _event("finding", "事件一", ts=100.0)
    e2 = _event("finding", "事件二", ts=200.0)
    e3 = _event("finding", "事件三", ts=300.0)
    store.upsert_edge(e1["id"], e2["id"], "refutes")
    store.upsert_edge(e2["id"], e3["id"], "supports")
    store.upsert_edge(e3["id"], e1["id"], "supersedes")
    conflicts = graph.timeline_conflicts([e1["id"], e2["id"], e3["id"]])
    assert {(c["src"], c["dst"], c["relation"]) for c in conflicts} == {
        (e1["id"], e2["id"], "refutes"), (e3["id"], e1["id"], "supersedes")}
    assert graph.timeline_conflicts([e1["id"]]) == [], "两端都在集合内才算"
    assert graph.timeline_conflicts([]) == []
    assert graph.timeline_conflicts(None) == []


def test_timeline_path_missing_seed_cycle_and_links(mem_db):
    e1 = _event("finding", "事件一", ts=100.0)
    e2 = _event("finding", "事件二", ts=200.0)
    e3 = _event("finding", "事件三", ts=300.0)
    store.upsert_edge(e1["id"], e2["id"], "same_topic")
    store.upsert_edge(e2["id"], e3["id"], "supports")
    store.upsert_edge(e3["id"], e1["id"], "same_topic")   # 环
    out = graph.timeline_path(["missing-seed", e1["id"]])
    assert [e["id"] for e in out["events"]] == [e1["id"], e2["id"], e3["id"]]
    assert out["links"] == [
        {"src": e1["id"], "dst": e2["id"], "relation": "same_topic"},
        {"src": e2["id"], "dst": e3["id"], "relation": "supports"}]
    # max_events 截断
    capped = graph.timeline_path([e1["id"]], max_events=2)
    assert [e["id"] for e in capped["events"]] == [e1["id"], e2["id"]]
    assert len(capped["links"]) == 1
    # 空种子 / 不存在种子
    assert graph.timeline_path([]) == {"events": [], "links": []}
    assert graph.timeline_path(["nope"]) == {"events": [], "links": []}


def test_timeline_path_adjacent_events_without_edge_have_empty_relation(mem_db):
    e1 = _event("finding", "孤立一", ts=100.0)
    e2 = _event("finding", "孤立二", ts=200.0)
    out = graph.timeline_path([e1["id"], e2["id"]])
    assert [e["id"] for e in out["events"]] == [e1["id"], e2["id"]]
    assert out["links"] == [{"src": e1["id"], "dst": e2["id"], "relation": ""}]
