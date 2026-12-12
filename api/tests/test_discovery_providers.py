"""多源检索 Provider 录制响应测试（T3-5）：S2/OpenAlex 的 HTTP 协议层 + 去重链 +
断网回放缓存。此前这些只有 discover 端点的粗粒度打桩，provider 内部的
429 退避 / 缓存回放 / abstract_inverted_index 重组 / 三索引去重都没测过。
"""
from __future__ import annotations

import types

from app.rag import discovery as dv


def _resp(status=200, payload=None):
    return types.SimpleNamespace(
        status_code=status,
        raise_for_status=lambda: (_ for _ in ()).throw(
            Exception(f"http {status}")) if status >= 400 else None,
        json=lambda: payload or {})


# ---------- S2 provider ----------

def test_s2_provider_success_writes_cache(monkeypatch):
    payload = {"data": [
        {"title": "Attention Is All You Need", "year": 2017, "venue": "NeurIPS",
         "citationCount": 90000, "externalIds": {"DOI": "10.x/att", "ArXiv": "1706.03762"},
         "authors": [{"name": "A"}, {"name": "B"}],
         "openAccessPdf": {"url": "https://arxiv.org/pdf/1706.03762"},
         "abstract": "the transformer"}]}
    seen = {}
    monkeypatch.setattr(dv.httpx, "get",
                        lambda url, **kw: seen.update(url=url, kw=kw) or _resp(200, payload))
    monkeypatch.setattr(dv.time, "sleep", lambda *_: None)
    out = dv._s2_provider("transformer", limit=5)
    assert out["ok"] and out["source"] == "live"
    e = out["entries"][0]
    assert e["doi"] == "10.x/att" and e["arxiv_id"] == "1706.03762"
    assert e["pdf_url"].endswith("1706.03762")
    assert "graph/v1/paper/search" in seen["url"]
    assert seen["kw"]["params"]["limit"] == 5


def test_s2_provider_429_backoff_then_success(monkeypatch):
    state = {"n": 0}

    def flaky(url, **kw):
        state["n"] += 1
        return _resp(429) if state["n"] == 1 else _resp(200, {"data": []})

    monkeypatch.setattr(dv.httpx, "get", flaky)
    sleeps = []
    monkeypatch.setattr(dv.time, "sleep", sleeps.append)
    out = dv._s2_provider("q", 5)
    assert out["ok"] and state["n"] == 2 and sleeps == [2.0]


def test_s2_provider_offline_replays_cache(monkeypatch):
    def down(url, **kw):
        raise ConnectionError("network unreachable")

    monkeypatch.setattr(dv.httpx, "get", down)
    monkeypatch.setattr(dv, "_tool_cache_read",
                        lambda *a, **k: {"entries": [{"title": "cached", "sources": ["s2"]}]})
    out = dv._s2_provider("q", 5)
    assert out["ok"] and out["source"] == "cache_offline"
    assert out["entries"][0]["title"] == "cached"
    assert "ConnectionError" in (out["error"] or "")


def test_s2_provider_offline_no_cache_is_honest_failure(monkeypatch):
    monkeypatch.setattr(dv.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(ConnectionError("x")))
    monkeypatch.setattr(dv, "_tool_cache_read", lambda *a, **k: None)
    out = dv._s2_provider("q", 5)
    assert not out["ok"] and out["source"] == "none"


# ---------- OpenAlex provider ----------

def test_openalex_provider_reassembles_inverted_abstract(monkeypatch):
    inv = {"We": [0, 4], "propose": [1], "the": [2, 5], "Transformer": [3]}
    payload = {"results": [
        {"display_name": "Attention", "publication_year": 2017,
         "primary_location": {"source": {"display_name": "NeurIPS"},
                              "pdf_url": "https://pdf"},
         "doi": "https://doi.org/10.y/att", "cited_by_count": 7,
         "authorships": [{"author": {"display_name": "A V"}}],
         "abstract_inverted_index": inv}]}
    monkeypatch.setattr(dv.httpx, "get", lambda url, **kw: _resp(200, payload))
    out = dv._openalex_provider("attention", 5)
    assert out["ok"]
    e = out["entries"][0]
    assert e["abstract"] == "We propose the Transformer We the"
    assert e["venue"] == "NeurIPS" and e["doi"] == "10.y/att"


# ---------- 三索引去重链 ----------

def _e(**kw):
    base = {"title": "", "authors": [], "year": 0, "venue": "", "doi": "",
            "arxiv_id": "", "citation_count": 0, "abstract": "", "sources": [],
            "pdf_url": ""}
    base.update(kw)
    return base


def test_dedup_merges_by_doi_then_absorbs_fields():
    a = _e(title="Attention Is All You Need", doi="10.x/a", sources=["s2"],
           citation_count=5, venue="NeurIPS")
    b = _e(title="attention is all you need", doi="10.X/a", sources=["openalex"],
           citation_count=9, pdf_url="https://pdf", abstract="ab")
    out = dv._dedup([a, b])
    assert len(out) == 1
    g = out[0]
    assert g["sources"] == ["s2", "openalex"]
    assert g["citation_count"] == 9          # 引用数取最大
    assert g["pdf_url"] == "https://pdf"     # 非空字段互补


def test_dedup_merges_by_arxiv_and_title():
    a = _e(title="Attention", arxiv_id="1706.03762", sources=["arxiv"])
    b = _e(title="Attention", arxiv_id="1706.03762", sources=["s2"], doi="10.x/b")
    c = _e(title="ATTENTION!!", sources=["openalex"])   # title_norm 与 a 相同
    out = dv._dedup([a, b, c])
    assert len(out) == 1 and out[0]["sources"] == ["arxiv", "s2", "openalex"]


def test_dedup_keeps_distinct_papers():
    out = dv._dedup([_e(title="Paper One", doi="10.x/1"),
                     _e(title="Paper Two", doi="10.x/2")])
    assert len(out) == 2
