"""时序检索三层防线（时序生态第 2 步）集成测试：分支降权 / 重排后划分 / 未知中性 /
无窗零影响 / general 不触发 / 锚点字段 / 窗外引用 guardrail。

密闭测试（屏蔽凭据 + LLM stub），论文年份经 papers 表（arXiv 编号定年）。
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_tw_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_PROVIDER"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"

from app import db
from app.agents.nodes import (
    fuse_node,
    planner_node,
    responder_node,
    retrieve_task_node,
)
from app.rag.answering import build_anchors, format_context


@pytest.fixture(scope="module")
def tw_papers() -> list[str]:
    """两篇：2017 年（arXiv 1706.03762）与无年份（无 arXiv 无 pub_year）。"""
    db.init_db()
    with db.tx() as conn:
        conn.execute("INSERT OR REPLACE INTO papers (id,title,arxiv_id,file_path,file_hash,"
                     "page_count,docir_path,version,supersedes,created_at,meta_json) "
                     "VALUES ('p17','Old Paper','1706.03762','','h17',1,'','','','0','{}'),"
                     "('pn','No Year Paper','','','hn',1,'','','','0','{}')")
    return ["p17", "pn"]


def _hits(n: int, pid: str) -> list[dict]:
    return [{"chunk_id": f"{pid}_c{i}", "paper_id": pid, "page": 0, "section_path": "s",
             "text": f"chunk {i} attention content", "score": 0.9 - i * 0.01}
            for i in range(n)]


# ---------------- 第①层：retrieve_task 分支降权 ----------------

def test_retrieve_tags_year_and_demotes_outside(tw_papers, monkeypatch):
    import app.agents.nodes as nm

    monkeypatch.setattr(nm.indexing, "hybrid_search",
                        lambda pids, q, top_k=10: {"hits": _hits(4, pids[0]),
                                                   "channels": ["bm25"], "bm25_count": 4,
                                                   "dense_count": 0})
    window = {"expr": "2020 年及以后", "mode": "since", "y_from": 2020, "y_to": None}
    out = retrieve_task_node({"step": {"paper_id": "p17", "query": "attention",
                                       "aspect": "a", "step_id": "s1-1"},
                              "retries": 0, "question": "2020 年及以后的注意力方法",
                              "time_window": window})
    hits = out["raw_hits"]
    assert all(h["year"] == 2017 for h in hits), "整支打论文级年份（arXiv 定年）"
    assert all(h["in_window"] is False for h in hits), "2017 < 2020 → 全组窗外"
    # 评审 C5：分支层只负责打标（整支同篇 → 无块间次序可言）；窗外后置的行为
    # 断言在 fuse 的划分/回捞测试里（见下方 test_fuse_rescues_in_window_from_pool）。
    assert "time_window_demoted" in out["guardrails"]


def test_retrieve_unknown_year_neutral(tw_papers, monkeypatch):
    """无 arXiv 无 pub_year → in_window None（中性）：不打 demoted、不降权。"""
    import app.agents.nodes as nm

    monkeypatch.setattr(nm.indexing, "hybrid_search",
                        lambda pids, q, top_k=10: {"hits": _hits(3, pids[0]),
                                                   "channels": ["bm25"], "bm25_count": 3,
                                                   "dense_count": 0})
    window = {"expr": "2020 年及以后", "mode": "since", "y_from": 2020, "y_to": None}
    out = retrieve_task_node({"step": {"paper_id": "pn", "query": "attention",
                                       "aspect": "a", "step_id": "s1-1"},
                              "retries": 0, "question": "2020 年及以后的方法",
                              "time_window": window})
    hits = out["raw_hits"]
    assert all(h["in_window"] is None for h in hits), "未知年份中性"
    assert all("time_demoted" not in h for h in hits)
    assert "time_window_demoted" not in out["guardrails"]


def test_retrieve_no_window_byte_identical(tw_papers, monkeypatch):
    """无窗：payload 不带 time_window → 命中不带 year/in_window 键（逐字节一致约束）。"""
    import app.agents.nodes as nm

    monkeypatch.setattr(nm.indexing, "hybrid_search",
                        lambda pids, q, top_k=10: {"hits": _hits(3, pids[0]),
                                                   "channels": ["bm25"], "bm25_count": 3,
                                                   "dense_count": 0})
    out = retrieve_task_node({"step": {"paper_id": "p17", "query": "attention",
                                       "aspect": "a", "step_id": "s1-1"},
                              "retries": 0, "question": "注意力机制"})
    for h in out["raw_hits"]:
        assert "year" not in h and "in_window" not in h and "time_demoted" not in h


# ---------------- 第②层：fuse 重排后稳定划分 ----------------

def test_fuse_partition_puts_outside_last(tw_papers):
    """重排（密闭环境降级为截断）后：窗外块稳定后置，窗内/未知保持相对顺序。"""
    # p17=2017（窗外）、pn=未知（中性）——窗外块分数最高，截断后仍被划到尾部
    # （year/in_window 由 retrieve_task 打标，此处模拟分支输出形态）
    raw = ([{**h, "aspect": "a", "rrf": 0.9 - i * 0.01, "year": 2017, "in_window": False}
            for i, h in enumerate(_hits(6, "p17"))]
           + [{**h, "aspect": "a", "rrf": 0.3, "year": None, "in_window": None}
              for h in _hits(4, "pn")])
    st = {"question": "2020 年及以后的注意力方法",
          "plan": {"mode": "single", "steps": [],
                   "time_window": {"expr": "2020 年及以后", "mode": "since",
                                   "y_from": 2020, "y_to": None}},
          "raw_hits": raw, "branch_stats": [{"channels": ["bm25"], "bm25": 10, "dense": 0}]}
    out = fuse_node(st)
    ev = out["evidence"]
    assert ev, "fuse 出证据"
    flags = [h.get("in_window") for h in ev]
    assert False not in flags[:len([f for f in flags if f is not False])], \
        "窗外块不得出现在窗内/未知块之前"
    assert any(f is False for f in flags), "窗外块仍在证据包尾部（只重排不删除）"


# ---------------- 评审 C5：fuse 行为测试（回捞 / 每面保底顺序） ----------------

def test_fuse_rescues_in_window_from_pool(tw_papers, monkeypatch):
    """窗内回捞：重排把窗外旧文全部选进前 8 时，重排池里的窗内块被回捞补位，
    窗外块只保留剩余名额（评审 C5 行为测试——划分真正起作用的地方）。"""
    import app.agents.nodes as nm

    # 划分逻辑作用在**重排后**的前 8：显式 on 让重排桩生效——不依赖 rerank_mode 默认档，
    # 也不依赖环境 .env 里是否配了 RERANK_THINKING_MODEL
    monkeypatch.setattr(nm.indexing.settings, "rerank_mode", "on")
    monkeypatch.setattr(nm.indexing, "rerank_available", lambda: True)
    # 模拟 cross-encoder 只看文本 → 把 2017 旧文全部排进前 8（窗内块全军覆没）
    monkeypatch.setattr(nm.indexing, "rerank_hits",
                        lambda q, hits, top_k=8, **k:
                        [h for h in hits if h.get("paper_id") == "p17"][:top_k])
    raw = ([{**h, "aspect": "a", "rrf": 0.9 - i * 0.01, "year": 2017, "in_window": False}
            for i, h in enumerate(_hits(8, "p17"))]
           + [{**h, "aspect": "b", "rrf": 0.4 - i * 0.01, "year": 2023, "in_window": True}
              for i, h in enumerate(_hits(2, "pn"))])
    st = {"question": "2020 年及以后的注意力方法",
          "plan": {"mode": "single", "steps": [],
                   "time_window": {"expr": "2020 年及以后", "mode": "since",
                                   "y_from": 2020, "y_to": None}},
          "raw_hits": raw, "branch_stats": [{"channels": ["bm25"], "bm25": 10, "dense": 0}]}
    out = fuse_node(st)
    ev = out["evidence"]
    assert len(ev) == 8, "回捞补位占掉窗外名额（总量不变）"
    flags = [h.get("in_window") for h in ev]
    assert flags[:2] == [True, True], "窗内块（含回捞的 2 块）排在最前"
    assert False not in flags[:2] and flags[2:] == [False] * 6, "窗外块后置且数量被回捞压缩"
    assert "窗内回捞" in out["trace"][0]["summary"], "trace 摘要如实记录回捞"


def test_fuse_floor_fills_after_partition(tw_papers, monkeypatch):
    """每面保底补位在划分之后执行；修复五轮窗内优先归一：未知年份保底块仍在包内
    且排在窗外块之前（窗外不得先于窗内/未知）。"""
    import app.agents.nodes as nm

    monkeypatch.setattr(nm.indexing.settings, "rerank_mode", "on")   # 同上：显式让重排桩生效
    monkeypatch.setattr(nm.indexing, "rerank_available", lambda: True)
    monkeypatch.setattr(nm.indexing, "rerank_hits",
                        lambda q, hits, top_k=8, **k:
                        [h for h in hits if h.get("paper_id") == "p17"][:top_k])
    raw = ([{**h, "aspect": "a", "rrf": 0.9 - i * 0.01, "year": 2017, "in_window": False}
            for i, h in enumerate(_hits(8, "p17"))]
           + [{**h, "aspect": "b", "rrf": 0.2, "year": None, "in_window": None}
              for h in _hits(1, "pn")])
    st = {"question": "2020 年及以后的注意力方法",
          "plan": {"mode": "single", "steps": [],
                   "time_window": {"expr": "2020 年及以后", "mode": "since",
                                   "y_from": 2020, "y_to": None}},
          "raw_hits": raw, "branch_stats": [{"channels": ["bm25"], "bm25": 9, "dense": 0}]}
    out = fuse_node(st)
    ev = out["evidence"]
    assert len(ev) == 8
    assert ev[0]["chunk_id"] == "pn_c0", "未知年份的面 b 保底块仍在包内且排在窗外块之前"
    assert all(h.get("in_window") is False for h in ev[1:]), "窗外块不得排在未知年份块之前"
    assert "每面保底补位" in out["trace"][0]["summary"]


def test_retrieve_bm25_degraded_and_reference_hits_tagged(tw_papers, monkeypatch):
    """BM25 降级路径与引用伪命中同样打年份标（评审 C5：三层防线第①层覆盖所有分支）。"""
    import app.agents.nodes as nm

    def _boom(*a, **k):
        raise RuntimeError("hybrid down")

    monkeypatch.setattr(nm.indexing, "hybrid_search", _boom)
    monkeypatch.setattr(nm.indexing, "fts_search",
                        lambda pids, q, top_k=10: _hits(2, pids[0]))
    with db.tx() as conn:
        conn.execute('INSERT OR REPLACE INTO "references" (id,paper_id,idx,raw,title,arxiv_id) '
                     "VALUES ('tw_r1','p17',1,'…','A 2019 Reference Work','')")
    out = retrieve_task_node({"step": {"paper_id": "p17", "query": "references",
                                       "aspect": "a", "step_id": "s1-1"},
                              "retries": 0,
                              "question": "参考文献 [1] 里有哪些 2020 年及以后的工作",
                              "time_window": {"expr": "2020 年及以后", "mode": "since",
                                              "y_from": 2020, "y_to": None}})
    hits = out["raw_hits"]
    assert any(h.get("kind") == "reference" for h in hits), "引用意图产生伪命中"
    ref_hit = next(h for h in hits if h.get("kind") == "reference")
    assert ref_hit["year"] == 2017 and ref_hit["in_window"] is False, "伪命中同样打论文级年份标"
    assert all("year" in h and "in_window" in h for h in hits), "降级路径的正文命中也打标"
    assert "retrieval_degraded:bm25_only" in out["guardrails"]
    assert "time_window_demoted" in out["guardrails"]


# ---------------- 评审 C5：fan_out 载荷 / _push_success 键 / note 注入门控 ----------------

def test_fan_out_payload_carries_time_window():
    """fan_out 的 Send 载荷必须带 plan.time_window（评审 C5：防计划键改动静默丢窗）。"""
    from langgraph.types import Send

    from app.agents.nodes import fan_out
    window = {"expr": "2020 年及以后", "mode": "since", "y_from": 2020, "y_to": None}
    st = {"plan": {"mode": "single", "time_window": window,
                   "steps": [{"paper_id": "p17", "query": "q", "aspect": "a"},
                             {"paper_id": "pn", "query": "q", "aspect": "b"}]},
          "retries": 0, "question": "2020 年及以后的方法"}
    sends = fan_out(st)
    assert isinstance(sends, list) and all(isinstance(s, Send) for s in sends)
    assert all(s.arg.get("time_window") == window for s in sends), "每路分支载荷都带时间窗"
    assert fan_out({"plan": {"steps": []}}) == "executor_fuse", "空计划直达 fuse"


def test_push_success_time_window_keys(tw_papers):
    """_push_success：final 带窗 → final 事件含 time_window/time_check 键；
    无窗 → 键缺省（旧会话消费方零影响）。"""
    import time as _time
    from types import SimpleNamespace

    from app.agents.runner import _push_success
    events: list[tuple] = []
    q = SimpleNamespace(put=lambda kv: events.append(kv),
                        record_only=lambda kv: events.append(kv))
    final = {"answer": "x", "claims": [], "mode": "generative", "evidence": [],
             "branch_stats": [], "trace": [], "guardrails": [],
             "time_window": {"mode": "since", "y_from": 2020, "papers": {"outside": ["p17"]}},
             "time_check": {"outside": ["E1"], "undated": []}}
    _push_success(q, final, "q", _time.time(), "t1", "c1")
    fin = dict(events)["final"]
    assert fin["time_window"]["mode"] == "since"
    assert fin["time_check"] == {"outside": ["E1"], "undated": []}
    events.clear()
    _push_success(q, {"answer": "x", "claims": [], "mode": "generative", "evidence": [],
                      "branch_stats": [], "trace": [], "guardrails": []},
                  "q", _time.time(), "t1", "c1")
    fin2 = dict(events)["final"]
    assert "time_window" not in fin2 and "time_check" not in fin2, "无窗不产出时序键"


def test_time_window_note_only_with_window():
    """time_window_note：仅在有窗时注入 <time_window_note> 块（评审 C5）。"""
    from app.rag.answering import build_qa_messages, time_window_note
    assert time_window_note(None) == ""
    msgs = build_qa_messages("注意力机制", hits=[], doc_mode="paper",
                             time_note="", time_window=None)
    assert all("<time_window_note>" not in m["content"] for m in msgs), "无窗不注入"
    msgs2 = build_qa_messages("2020 年及以后的注意力方法", hits=[], doc_mode="paper",
                              time_note=time_window_note({"label": "2020→"}),
                              time_window={"mode": "since", "y_from": 2020})
    assert any("<time_window_note>" in m["content"] for m in msgs2), "有窗注入说明块"


def test_e_papers_only_cited():
    """runner 的 e_papers 取自被引用的 E#（claims[].support[].eid）——未引用证据不入清单。"""
    from app.agents.runner import _e_papers_of_final
    final = {"anchors": {"E1": {"paper_id": "p1", "year": 2017},
                         "E2": {"paper_id": "p2", "year": 2023},
                         "E3": {"paper_id": "p3", "year": 2020}},
             "claims": [{"support": [{"eid": "E2"}, {"eid": "E1"}]},
                        {"support": [{"eid": "E2"}, {"eid": "E9"}]}]}   # E2 重复去重；E9 无锚点跳过
    assert _e_papers_of_final(final) == [{"paper_id": "p2", "year": 2023},
                                          {"paper_id": "p1", "year": 2017}]


