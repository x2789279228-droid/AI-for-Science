"""实体图构建（GraphRAG 层 2 / 层 3）：
- 规则一档：零 LLM、确定性（两次构建逐行一致）、全部接地（无零提及实体）、参考文献段与样板段不参与
- LLM 二档：结构化结果回到块文本接地（编造的实体丢弃并计数）；类型化关系两端必须都接地；
  按卡片签名缓存（第二次构建零 LLM 调用，卡片变了的才重调）；LLM 不可用 / 失败如实记账、不阻塞一档
- 文献关系：graph_adj 四种 kind 的行 + 实体社区落库（label / 成员 / 论文年份跨度）
- 触发：入库 / 删除路径排队重建；排队语义（重复排队 False、构建中再排队不丢）；构建后回调
"""
from __future__ import annotations

import inspect
import json
import threading
import time

import pytest

from app import db
from app.library import cleanup, pipeline
from app.rag import kg
from tests import fixtures_kg as fx

_REAL_SCHEDULE = kg.build.schedule                    # 模块导入期取真身（conftest 的关闭桩是逐用例打的）
_REAL_STARTUP = kg.build.schedule_startup_build


def _wait_until(pred, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


@pytest.fixture()
def corpus(monkeypatch):
    """夹具语料 + 密闭构建：会话库里其他用例的论文不进本次构建，构建后回调清空。"""
    fx.wipe_corpus()
    pids = fx.seed_corpus()
    real_load = kg.build._load_corpus
    monkeypatch.setattr(kg.build, "_load_corpus", lambda: fx.only_papers(real_load(), pids))
    saved_hooks = list(kg.build._post_hooks)
    kg.build._post_hooks.clear()
    yield pids
    kg.build._post_hooks[:] = saved_hooks
    fx.wipe_corpus()


def _graph_rows() -> dict:
    """实体图全表（去掉时间戳），用于两次构建的逐行比对。"""
    return {
        "entities": [tuple(r) for r in db.query(
            "SELECT id,name,type,aliases_json,description,source,paper_count,mention_count,degree,"
            "community FROM kg_entities ORDER BY id")],
        "mentions": [tuple(r) for r in db.query(
            "SELECT * FROM kg_mentions ORDER BY entity_id, chunk_id")],
        "edges": [tuple(r) for r in db.query("SELECT * FROM kg_edges ORDER BY src, dst, relation")],
        "adj": [tuple(r) for r in db.query("SELECT * FROM graph_adj ORDER BY src, dst, kind")],
        "papers": [tuple(r) for r in db.query(
            "SELECT paper_id,card_sig,n_entities,n_mentions,llm_status,llm_json,model,prompt_version "
            "FROM kg_papers ORDER BY paper_id")],
        "communities": [tuple(r) for r in db.query(
            "SELECT sig,community_id,member_json,label,member_count,paper_ids_json,year_span_json,"
            "summary_status FROM kg_communities ORDER BY community_id")],
    }


def _names_in(pid: str) -> set[str]:
    return {r["name"] for r in db.query(
        "SELECT DISTINCT e.name FROM kg_mentions m JOIN kg_entities e ON e.id=m.entity_id "
        "WHERE m.paper_id=?", (pid,))}


# ---------- 规则一档 ----------

def test_rule_only_build_is_grounded_and_deterministic(corpus):
    p1, p2, p3 = corpus
    st = kg.build_all(use_llm=False, now=1000.0)
    assert st["papers"] == 3 and st["chunks"] == sum(len(v) for v in fx.BODY.values()) - 2
    assert st["llm"] == {"off": 3} and st["ungrounded_dropped"] == 0
    assert st["by_source"]["seed"] >= 8 and "rule" in st["by_source"]
    assert st["entities"] == db.query("SELECT COUNT(*) n FROM kg_entities")[0]["n"]
    assert st == kg.build.last_build()

    # 接地：没有零提及的实体；每条提及都指向真实块
    orphans = db.query("SELECT COUNT(*) n FROM kg_entities e WHERE NOT EXISTS "
                       "(SELECT 1 FROM kg_mentions m WHERE m.entity_id=e.id)")[0]["n"]
    dangling = db.query("SELECT COUNT(*) n FROM kg_mentions m LEFT JOIN chunks c ON c.id=m.chunk_id "
                        "WHERE c.id IS NULL")[0]["n"]
    assert (orphans, dangling) == (0, 0)

    # 参考文献段 / 样板段不参与：这两块里堆满实体名，却不得产生任何提及
    ph = ",".join("?" * len(fx.EXCLUDED_SECTIONS))
    leaked = db.query(
        f"SELECT COUNT(*) n FROM kg_mentions m JOIN chunks c ON c.id=m.chunk_id "
        f"WHERE c.section_path IN ({ph})", fx.EXCLUDED_SECTIONS)[0]["n"]
    assert leaked == 0
    assert "RoBERTa" in _names_in(p2) and "RoBERTa" not in _names_in(p3)
    assert "ViT" in _names_in(p3), "别名「Vision Transformer」归到种子实体 ViT"

    # 种子实体的别名 → 同一实体；规则档发现的数据集带类型
    names1 = _names_in(p1)
    assert {"Pre-LN Transformer", "layer normalization", "learning rate warmup", "BERT",
            "WQX-Bench", "Transformer"} <= names1, names1
    assert "Post-LN" not in names1, "只出现一次的缩写不进词表"
    wqx = db.query("SELECT name,type,source,paper_count FROM kg_entities WHERE name='WQX-Bench'")
    assert len(wqx) == 1 and tuple(wqx[0])[1:] == ("dataset", "rule", 2)
    assert "SQuAD" in _names_in(p2) and "ImageNet" in _names_in(p3)

    # 共现边：边权 = 共现块数，证据指向真实块
    co = db.query("SELECT weight,evidence_json FROM kg_edges WHERE relation='cooccur' AND source='rule'")
    assert co and all(r["weight"] >= 1 and json.loads(r["evidence_json"]) for r in co)
    ev = json.loads(co[0]["evidence_json"])
    assert {"chunk_id", "paper_id", "page"} <= set(ev[0]), "证据条目带键，前端 / 检索通道直接用"
    assert db.query("SELECT paper_id FROM chunks WHERE id=?", (ev[0]["chunk_id"],))[0]["paper_id"] \
        == ev[0]["paper_id"]

    # 文献关系邻接 + 实体社区
    kinds = {r["kind"]: r["n"] for r in db.query("SELECT kind, COUNT(*) n FROM graph_adj GROUP BY kind")}
    assert set(kinds) == {"shares_entities", "same_community"}, kinds   # 夹具无 references → 无 cites / cocites
    assert kinds["same_community"] == 3, "三篇论文节点 <5 → 同一社区，三对全连"
    comms = kg.communities.list_communities()
    assert comms and all(c["label"] and c["member_count"] >= 2 and c["summary_status"] == "pending"
                         for c in comms)
    assert {c["community_id"] for c in comms} == {r["community"] for r in db.query(
        "SELECT DISTINCT community FROM kg_entities WHERE community >= 0")}
    span = comms[0]["year_span"]
    assert len(span) == 2 and 2019 <= span[0] <= span[1] <= 2021
    assert set(comms[0]["paper_ids"]) <= set(corpus)

    # 重建幂等：同样的输入 → 逐行一致
    first = _graph_rows()
    st2 = kg.build_all(use_llm=False, now=1006.0)
    assert _graph_rows() == first and st2["built_at"] == 1006.0


# ---------- LLM 二档 ----------

def _install_fake_llm(monkeypatch, calls: list[str], payload_for: str):
    def fake_llm(messages, schema, **kw):
        title = messages[1]["content"].split("标题：", 1)[1].split("\n", 1)[0]
        calls.append(title)
        if title == payload_for:
            return schema.model_validate({
                "entities": [
                    {"name": "RoBERTa", "type": "model", "aliases": ["鲁伯特"],
                     "description": "优化的 BERT 预训练"},
                    {"name": "HALX-9000", "type": "dataset", "aliases": [],
                     "description": "语料里根本不存在（编造）"},
                ],
                "relations": [
                    {"source": "RoBERTa", "target": "GLUE", "relation": "evaluated_on"},
                    {"source": "RoBERTa", "target": "HALX-9000", "relation": "evaluated_on"},
                ]}).model_dump()
        return schema.model_validate({"entities": [], "relations": []}).model_dump()

    monkeypatch.setattr(kg.llm_extract.llm, "available", lambda force=False: True)
    monkeypatch.setattr(kg.llm_extract.llm, "chat_json_validated", fake_llm)


def test_llm_tier_grounds_caches_and_drops_hallucinated_entities(corpus, monkeypatch):
    p1, p2, _p3 = corpus
    calls: list[str] = []
    _install_fake_llm(monkeypatch, calls, fx.TITLES[p2])
    st = kg.build_all(use_llm=True, now=1000.0)

    assert st["llm"] == {"done": 3} and st["llm_entities"] == 2 and st["ungrounded_dropped"] == 1
    assert st["typed_edges"] == 1, "关系两端必须都接地：指向编造实体的关系丢弃"
    assert db.query("SELECT COUNT(*) n FROM kg_entities WHERE name='HALX-9000'")[0]["n"] == 0
    row = db.query("SELECT llm_status, llm_json FROM kg_papers WHERE paper_id=?", (p2,))[0]
    assert row["llm_status"] == "done" and json.loads(row["llm_json"])["entities"][0]["name"] == "RoBERTa"
    lx = kg.extract.seed_lexicon()
    typed = [dict(r) for r in db.query("SELECT src,dst,relation,source FROM kg_edges WHERE source='llm'")]
    assert [(t["src"], t["dst"], t["relation"]) for t in typed] == [
        (lx.resolve("RoBERTa"), lx.resolve("GLUE"), "evaluated_on")]
    rob = db.query("SELECT source, description, aliases_json FROM kg_entities WHERE name='RoBERTa'")[0]
    assert rob["source"] == "seed", "已在种子词表里的实体：来源与类型以人工词表为准"
    assert rob["description"] == "优化的 BERT 预训练" and "鲁伯特" in json.loads(rob["aliases_json"])
    assert sorted(calls) == sorted(fx.TITLES.values()), "每篇一次调用"

    # 卡片签名没变 → 第二次构建零 LLM 调用，产物不变
    calls.clear()
    before = _graph_rows()
    kg.build_all(use_llm=True, now=1003.0)
    assert calls == [] and _graph_rows() == before

    # 卡片变了（新块进了代表片段）→ 只对这一篇重调
    with db.tx() as c:
        c.execute("INSERT INTO chunks(id,paper_id,seq,text,page,section_path,kind) VALUES(?,?,?,?,?,?,?)",
                  (f"{p1}_new", p1, 9, "We add a discussion of layer normalization and dropout.", 9,
                   "4 Discussion", "detail"))
    kg.build_all(use_llm=True, now=1004.0)
    assert calls == [fx.TITLES[p1]]


def test_llm_tier_records_unavailable_and_error_without_blocking(corpus, monkeypatch):
    monkeypatch.setattr(kg.llm_extract.llm, "available", lambda force=False: False)
    st = kg.build_all(use_llm=True, now=1000.0)
    assert st["llm"] == {"unavailable": 3}
    assert {r["paper_id"]: r["llm_status"] for r in db.query("SELECT paper_id, llm_status FROM kg_papers")} \
        == {p: "unavailable" for p in corpus}
    rule_only = _graph_rows()
    kg.build_all(use_llm=False, now=1001.0)
    assert _graph_rows()["entities"] == rule_only["entities"], "LLM 不可用 = 纯规则"

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(kg.llm_extract.llm, "available", lambda force=False: True)
    monkeypatch.setattr(kg.llm_extract.llm, "chat_json_validated", boom)
    st = kg.build_all(use_llm=True, now=1002.0)
    assert st["llm"] == {"error": 3} and st["entities"] > 0, "单篇二档抛错按 error 记账，不阻塞一档"


# ---------- 删除级联 ----------

def test_delete_paper_purges_kg_rows_and_reschedules(corpus, monkeypatch):
    p1, p2, p3 = corpus
    kg.build_all(use_llm=False, now=1000.0)
    with db.tx() as c:
        c.execute("INSERT INTO embed_ledger(paper_id,col,model,dim,n,built_at) VALUES(?,?,?,?,?,?)",
                  (p2, "vec", "test-engine", 8, 1, 0.0))
    assert db.query("SELECT COUNT(*) n FROM kg_mentions WHERE paper_id=?", (p2,))[0]["n"] > 0
    queued: list = []
    monkeypatch.setattr(kg.build, "schedule", lambda delay=0.0: queued.append(delay) or True)

    cleanup.delete_paper(p2)

    assert queued == [0.0], "删除后必须排队重算（实体 / 边 / 社区是全库共享的派生）"
    for sql, params in (("SELECT COUNT(*) n FROM kg_mentions WHERE paper_id=?", (p2,)),
                        ("SELECT COUNT(*) n FROM kg_papers WHERE paper_id=?", (p2,)),
                        ("SELECT COUNT(*) n FROM graph_adj WHERE src=? OR dst=?", (p2, p2)),
                        ("SELECT COUNT(*) n FROM embed_ledger WHERE paper_id=?", (p2,))):
        assert db.query(sql, params)[0]["n"] == 0, sql
    # 重算后：已删论文独有的实体消失，共享实体保留（规则档候选是全库统计：只剩 2 次出现的
    # WQX-Bench 跌破门槛，随重建消失——如实反映，不是残留）
    kg.build_all(use_llm=False, now=1001.0)
    assert db.query("SELECT COUNT(*) n FROM kg_entities WHERE name='RoBERTa'")[0]["n"] == 0
    assert db.query("SELECT COUNT(*) n FROM kg_entities WHERE name='WQX-Bench'")[0]["n"] == 0
    assert db.query("SELECT paper_count FROM kg_entities WHERE name='BERT'")[0]["paper_count"] == 1
    assert db.query("SELECT COUNT(*) n FROM graph_adj WHERE src=? OR dst=?", (p2, p2))[0]["n"] == 0
    assert {r["paper_id"] for r in db.query("SELECT paper_id FROM kg_papers")} == {p1, p3}


# ---------- 触发与排队 ----------

def test_ingest_and_delete_paths_schedule_build(monkeypatch):
    queued: list = []
    monkeypatch.setattr(kg.build, "schedule", lambda delay=0.0: queued.append(delay) or True)
    pipeline._schedule_kg_build()
    assert queued == [0.0]
    assert inspect.getsource(pipeline).count("_schedule_kg_build()") == 3, "定义 + 解析完成 + 续建完成"
    assert "_schedule_kg_build()" in inspect.getsource(cleanup).replace("def _schedule_kg_build", "")

    def boom(delay: float = 0.0) -> bool:
        raise RuntimeError("queue failed")

    monkeypatch.setattr(kg.build, "schedule", boom)
    pipeline._schedule_kg_build()
    cleanup._schedule_kg_build()               # 排队失败不外抛


def test_schedule_coalesces_and_does_not_lose_a_request_made_while_busy(corpus, monkeypatch):
    assert kg.build._state == {"queued": False, "running": False}
    started, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def fake_build(**kw):
        calls.append(1)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
        return {"n": len(calls)}

    monkeypatch.setattr(kg.build, "build_all", fake_build)
    assert _REAL_SCHEDULE() is True
    try:
        assert started.wait(5)
        assert _REAL_SCHEDULE() is True, "构建进行中再排队：记一笔，本轮结束后再算一遍"
        assert _REAL_SCHEDULE() is False, "已在排队不重复"
        release.set()
        assert _wait_until(lambda: kg.build._state == {"queued": False, "running": False})
    finally:
        release.set()
        _wait_until(lambda: not kg.build._state["running"])
    assert len(calls) == 2


def test_drain_runs_post_hooks_after_success_only(corpus, monkeypatch):
    seen: list = []

    def hook(stats: dict) -> None:
        seen.append(stats["papers"])

    def failing(stats: dict) -> None:
        raise RuntimeError("hook failed")

    kg.build.register_post_hook(hook)
    kg.build.register_post_hook(hook)          # 同一回调不重复登记
    kg.build.register_post_hook(failing)

    monkeypatch.setattr(kg.build, "build_all", lambda **kw: {"papers": 3})
    kg.build._state["queued"] = True
    kg.build._drain()                          # 失败的回调只记日志，不外抛
    assert seen == [3] and kg.build._state == {"queued": False, "running": False}

    def broken_build(**kw):
        raise RuntimeError("build failed")

    monkeypatch.setattr(kg.build, "build_all", broken_build)
    kg.build._state["queued"] = True
    kg.build._drain()                          # 构建失败不外抛，回调不跑
    assert seen == [3] and kg.build._state == {"queued": False, "running": False}


def test_startup_build_only_when_graph_missing_or_llm_pending(monkeypatch):
    queued: list = []
    monkeypatch.setattr(kg.build, "schedule", lambda delay=0.0: queued.append(delay) or True)
    monkeypatch.setattr(kg.build.store, "stats",
                        lambda: {"built": True, "llm_status": {"done": 3, "off": 1}})
    _REAL_STARTUP(delay_s=0)
    time.sleep(0.2)
    assert queued == [], "图已是最新 → 启动不重建"

    monkeypatch.setattr(kg.build.store, "stats", lambda: {"built": False, "llm_status": {}})
    _REAL_STARTUP(delay_s=0)
    assert _wait_until(lambda: len(queued) == 1) and queued == [0.0], "库里没有图 → 补建"

    queued.clear()
    monkeypatch.setattr(kg.build.store, "stats",
                        lambda: {"built": True, "llm_status": {"done": 2, "unavailable": 1}})
    _REAL_STARTUP(delay_s=0)
    assert _wait_until(lambda: len(queued) == 1), "有论文的二档当时不可用 → LLM 可用后补建"

    def broken() -> dict:
        raise RuntimeError("db locked")

    monkeypatch.setattr(kg.build.store, "stats", broken)
    _REAL_STARTUP(delay_s=0)                  # 启动期后台任务失败只记日志
    time.sleep(0.2)
