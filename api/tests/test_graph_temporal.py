"""图谱时序化（时序生态第 3 步）：边年份 / year_source 口径 / 无年份论文不报错。

口径：节点 year_source ∈ arxiv | pub_year | created | unknown（created=入库年，
时间语义按未知处理）；边 year = 引用方（source）年份，前端时间机/谱系推演用。
"""
from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_gt_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_PROVIDER"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"

from app import db
from app.agents.insights import _year_info, _year_of, enrich
from app.agents.tools import _citation_graph
from app.api_routes.graph_routes import _build_graph

_NOW = time.time()
_BLOCKED_HTTPX_POST_CALLS: list[str] = []


@pytest.fixture(autouse=True)
def _block_outbound_network(monkeypatch, request):
    """文件级密闭：socket 仅放行回环；httpx.post 换成抛错并计数的桩
    （Windows 同步 httpx 走 asyncio proactor，可能绕过 socket.connect）。"""
    import socket

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_connection = socket.create_connection

    def _host(address):
        return address[0] if isinstance(address, tuple) else ""

    def _connect(sock, address, *a, **kw):
        if _host(address) in ("127.0.0.1", "::1", "localhost"):
            return real_connect(sock, address, *a, **kw)
        raise AssertionError(f"测试禁止真实出网: {address}")

    def _connect_ex(sock, address, *a, **kw):
        if _host(address) in ("127.0.0.1", "::1", "localhost"):
            return real_connect_ex(sock, address, *a, **kw)
        raise AssertionError(f"测试禁止真实出网: {address}")

    def _create_connection(address, *a, **kw):
        if _host(address) in ("127.0.0.1", "::1", "localhost"):
            return real_create_connection(address, *a, **kw)
        raise AssertionError(f"测试禁止真实出网: {address}")

    def _stub_post(url, *args, **kwargs):
        _BLOCKED_HTTPX_POST_CALLS.append(str(url))
        raise httpx.ConnectError(f"测试禁止真实出网: httpx.post {url}")

    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _connect_ex)
    monkeypatch.setattr(socket, "create_connection", _create_connection)
    monkeypatch.setattr(httpx, "post", _stub_post)
    before = len(_BLOCKED_HTTPX_POST_CALLS)
    yield
    n = len(_BLOCKED_HTTPX_POST_CALLS) - before
    if n:
        print(f"\n[A4f] httpx.post stub intercepted {n} call(s) in {request.node.name}")

PAPERS = {
    "pE": {"title": "Temporal Core Paper", "arxiv_id": "1711.99999", "created": 1700000000},
    "pF": {"title": "Citing Successor", "arxiv_id": "1810.00001", "created": 1700000000},
    "pG": {"title": "No Metadata Textbook", "arxiv_id": "", "created": _NOW},   # 入库=今年
}
REFS = [("pF", 1, "Temporal Core Paper", "", "pE")]


@pytest.fixture(scope="module", autouse=True)
def _seed():
    db.init_db()
    with db.tx() as c:
        for pid, p in PAPERS.items():
            c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,arxiv_id,"
                      "created_at,meta_json) VALUES(?,?,?,?,?,?,?)",
                      (pid, p["title"], "", f"h_{pid}", p["arxiv_id"], p["created"], "{}"))
        for i, (src, idx, t, aid, _tgt) in enumerate(REFS):
            c.execute('INSERT OR REPLACE INTO "references"(id,paper_id,idx,raw,title,arxiv_id)'
                      " VALUES(?,?,?,?,?,?)", (f"r_{src}_{i}", src, idx, t, t, aid))
    yield
    with db.tx() as c:
        for pid in PAPERS:
            c.execute("DELETE FROM papers WHERE id=?", (pid,))
            c.execute('DELETE FROM "references" WHERE paper_id=?', (pid,))


# ---------- _year_info 口径 ----------

def test_year_info_sources():
    y, src = _year_info({"arxiv_id": "1706.03762", "pub_year": 0, "created_at": _NOW})
    assert (y, src) == (2017, "arxiv"), "arXiv 编号优先"
    y, src = _year_info({"arxiv_id": "", "pub_year": 2023, "created_at": _NOW})
    assert (y, src) == (2023, "pub_year")
    y, src = _year_info({"arxiv_id": "", "pub_year": 0, "created_at": _NOW})
    assert src == "created", "入库年有来源标记（created）"
    y, src = _year_info({})
    assert y is None and src == "unknown"
    # 薄封装一致性
    assert _year_of({"arxiv_id": "1810.04805"}) == 2018
    assert _year_of({}) is None


# ---------- enrich：节点 year_source ----------

def test_enrich_nodes_carry_year_source():
    g = _citation_graph(list(PAPERS))
    out = enrich(g)
    by_id = {(n.get("paper_id") or n.get("id")): n for n in out["nodes"]}
    assert by_id["pE"]["year"] == 2017 and by_id["pE"]["year_source"] == "arxiv"
    assert by_id["pG"]["year"] is None or by_id["pG"]["year_source"] == "created", \
        "无元数据论文：入库年来源必须标 created（时间语义按未知处理）"


# ---------- 边年份 ----------

def test_build_graph_edges_carry_citing_year():
    ids = ["pF", "pE"]
    g = _build_graph(ids, weighted=False)
    e = next(e for e in g["edges"] if {e["source"], e["target"]} == {"pF", "pE"})
    assert e["year"] == 2018, "边年份 = 引用方（source）年份"


def test_build_graph_no_year_paper_no_crash():
    """无年份论文（入库年 source）参与构图不报错；边年份如实为入库年或 None。"""
    ids = ["pG", "pF"]
    g = _build_graph(ids, weighted=False)
    assert isinstance(g.get("edges"), list)
    for e in g["edges"]:
        assert "year" in e, "边统一带 year 键（值可能为入库年/None）"


# ---------- 与 timewindow 口径一致性 ----------

def test_year_source_semantics_match_timewindow():
    """insights._year_info 与 rag.timewindow._paper_year_info 的年份一致；
    差异仅在 created 终点：insights 如实标来源、timewindow 视为未知（None）。"""
    from app.rag.timewindow import _paper_year_info
    row = {"arxiv_id": "2005.14165", "pub_year": 0}
    y1, _ = _year_info({"arxiv_id": "2005.14165", "created_at": None})
    y2, _ = _paper_year_info(row)
    assert y1 == y2 == 2020
    row_created = {"arxiv_id": "", "pub_year": 0}
    y3, src3 = _year_info({"arxiv_id": "", "pub_year": 0, "created_at": 1700000000})
    y4, src4 = _paper_year_info(row_created)
    assert y3 == 2023 and src3 == "created"
    assert y4 is None and src4 == "unknown", "timewindow 口径：入库年=未知"