def test_planner_time_window_disable_switch(tw_papers, monkeypatch):
    """SCHOLAR_DISABLE_TIME_WINDOW=1：计划不解析时间窗（评测基线开关，评审 C5）。"""
    q = {"question": "2019 年及以后发表的论文里哪些用了自注意力",
         "paper_ids": tw_papers, "doc_mode": "paper",
         "intent": {"type": "qa_single", "aspects": [], "language": "zh"}}
    monkeypatch.setenv("SCHOLAR_DISABLE_TIME_WINDOW", "1")
    st = planner_node(dict(q))
    assert "time_window" not in st["plan"], "开关关闭 → 不写 time_window"
    monkeypatch.delenv("SCHOLAR_DISABLE_TIME_WINDOW")
    st2 = planner_node(dict(q))
    assert st2["plan"]["time_window"]["y_from"] == 2019, "未关闭 → 正常解析"


# ---------------- planner：解析写入 / general 不触发 ----------------

def test_planner_writes_time_window(tw_papers):
    st = planner_node({"question": "2019 年及以后发表的论文里哪些用了自注意力",
                       "paper_ids": tw_papers, "doc_mode": "paper",
                       "intent": {"type": "qa_single", "aspects": [], "language": "zh"}})
    tw = st["plan"].get("time_window")
    assert tw and tw["mode"] == "since" and tw["y_from"] == 2019
    assert "时间窗 2019→" in st["trace"][0]["summary"], "规划卡片摘要带时间窗"


