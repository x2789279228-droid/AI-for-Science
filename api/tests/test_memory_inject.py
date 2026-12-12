"""模块七 R4：responder 注入块与 [M#] 独立校验单测（全离线）。

对应清单 §三#12（时间线注入 + kind 过滤）、§2.9（[M#] L1 存在性校验、与 E# 互不干扰）、
ChatBody.use_memory 开关接线。
"""
from __future__ import annotations

from datetime import datetime

from app.memory import retrieve, store
from app.memory.timeparse import LOCAL_TZ
from app.rag.answering import build_qa_messages, validate_memory_citations

TZ = LOCAL_TZ
NOW = datetime(2026, 11, 21, 10, 0, tzinfo=TZ).timestamp()
U = "u_inj"


# ---------- [M#] 独立编号校验 ----------

def test_validate_memory_citations_strips_invalid():
    answer = "记忆里你提过 [M1]，另外 [M9] 不存在，证据见 [E2]。"
    cleaned, guards = validate_memory_citations(answer, n_memory=2)
    assert "[M1]" in cleaned and "[M9]" not in cleaned
    assert "[E2]" in cleaned, "E# 编号空间必须完全不受 M# 校验影响"
    assert guards == ["invalid_memory_citation:M9"]


def test_validate_memory_citations_no_memory():
    cleaned, guards = validate_memory_citations("提到 [M1] 和 [M3]", n_memory=0)
    assert "[M" not in cleaned
    assert guards == ["invalid_memory_citation:M1", "invalid_memory_citation:M3"]


def test_validate_memory_no_false_no_citation():
    """M# 是可选回指：回答不含任何 [M#] 不得产生 guardrail（不参与 no_citation）。"""
    cleaned, guards = validate_memory_citations("普通回答无记忆引用 [E1]。", n_memory=3)
    assert guards == [] and cleaned == "普通回答无记忆引用 [E1]。"
    cleaned2, guards2 = validate_memory_citations("含 [M1] 的合法引用。", n_memory=1)
    assert guards2 == [] and "[M1]" in cleaned2


# ---------- build_qa_messages 注入 ----------

def test_build_qa_messages_memory_block():
    msgs = build_qa_messages("问题", [], memory_block="[M1] (hypothesis · 3 天前) 假设 X")
    user_content = msgs[1]["content"]
    assert "<memory_timeline>" in user_content and "[M1]" in user_content
    # r9：合法例外必须声明在 system 层级（否则被「禁止外部知识」压成分级拒答——实测复现）
    assert "记忆时间线例外" in msgs[0]["content"]
    assert "[M编号]" in msgs[0]["content"]
    msgs_plain = build_qa_messages("问题", [])
    assert "<memory_timeline>" not in msgs_plain[1]["content"], "空注入不得改变旧消息形态"
    assert "记忆时间线例外" not in msgs_plain[0]["content"], "空注入不得改系统提示词"


# ---------- build_memory_block（检索 + 时间线路径 → 注入块） ----------

def _seed(user: str):
    h = store.add_event("hypothesis", "我假设稀疏注意力可以降低显存占用", user_id=user,
                        conversation_id="inj1", turn=1, thread_id="inj1:1",
                        ts=datetime(2026, 11, 10, 9, 0, tzinfo=TZ).timestamp(), source="rule")
    p = store.add_event("preference", "用户偏好中文回答论文问题", user_id=user,
                        conversation_id="inj1", turn=2, thread_id="inj1:2",
                        ts=datetime(2026, 11, 12, 9, 0, tzinfo=TZ).timestamp(), source="rule")
    return h, p


def test_build_memory_block_paper_mode_filters_kinds():
    _seed(U)
    block, anchors, _gate = retrieve.build_memory_block("稀疏注意力 显存", doc_mode="paper",
                                                        user_id=U, now_ts=NOW)
    assert "[M1]" in block
    assert "偏好中文回答" not in block,         "专业模式必须过滤 preference 等非研究性记忆（清单 §三#12；引导语含『偏好』一词不算）"
    assert set(anchors) == {"M1"}
    a = anchors["M1"]
    assert a["conversation_id"] == "inj1" and a["turn"] == 1 and a["thread_id"] == "inj1:1"
    assert a["content"].startswith("我假设")


def test_build_memory_block_general_mode_full():
    _seed(U + "g")
    block, anchors, gate = retrieve.build_memory_block("我之前关于稀疏注意力、显存的偏好是什么",
                                                       doc_mode="general", user_id=U + "g",
                                                       now_ts=NOW)
    assert gate["trigger"] is True and gate["top_relevance_raw"] > 0
    assert "[M1]" in block and "[M2]" in block, "普通模式注入全量 kind"
    assert set(anchors) == {"M1", "M2"}


def test_build_memory_block_excludes_literature_notes():
    """注入块的引导语是「该用户本人的历史研究记忆」——文献摘录混进去，模型就会把论文
    结论说成「你之前的研究发现」（线上库实证）。标注前的事件（无 origin）按本人陈述对待。"""
    h, _p = _seed(U + "lit")
    note = store.add_event("finding", "稀疏注意力模式可随序列长度线性缩放，适配长文档处理",
                           user_id=U + "lit", conversation_id="inj1", turn=3, source="llm",
                           ts=datetime(2026, 11, 13, 9, 0, tzinfo=TZ).timestamp(),
                           meta={"origin": "literature", "e_refs": ["E1"]})
    bogus = store.add_event("hypothesis", "我之前假设稀疏注意力能降低显存占用",
                            user_id=U + "lit", conversation_id="inj1", turn=4, source="llm",
                            ts=datetime(2026, 11, 14, 9, 0, tzinfo=TZ).timestamp(),
                            meta={"origin": "literature"})
    block, anchors, gate = retrieve.build_memory_block(
        "我之前的稀疏注意力显存假设怎么样了？", doc_mode="general", user_id=U + "lit", now_ts=NOW)
    ids = {a["memory_id"] for a in anchors.values()}
    assert h["id"] in ids, "本人陈述照常注入"
    assert note["id"] not in ids and bogus["id"] not in ids, "文献摘录不进「本人历史记忆」"
    assert "线性缩放" not in block and "显存占用）" not in block
    assert gate["top_relevance_raw"] > 0 and gate["trigger"] is True


