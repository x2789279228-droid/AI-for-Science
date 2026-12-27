"""实体图查询层（rag/kg/store.py）：实体验证 / 提及块 / 邻接查询 / 账本统计。

直接播派生表（kg_entities / kg_mentions / kg_edges / graph_adj / kg_papers / kg_communities）
覆盖每个查询函数的排序、过滤、空输入与边界；另用 fixtures_kg 真语料跑一次 build_all
验证查询结果确实是库内真实实体与块（接地）。隔离库走 tmp_path，不触真实数据目录。
"""
from __future__ import annotations

import json
import threading

import pytest

from app import db
from app.rag.kg import store
from tests import fixtures_kg as fx


@pytest.fixture()
def kg_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "kg_store.db"))
    import app.db._runtime as rt
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


def _entity(c: object, eid: str, name: str, etype: str = "model", *,
            aliases: list[str] | None = None, source: str = "seed",
            paper_count: int = 1, mention_count: int = 1, degree: float = 0.0,
            community: int = -1) -> None:
    c.execute(
        "INSERT OR REPLACE INTO kg_entities(id,name,type,aliases_json,description,source,"
        "paper_count,mention_count,degree,community) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (eid, name, etype, json.dumps(aliases or []), "", source, paper_count,
         mention_count, degree, community))


# 场景：播入实体与跨论文提及后查 all_entities/entities_in_papers；预期：aliases 解析、类型过滤生效、按论文去重返回实体集合、空/未知入参安全。
def test_all_entities_and_entities_in_papers(kg_db):
    with db.tx() as c:
        _entity(c, "e1", "BERT", "model", aliases=["BERT-base", "bert"], source="seed")
        _entity(c, "e2", "GLUE", "dataset", source="rule")
        _entity(c, "e3", "RoBERTa", "model", source="llm")
        c.executemany("INSERT INTO kg_mentions(entity_id,chunk_id,paper_id,page,n) "
                      "VALUES(?,?,?,?,?)",
                      [("e1", "c1", "p1", 0, 2), ("e2", "c1", "p1", 0, 1),
                       ("e1", "c2", "p2", 1, 1), ("e3", "c3", "p3", 0, 1)])
    ents = store.all_entities()
    assert {e["id"] for e in ents} == {"e1", "e2", "e3"}
    bert = next(e for e in ents if e["id"] == "e1")
    assert bert["aliases"] == ["BERT-base", "bert"] and "aliases_json" not in bert
    assert set(bert) == {"id", "name", "type", "aliases", "description", "source",
                         "paper_count", "mention_count", "degree", "community"}
    only_models = store.all_entities({"model"})
    assert {e["id"] for e in only_models} == {"e1", "e3"}
    assert store.all_entities(set()) == store.all_entities(), "空集合 = 不过滤"

    assert store.entities_in_papers([]) == set()
    assert store.entities_in_papers(["p1"]) == {"e1", "e2"}
    assert store.entities_in_papers(["p1", "p2"]) == {"e1", "e2"}, "跨论文去重"
    assert store.entities_in_papers(["p3"]) == {"e3"}
    assert store.entities_in_papers(["nope"]) == set()


# 场景：构造出边/入边/悬空实体边后查 neighbors；预期：按边权降序、标注 out/in 方向与证据、跳过不存在实体、limit 截断且未知实体返回空。
def test_neighbors_orders_by_weight_directions_and_skips_dangling(kg_db):
    with db.tx() as c:
        _entity(c, "e_center", "Center", paper_count=2, mention_count=5)
        _entity(c, "e_out", "OutEntity", "dataset", mention_count=2)
        _entity(c, "e_in", "InEntity", "method", mention_count=1)
        c.executemany(
            "INSERT INTO kg_edges(src,dst,relation,weight,evidence_json,source) "
            "VALUES(?,?,?,?,?,?)",
            [("e_center", "e_out", "cooccur", 5.0, '[{"chunk_id":"c1"}]', "rule"),
             ("e_in", "e_center", "uses", 2.0, '[{"chunk_id":"c2"}]', "rule"),
             ("e_center", "e_ghost", "cooccur", 9.0, "[]", "rule")])
    rows = store.neighbors("e_center")
    assert [r["id"] for r in rows] == ["e_out", "e_in"], "边权降序；悬空实体跳过"
    out, inn = rows
    assert out["direction"] == "out" and out["relation"] == "cooccur"
    assert out["weight"] == 5.0 and out["evidence"] == [{"chunk_id": "c1"}]
    assert out["name"] == "OutEntity" and out["type"] == "dataset"
    assert out["paper_count"] == 1 and out["mention_count"] == 2
    assert inn["direction"] == "in" and inn["relation"] == "uses"
    assert inn["weight"] == 2.0 and inn["evidence"] == [{"chunk_id": "c2"}]
    assert store.neighbors("e_center", limit=1) == [out], "limit 截断到前 N 条有效邻接"
    assert store.neighbors("e_unknown") == []