def test_planner_general_mode_no_window(tw_papers):
    """普通文档模式不解析时间窗（普通文档年份全是入库年，解析必然误导）。"""
    st = planner_node({"question": "2019 年及以后的章节讲了什么",
                       "paper_ids": tw_papers, "doc_mode": "general",
                       "intent": {"type": "qa_single", "aspects": [], "language": "zh"}})
    assert "time_window" not in st["plan"], "general 模式不写 time_window"


def test_planner_bare_year_no_window(tw_papers):
    st = planner_node({"question": "BERT 是 2018 年提出的吗",
                       "paper_ids": tw_papers, "doc_mode": "paper",
                       "intent": {"type": "qa_single", "aspects": [], "language": "zh"}})
    assert "time_window" not in st["plan"], "裸年份不触发（金标反例语义）"


# ---------------- 第③层：证据标签 + 锚点字段 + 引用后验 ----------------

def test_format_context_year_labels_only_with_window():
    hits = [{"chunk_id": "c1", "paper_id": "p17", "page": 0, "section_path": "s",
             "text": "x", "year": 2017, "in_window": False}]
    plain, _ = format_context(hits)
    assert "2017年发表" not in plain, "无窗调用标签与旧版逐字节一致"
    with_w, _ = format_context(hits, time_window={"mode": "since", "y_from": 2020})
    assert "2017年发表" in with_w
    assert "（发表年份超出所问时间窗）" in with_w
    hits_ok = [{**hits[0], "in_window": True}]
    in_w, _ = format_context(hits_ok, time_window={"mode": "since", "y_from": 2017})
    assert "2017年发表" in in_w and "超出所问时间窗" not in in_w


