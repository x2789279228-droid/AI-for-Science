"""证据时效跨会话衔接（时序生态第 5 步）：extract e_papers 落 meta + 简报
evidence_freshness 画像 + 旧事件 trace 回查。全离线（规则路），只测事实陈述不测判定。"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_mf_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_PROVIDER"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"

from app import trace_store
from app.memory import briefing, store
from app.memory.extract import extract_turn

U = "u_fresh"
CONV = "mf1"


@pytest.fixture(scope="module", autouse=True)
def _seed():
    from app import db
    db.init_db()
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,arxiv_id,"
                  "created_at,meta_json) VALUES"
                  # arXiv 基 id 须与其他测试模块错开（如 test_graph_temporal 的
                  # 1706.99999）——_citation_graph 的版本族 canonical 合并按「最新
                  # created_at 胜出」，同基 id 会让本模块的论文被并族重映射（评审 C3）
                  "('fpA','Fresh Core Paper','','hA','1712.00003',1700000000,'{}'),"
                  "('fpB','Fresh Successor','','hB','1810.00001',1700000000,'{}')")
    yield
    # teardown（复检低12）：清掉本模块种子的全部行——含 D3 复检新增的 fpU 论文、
    # u_d3/u_memo/u_q 用户的事件与 d3* 会话的 trace，不往共享测试库留数据。
    with db.tx() as c:
        c.execute("DELETE FROM papers WHERE id IN ('fpA','fpB','fpU')")
        c.execute('DELETE FROM "references" WHERE paper_id IN (\'fpA\',\'fpB\',\'fpU\')')
        c.execute("DELETE FROM memory_events WHERE user_id IN (?, 'u_d3', 'u_memo', 'u_q')", (U,))
        c.execute("DELETE FROM trace_events WHERE conversation_id LIKE ? OR conversation_id LIKE 'd3%'",
                  (f"{CONV}%",))


def test_extract_turn_writes_e_papers_meta():
    out = extract_turn("我假设低秩适配够用", "实验表明低秩适配效果稳定 [E1]。",
                       conversation_id=CONV, turn=1, thread_id=f"{CONV}:1", user_id=U,
                       e_refs=["E1"],
                       e_papers=[{"paper_id": "fpA", "year": 2017},
                                 {"paper_id": "fpB", "year": 2018}])
    assert out["created"], "规则路必须产出事件"
    for ev in out["created"]:
        meta = ev["meta"]
        assert meta.get("e_refs") == ["E1"]
        assert meta.get("e_papers"), "被引用论文清单必须落 meta（简报时效数据源）"
        assert meta["e_papers"][0]["paper_id"] == "fpA"


def test_brief_evidence_freshness_fact_only():
    """简报时效行：年份范围 + 更晚引用 + 有新版清单；只陈述事实不推进判定。"""
    hyp = store.add_event("hypothesis", "我假设时序检索可以提升日期类问题的回答质量",
                          user_id=U, conversation_id=CONV, turn=1,
                          thread_id=f"{CONV}:1", source="rule",
                          meta={"e_papers": [{"paper_id": "fpA", "year": 2017}]})
    # 库内边：fpB(2018) 引用 fpA(2017) → fpA.cited_by_newer=1
    from app import db
    with db.tx() as c:
        c.execute('INSERT OR REPLACE INTO "references"(id,paper_id,idx,raw,title,'
                  'arxiv_id,doi,title_norm) VALUES'
                  "('fr1','fpB',1,'Fresh Core Paper','Fresh Core Paper','','',"
                  "'fresh core paper')")
    brief = briefing.build_brief(user_id=U, use_judge=False)
    item = next(i for i in brief["items"] if i["hypothesis"]["id"] == hyp["id"])
    fr = item.get("evidence_freshness")
    assert fr, "有 e_papers 的假设必须带时效画像"
    assert fr["n_papers"] == 1
    assert fr["years"] == [2017, 2017]
    assert any(x["cited_by_newer"] >= 1 for x in fr["newer_cited"]), \
        "fpB(2018) 引用 fpA → 更晚引用计数 ≥1"
    # 只陈述事实：verdict 不因时效改变（无判定边 → unverified）
    assert item["verdict"] == "unverified" and item["verdict_source"] == ""


def test_brief_old_event_trace_lookup():
    """旧事件无 e_papers → 经 trace_store 回查 final：
    有 claims 时只取**被引用** E#（复检中7，方案 D3 严格口径）；
    claims 为空（抽取式/老会话）→ 无被引用证据 → 不产出时效字段（不回退全锚点）。"""
    hyp = store.add_event("hypothesis", "我假设回查链路可以覆盖旧会话事件",
                          user_id=U, conversation_id=CONV, turn=2,
                          thread_id=f"{CONV}:2", source="rule")   # 无 meta.e_papers
    trace_store.append_trace(
        f"{CONV}:2", CONV, 2, "回查问题", "done",
        [("final", {"anchors": {"E1": {**_anchor("fpA", 2017), "paper_id": "fpA",
                                       "year": 2017},
                                "E2": {**_anchor("fpB", 2018), "paper_id": "fpB",
                                       "year": 2018}},
                    "answer": "x", "claims": [], "mode": "generative"})])
    brief = briefing.build_brief(user_id=U, use_judge=False)
    item = next(i for i in brief["items"] if i["hypothesis"]["id"] == hyp["id"])
    assert "evidence_freshness" not in item, "claims 为空 → 无被引用证据 → 不产出时效字段"

    # 同事件补一条带 claims 的 trace（新 thread）：只取被引用的 E2 → 只有 fpB
    hyp2 = store.add_event("hypothesis", "我假设回查只取被引用的证据",
                           user_id=U, conversation_id=CONV, turn=3,
                           thread_id=f"{CONV}:3", source="rule")
    trace_store.append_trace(
        f"{CONV}:3", CONV, 3, "回查问题", "done",
        [("final", {"anchors": {"E1": {**_anchor("fpA", 2017), "paper_id": "fpA",
                                       "year": 2017},
                                "E2": {**_anchor("fpB", 2018), "paper_id": "fpB",
                                       "year": 2018}},
                    "answer": "x",
                    "claims": [{"support": [{"eid": "E2"}]}],
                    "mode": "generative"})])
    brief2 = briefing.build_brief(user_id=U, use_judge=False)
    item2 = next(i for i in brief2["items"] if i["hypothesis"]["id"] == hyp2["id"])
    fr = item2.get("evidence_freshness")
    assert fr and fr["years"] == [2018, 2018], "claims 只引用 E2 → 年份画像只来自 fpB"
    assert fr["n_papers"] == 1 and not fr.get("n_papers_undated")


def test_brief_no_papers_field_absent():
    """无 e_papers 且 trace 查不到 → 字段缺省（前端行自动隐藏，不冒充）。"""
    hyp = store.add_event("hypothesis", "我假设无证据的假设不带时效行",
                          user_id=U, conversation_id="mf_none", turn=1,
                          thread_id="mf_none_missing:1", source="rule")
    brief = briefing.build_brief(user_id=U, use_judge=False)
    item = next(i for i in brief["items"] if i["hypothesis"]["id"] == hyp["id"])
    assert "evidence_freshness" not in item


# ---------------- 评审 D3：回查只取被引用 E# / thread 记忆化 / 查询批处理 ----------------

def _anchor(pid: str, year: int | None) -> dict:
    return {"paper_id": pid, "year": year, "page": 1, "section_path": "s",
            "paper_label": "", "bbox": [], "chunk_id": "", "block_ids": []}


def test_trace_lookup_cited_only():
    """评审 D3 验收 3：trace 中只有 E2 被引用时，回查结果只含 E2 的论文。"""
    from app.agents.runner import _e_papers_of_final
    final = {"anchors": {"E1": {"paper_id": "fpA", "year": 2017},
                         "E2": {"paper_id": "fpB", "year": 2018}},
             "claims": [{"support": [{"eid": "E2"}]},
                        {"support": [{"eid": "E1"}, {"eid": "E2"}]}]}
    # runner 同口径：claims 里 E1、E2 都被引用 → 两篇都入清单（对照基准）
    assert {p["paper_id"] for p in _e_papers_of_final(final)} == {"fpA", "fpB"}

    final2 = {"anchors": {"E1": {"paper_id": "fpA", "year": 2017},
                          "E2": {"paper_id": "fpB", "year": 2018}},
              "claims": [{"support": [{"eid": "E2"}]}]}
    hyp = store.add_event("hypothesis", "我假设回查只统计被引用的证据",
                          user_id="u_d3", conversation_id="d3", turn=1,
                          thread_id="d3:1", source="rule")
    trace_store.append_trace(
        "d3:1", "d3", 1, "问题", "done",
        [("final", {"anchors": {k: {**_anchor(a["paper_id"], a["year"]), "paper_id": a["paper_id"],
                                    "year": a["year"]}
                                for k, a in final2["anchors"].items()},
                    "answer": "x", "claims": final2["claims"], "mode": "generative"})])
    papers = briefing._hypothesis_papers(hyp, {})
    assert [p["paper_id"] for p in papers] == ["fpB"], "只取被引用的 E2 → 只有 fpB"


def test_trace_lookup_memoized_per_thread():
    """评审 D3：同一 thread_id 在一次构建内只查一次 trace。"""
    calls = {"n": 0}
    real_get = trace_store.get_trace

    def counting(tid):
        calls["n"] += 1
        return real_get(tid)

    u = "u_memo"
    for i in range(2):   # 同一会话两个假设（turn 1/2），thread_id 相同
        store.add_event("hypothesis", f"我假设记忆化第{i}条",
                        user_id=u, conversation_id="d3m", turn=i + 1,
                        thread_id="d3m:1", source="rule")
    import app.memory.briefing as bf
    orig = bf._hypothesis_papers

    def memo_wrapped(hyp, memo=None):
        return orig(hyp, memo if memo is not None else {})

    # 直接驱动 build 内部路径：两个假设共享 thread_id → memo 命中 1 次
    bf_trace = {"n": 0}
    def counting2(tid):
        bf_trace["n"] += 1
        return real_get(tid)
    monkey_trace = counting2
    from unittest import mock
    with mock.patch.object(trace_store, "get_trace", monkey_trace):
        hyps = [h for h in store.list_events(kind="hypothesis", limit=100) if h["user_id"] == u]
        memo: dict[str, list[dict]] = {}
        papers = [bf._hypothesis_papers(h, memo) for h in hyps]
    assert bf_trace["n"] == 1, "同 thread_id 只回查一次"
    assert papers[0] == papers[1]


def test_freshness_query_count_batched(monkeypatch):
    """评审 D3 验收 1：假设数 1 与 20 时，时效相关 db.query 次数相同且 ≤ 6
    （引用图谱缓存预热属冷启动成本，先完成再计数）。"""
    briefing._evidence_freshness_map(["fpA", "fpB"])   # 预热（库内边缓存按数据版本）
    import app.db as app_db
    real_query = app_db.query
    counter = {"n": 0}

    def counting(sql, *a, **k):
        if "FROM papers" in sql or '"references"' in sql:
            counter["n"] += 1
        return real_query(sql, *a, **k)

    monkeypatch.setattr(app_db, "query", counting)
    monkeypatch.setattr(briefing, "db_query", counting)

    h1 = store.add_event("hypothesis", "我假设批处理查询一",
                         user_id="u_q", conversation_id="d3q", turn=1,
                         thread_id="d3q:1", source="rule",
                         meta={"e_papers": [{"paper_id": "fpA", "year": 2017}]})
    briefing.build_brief(user_id="u_q", use_judge=False)
    n1 = counter["n"]
    counter["n"] = 0
    for i in range(20):
        store.add_event("hypothesis", f"我假设批处理查询二十之{i}",
                        user_id="u_q", conversation_id="d3q", turn=i + 2,
                        thread_id=f"d3q:{i + 2}", source="rule",
                        meta={"e_papers": [{"paper_id": "fpA", "year": 2017}]})
    brief20 = briefing.build_brief(user_id="u_q", use_judge=False)
    n20 = counter["n"]
    assert n1 == n20, f"查询次数与假设数无关（{n1} vs {n20}）"
    assert n20 <= 6, f"时效查询次数 ≤ 6（实测 {n20}）"
    item = next(i for i in brief20["items"] if i["hypothesis"]["id"] == h1["id"])
    assert item["evidence_freshness"]["n_papers"] == 1


# ---------------- 评审 D4：n_papers 口径（只计有年份）+ n_papers_undated ----------------

def test_freshness_dated_and_undated_counts():
    """评审 D4：n_papers 只统计有年份论文；无年份单列 n_papers_undated。"""
    from app import db
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,arxiv_id,"
                  "created_at,meta_json) VALUES"
                  "('fpU','Undated For Brief','','hU','',1700000000,'{}')")
    fresh_map = briefing._evidence_freshness_map(["fpA", "fpU"])
    titles = briefing._paper_titles(["fpA", "fpU"])
    fr = briefing._evidence_freshness(
        [{"paper_id": "fpA", "year": 2017}, {"paper_id": "fpU", "year": None}],
        fresh_map, titles)
    assert fr and fr["n_papers"] == 1, "只统计有年份的论文"
    assert fr["n_papers_undated"] == 1
    assert fr["years"] == [2017, 2017]