# 场景：构造多块多实体提及后查 mention_chunks；预期：返回完整 chunk 列、按命中实体数与次数排序、支持 paper/limit 过滤且空入参安全。
def test_mention_chunks_orders_filters_and_returns_real_chunk_columns(kg_db):
    with db.tx() as c:
        c.executemany(
            "INSERT INTO chunks(id,paper_id,seq,text,page,section_path,kind) "
            "VALUES(?,?,?,?,?,?,?)",
            [("c1", "p1", 0, "alpha", 2, "1 Intro", "detail"),
             ("c2", "p1", 1, "beta", 1, "2 Method", "detail"),
             ("c3", "p2", 2, "gamma", 5, "1 Intro", "detail"),
             ("c4", "p2", 3, "delta", 1, "1 Intro", "detail")])
        c.executemany(
            "INSERT INTO kg_mentions(entity_id,chunk_id,paper_id,page,n) VALUES(?,?,?,?,?)",
            [("e1", "c1", "p1", 2, 2), ("e2", "c1", "p1", 2, 1),
             ("e1", "c2", "p1", 1, 3), ("e2", "c2", "p1", 1, 1),
             ("e1", "c3", "p2", 5, 5)])
    assert store.mention_chunks([]) == []
    rows = store.mention_chunks(["e1", "e2"])
    assert [r["chunk_id"] for r in rows] == ["c2", "c1", "c3"]
    assert [(r["n"], r["n_ent"]) for r in rows] == [(4, 2), (3, 2), (5, 1)]
    assert set(rows[0]) == {"chunk_id", "paper_id", "text", "page", "bbox_json",
                            "section_path", "block_ids", "kind", "section_hier",
                            "pages_json", "has_formula", "figure_id", "n", "n_ent"}
    assert rows[0]["text"] == "beta" and rows[0]["paper_id"] == "p1"
    assert rows[0]["section_path"] == "2 Method"
    # 单实体：按出现次数降序（c3=5 → c2=3 → c1=2）
    one = store.mention_chunks(["e1"])
    assert [r["chunk_id"] for r in one] == ["c3", "c2", "c1"]
    # paper_ids 过滤
    scoped = store.mention_chunks(["e1"], paper_ids=["p1"])
    assert [r["chunk_id"] for r in scoped] == ["c2", "c1"]
    # limit
    assert [r["chunk_id"] for r in store.mention_chunks(["e1"], limit=1)] == ["c3"]
    # 没有提及的实体
    assert store.mention_chunks(["e_none"]) == []


# 场景：查多个 chunk（含无提及与跨 400 批量的 id）的 mention_rows_for_chunks；预期：按 chunk 分组实体、未提及块不出现、空入参返回空 dict。
def test_mention_rows_for_chunks_groups_and_skips_unmentioned(kg_db):
    with db.tx() as c:
        c.executemany(
            "INSERT INTO kg_mentions(entity_id,chunk_id,paper_id,page,n) VALUES(?,?,?,?,?)",
            [("e1", "c1", "p1", 0, 1), ("e2", "c1", "p1", 0, 1),
             ("e2", "c2", "p1", 1, 1), ("e3", "c9", "p2", 0, 1)])
    assert store.mention_rows_for_chunks([]) == {}
    out = store.mention_rows_for_chunks(["c1", "c2", "c_none"])
    assert {k: sorted(v) for k, v in out.items()} == {"c1": ["e1", "e2"], "c2": ["e2"]}
    assert "c_none" not in out
    # 跨批次（>400 个 id 分批查）也要正确合并
    ids = ["c1"] + [f"c_batch_{i}" for i in range(405)]
    assert sorted(store.mention_rows_for_chunks(ids)["c1"]) == ["e1", "e2"]


