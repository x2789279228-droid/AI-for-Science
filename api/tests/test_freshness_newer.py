"""cited_by_newer 口径与 library_years 缓存（评审 C3/C4/C5）。

C3：cited_by_newer 复用引用图谱的匹配逻辑（agents.tools._citation_graph）——
带标点标题（title_norm 与原文两侧口径不同）、带 vN 的 arXiv 编号均被计入；
引用方年份未知不计入。C4：读库失败返回空且不写缓存。C5：数据版本变化后缓存失效。
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_fn_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_PROVIDER"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"

from app import cache, db
from app.rag import timewindow


@pytest.fixture(scope="module")
def fn_papers() -> dict[str, str]:
    """五篇：2017 / 2023（无 arXiv）/ 2020（vN 编号）/ 无年份 / 2019。

    arXiv 编号避开其他测试模块的真实语料（e2e 用 1706.03762 等走完整解析管线）；
    created_at 取未来大值——_citation_graph 的版本族 canonical 合并「最新 created_at
    胜出」，防止先跑的模块用同 arXiv 基 id 抢走 canonical 导致边被重映射。
    复检低12：模块结束**清理种子行**——不再往共享测试库留数据。
    """
    import time as _time
    fresh_created = str(_time.time() + 9999.0)
    db.init_db()
    with db.tx() as conn:
        conn.execute("INSERT OR REPLACE INTO papers (id,title,arxiv_id,pub_year,file_path,"
                     "file_hash,page_count,docir_path,version,supersedes,created_at,meta_json) "
                     "VALUES "
                     "('p17','Self-Attention Networks','1711.00001','','h1','f1',1,'','','',?,'{}'),"
                     "('p23','A Survey of Transformer','','2023','h2','f2',1,'','','',?,'{}'),"
                     "('pv','Vision Transformer','2004.04012v2','','h3','f3',1,'','','',?,'{}'),"
                     "('pu','Undated Paper','','','h4','f4',1,'','','',?,'{}'),"
                     "('p19','Older Citer','1911.00002','','h5','f5',1,'','','',?,'{}')",
                     tuple([fresh_created] * 5))
        # 引用边（与 /api/graph 同源口径 agents.tools._citation_graph；注意图谱按
        # 无向键去重——同一论文对的引用行只保留先处理的一条，测试数据不复用论文对）：
        conn.execute('INSERT OR REPLACE INTO "references" (id,paper_id,idx,raw,title,arxiv_id) '
                     "VALUES "
                     # p23→p17：标题两侧同为原文小写可命中；title_norm 归一后不等
                     # （旧实现 title_norm 对 papers.title 小写 → 错配漏计，评审 C3）
                     "('r1','p23',1,'…','Self-Attention Networks',''),"
                     # p23→pv：带 vN 的 arXiv 编号两侧同形（编号不丢）
                     "('r2','p23',2,'…','','2004.04012v2'),"
                     # pu→p19：引用方年份未知 → 不计入（不猜更晚）
                     "('r3','pu',1,'…','Older Citer',''),"
                     # p19→p23：引用方更早 → 不计入 cited_by_newer
                     "('r4','p19',1,'…','A Survey of Transformer','')")
    yield {"p17": "2017", "p23": "2023", "pv": "2020", "pu": "unknown", "p19": "2019"}
    # teardown：清掉本模块种子的论文与引用行（session 库跨模块共享；缓存由
    # conftest 的 autouse 隔离 fixture 逐测试清空，无需手动 bump）
    timewindow._years_cache.clear()
    timewindow._cg_cache.clear()
    with db.tx() as conn:
        conn.execute('DELETE FROM "references" WHERE paper_id IN '
                     "('p17','p23','pv','pu','p19')")
        conn.execute("DELETE FROM papers WHERE id IN ('p17','p23','pv','pu','p19')")


def _fresh_info() -> dict[str, dict]:
    timewindow._cg_cache.clear()
    timewindow._years_cache.clear()
    return timewindow.freshness_for(["p17", "p23", "pv", "pu", "p19"])


def test_cited_by_newer_punctuated_title_counted(fn_papers):
    """带标点差异的标题（title_norm ≠ title.lower()）经引用图谱口径被计入。"""
    info = _fresh_info()
    assert info["p17"]["cited_by_newer"] == 1, "p23(2023) 更晚引用 p17（标题口径）"
    assert info["p23"]["cited_by_newer"] == 0, "引用方更早（2019）不计"
    assert info["pu"]["cited_by_newer"] == 0


def test_cited_by_newer_versioned_arxiv_counted(fn_papers):
    """带 vN 的 arXiv 编号两侧同形即计入（编号不丢）。"""
    info = _fresh_info()
    assert info["pv"]["cited_by_newer"] == 1, "p23 经 2004.04012v2 编号命中 pv（2023>2020）"


def test_cited_by_newer_unknown_citer_excluded(fn_papers):
    """引用方年份未知不计入——不猜更晚。"""
    info = _fresh_info()
    assert info["p19"]["cited_by_newer"] == 0, "pu 年份未知，其引用边不计"


def test_cited_by_newer_matches_graph_edges(fn_papers):
    """口径一致性：cited_by_newer 计数的边来自 _citation_graph——与 /api/graph 同源。
    （金标口径：sum(cited_by_newer) == 图谱中引用方更晚的边数。）"""
    from app.agents.tools import _citation_graph
    timewindow._cg_cache.clear()
    timewindow._years_cache.clear()
    ids = [r["id"] for r in db.query("SELECT id FROM papers WHERE status='active'")]
    edges = _citation_graph(ids)["edges"]
    years = timewindow.library_years()
    newer_edges = [e for e in edges
                   if (years.get(e["source"], (None, ""))[0] or 0)
                   and (years.get(e["target"], (None, ""))[0] or 0)
                   and years[e["source"]][0] > years[e["target"]][0]]
    info = timewindow.freshness_for(ids)
    assert sum(v["cited_by_newer"] for v in info.values()) == len(newer_edges)


def test_library_years_recovers_after_failure(monkeypatch, fn_papers):
    """评审 C4：读库失败 → 返回空且**不写缓存**；恢复后下一次调用立即拿到年份
    （不会被钉死在空结果上直到数据版本变化）。"""
    timewindow._years_cache.clear()
    import app.db as app_db
    real_query = app_db.query
    state = {"fail": True}

    def flaky(*a, **k):
        if state["fail"]:
            raise RuntimeError("db down")
        return real_query(*a, **k)

    monkeypatch.setattr(app_db, "query", flaky)
    assert timewindow.library_years() == {}
    assert timewindow._years_cache.get(cache.get_revision()) is None, "失败结果不得入缓存"
    state["fail"] = False
    years = timewindow.library_years()
    assert years.get("p17", (None, ""))[0] == 2017, "恢复后立即读到真实年份"


def test_library_years_cache_invalidated_on_revision_bump(monkeypatch, fn_papers):
    """评审 C5：数据版本变化后缓存失效（bump → 重新读库拿到新值）。"""
    timewindow._years_cache.clear()
    years1 = timewindow.library_years()
    assert years1["p23"] == (2023, "pub_year")
    # bump 数据版本（重新解析/回填路径都走这里）→ 缓存必须重建
    with db.tx() as conn:
        conn.execute("UPDATE papers SET pub_year=2024 WHERE id='p23'")
    cache.bump_revision()
    years2 = timewindow.library_years()
    assert years2["p23"] == (2024, "pub_year"), "bump 后新读到的 pub_year 生效"


def test_citation_graph_reads_references_once(fn_papers, monkeypatch):
    """N+1 收口：_citation_graph 取多篇时 references 只查一次（≤400 篇一块），
    且结果与原「逐篇 ORDER BY idx」实现逐行一致（顺序含在内）。"""
    from app.agents import tools

    ids = list(fn_papers)
    real = db.query
    seen = {"refs": 0}

    def counting(sql, *a, **k):
        if 'FROM "references"' in sql:
            seen["refs"] += 1
        return real(sql, *a, **k)

    monkeypatch.setattr(db, "query", counting)
    tools._citation_graph(ids)
    assert seen["refs"] == 1, f"references 查询应为 1 次（实测 {seen['refs']}）"

    fetched = tools._reference_rows_by_paper(ids)
    for pid in ids:   # 对照：旧的逐篇查询
        legacy = [(r["paper_id"], r["title"], r["arxiv_id"]) for r in real(
            'SELECT paper_id, title, arxiv_id FROM "references" WHERE paper_id=? ORDER BY idx',
            (pid,))]
        assert [(r["paper_id"], r["title"], r["arxiv_id"]) for r in fetched.get(pid, [])] == legacy
