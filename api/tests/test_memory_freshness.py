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
    with db.tx() as c:
        c.execute("DELETE FROM papers WHERE id IN ('fpA','fpB')")
        c.execute("DELETE FROM memory_events WHERE user_id=?", (U,))
        c.execute("DELETE FROM trace_events WHERE conversation_id LIKE ?", (f"{CONV}%",))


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
    """旧事件无 e_papers → 经 trace_store 回查 final.anchors（含年份）。"""
    hyp = store.add_event("hypothesis", "我假设回查链路可以覆盖旧会话事件",
                          user_id=U, conversation_id=CONV, turn=2,
                          thread_id=f"{CONV}:2", source="rule")   # 无 meta.e_papers
    trace_store.append_trace(
        f"{CONV}:2", CONV, 2, "回查问题", "done",
        [("final", {"anchors": {"E1": {"paper_id": "fpA", "year": 2017,
                                       "page": 1, "section_path": "s", "paper_label": "",
                                       "bbox": [], "chunk_id": "", "block_ids": []}},
                    "answer": "x", "claims": [], "mode": "generative"})])
    brief = briefing.build_brief(user_id=U, use_judge=False)
    item = next(i for i in brief["items"] if i["hypothesis"]["id"] == hyp["id"])
    fr = item.get("evidence_freshness")
    assert fr and fr["years"] == [2017, 2017], "旧事件经 trace 回查得到年份画像"


def test_brief_no_papers_field_absent():
    """无 e_papers 且 trace 查不到 → 字段缺省（前端行自动隐藏，不冒充）。"""
    hyp = store.add_event("hypothesis", "我假设无证据的假设不带时效行",
                          user_id=U, conversation_id="mf_none", turn=1,
                          thread_id="mf_none_missing:1", source="rule")
    brief = briefing.build_brief(user_id=U, use_judge=False)
    item = next(i for i in brief["items"] if i["hypothesis"]["id"] == hyp["id"])
    assert "evidence_freshness" not in item