# 场景：构造 src/dst 双向 graph_adj 后查 paper_neighbors；预期：other 正确、按权降序、kinds 过滤只留指定关系（修复 SQL 优先级 bug）、limit 与空结果正确。
def test_paper_neighbors_filters_kinds_and_computes_other(kg_db):
    with db.tx() as c:
        c.executemany(
            "INSERT INTO graph_adj(src,dst,kind,weight,evidence_json) VALUES(?,?,?,?,?)",
            [("p1", "p2", "cites", 0.9, '{"ref_idx":1}'),
             ("p3", "p1", "shares_entities", 0.5, "{}"),
             ("p1", "p4", "same_community", 0.7, "{}"),
             ("p1", "p5", "cites", 0.2, "{}"),
             ("p6", "p1", "cocites", 0.99, '{"x":2}')])
    rows = store.paper_neighbors("p1")
    assert [(r["other"], r["kind"], r["weight"]) for r in rows] == [
        ("p6", "cocites", 0.99), ("p2", "cites", 0.9),
        ("p4", "same_community", 0.7), ("p3", "shares_entities", 0.5),
        ("p5", "cites", 0.2)]
    assert all("evidence_json" not in r for r in rows)
    assert rows[0]["evidence"] == {"x": 2} and rows[1]["evidence"] == {"ref_idx": 1}
    assert (rows[0]["src"], rows[0]["dst"]) == ("p6", "p1")
    assert (rows[1]["src"], rows[1]["dst"]) == ("p1", "p2")
    cites = store.paper_neighbors("p1", kinds=("cites",))
    assert [(r["other"], r["weight"]) for r in cites] == [("p2", 0.9), ("p5", 0.2)]
    assert [r["other"] for r in store.paper_neighbors("p1", kinds=("cites",), limit=1)] == ["p2"]
    assert store.paper_neighbors("p_unknown") == []


# 场景：播入实体/边/论文账本/社区/邻接后查 edges_among/paper_ledger/stats；预期：边过滤与降序、账本行读取、统计各项计数/分组/时间正确。
def test_edges_among_paper_ledger_and_stats(kg_db):
    with db.tx() as c:
        _entity(c, "a", "A", "model", source="seed", paper_count=2, mention_count=3, community=0)
        _entity(c, "b", "B", "dataset", source="rule", mention_count=1, community=0)
        _entity(c, "c", "C", "method", source="llm", mention_count=2, community=1)
        c.executemany(
            "INSERT INTO kg_edges(src,dst,relation,weight,evidence_json,source) "
            "VALUES(?,?,?,?,?,?)",
            [("a", "b", "cooccur", 2.0, '[{"chunk_id":"c1"}]', "rule"),
             ("a", "c", "uses", 1.0, '[{"chunk_id":"c2"}]', "llm"),
             ("c", "b", "evaluated_on", 5.0, "[]", "llm")])
        c.execute(
            "INSERT INTO kg_papers(paper_id,card_sig,n_entities,n_mentions,llm_status,"
            "llm_json,model,prompt_version,built_at) VALUES(?,?,?,?,?,?,?,?,?)",
            ("p1", "sig1", 2, 3, "done", "{}", "m", "pv", 1000.0))
        c.execute(
            "INSERT INTO kg_papers(paper_id,card_sig,n_entities,n_mentions,llm_status,"
            "llm_json,model,prompt_version,built_at) VALUES(?,?,?,?,?,?,?,?,?)",
            ("p2", "sig2", 1, 1, "off", "", "", "", 1100.0))
        c.execute(
            "INSERT INTO kg_communities(sig,community_id,member_json,label,member_count,"
            "paper_ids_json,year_span_json,summary,claims_json,anchors_json,guardrails_json,"
            "summary_status,model,prompt_version,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("s", 0, '["a","b"]', "A", 2, '["p1"]', "[2020,2021]", "sum", "[]", "{}", "[]",
             "done", "m", "pv", 1000.0))
        c.execute(
            "INSERT INTO graph_adj(src,dst,kind,weight,evidence_json) VALUES(?,?,?,?,?)",
            ("p1", "p2", "cites", 0.9, "{}"))
    assert store.edges_among(set()) == []
    assert store.edges_among({"a", "b"}) == [{
        "src": "a", "dst": "b", "relation": "cooccur", "weight": 2.0,
        "source": "rule", "evidence": [{"chunk_id": "c1"}]}]
    both = store.edges_among({"a", "b", "c"})
    assert [(r["src"], r["dst"], r["weight"]) for r in both] == [
        ("c", "b", 5.0), ("a", "b", 2.0), ("a", "c", 1.0)]
    assert len(store.edges_among({"a", "b", "c"}, limit=1)) == 1

    ledger = store.paper_ledger("p1")
    assert ledger is not None and ledger["card_sig"] == "sig1"
    assert ledger["llm_status"] == "done" and ledger["built_at"] == 1000.0
    assert store.paper_ledger("missing") is None

    st = store.stats()
    assert st["built"] is True
    assert (st["entities"], st["mentions"], st["edges"], st["papers"]) == (3, 6, 3, 2)
    assert st["by_source"] == {"seed": 1, "rule": 1, "llm": 1}
    assert st["by_type"] == {"model": 1, "dataset": 1, "method": 1}
    assert st["llm_status"] == {"done": 1, "off": 1}
    assert st["adjacency"] == {"cites": 1}
    assert st["communities"] == 1 and st["communities_summarized"] == 1
    assert st["built_at"] == 1100.0