def test_build_anchors_time_fields():
    hits = [{"chunk_id": "c1", "paper_id": "p17", "page": 0, "section_path": "s",
             "text": "x", "bbox": [], "block_ids": [], "year": 2017, "in_window": False,
             "freshness": {"year": 2017, "version": "v2", "superseded_by": "",
                           "cited_by_newer": 6}}]
    a = build_anchors({1: hits[0]})["E1"]
    assert a["year"] == 2017 and a["in_window"] is False
    assert a["version"] == "v2" and a["cited_by_newer"] == 6
    assert "superseded_by" in a
    # 无窗/旧数据：字段缺省即不出现（旧会话回放零影响）
    plain = [{"chunk_id": "c1", "paper_id": "p17", "page": 0, "section_path": "s",
              "text": "x", "bbox": [], "block_ids": []}]
    a2 = build_anchors({1: plain[0]})["E1"]
    assert "year" not in a2 and "in_window" not in a2 and "cited_by_newer" not in a2


def test_build_anchors_source_label():
    """V7 证据卡来源标签：图注 / 模型读数 / 表格 / 公式 / 正文；含读数段才带 has_readout。"""
    def hit(kind="", text="x"):
        return {"chunk_id": "c1", "paper_id": "p1", "page": 0, "section_path": "s", "bbox": [],
                "block_ids": [], "kind": kind, "text": text}
    marks = {1: hit("figure", "Figure 2: Training curve."),
             2: hit("figure", "Figure 3: Loss. 图说明（模型生成）：loss reaches 0.31 at step 5k."),
             3: hit("table", "| a | b |"), 4: hit("formula", "E = mc^2"), 5: hit("", "plain text")}
    a = build_anchors(marks)
    assert [a[k]["source_label"] for k in ("E1", "E2", "E3", "E4", "E5")] == [
        "caption", "vlm_readout", "table", "formula", "text"]
    assert a["E2"]["has_readout"] is True and "has_readout" not in a["E1"]