def test_build_memory_block_no_match_empty():
    _seed(U + "n")
    block, anchors, gate = retrieve.build_memory_block("量子纠错码的表面码阈值", doc_mode="paper",
                                                       user_id=U + "n", now_ts=NOW)
    assert block == "" and anchors == {} and gate["trigger"] is False


def test_top_k_cut_happens_after_kind_filter():
    """top-k 截断必须发生在过滤之后。此前先取全量前 5 再按 kind / 相关度筛：近期的高
    重要度无关记忆（专业模式不注入的 preference 等）占满前 5，相关但较早的假设被挤出去，
    整块不注入、分流门也不触发。"""
    user = U + "cut"
    store.add_event("hypothesis", "我假设稀疏注意力可以降低显存占用", user_id=user,
                    conversation_id="injcut", turn=1,
                    ts=datetime(2026, 11, 1, 9, 0, tzinfo=TZ).timestamp(), source="rule")
    for i in range(6):       # 6 条刚发生、重要度拉满、与问题无关的偏好
        store.add_event("preference", f"回答一律用中文并附上编号cut{i}", user_id=user,
                        conversation_id="injcut", turn=2, importance=10,
                        ts=NOW - 60, source="rule")
    block, anchors, gate = retrieve.build_memory_block(
        "我之前关于稀疏注意力、显存的假设怎么样了？", doc_mode="paper", user_id=user, now_ts=NOW)
    assert set(anchors) == {"M1"} and "降低显存占用" in block
    assert gate["trigger"] is True


def test_retrieve_require_relevance_drops_unrelated():
    user = U + "rel"
    rel = store.add_event("hypothesis", "我假设混合检索可以提升召回率", user_id=user,
                          conversation_id="injrel", turn=1, ts=NOW - 30 * 86400, source="rule")
    for i in range(5):
        store.add_event("decision", f"决定采用第rel{i}号绘图配色", user_id=user,
                        conversation_id="injrel", turn=2, importance=10, ts=NOW - 60,
                        source="rule")
    res = retrieve.retrieve_memories("召回率怎么样", user_id=user, top_k=3, now_ts=NOW,
                                     touch=False)
    assert rel["id"] not in {i["id"] for i in res["items"][:3]}, "前置条件：无关记忆挤占前 k"
    res2 = retrieve.retrieve_memories("召回率怎么样", user_id=user, top_k=3, now_ts=NOW,
                                      touch=False, require_relevance=True)
    assert [i["id"] for i in res2["items"]] == [rel["id"]]
    assert res2["meta"]["n_candidates"] == 1


def test_relevance_outranks_recent_but_hardly_related():
    """等权三信号里时近 + 重要度占 2/3：刚写入、重要度拉满、只沾一个词的记忆会压过
    「相关但较早」的记忆（线上库里每轮都新增文献摘录，旧假设几乎永远进不了前 k）。
    注入块的种子按相关度优先选，三信号分只做并列时的次序。"""
    user = U + "rank"
    rel = store.add_event("hypothesis", "我假设混合检索可以提升召回率", user_id=user,
                          conversation_id="injrank", turn=1, importance=5,
                          ts=NOW - 30 * 86400, source="rule")
    for i in range(6):
        store.add_event("decision", f"决定采用第rank{i}号召回率报告模板", user_id=user,
                        conversation_id="injrank", turn=2, importance=10, ts=NOW - 60,
                        source="rule")
    q = "召回率怎么样，混合检索呢"
    default = retrieve.retrieve_memories(q, user_id=user, top_k=3, now_ts=NOW, touch=False)
    assert rel["id"] not in {i["id"] for i in default["items"][:3]}, "前置条件：三信号口径下被挤占"
    by_rel = retrieve.retrieve_memories(q, user_id=user, top_k=3, now_ts=NOW, touch=False,
                                        rank_by="relevance")
    assert by_rel["items"][0]["id"] == rel["id"]
    _block, anchors, _gate = retrieve.build_memory_block(q, doc_mode="paper", user_id=user, now_ts=NOW)
    assert anchors["M1"]["memory_id"] == rel["id"], "最相关的假设排时间线首位（按相关度入选，再按时间排）"


def test_build_memory_block_never_raises(monkeypatch):
    _seed(U + "x")
    monkeypatch.setattr(retrieve, "retrieve_memories",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    block, anchors, _gate = retrieve.build_memory_block("稀疏注意力", doc_mode="paper",
                                                        user_id=U + "x", now_ts=NOW)
    assert block == "" and anchors == {}, "注入路径任何失败都必须静默降级为空"


# ---------- ChatBody 开关 ----------

def test_chat_body_use_memory_default():
    from app.api_routes.routes import ChatBody
    body = ChatBody(question="q", paper_ids=["p1"])
    assert body.use_memory is True, "use_memory 默认开启（清单 §三#15）"