# 场景：空库直接调用 stats；预期：built=False、各项计数为 0、分组为空、built_at 为 None。
def test_stats_empty_db_reports_not_built(kg_db):
    st = store.stats()
    assert st["built"] is False
    assert (st["entities"], st["mentions"], st["edges"], st["papers"]) == (0, 0, 0, 0)
    assert st["by_source"] == {} and st["by_type"] == {} and st["llm_status"] == {}
    assert st["communities"] == 0 and st["communities_summarized"] == 0
    assert st["built_at"] is None


# 场景：两次 persist 不同 BuiltGraph 并用查询函数读取；预期：整表重写只留新数据，实体/提及/邻接/账本查询反映最新内容。
def test_persist_replaces_all_tables_and_queries_use_it(kg_db):
    bg = store.BuiltGraph(
        entities={
            "e1": {"id": "e1", "name": "BERT", "type": "model", "aliases": ["bert"],
                   "description": "desc", "source": "seed", "paper_count": 1,
                   "mention_count": 2, "degree": 1.5, "community": 0},
        },
        mentions=[("e1", "c1", "p1", 0, 2)],
        edges=[("e1", "e1", "cooccur", 1.0, "[]", "rule")],
        papers={"p1": {"card_sig": "s1", "n_entities": 1, "n_mentions": 2,
                       "llm_status": "off", "llm_json": "", "model": "",
                       "prompt_version": ""}},
        adj=[("p1", "p2", "cites", 0.9, "{}")],
        stats={"entities": 1, "papers": 1})
    assert store.persist(bg, now=1234.0) == {"entities": 1, "papers": 1}
    assert store.all_entities()[0]["aliases"] == ["bert"]
    assert store.entities_in_papers(["p1"]) == {"e1"}
    assert store.neighbors("e1") == [{
        "id": "e1", "name": "BERT", "type": "model", "paper_count": 1,
        "mention_count": 2, "relation": "cooccur", "weight": 1.0,
        "direction": "out", "evidence": []}]
    assert store.mention_rows_for_chunks(["c1"]) == {"c1": ["e1"]}
    assert store.paper_neighbors("p1")[0]["other"] == "p2"
    assert store.paper_ledger("p1")["card_sig"] == "s1"

    # 整表重写：第二次 persist 只留新内容
    bg2 = store.BuiltGraph(
        entities={"e2": {"id": "e2", "name": "GLUE", "type": "dataset", "aliases": [],
                         "source": "rule", "paper_count": 1, "mention_count": 1,
                         "degree": 0.0}},
        mentions=[("e2", "c2", "p2", 0, 1)],
        edges=[], papers={}, adj=[], stats={"entities": 1})
    store.persist(bg2, now=1235.0)
    assert {e["id"] for e in store.all_entities()} == {"e2"}
    assert store.entities_in_papers(["p1"]) == set()
    assert store.paper_ledger("p1") is None
    assert store.paper_neighbors("p1") == []
    assert store.mention_rows_for_chunks(["c1"]) == {}


# 场景：用 fixtures_kg 语料跑 build_all 后调用各查询函数；预期：实体/提及块/关系邻接均来自库内真实论文与 chunk，且 stats 显示已建图。
def test_built_graph_queries_are_grounded_in_real_corpus(kg_db):
    fx.seed_corpus()
    from app.rag import kg
    st = kg.build_all(use_llm=False, now=1000.0)
    assert st["papers"] == 3 and st["entities"] > 0
    all_ids = {e["id"] for e in store.all_entities()}
    in_preln = store.entities_in_papers([fx.P_PRELN])
    assert in_preln and in_preln <= all_ids

    chunks = store.mention_chunks(sorted(in_preln), paper_ids=[fx.P_PRELN], limit=5)
    assert chunks and all(c["paper_id"] == fx.P_PRELN for c in chunks)
    real_chunk_ids = {r["id"] for r in db.query(
        "SELECT id FROM chunks WHERE paper_id=?", (fx.P_PRELN,))}
    assert {c["chunk_id"] for c in chunks} <= real_chunk_ids
    assert all(c["n"] >= 1 and c["n_ent"] >= 1 for c in chunks)

    rows = store.mention_rows_for_chunks([c["chunk_id"] for c in chunks])
    assert rows and set(rows) <= {c["chunk_id"] for c in chunks}
    assert all(set(v) <= all_ids for v in rows.values())

    adj = store.paper_neighbors(fx.P_PRELN)
    assert adj and all(a["other"] in fx.PIDS for a in adj)
    assert store.stats()["built"] is True