def _run_responder(monkeypatch, evidence, plan, answer):
    from app.llm import client as llm_client
    claims_json = ('{"claims":[{"text":"stub claim","evidence_ids":[1],'
                   '"quote":"chunk 0 attention content"}]}')
    monkeypatch.setattr(llm_client, "available", lambda force=False: True)
    monkeypatch.setattr(llm_client, "stream_chat", lambda msgs, **kw: iter([answer]))
    monkeypatch.setattr(llm_client, "chat", lambda msgs, **kw: {"text": claims_json, "model": "stub"})
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    state = {"question": "2020 年及以后的注意力方法有哪些",
             "intent": {"type": "qa_single", "language": "zh"},
             "agent": "reader", "doc_mode": "paper", "paper_ids": ["p17"],
             "plan": plan, "evidence": evidence, "retries": 0,
             "use_memory": False}
    return responder_node(state)


def test_responder_time_check_and_guardrail(tw_papers, monkeypatch):
    """引用窗外证据 → final.time_check.outside + time_window_mismatch guardrail。"""
    plan = {"mode": "single", "steps": [],
            "time_window": {"expr": "2020 年及以后", "mode": "since",
                            "y_from": 2020, "y_to": None, "label": "2020→"}}
    ev = [{**h, "year": 2017, "in_window": False} for h in _hits(2, "p17")]
    out = _run_responder(monkeypatch, ev, plan,
                         "有如下方法 [E1]，另有内容 [E2]。")
    assert out["time_check"]["outside"] == ["E1", "E2"]
    assert any(g.startswith("time_window_mismatch:E1,E2") for g in out["guardrails"])
    tw = out["time_window"]
    assert tw["mode"] == "since" and tw["papers"]["outside"] == ["p17"]
    assert out["anchors"]["E1"]["in_window"] is False, "锚点带窗外标记"
    assert out["anchors"]["E1"]["cited_by_newer"] == 0


