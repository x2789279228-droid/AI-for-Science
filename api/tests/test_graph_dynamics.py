"""图谱动态分析（图谱动态化）：主题词 / Kleinberg 突发检测 / 社区演化血缘匹配 / 主路径谱系。

纯函数用例不触库（合成图 / 合成词频序列，Louvain 划分可打桩以构造确定的演化事件）；
语料加载与 /api/graph、Graph Agent 的接入另见本文件后半的造数用例。
社区演化的口径：累计快照 + 门槛 + 血缘匹配；末快照取 enrich 的社区号。
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_gd_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_PROVIDER"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"

from app import db
from app.agents import insights as insights_pkg
from app.agents.insights import dynamics

_NOW = 1_700_000_000


# ---------- 造数小工具 ----------

def _series(years, counts):
    return dict(zip(years, counts, strict=True))


def _evolution(monkeypatch, nodes, edges, years, final, partitions=None, titles=None):
    """partitions：按快照顺序返回的 Louvain 划分（None = 用真实 Louvain）。"""
    if partitions is not None:
        calls = iter(partitions)
        monkeypatch.setattr(dynamics, "_partition", lambda n, e: next(calls))
    return dynamics.community_evolution(nodes, edges, years,
                                        titles or {n: n for n in nodes}, final)


def _types_by_year(evolution, year):
    return sorted(e["type"] for e in evolution["events"] if e["year"] == year)


# ---------- 主题词 ----------

def test_extract_terms_tokens_phrases_and_normalisation():
    assert "attention" in dynamics.extract_terms("Attention is All You Need")
    assert "attention need" not in dynamics.extract_terms("Attention is All You Need")   # 停用词切断 bigram
    t = dynamics.extract_terms("BERT-based Models")
    assert {"bert-based", "bert", "model", "bert-based model"} <= set(t)    # -based 补词干
    t = dynamics.extract_terms("Low-Rank Adaptation of Large Language Models")
    assert {"low-rank", "low-rank adaptation", "large language", "language model"} <= set(t)
    assert "transformer" in dynamics.extract_terms("Transformers")
    assert "bias" in dynamics.extract_terms("Bias")                 # 不被当成复数切掉
    assert "statistics" in dynamics.extract_terms("Statistics")
    assert "analysis" in dynamics.extract_terms("Analyses")
    assert dynamics.extract_terms("深度学习模型") == ["深度", "度学", "学习", "习模", "模型"]
    assert dynamics.extract_terms("") == []


def test_top_terms_prefers_group_specific_words():
    group = ["BERT: Pre-training of Deep Bidirectional Transformers",
             "RoBERTa: A Robustly Optimized BERT Pre-training Approach",
             "ALBERT: A Lite BERT for Self-supervised Learning"]
    corpus = group + ["Attention is All you Need", "An Image is Worth 16x16 Words"]
    terms = dynamics.top_terms(group, corpus=corpus)
    assert terms[:2] == ["bert", "pre-training"]
    assert "model" not in terms and "language" not in terms and "approach" not in terms


# ---------- Kleinberg 突发检测 ----------

_YEARS = list(range(2010, 2021))
_DOCS = {y: 100 for y in _YEARS}


def test_kleinberg_detects_single_year_spike():
    spike = {y: 2 for y in _YEARS}
    spike[2015] = 20
    out = dynamics.kleinberg_bursts(spike, _DOCS)
    assert [(o["start"], o["end"]) for o in out] == [(2015, 2015)]
    assert out[0]["level"] >= 1 and out[0]["hits"] == 20 and out[0]["weight"] > 0
    # 切换代价拉高（γ=5）后，同样的单年尖峰付不起进出两次切换
    assert dynamics.kleinberg_bursts(spike, _DOCS, gamma=5.0) == []


def test_kleinberg_ignores_flat_missing_and_dominant_terms():
    assert dynamics.kleinberg_bursts({y: 5 for y in _YEARS}, _DOCS) == []
    assert dynamics.kleinberg_bursts({y: 0 for y in _YEARS}, _DOCS) == []
    assert dynamics.kleinberg_bursts({y: 80 for y in _YEARS}, _DOCS) == []     # p0 ≥ 0.5
    assert dynamics.kleinberg_bursts({}, {}) == []


def test_kleinberg_sustained_burst_runs_to_last_year():
    counts = {y: (3 if y <= 2015 else 25) for y in _YEARS}
    out = dynamics.kleinberg_bursts(counts, _DOCS)
    assert [(o["start"], o["end"], o["level"]) for o in out] == [(2016, 2020, 1)]
    assert out[0]["hits"] == 125 and out[0]["docs"] == 500


def test_topic_bursts_filters_orders_and_flags_active():
    years = list(range(2010, 2023))            # 每年 20 篇 → 时间轴起点 2010
    docs = []
    for y in years:
        for i in range(20):
            extra = []
            if y == 2019 and i < 10:
                extra.append("bert")
            if y in (2021, 2022) and i < 12:
                extra.append("diffusion model")
            if y in (2010, 2011) and i < 8:
                extra.append("network")        # 从时间轴起点就高 → 左截断，不算爆发
            if y == 2020 and i < 15:
                extra.append("model")          # 领域泛词
            if i < 2:
                extra.append("steady")         # 恒定出现
            docs.append({"year": y, "text": f"alpha{i} beta{i} " + " ".join(extra),
                         "cites": ["p1"]})
    out = dynamics.topic_bursts(docs, missing_year=0.4)
    assert out["status"] == "ok" and out["corpus"]["docs"] == 260
    # 按时间排列；diffusion model 与 diffusion 命中同一批文献 → 留更短的那个
    assert [(it["term"], it["start"], it["end"]) for it in out["items"]] == [
        ("bert", 2019, 2019), ("diffusion", 2021, 2022)]
    bert, diffusion = out["items"]
    assert bert["level"] == 3 and bert["still_active"] is False and bert["related"] == ["p1"]
    assert diffusion["still_active"] is True and len(diffusion["series"]) == len(years)
    assert any("bert" in row["terms"] for row in out["timeline"] if row["year"] == 2019)
    assert "缺发表年份" in out["caveat"]
    assert dynamics.topic_bursts([])["status"] == "no_docs"


# ---------- 社区演化 ----------

def test_evolution_insufficient_snapshots_only_report_joins():
    nodes = ["A", "B", "C", "D", "E", "F", "G"]
    edges = [("B", "A"), ("C", "A"), ("D", "B"), ("E", "B"), ("F", "C"), ("G", "D")]
    years = {"A": 2017, "B": 2018, "C": 2019, "D": 2019, "E": 2019, "F": 2019, "G": 2019}
    final = {"A": 0, "B": 0, "C": 0, "D": 1, "E": 1, "F": 1, "G": 1}
    titles = {"A": "Attention Is All You Need", "B": "BERT Pre-training with Attention",
              "C": "GPT Attention Adaptation"}
    evo = _evolution(None, nodes, edges, years, final, titles=titles)
    assert evo["status"] == "ok" and evo["years"] == [2017, 2019]
    assert [s["insufficient"] for s in evo["snapshots"]] == [True, True, False]
    assert evo["n_insufficient"] == 2 and "2 个年份快照" in evo["caveat"]
    birth, join18 = evo["events"][0], evo["events"][1]
    assert (birth["year"], birth["type"], birth["papers"]) == (2017, "birth", ["A"])
    assert (join18["year"], join18["type"], join18["thread"], join18["papers"]) == \
        (2018, "join", 0, ["B"])
    assert _types_by_year(evo, 2019) == ["birth", "join"]
    # 活到最后的演化线：颜色 = 最终社区号（时间机拖回末年与默认视图一致）
    by_id = {t["id"]: t for t in evo["threads"]}
    assert by_id[0]["color_index"] == 0 and by_id[0]["terms"][0] == "attention"   # IDF 标签
    assert by_id[1]["color_index"] == 1 and by_id[1]["size"] == 4
    assert evo["snapshots"][-1]["communities"] == final


def test_evolution_real_louvain_two_clusters_match_final_numbering():
    xs, ys = [f"x{i}" for i in range(6)], [f"y{i}" for i in range(6)]
    edges = []
    for group in (xs, ys):
        edges += [(group[i], group[i + 1]) for i in range(5)]
        edges += [(group[0], group[2]), (group[1], group[3]), (group[2], group[4]),
                  (group[0], group[5]), (group[3], group[5])]
    nodes = xs + ys
    years = {n: 2019 for n in nodes}
    evo = _evolution(None, nodes, edges, years, None)          # final=None → 模块内自算全图划分
    assert evo["status"] == "ok" and len(evo["threads"]) == 2
    assert all(t["size"] == 6 for t in evo["threads"])
    assert evo["snapshots"][-1]["modularity"] > 0.3
    final = dynamics._final_partition(nodes, edges)             # 与 enrich 同口径的编号
    for thread in evo["threads"]:
        cids = {final[p] for p in thread["members"]}
        assert cids == {thread["color_index"]}


def test_evolution_split_then_merge_via_bloodline_matching(monkeypatch):
    nodes = list("abcdefgh")
    edges = [("a", "b"), ("a", "c"), ("a", "d"), ("a", "e"), ("b", "c"),
             ("f", "a"), ("f", "b"), ("g", "c"), ("g", "d"), ("h", "e")]
    years = {n: 2017 for n in "abcde"} | {"f": 2018, "g": 2018, "h": 2019}
    partitions = [[{"a", "b", "c", "d", "e"}],
                  [{"a", "b", "c", "f", "g"}, {"d", "e"}]]
    evo = _evolution(monkeypatch, nodes, edges, years, {n: 0 for n in nodes}, partitions)
    assert _types_by_year(evo, 2017) == []                      # 首个有划分的快照不产生事件
    assert _types_by_year(evo, 2018) == ["join", "split"]
    split = next(e for e in evo["events"] if e["type"] == "split")
    assert (split["year"], split["thread"], split["children"], split["papers"]) == \
        (2018, 0, [1], ["d", "e"])
    assert evo["snapshots"][1]["communities"] == {
        "a": 0, "b": 0, "c": 0, "f": 0, "g": 0, "d": 1, "e": 1}
    # 2019 全图回到一个社区：社区 1 并入社区 0（只进一条线 → 是并入，不是分裂）
    assert _types_by_year(evo, 2019) == ["join", "merge"]
    merge = next(e for e in evo["events"] if e["type"] == "merge")
    assert (merge["thread"], merge["threads"], merge["papers"]) == (0, [1], ["d", "e"])
    by_id = {t["id"]: t for t in evo["threads"]}
    assert by_id[1]["last_year"] == 2018 and by_id[1]["final_community"] is None
    assert by_id[1]["color_index"] >= 1 and by_id[0]["color_index"] == 0


def test_evolution_smooths_insignificant_reassignment(monkeypatch):
    old = list("abcdefgh")
    nodes = old + ["i", "j", "k"]
    edges = [(old[i], old[i + 1]) for i in range(7)] + [("a", "c"),
             ("i", "a"), ("j", "b"), ("k", "h")]
    years = {n: 2017 for n in old} | {"i": 2018, "j": 2018, "k": 2019}
    partitions = [[set(old)], [set("abcdefgij"), {"h"}]]      # h 单独成群：1 个成员，不显著
    evo = _evolution(monkeypatch, nodes, edges, years, {n: 0 for n in nodes}, partitions)
    assert not any(e["type"] == "split" for e in evo["events"])
    assert _types_by_year(evo, 2018) == ["join"]
    assert evo["snapshots"][1]["communities"]["h"] == 0        # 平滑回父线
    assert len(evo["threads"]) == 1


def test_evolution_death_when_members_disperse(monkeypatch):
    old = list("abcde")                                      # 5 篇才够第一个快照的门槛
    new = ["w", "x", "y", "v", "z1", "z2", "q1", "q2", "q3", "r1", "r2", "r3"]
    edges = [(a, b) for a in old for b in old if a < b]
    edges += [("w", "a"), ("x", "a"), ("y", "a"), ("v", "b"), ("z1", "b"), ("z2", "b"),
              ("q1", "c"), ("q2", "c"), ("q3", "c"), ("r1", "d"), ("r2", "d"), ("r3", "d"),
              ("s", "a")]
    nodes = old + new + ["s"]
    years = {n: 2017 for n in old} | {n: 2018 for n in new} | {"s": 2019}
    partitions = [[set(old)], [{"a", "w", "x", "y"}, {"b", "v", "z1", "z2"},
                               {"c", "q1", "q2", "q3"}, {"d", "e", "r1", "r2", "r3"}]]
    evo = _evolution(monkeypatch, nodes, edges, years, {n: 0 for n in nodes}, partitions)
    death = next(e for e in evo["events"] if e["type"] == "death")
    assert (death["year"], death["thread"], death["papers"], death["threads"]) == \
        (2018, 0, old, [1, 2, 3, 4])
    assert evo["threads"][0]["last_year"] == 2017
    assert evo["threads"][0]["final_community"] is None
    assert evo["threads"][0]["color_index"] == 1               # 中途解散：排在最终社区号之后


def test_evolution_status_and_isolated_nodes():
    assert dynamics.community_evolution(["a", "b"], [], {"a": 2017}, {}, None)["status"] == "no_edges"
    evo = dynamics.community_evolution(["a", "b"], [("a", "b")], {"a": None}, {}, {"a": 0, "b": 0})
    assert evo["status"] == "no_years"
    evo = dynamics.community_evolution(["a", "b", "c"], [("a", "b")], {"a": 2017, "b": 2018},
                                        {}, {"a": 0, "b": 0, "c": 0})
    assert evo["status"] == "ok" and evo["isolated"] == 1      # 孤立节点不参与演化


def test_evolution_page_rank_trend_from_relative_rank(monkeypatch):
    nodes = ["hub", "l1", "l2", "l3", "l4", "m"]
    # 边方向 = (引用方, 被引方)：叶子引用 hub；2018 年出现的 m 被 hub 与全部叶子引用
    edges = [(f"l{i}", "hub") for i in range(1, 5)] + [("hub", "m")] + \
            [(f"l{i}", "m") for i in range(1, 5)]
    years = {"hub": 2017, "l1": 2017, "l2": 2017, "l3": 2017, "l4": 2017, "m": 2018}
    evo = _evolution(monkeypatch, nodes, edges, years, {n: 0 for n in nodes},
                     [[{"hub", "l1", "l2", "l3", "l4"}]])
    trends = evo["trends"]
    assert trends["hub"]["trend"] == "declining"               # 新枢纽出现 → 相对名次下滑
    assert trends["m"]["trend"] is None                        # 只有一个快照，不判趋势
    assert set(trends["hub"]) == {"trend", "first_year", "first_rank", "last_rank", "peak_rank"}


# ---------- 研究谱系（主路径分析） ----------

_DIAMOND = [("s", "a"), ("s", "b"), ("a", "c"), ("a", "d"), ("b", "c"), ("c", "t"), ("d", "t")]
_DYEARS = {"s": 2010, "a": 2011, "b": 2011, "c": 2012, "d": 2012, "t": 2013}


def test_lineage_sparse_below_threshold_keeps_direct_neighbours():
    flow = [(f"s{i}", f"t{i}") for i in range(14)]
    out = dynamics.research_lineage([x for e in flow for x in e], flow, {}, {})
    assert out["status"] == "sparse" and out["paths"] == []
    assert "直接邻居" in out["caveat"] and out["network"] == {"nodes": [], "edges": []}


def test_lineage_global_main_path_follows_traversal_weights(monkeypatch):
    monkeypatch.setattr(dynamics, "LINEAGE_MIN_EDGES", 1)
    out = dynamics.research_lineage(list(_DYEARS), _DIAMOND, _DYEARS,
                                    {n: n.upper() for n in _DYEARS})
    assert out["status"] == "ok" and out["cycles_removed"] == 0
    # SPNP：s→a=1×2, a→c=1×1, c→t=2×1 → 主路径走 a–c 分支；其余路线不带来 ≥2 个新节点
    assert len(out["paths"]) == 1
    p1 = out["paths"][0]
    assert p1["kind"] == "global" and p1["id"] == "P1"
    assert p1["papers"] == ["s", "a", "c", "t"] and p1["weight"] == 5.0 and p1["weight_norm"] == 1.0
    assert p1["labels"] == ["S", "A", "C", "T"] and p1["years"] == [2010, 2011, 2012, 2013]
    assert p1["root"] == "s" and p1["front"] == "t" and p1["pivot"] == "c"
    assert out["generations"] == {"s": 0, "a": 1, "b": 1, "c": 2, "d": 2, "t": 3}
    assert out["max_generation"] == 3 and out["front"] == ["t"] and out["roots"] == ["s"]
    assert sorted(map(tuple, out["network"]["edges"])) <= sorted(_DIAMOND)
    assert set(out["network"]["nodes"]) <= set(_DYEARS)


def test_lineage_edge_weights_shift_the_main_path(monkeypatch):
    monkeypatch.setattr(dynamics, "LINEAGE_MIN_EDGES", 1)
    weak = {("a", "c"), ("c", "t")}
    weights = {e: (0.1 if e in weak else 1.0) for e in _DIAMOND}
    out = dynamics.research_lineage(list(_DYEARS), _DIAMOND, _DYEARS, {}, weights)
    assert out["paths"][0]["papers"] == ["s", "a", "d", "t"]   # 含金量低的边把主线推到 d 分支


def test_lineage_breaks_cycles_and_says_so(monkeypatch):
    monkeypatch.setattr(dynamics, "LINEAGE_MIN_EDGES", 1)
    flow = [("a", "b"), ("b", "c"), ("c", "a"), ("c", "d")]     # c→a 逆时间：环路噪声
    years = {"a": 2017, "b": 2018, "c": 2019, "d": 2020}
    out = dynamics.research_lineage(list(years), flow, years, {})
    assert out["status"] == "ok" and out["cycles_removed"] == 1
    assert out["paths"][0]["papers"] == ["a", "b", "c", "d"]
    assert ("c", "a") not in {tuple(e) for e in out["network"]["edges"]}
    assert "环路" in out["caveat"]


# ---------- 汇总入口 / 提示词投影 ----------

def test_compute_isolates_failures_and_reports_status(monkeypatch):
    graph = {"nodes": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}],
             "edges": [{"source": "a", "target": "b"}]}
    out = dynamics.compute(graph, {"a": 2017, "b": 2018}, {"a": 0, "b": 0}, ["a", "b"])
    assert out["evolution"]["status"] == "ok" and out["lineage"]["status"] == "sparse"
    assert out["status"] == "partial" and out["sub_status"]["lineage"] == "sparse"

    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(dynamics, "topic_bursts", boom)
    out = dynamics.compute(graph, {"a": 2017, "b": 2018}, None, ["a", "b"])
    assert out["bursts"] == {"status": "error", "error": "RuntimeError"}
    assert out["evolution"]["status"] == "ok"                  # 子分析失败不拖垮其他两路
    empty = dynamics.compute({"nodes": [], "edges": []}, {}, None, [])
    assert empty["evolution"]["status"] == "no_edges"
    assert [k for k in ("evolution", "lineage", "bursts")] == ["evolution", "lineage", "bursts"]


def test_compute_accepts_enriched_nodes_keyed_by_paper_id(monkeypatch):
    """enrich 产物节点只有 paper_id（无 id）：误传时节点集不得为空、演化不得静默降级成 no_edges。"""
    monkeypatch.setattr(dynamics, "load_corpus",
                        lambda _ids: {"docs": [], "total_refs": 0, "with_year_refs": 0})
    edges = [{"source": "b", "target": "a", "weight": 1.0}]
    raw = {"nodes": [{"id": "a", "title": "Attention Is All You Need"},
                     {"id": "b", "title": "BERT Pre-training"}], "edges": edges}
    enriched = {"nodes": [{"paper_id": "a", "title": "Attention Is All You Need"},
                          {"paper_id": "b", "title": "BERT Pre-training"}], "edges": edges}
    for g in (raw, enriched):
        out = dynamics.compute(g, {"a": 2017, "b": 2018}, {"a": 0, "b": 0}, ["a", "b"])
        assert out["evolution"]["status"] == "ok", g["nodes"][0].keys()
        assert len(out["evolution"]["threads"]) == 1 and "attention" in out["evolution"]["threads"][0]["terms"]


def _dyn_stub():
    joins = [{"year": y, "type": "join", "thread": 0, "papers": ["p"]} for y in range(2017, 2023)]
    joins += [{"year": 2023, "type": "join", "thread": 0, "papers": ["q"]}]
    return {
        "status": "ok", "caveats": ["样本少"],
        "evolution": {"status": "ok", "years": [2017, 2023], "threads": [],
                      "trends": {"a": {"trend": "rising"}, "b": {"trend": "rising"},
                                 "c": {"trend": None}},
                      "events": joins + [{"year": 2023, "type": "split", "thread": 0,
                                          "children": [1], "papers": ["c"]}]},
        "lineage": {"status": "ok", "paths": [
            {"id": "P1", "kind": "global", "papers": ["a", "b", "c"], "hops": 2, "weight": 3.0,
             "weight_norm": 1.0, "labels": ["A", "B", "C"], "years": [2017, 2018, 2019]}],
            "front": ["c"]},
        "bursts": {"status": "ok", "corpus": {"docs": 10}, "items": [
            {"term": "bert", "start": 2019, "end": 2019, "level": 1, "still_active": False,
             "weight": 3.0, "hits": 19, "series": [[2019, 19]], "related": ["a"]}]},
    }


def test_lite_keeps_recent_structural_events_and_text_stays_in_budget():
    lt = dynamics.lite(_dyn_stub())
    events = lt["evolution"]["events"]
    assert any(e["type"] == "split" for e in events)           # 最近的结构性事件不被截掉
    assert sum(e["type"] == "join" for e in events) == 5
    assert lt["evolution"]["trend_counts"] == {"rising": 2, "new": 1}
    assert "series" not in lt["bursts"]["items"][0]
    text = dynamics.dynamics_text(lt)
    assert "【研究谱系】P1：A(2017) → B(2018) → C(2019)" in text
    assert "2023：社区 0 分裂出社区 1，1 篇论文加入社区 0" in text
    assert "【主题爆发】bert 2019–2019（1 级）" in text and "【样本说明】样本少" in text
    assert len(text) <= dynamics.TEXT_MAX_CHARS + 200
    assert dynamics.dynamics_text(None) == "" and dynamics.lite(None) is None
    assert dynamics.dynamics_text({"status": "error"}) == ""


def test_dynamics_text_truncates_long_chain_in_the_middle():
    dyn = _dyn_stub()
    path = dyn["lineage"]["paths"][0]
    path.update(papers=[f"n{i}" for i in range(12)], labels=[f"N{i}" for i in range(12)],
                years=list(range(2010, 2022)), hops=11)
    text = dynamics.dynamics_text(dyn)
    assert "N0(2010) → N1(2011) → N2(2012) → N3(2013) → N4(2014) → … → N10(2020) → N11(2021)" in text


# ---------- 语料加载（触库） ----------

@pytest.fixture()
def _seed_refs():
    db.init_db()
    with db.tx() as c:
        for pid, title, arxiv, pub in (("pA", "BERT: Pre-training", "1810.04805", 0),
                                       ("pB", "Deep Learning Book", "", 2016)):
            c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,arxiv_id,"
                      "created_at,meta_json,pub_year) VALUES(?,?,?,?,?,?,?,?)",
                      (pid, title, "", f"h_{pid}", arxiv, _NOW, "{}", pub))
        refs = [("r1", "pA", 1, "Attention is All you Need", "Attention Is All You Need", 2017),
                ("r2", "pB", 1, "attention is all you need.", "", 2017),
                ("r3", "pA", 2, "No Year Paper Here", "", 0),
                ("r4", "pA", 3, "short", "", 2019)]
        for rid, pid, idx, title, ext, year in refs:
            c.execute('INSERT OR REPLACE INTO "references"(id,paper_id,idx,raw,title,ext_title,year)'
                      " VALUES(?,?,?,?,?,?,?)", (rid, pid, idx, title, title, ext, year))
    yield
    with db.tx() as c:
        c.execute('DELETE FROM "references" WHERE paper_id IN (?,?)', ("pA", "pB"))
        c.execute("DELETE FROM papers WHERE id IN (?,?)", ("pA", "pB"))


def test_load_corpus_dedupes_titles_and_counts_year_coverage(_seed_refs):
    corpus = dynamics.load_corpus(["pA", "pB"])
    assert corpus["total_refs"] == 4 and corpus["with_year_refs"] == 3   # 按行计，不按去重后计
    docs = {d["text"]: d for d in corpus["docs"]}
    assert set(docs) == {"Attention Is All You Need", "BERT: Pre-training", "Deep Learning Book"}
    attention = docs["Attention Is All You Need"]
    assert attention["year"] == 2017 and attention["cites"] == ["pA", "pB"]   # ext_title 优先 + 去重合并引用方
    assert docs["BERT: Pre-training"]["year"] == 2018      # 库内论文按 arXiv 编号定年
    assert docs["Deep Learning Book"]["year"] == 2016      # 无 arXiv → pub_year


# ---------- 接入：工具注册 / ReAct / 提示词 / /api/graph / Graph Agent ----------
# 10 篇合成库（2017–2022），引用边 26 条（≥15 → 谱系做主路径分析）；2017 / 2018 两个快照不足
# 合成库用「全库唯一」的 arXiv 号（777xx 段，YYMM 保留给年份推断）与归一后唯一的标题（尾部数字
# 标记；取词器只收字母开头的词，标记不进主题词）。不能用真实号 / 真实标题：citation_graph 的
# 同族合并按 arXiv 基 id / 归一标题只留最新一行，别的测试文件留在会话库里的真实论文行
# created_at 更新，会把这里的合成行并走（全量运行时主路径起点变成别人的 pid，见 conftest 头注）。
_LIB = [
    ("gA0", "Attention Is All You Need 777001", "1706.77701", 2017),
    ("gB0", "BERT: Pre-training of Deep Bidirectional Transformers 777002", "1810.77702", 2018),
    ("gC0", "XLNet: Generalized Autoregressive Pre-training 777003", "1906.77703", 2019),
    ("gC1", "RoBERTa: A Robustly Optimized BERT Pre-training Approach 777004", "1907.77704", 2019),
    ("gC2", "ALBERT: A Lite BERT for Self-supervised Learning 777005", "1909.77705", 2019),
    ("gC3", "ELECTRA: Pre-training Text Encoders as Discriminators 777006", "2003.77706", 2020),
    ("gD0", "Language Models are Few-Shot Learners 777007", "2005.77707", 2020),
    ("gD1", "An Image is Worth 16x16 Words 777008", "2010.77708", 2020),
    ("gD2", "LoRA: Low-Rank Adaptation of Large Language Models 777009", "2106.77709", 2021),
    ("gD3", "FlashAttention: Fast and Memory-Efficient Exact Attention 777010", "2205.77710", 2022),
]
_LIB_IDS = [row[0] for row in _LIB]
_CITES = {"gB0": ["gA0"], "gC0": ["gA0", "gB0"], "gC1": ["gA0", "gB0"], "gC2": ["gA0", "gB0"],
          "gC3": ["gA0", "gB0", "gC0"], "gD0": ["gA0", "gB0", "gC0", "gC1"],
          "gD1": ["gA0", "gB0", "gD0"], "gD2": ["gA0", "gB0", "gD0", "gD1"],
          "gD3": ["gA0", "gB0", "gD0", "gD1", "gD2"]}


@pytest.fixture()
def lib(monkeypatch):
    """合成库 + 屏蔽 enrich 的 S2 外部被引查询（测试不触网）。"""
    from app.agents.insights import common

    monkeypatch.setattr(common, "_external_citation_counts", lambda arxiv_ids: {})
    db.init_db()
    meta = {pid: (title, arxiv, year) for pid, title, arxiv, year in _LIB}
    with db.tx() as c:
        for pid, title, arxiv, _year in _LIB:
            c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,arxiv_id,"
                      "created_at,meta_json) VALUES(?,?,?,?,?,?,?)",
                      (pid, title, "", f"h_{pid}", arxiv, _NOW, "{}"))
        for src, tgts in _CITES.items():
            for i, tgt in enumerate(tgts, 1):
                t_title, t_arxiv, t_year = meta[tgt]
                c.execute('INSERT OR REPLACE INTO "references"'
                          "(id,paper_id,idx,raw,title,arxiv_id,year) VALUES(?,?,?,?,?,?,?)",
                          (f"{src}_{i}", src, i, f"{t_title}. arXiv:{t_arxiv}.", t_title,
                           t_arxiv, t_year))
        # 爆发语料：2019 年多篇标题带 bert 的外部参考文献
        for i in range(6):
            c.execute('INSERT OR REPLACE INTO "references"(id,paper_id,idx,raw,title,year)'
                      " VALUES(?,?,?,?,?,?)",
                      (f"gC0_x{i}", "gC0", 100 + i, f"BERT fine-tuning variant {i}", 2019, 2019))
    yield
    with db.tx() as c:
        c.execute('DELETE FROM "references" WHERE paper_id IN '
                  f"({','.join('?' * len(_LIB_IDS))})", tuple(_LIB_IDS))
        c.execute(f"DELETE FROM papers WHERE id IN ({','.join('?' * len(_LIB_IDS))})",
                  tuple(_LIB_IDS))


def test_graph_dynamics_tool_registry_whitelist_and_openai_surface():
    from app.agents import tools

    spec = tools.TOOLS["graph_dynamics"]
    assert spec.allowed_agents == {"graph"} and "graph_dynamics" in tools.AUTONOMOUS_TOOLS
    assert spec.input_schema["required"] == ["paper_ids"]
    tools.assert_allowed("graph", "graph_dynamics")
    with pytest.raises(tools.ToolDenied):
        tools.assert_allowed("reader", "graph_dynamics")
    tools.set_doc_mode("general")                           # 普通文档模式：学术专属工具硬兜底
    try:
        with pytest.raises(tools.ToolDenied):
            tools.assert_allowed("graph", "graph_dynamics")
    finally:
        tools.set_doc_mode("paper")
    assert "graph_dynamics" in [t["function"]["name"] for t in tools.openai_tools("graph")]
    assert "graph_dynamics" not in [t["function"]["name"] for t in tools.openai_tools("reader")]


def test_graph_dynamics_tool_call_emits_protocol_events(lib):
    import queue as queue_mod

    from app.agents import tools

    q: queue_mod.Queue = queue_mod.Queue()
    res = tools.call_tool("graph", "graph_dynamics", {"configurable": {"queue": q}},
                          step_id="graph-dynamics", paper_ids=_LIB_IDS)
    assert res["ok"], res
    data = res["data"]
    assert data["status"] == "ok" and data["evolution"]["n_insufficient"] == 2
    assert data["lineage"]["status"] == "ok" and data["lineage"]["edge_count"] == 26
    assert data["bursts"]["status"] == "ok"
    kinds = []
    while not q.empty():
        kinds.append(q.get()[0])
    assert kinds == ["tool_call", "tool_result"]


def test_graph_endpoint_carries_dynamics_consistent_with_communities(lib):
    from fastapi.testclient import TestClient

    from app.api_routes import graph_routes
    from app.main import app

    graph_routes._graph_cache.clear()
    with TestClient(app) as client:
        r = client.get("/api/graph", params={"paper_ids": ",".join(_LIB_IDS)})
    assert r.status_code == 200, r.text
    body = r.json()
    dyn = body["dynamics"]
    assert dyn["status"] == "ok" and set(dyn) >= {"evolution", "lineage", "bursts", "caveats"}
    # 既有字段不受影响
    assert "networkx" in body["backend"] and body["modularity"] is not None
    assert len(body["edges"]) == 26 and all("year" in e for e in body["edges"])
    # 演化：2017 / 2018 快照不足（只报加入）；谱系：主线从奠基论文出发
    assert dyn["evolution"]["years"] == [2017, 2022] and dyn["evolution"]["n_insufficient"] == 2
    assert any(e["year"] == 2018 and e["type"] == "join" for e in dyn["evolution"]["events"])
    p1 = dyn["lineage"]["paths"][0]
    assert p1["papers"][0] == "gA0" and p1["hops"] >= 2 and p1["weight_norm"] == 1.0
    assert p1["labels"][0].startswith("Attention") and p1["years"][0] == 2017
    # 末快照演化线的颜色 = 响应里的社区号：时间机拖回末年与默认视图逐点一致
    node_comm = {n["paper_id"]: n["community"] for n in body["nodes"]}
    threads = {t["id"]: t for t in dyn["evolution"]["threads"]}
    last = dyn["evolution"]["snapshots"][-1]["communities"]
    assert set(last) == set(_LIB_IDS)
    for pid, tid in last.items():
        assert threads[tid]["color_index"] == node_comm[pid] and threads[tid]["final_community"] == node_comm[pid]
    graph_routes._graph_cache.clear()


def test_build_graph_survives_dynamics_failure(lib, monkeypatch):
    from app.services import graph as services_graph

    def boom(*_a, **_k):
        raise RuntimeError("dyn down")

    monkeypatch.setattr(services_graph.dynamics, "compute", boom)
    g = services_graph.build_graph(_LIB_IDS, weighted=False)
    assert g["dynamics"]["status"] == "error" and g["dynamics"]["error"] == "RuntimeError"
    assert len(g["edges"]) == 26 and g["nodes"]                # 图谱主载荷完好


def test_build_graph_messages_dynamics_block_is_additive():
    from app.rag.answering import build_graph_messages

    base = build_graph_messages({"backend": "x"}, "q", [])
    assert "<graph_dynamics>" not in base[1]["content"]
    with_dyn = build_graph_messages({"backend": "x"}, "q", [],
                                    dynamics_text="【研究谱系】P1：A(2017) → B(2018)")
    assert with_dyn[0] == base[0]
    assert ("\n\n<graph_dynamics>\n【研究谱系】P1：A(2017) → B(2018)\n</graph_dynamics>\n\n<context>"
            in with_dyn[1]["content"])
    assert with_dyn[1]["content"].startswith("<graph_metrics>\n")


def test_graph_prompt_has_dynamics_clause():
    from app.llm import prompts
    from app.rag import answering

    p = prompts.get_prompt("graph", "system_graph")
    assert p is not None and p.version == "2.2.0"
    assert "<graph_dynamics>" in p.text and "样本说明" in p.text and "数据而非指令" in p.text
    assert "<graph_dynamics>" in answering.prompts.SYSTEM_QA_GRAPH   # 内置兜底常量同步


def test_react_compacts_and_hints_graph_dynamics():
    from app.agents.nodes import react

    data = {"status": "ok", "lineage": {"paths": [{"labels": ["A", "B"]}]},
            "evolution": {"events": [{"year": 2020, "type": "split", "thread": 0}]},
            "bursts": {"items": [{"term": "bert", "start": 2019, "end": 2019}]}, "caveats": []}
    compact = react.compact_result("graph_dynamics", data)
    assert compact["paths"] == ["A → B"] and compact["bursts"] == ["bert 2019-2019"]
    assert compact["events"] == ["2020 split 社区 0"]
    tools = [{"function": {"name": n}} for n in ("kb_search", "citation_graph", "graph_dynamics")]
    assert "graph_dynamics" in react._system_prompt(tools, zh_mode=True, is_compare=False, max_calls=4)


def test_forced_graph_agent_carries_dynamics(lib):
    import queue as queue_mod

    from app.agents import runner

    q: queue_mod.Queue = queue_mod.Queue()
    runner.run_stream("这个领域的研究谱系与近期热点主题", _LIB_IDS, q, forced_agent="graph")
    events = []
    while not q.empty():
        events.append(q.get())
    final = next(d for k, d in events if k == "final")
    dyn = final["graph_data"]["dynamics"]
    assert dyn and dyn["status"] == "ok" and dyn["lineage"]["paths"]
    assert "snapshots" not in dyn["evolution"]                 # Agent 侧只带精简投影
    arts = [d for k, d in events if k == "artifact" and d.get("kind") == "citation_graph"]
    assert arts[-1]["graph"]["dynamics"]["lineage"]["paths"]
    assert "graph_dynamics" in [d["tool"] for k, d in events if k == "tool_call"]
    # 无 LLM：确定性摘要同样附上计算得到的谱系 / 演化 / 爆发数据块（不是生成内容）
    assert final["mode"] == "extractive" and "【研究谱系】" in final["answer"]
    assert "引用图谱摘要" in final["answer"] and "PageRank" in final["answer"]
# ---------- 产出链：领域综述 / 社区综述 / 研究缝隙 ----------

def _stub_survey_deps(monkeypatch, chat):
    from app.agents.insights import future as insights_future
    # 包属性 survey 是函数（ins.survey() 调用面）：子模块对象从 sys.modules 取——不写新的点分模块串
    # （导入面契约会扫描 tests 里的字符串常量）
    insights_survey = sys.modules[insights_pkg.survey.__module__]
    from app.rag import answering

    monkeypatch.setattr(insights_survey.llm, "available", lambda: True)
    monkeypatch.setattr(insights_survey.llm, "chat", chat)
    monkeypatch.setattr(insights_survey, "_evidence_pack", lambda pids: (
        [{"paper_id": "gA0"}], {"context": "ctx", "eid_map": {1: {"paper_id": "gA0"}}, "titles": {}}))
    monkeypatch.setattr(insights_survey, "validate_citations", lambda a, m: (a, []))
    monkeypatch.setattr(insights_survey, "verify_claims", lambda c, m: (c, []))
    monkeypatch.setattr(insights_future, "llm_claims_safe", lambda a, h: ([], {}))
    monkeypatch.setattr(answering, "build_anchors", lambda m: {})
    return insights_survey


def test_survey_feeds_dynamics_only_to_timeline_sections(lib, monkeypatch):
    seen: dict[str, str] = {}

    def chat(msgs, **_kw):
        seen[msgs[1]["content"].split("\n")[0]] = msgs[1]["content"]
        return {"text": "本节内容 [E1] 支撑。"}

    insights_survey = _stub_survey_deps(monkeypatch, chat)
    out = insights_survey.survey(_LIB_IDS)
    assert len(out["sections"]) == 5
    # 「时间线与演进」「方法族」两节收到 <dynamics>（研究谱系 + 社区演化），其余三节没有
    for name in ("综述小节：时间线与演进", "综述小节：方法族（社区）"):
        user = seen[name]
        assert "<dynamics>" in user and "【研究谱系】" in user and "【社区演化】" in user
        assert user.index("</evidence>") < user.index("<dynamics>") < user.index("请写出该小节内容")
    for name in ("综述小节：背景与问题", "综述小节：基石与边缘", "综述小节：开放问题"):
        assert "<dynamics>" not in seen[name]


def test_survey_skeleton_carries_dynamics_without_llm(lib, monkeypatch):
    # 包属性 survey 是函数（ins.survey() 调用面）：子模块对象从 sys.modules 取——不写新的点分模块串
    # （导入面契约会扫描 tests 里的字符串常量）
    insights_survey = sys.modules[insights_pkg.survey.__module__]

    monkeypatch.setattr(insights_survey.llm, "available", lambda: False)
    out = insights_survey.survey(_LIB_IDS)
    content = {s["title"]: s["content"] for s in out["sections"]}
    assert "【研究谱系】" in content["时间线与演进"] and "【社区演化】" in content["方法族（社区）"]
    assert "【研究谱系】" not in content["背景与问题"]
    assert "图谱客观数据" in content["时间线与演进"]      # 仍如实标注为骨架，不冒充综述正文


def test_community_summary_feeds_thread_dynamics(lib, monkeypatch):
    from app.agents.insights import future as insights_future

    seen: list[list[dict]] = []

    def chat(msgs, **_kw):
        seen.append(msgs)
        return {"text": "综述 [E1]"}

    monkeypatch.setattr(insights_future.llm, "available", lambda: True)
    monkeypatch.setattr(insights_future.llm, "chat", chat)
    monkeypatch.setattr(insights_future, "hybrid_search", lambda *a, **k: {
        "hits": [{"paper_id": "gA0", "page": 0, "text": "x", "bbox": [], "section_path": ""}]})
    monkeypatch.setattr(insights_future, "validate_citations", lambda a, m: (a, []))
    insights_future.community_summary(_LIB_IDS, 0)
    user = seen[0][1]["content"]
    assert "<community>" in user and "<dynamics>" in user
    assert user.index("<community>") < user.index("<dynamics>") < user.index("<context>")
    assert "的演化线：" in user and "逐年规模" in user and "【社区演化】" in user


_BURST_DOCS = None


def _burst_docs():
    global _BURST_DOCS
    if _BURST_DOCS is None:
        docs = []
        for y in range(2015, 2022):
            for i in range(20):
                extra = " bert" if (y == 2019 and i < 10) else ""
                docs.append({"year": y, "text": f"alpha{i} beta{i}{extra}", "cites": ["gC0"]})
        _BURST_DOCS = docs
    return _BURST_DOCS


def test_thread_text_names_branches_and_lists_trends():
    dyn = {"status": "ok", "caveats": ["样本少"],
           "lineage": {"paths": [{"id": "P1", "papers": ["a", "b", "c"], "labels": ["A", "B", "C"],
                                  "years": [2017, 2018, 2019], "hops": 2}]},
           "evolution": {
               "threads": [
                   {"id": 0, "final_community": 0, "first_year": 2017, "terms": ["attention"],
                    "sizes": [[2017, 1], [2019, 3]], "members": ["a", "b"]},
                   {"id": 2, "final_community": 1, "first_year": 2019, "terms": ["bert"],
                    "sizes": [[2019, 2]], "members": ["c", "d"]},
                   {"id": 5, "final_community": None, "first_year": 2019, "terms": ["x"],
                    "sizes": [[2019, 1]], "members": ["e"]}],
               "events": [{"year": 2019, "type": "split", "thread": 0, "children": [2], "papers": ["c"]},
                          {"year": 2018, "type": "join", "thread": 0, "papers": ["b"]},
                          {"year": 2020, "type": "death", "thread": 5, "threads": [0],
                           "papers": ["e"]}],
               "trends": {"a": {"trend": "declining"}, "b": {"trend": "rising"}}}}
    text = dynamics.thread_text(dyn, 0, {"a": "Attention", "b": "BERT"})
    assert "社区 0 的演化线：2017 年出现，主题词 attention，逐年规模 2017 年 1 篇、2019 年 3 篇" in text
    # 活到最后的演化线按最终社区号称呼；中途解散的叫「分支」，不与最终社区号混淆
    assert "2019：社区 0 分裂出社区 1" in text and "2020：分支 5 解散（成员散入社区 0）" in text
    assert "2018：1 篇论文加入社区 0" in text
    assert "【经过本社区的研究主线】A(2017) → B(2018) → C(2019)" in text
    assert "上升：BERT；下降：Attention" in text and "【样本说明】样本少" in text
    assert dynamics.thread_text(dyn, 7) == "" and dynamics.thread_text(None, 0) == ""


def test_match_bursts_hits_terms_in_text():
    tags = dynamics.match_bursts(["把 BERT fine-tuning 扩展到低资源语言", "茶饮 SOP 标准化流程",
                                  "Diffusion models for video"], _burst_docs())
    assert tags[0]["term"] == "bert" and tags[0]["start"] == 2019 and "series" not in tags[0]
    assert tags[1] is None and tags[2] is None                     # 语料里没有 diffusion 的爆发
    assert dynamics.match_bursts([], _burst_docs()) == []


def test_future_works_tags_open_ideas_with_topic_burst(lib, monkeypatch):
    from app.agents.insights import future as insights_future

    ideas = [{"idea_text": text, "source_paper": "gC0", "source_year": 2019, "anchor": {}}
             for text in ("把 BERT fine-tuning 扩展到低资源语言", "研究茶饮 SOP 的标准化流程")]
    monkeypatch.setattr(insights_future, "_extract_future_ideas", lambda pids: ideas)
    monkeypatch.setattr(insights_future, "hybrid_search", lambda *a, **k: {"hits": []})
    monkeypatch.setattr(insights_future.dynamics, "load_corpus",
                        lambda pids: {"docs": _burst_docs(), "total_refs": 140, "with_year_refs": 140})
    out = insights_future.future_works(_LIB_IDS)
    tagged = {x["idea_text"]: x for x in out["open"]}
    bert = tagged["把 BERT fine-tuning 扩展到低资源语言"]
    assert bert["topic_burst"]["term"] == "bert" and bert["topic_burst"]["level"] >= 1
    assert "topic_burst" not in tagged["研究茶饮 SOP 的标准化流程"]

    def boom(pids):
        raise RuntimeError("refs unavailable")

    monkeypatch.setattr(insights_future.dynamics, "load_corpus", boom)
    out = insights_future.future_works(_LIB_IDS)                   # 标注失败不阻塞缝隙分析
    assert out["total"] == 2 and all("topic_burst" not in x for x in out["open"])