def test_responder_undated_and_no_window_clean(tw_papers, monkeypatch):
    """未知年份引用 → time_check.undated；无窗问题不产出 time_window/time_check。"""
    plan = {"mode": "single", "steps": [],
            "time_window": {"expr": "2019 年及以后", "mode": "since",
                            "y_from": 2019, "y_to": None, "label": "2019→"}}
    ev = [{**h, "year": None, "in_window": None} for h in _hits(1, "pn")]
    out = _run_responder(monkeypatch, ev, plan, "内容如下 [E1]。")
    assert out["time_check"] == {"outside": [], "undated": ["E1"]}
    assert out["time_window"]["papers"]["undated"] == ["pn"]
    assert not any(g.startswith("time_window_mismatch") for g in out["guardrails"])

    # 无窗：同证据（无 year 键）→ final 无时序字段
    ev_plain = _hits(1, "p17")
    out2 = _run_responder(monkeypatch, ev_plain, {"mode": "single", "steps": []},
                          "内容如下 [E1]。")
    assert "time_window" not in out2 and "time_check" not in out2
    assert "year" not in out2["anchors"]["E1"]


def test_recover_preserves_time_window(monkeypatch):
    """恢复重检索：重建的 plan 保留 time_window（重规划不丢窗）。"""
    from app.agents.nodes import recover_node
    st = {"pending_failure": {"kind": "insufficient_evidence", "missing": ["面A"],
                              "node": "verifier"},
          "recover_count": 0, "re_retrieve_count": 0, "retries": 0,
          "plan": {"mode": "single", "steps": [{"paper_id": "p17", "query": "q", "aspect": "面A"}],
                   "time_window": {"expr": "2020 年及以后", "mode": "since",
                                   "y_from": 2020, "y_to": None}},
          "paper_ids": ["p17"], "question": "2020 年及以后的注意力方法",
          "doc_mode": "paper", "intent": {"type": "qa_single"}}
    upd = recover_node(st)
    assert upd["plan"].get("time_window", {}).get("y_from") == 2020, "时间窗随重检索保留"
