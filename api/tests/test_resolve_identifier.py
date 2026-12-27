"""多源发现纯函数补测（A4）：标识符精确解析、参考文献列表解析、倒排摘要还原、
去重合并、元数据批量补全、多源并行检索边界。全程离线，HTTP 边界打桩 + socket 拦截。"""
from __future__ import annotations

import sys
import types

import pytest

from app.rag import discovery as dv


@pytest.fixture(autouse=True)
def _block_outbound_network(monkeypatch):
    """密闭：非本机回环的 socket 连接立即失败（本文件所有 HTTP 均在 httpx 层打桩）。"""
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

    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _connect_ex)
    monkeypatch.setattr(socket, "create_connection", _create_connection)


class _Resp:
    def __init__(self, payload=None, status=200, *, exc=None):
        self._payload = payload
        self.status_code = status
        self._exc = exc

    def raise_for_status(self):
        if self._exc is not None:
            raise self._exc
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")

    def json(self):
        return self._payload if self._payload is not None else {}


def _paper(title="Paper", *, doi="", arxiv="", citations=7, venue="NeurIPS",
           year=2020, abstract="an abstract", pdf="https://pdf/x", authors=None):
    return {
        "title": title, "year": year, "venue": venue, "citationCount": citations,
        "externalIds": {"DOI": doi, "ArXiv": arxiv}, "abstract": abstract,
        "openAccessPdf": {"url": pdf} if pdf else {},
        "authors": [{"name": a} for a in (authors if authors is not None else ["A"])],
    }


def _entry(**kw):
    base = {"title": "", "authors": [], "year": 0, "venue": "", "doi": "",
            "arxiv_id": "", "citation_count": 0, "abstract": "", "sources": [],
            "pdf_url": ""}
    base.update(kw)
    return base


# ---------- resolve_identifier ----------

def test_resolve_identifier_arxiv_variants_normalize_to_s2_path(monkeypatch):
    """arXiv 编号的裸 id / 版本号 / arXiv: 前缀 / abs 与 pdf URL 都归一成 ARXIV:编号。"""
    seen: list[str] = []

    def fake_get(url, **kw):
        seen.append(url)
        return _Resp(_paper(title="Attention", arxiv="1706.03762"))

    monkeypatch.setattr(dv.httpx, "get", fake_get)
    variants = [
        "1706.03762",
        " 1706.03762v7 ",
        "arXiv:1706.03762v7",
        "ARXIV: 1706.03762V7",
        "https://arxiv.org/abs/1706.03762",
        "https://arxiv.org/pdf/1706.03762v7.pdf",
    ]
    for raw in variants:
        out = dv.resolve_identifier(arxiv_id=raw)
        assert out["ok"] is True and out["source"] == "s2"
        assert out["entries"][0]["title"] == "Attention"
        assert seen[-1].endswith("/paper/ARXIV:1706.03762"), (raw, seen[-1])


def test_resolve_identifier_doi_strips_whitespace(monkeypatch):
    """DOI 前后空白被去掉，URL 携带 DOI:<clean>，S2 字段映射完整。"""
    seen = {}

    def fake_get(url, **kw):
        seen["url"] = url
        return _Resp(_paper(title="BERT", doi="10.18653/v1/N19-1423",
                            arxiv="1810.04805", citations=30000))

    monkeypatch.setattr(dv.httpx, "get", fake_get)
    out = dv.resolve_identifier(doi=" 10.18653/v1/N19-1423 ")
    assert seen["url"].endswith("/paper/DOI:10.18653/v1/N19-1423")
    assert out["ok"] and out["source"] == "s2"
    e = out["entries"][0]
    assert e["arxiv_id"] == "1810.04805" and e["citation_count"] == 30000


def test_resolve_identifier_title_prefers_exact_norm_match(monkeypatch):
    """标题解析：大小写/标点归一后完全相等的候选优先，不被相似标题带偏。"""
    payload = {"data": [
        _paper(title="Attention Is All You Need (Extended Version)", doi="10.1/x"),
        _paper(title="attention is all you need", doi="10.1/exact"),
    ]}
    monkeypatch.setattr(dv.httpx, "get", lambda url, **kw: _Resp(payload))
    out = dv.resolve_identifier(title=" Attention Is All You Need! ")
    assert out["ok"] and out["source"] == "s2"
    assert [e["doi"] for e in out["entries"]] == ["10.1/exact"]


def test_resolve_identifier_title_without_exact_returns_first_candidate(monkeypatch):
    """标题无精确匹配但 S2 有候选时，回退第一条候选（不丢结果）。"""
    payload = {"data": [_paper(title="Attention Is All You Need", doi="10.1/first"),
                        _paper(title="Another Paper", doi="10.1/second")]}
    monkeypatch.setattr(dv.httpx, "get", lambda url, **kw: _Resp(payload))
    out = dv.resolve_identifier(title="transformer architecture")
    assert out["ok"] and len(out["entries"]) == 1
    assert out["entries"][0]["doi"] == "10.1/first"


def test_resolve_identifier_title_no_candidates_is_not_found(monkeypatch):
    """S2 标题检索返回空列表 → 如实 not_found（不发起 OpenAlex 请求）。"""
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        return _Resp({"data": []})

    monkeypatch.setattr(dv.httpx, "get", fake_get)
    out = dv.resolve_identifier(title="不存在的神奇论文")
    assert out == {"ok": False, "error": "not_found"}
    assert len(calls) == 1


def test_resolve_identifier_no_arguments_returns_not_found_without_http(monkeypatch):
    """title/doi/arxiv_id 全空：直接 not_found，零网络调用。"""
    monkeypatch.setattr(dv.httpx, "get",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应发请求")))
    assert dv.resolve_identifier() == {"ok": False, "error": "not_found"}


def test_resolve_identifier_s2_failure_falls_back_to_openalex_doi(monkeypatch):
    """S2 异常时按 DOI 回退 OpenAlex filter，并映射工作条目全部字段。"""
    seen = []
    work = {
        "display_name": "Attention Is All You Need", "publication_year": 2017,
        "primary_location": {"source": {"display_name": "NeurIPS"},
                             "pdf_url": "https://oa/pdf"},
        "doi": "https://doi.org/10.1/x", "cited_by_count": 42,
        "abstract_inverted_index": {"We": [0], "propose": [1], "attention": [2]},
    }

    def fake_get(url, **kw):
        seen.append((url, kw.get("params")))
        if "semanticscholar" in url:
            raise ConnectionError("s2 down")
        return _Resp({"results": [work]})

    monkeypatch.setattr(dv.httpx, "get", fake_get)
    out = dv.resolve_identifier(doi="10.1/x")
    assert out["ok"] and out["source"] == "openalex"
    assert seen[-1][0].startswith("https://api.openalex.org/works")
    assert seen[-1][1]["filter"] == "doi:10.1/x"
    e = out["entries"][0]
    assert e["title"] == "Attention Is All You Need" and e["year"] == 2017
    assert e["venue"] == "NeurIPS" and e["doi"] == "10.1/x"
    assert e["citation_count"] == 42 and e["abstract"] == "We propose attention"
    assert e["sources"] == ["openalex"] and e["pdf_url"] == "https://oa/pdf"
    assert e["authors"] == [] and e["arxiv_id"] == ""


def test_resolve_identifier_s2_failure_falls_back_to_openalex_title(monkeypatch):
    """S2 异常时标题回退 OpenAlex search；工作条目缺字段用空值兜底。"""
    seen = []
    work = {"display_name": "Title X", "publication_year": None, "doi": None,
            "cited_by_count": None, "primary_location": None,
            "abstract_inverted_index": None}

    def fake_get(url, **kw):
        seen.append((url, kw.get("params")))
        if "semanticscholar" in url:
            raise TimeoutError("s2 timeout")
        return _Resp({"results": [work]})

    monkeypatch.setattr(dv.httpx, "get", fake_get)
    out = dv.resolve_identifier(title="Title X")
    assert out["ok"] and out["source"] == "openalex"
    assert seen[-1][1]["search"] == "Title X"
    e = out["entries"][0]
    assert e["title"] == "Title X" and e["year"] == 0 and e["venue"] == ""
    assert e["doi"] == "" and e["abstract"] == "" and e["pdf_url"] == ""


def test_resolve_identifier_s2_and_openalex_both_fail_reports_both(monkeypatch):
    """S2 与 OpenAlex 都异常时返回两个异常类型的合并错误信息。"""

    def fake_get(url, **kw):
        if "semanticscholar" in url:
            raise OSError("s2 down")
        raise ValueError("oa down")

    monkeypatch.setattr(dv.httpx, "get", fake_get)
    out = dv.resolve_identifier(doi="10.1/x")
    assert out == {"ok": False, "error": "s2:OSError; openalex:ValueError"}


def test_resolve_identifier_arxiv_only_s2_failure_skips_unfiltered_openalex(monkeypatch):
    """仅 arXiv id 且 S2 异常：不得发起无过滤 OpenAlex 查询冒充命中，如实返回失败。"""
    urls = []

    def fake_get(url, **kw):
        urls.append(url)
        raise OSError("s2 down")

    monkeypatch.setattr(dv.httpx, "get", fake_get)
    out = dv.resolve_identifier(arxiv_id="1706.03762")
    assert out == {"ok": False, "error": "s2:OSError"}
    assert len(urls) == 1 and "semanticscholar" in urls[0]


def test_resolve_identifier_openalex_empty_results_returns_not_found(monkeypatch):
    """S2 异常且 OpenAlex 无结果 → not_found。"""

    def fake_get(url, **kw):
        if "semanticscholar" in url:
            raise ConnectionError("s2 down")
        return _Resp({"results": []})

    monkeypatch.setattr(dv.httpx, "get", fake_get)
    assert dv.resolve_identifier(doi="10.1/none") == {"ok": False, "error": "not_found"}


# ---------- _abstract_from_inverted ----------

def test_abstract_from_inverted_none_and_empty_return_empty_string():
    """倒排索引为 None/{} 时返回空串。"""
    assert dv._abstract_from_inverted(None) == ""
    assert dv._abstract_from_inverted({}) == ""


def test_abstract_from_inverted_reorders_and_truncates_600(monkeypatch):
    """倒排索引按位置还原原文；超过 600 字符截断到 600。"""
    inv = {"Transformer": [3], "the": [2, 5], "propose": [1], "We": [0, 4]}
    assert dv._abstract_from_inverted(inv) == "We propose the Transformer We the"
    long_inv = {"abcdefghij": list(range(80))}
    out = dv._abstract_from_inverted(long_inv)
    assert len(out) == 600
    assert out == " ".join(["abcdefghij"] * 80)[:600]


# ---------- parse_reference_list ----------

def test_parse_reference_list_empty_text_returns_empty_kind():
    """空串/纯空白 → kind=empty 且无条目。"""
    assert dv.parse_reference_list("") == {"kind": "empty", "items": []}
    assert dv.parse_reference_list("  \n\t ") == {"kind": "empty", "items": []}


def test_parse_reference_list_bibtex_extracts_title_year_doi_arxiv():
    """BibTeX：标题/年份/DOI/URL 或 eprint 中的 arXiv id 解析成字段；非数字年份回落 0。"""
    bib = """@article{vaswani17,
  title = {Attention Is All You Need},
  author = {Vaswani, Ashish},
  year = {2017},
  journal = {NeurIPS},
  url = {https://arxiv.org/abs/1706.03762v7}
}
@inproceedings{devlin19,
  title = {BERT: Pre-training},
  author = {Devlin, Jacob},
  year = {n.d.},
  doi = {10.18653/v1/N19-1423},
  eprint = {1810.04805v2}
}"""
    out = dv.parse_reference_list(bib)
    assert out["kind"] == "bibtex" and len(out["items"]) == 2
    first, second = out["items"]
    assert first["title"] == "Attention Is All You Need" and first["year"] == 2017
    assert first["arxiv_id"] == "1706.03762" and first["doi"] == ""
    assert first["raw"] == "Attention Is All You Need"
    assert second["title"] == "BERT: Pre-training" and second["year"] == 0
    assert second["doi"] == "10.18653/v1/N19-1423"
    assert second["arxiv_id"] == "1810.04805"


def test_parse_reference_list_bibtex_exception_falls_back_to_plain(monkeypatch):
    """BibTeX 解析器抛异常 → 回退纯文本逐行解析（不丢用户粘贴内容）。"""
    fake_mod = types.SimpleNamespace(
        parse_string=lambda text: (_ for _ in ()).throw(ValueError("bad bibtex")))
    monkeypatch.setitem(sys.modules, "bibtexparser", fake_mod)
    out = dv.parse_reference_list("@article{x, title={A Paper Title}}")
    assert out["kind"] == "plain" and len(out["items"]) == 1
    assert out["items"][0]["title"] == "@article{x, title={A Paper Title}}"


def test_parse_reference_list_bibtex_v1_api_supported(monkeypatch):
    """bibtexparser 1.x 无 parse_string 时走 loads() 兼容分支。"""
    legacy_entries = [{"title": "Legacy Bib", "year": "2021",
                       "doi": "10.1/legacy", "eprint": "2001.00001v3"}]
    fake_mod = types.SimpleNamespace(
        loads=lambda text: types.SimpleNamespace(entries=legacy_entries))
    monkeypatch.setitem(sys.modules, "bibtexparser", fake_mod)
    out = dv.parse_reference_list("@article{k, title={Legacy Bib}}")
    assert out["kind"] == "bibtex" and len(out["items"]) == 1
    it = out["items"][0]
    assert it["title"] == "Legacy Bib" and it["year"] == 2021
    assert it["doi"] == "10.1/legacy" and it["arxiv_id"] == "2001.00001"


def test_parse_reference_list_ris_multiple_records_and_invalid_year():
    """RIS：多记录逐条产出；PY 非数字回落 0；缺少 TI/DO 的记录保留空字段。"""
    ris = ("TY  - JOUR\n"
           "TI  - First Paper\n"
           "AU  - Someone Else\n"
           "DO  - 10.1/a\n"
           "PY  - 2020/05/01\n"
           "ER  -\n"
           "TY  - CONF\n"
           "TI  - Second Paper\n"
           "PY  - n.d.\n"
           "ER  -\n")
    out = dv.parse_reference_list(ris)
    assert out["kind"] == "ris" and len(out["items"]) == 2
    first, second = out["items"]
    assert first["title"] == "First Paper" and first["raw"] == "First Paper"
    assert first["doi"] == "10.1/a" and first["year"] == 2020
    assert second["title"] == "Second Paper" and second["doi"] == ""
    assert second["year"] == 0


def test_parse_reference_list_plain_doi_arxiv_title_and_short_line():
    """纯文本：逐行抽 DOI/arXiv（含 URL/版本/前缀），标题行整体作 title，短行跳过。"""
    plain = ("10.1109/CVPR.2016.90\n"
             "https://arxiv.org/abs/1810.04805v2\n"
             "arXiv:1706.03762v7\n"
             "Devlin J. BERT: Pre-training. NAACL, 2019.\n"
             "12345\n"
             "\n")
    out = dv.parse_reference_list(plain)
    assert out["kind"] == "plain" and len(out["items"]) == 4
    doi_line, url_line, pref_line, title_line = out["items"]
    assert doi_line["doi"] == "10.1109/CVPR.2016.90" and doi_line["title"] == ""
    assert url_line["arxiv_id"] == "1810.04805" and url_line["doi"] == ""
    assert pref_line["arxiv_id"] == "1706.03762" and pref_line["title"] == ""
    assert title_line["title"] == "Devlin J. BERT: Pre-training. NAACL, 2019."
    assert title_line["raw"] == title_line["title"] and title_line["year"] == 0
    assert title_line["doi"] == "" and title_line["arxiv_id"] == ""


def test_parse_reference_list_at_sign_without_entry_stays_plain():
    """含 @ 但不是 @type{ 的文本（如邮箱）不误判 BibTeX。"""
    out = dv.parse_reference_list("Contact author at a@b.com for the preprint")
    assert out["kind"] == "plain" and len(out["items"]) == 1


# ---------- _dedup ----------

def test_dedup_absorbs_missing_fields_and_registers_all_identifiers():
    """去重链：DOI 命中后补齐 arxiv_id 并登记该索引，第三条按 arxiv 命中，第四条按标题命中。"""
    a = _entry(title="Attention Is All You Need", doi="10.X/A", sources=["s2"],
               citation_count=None, year=0, authors=["A"], venue="")
    b = _entry(title="完全不同", doi="10.x/a", arxiv_id="1706.03762",
               sources=["s2", "openalex"], citation_count=12, year=2017,
               authors=["A", "B"], venue="NeurIPS", pdf_url="https://pdf",
               abstract="abs")
    c = _entry(title="另一个标题", arxiv_id="1706.03762", sources=["arxiv"],
               citation_count=3)
    d = _entry(title="ATTENTION IS ALL YOU NEED!!!", doi="10.y/other",
               arxiv_id="9999.99999", sources=["crossref"], citation_count=20,
               year=2018, authors=["A", "B", "C"])
    out = dv._dedup([a, b, c, d])
    assert len(out) == 1
    m = out[0]
    assert m["doi"] == "10.X/A" and m["arxiv_id"] == "1706.03762"
    assert m["venue"] == "NeurIPS" and m["pdf_url"] == "https://pdf"
    assert m["abstract"] == "abs" and m["year"] == 2017
    assert m["authors"] == ["A", "B", "C"] and m["citation_count"] == 20
    assert m["sources"] == ["s2", "openalex", "arxiv", "crossref"]
    assert m["title"] == "Attention Is All You Need"


def test_dedup_keeps_distinct_when_doi_differs_and_title_norm_differs():
    """DOI 与归一标题都不同 → 保持两条，不被引用数等字段误并。"""
    out = dv._dedup([
        _entry(title="Paper One", doi="10.1/one", sources=["s2"]),
        _entry(title="Paper Two", doi="10.1/two", sources=["openalex"]),
    ])
    assert [m["doi"] for m in out] == ["10.1/one", "10.1/two"]


# ---------- provider 适配与 search_multi ----------

def test_arxiv_provider_maps_entries_and_labels_live_vs_cache(monkeypatch):
    """_arxiv_provider：arXiv 条目映射到统一候选；source 非 live 标 cache，错误透传。"""
    from app.agents import tools as tools_mod

    calls = {"n": 0}

    def fake_arxiv(query, max_results=5):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"ok": True, "source": "cache_offline", "entries": [{
                "title": "T", "authors": ["A"], "published": "2024-01-15T00:00:00Z",
                "arxiv_id": "2401.12345", "abstract": "Abs", "pdf_url": "https://pdf"}]}
        if calls["n"] == 2:
            return {"ok": True, "source": "live", "entries": [{"title": "T2"}]}
        return {"ok": False, "source": "none", "error": "arxiv down"}

    monkeypatch.setattr(tools_mod, "_arxiv_search", fake_arxiv)
    out1 = dv._arxiv_provider("q", 4)
    assert out1["ok"] and out1["source"] == "cache_offline"
    e = out1["entries"][0]
    assert e["title"] == "T" and e["year"] == "2024"
    assert e["arxiv_id"] == "2401.12345" and e["sources"] == ["arxiv(cache)"]
    assert e["pdf_url"] == "https://pdf" and e["citation_count"] is None
    out2 = dv._arxiv_provider("q", 4)
    assert out2["entries"][0]["sources"] == ["arxiv(live)"]
    out3 = dv._arxiv_provider("q", 4)
    assert out3["ok"] is False and out3["error"] == "arxiv down"
    assert out3["source"] == "none" and out3["entries"] == []


def test_openalex_provider_failure_replays_cache_then_honest_failure(monkeypatch):
    """OpenAlex 请求异常：有缓存回放 cache_offline；无缓存如实 ok=False。"""
    monkeypatch.setattr(dv.httpx, "get",
                        lambda url, **kw: (_ for _ in ()).throw(ConnectionError("down")))
    seen = []

    def fake_read(kind, query):
        seen.append((kind, query))
        return {"entries": [{"title": "cached"}]}

    monkeypatch.setattr(dv, "_tool_cache_read", fake_read)
    out = dv._openalex_provider("q", 5)
    assert out["ok"] and out["source"] == "cache_offline"
    assert out["entries"][0]["title"] == "cached"
    assert seen == [("openalex", "q")] and "ConnectionError" in out["error"]

    monkeypatch.setattr(dv, "_tool_cache_read", lambda *a, **k: None)
    out2 = dv._openalex_provider("q", 5)
    assert out2["ok"] is False and out2["source"] == "none"
    assert out2["entries"] == [] and "ConnectionError" in out2["error"]


def test_search_multi_skips_unknown_sources_and_isolates_provider_exception(monkeypatch):
    """未知源名被忽略；单源抛异常不拖垮其余，per_source 如实记录失败。"""
    called = []
    monkeypatch.setattr(dv, "_arxiv_provider", lambda q, l: (
        called.append("arxiv") or {"ok": True, "source": "live", "entries": [
            _entry(title="Paper A", arxiv_id="2301.00001", sources=["arxiv(live)"])]}))
    monkeypatch.setattr(dv, "_s2_provider", lambda q, l: (
        called.append("s2") or (_ for _ in ()).throw(RuntimeError("s2 crashed"))))
    monkeypatch.setattr(dv, "_openalex_provider", lambda q, l: (
        called.append("openalex") or {"ok": True, "source": "live", "entries": []}))
    r = dv.search_multi("transformer", ["bogus", "arxiv", "s2"])
    assert sorted(called) == ["arxiv", "s2"]
    assert set(r["per_source"]) == {"arxiv", "s2"}
    assert r["per_source"]["arxiv"] == {"ok": True, "source": "live", "error": ""}
    assert r["per_source"]["s2"]["ok"] is False
    assert "RuntimeError: s2 crashed" in r["per_source"]["s2"]["error"]
    assert [e["title"] for e in r["entries"]] == ["Paper A"]


def test_search_multi_truncates_entries_to_limit_cap(monkeypatch):
    """结果条数上限 max(1, min(limit*3, 40))：limit=1 → 最多 3 条。"""
    entries = [_entry(title=f"P{i}", doi=f"10.1/{i}", sources=["s2"]) for i in range(5)]
    monkeypatch.setattr(dv, "_arxiv_provider",
                        lambda q, l: {"ok": False, "source": "none", "entries": []})
    monkeypatch.setattr(dv, "_s2_provider",
                        lambda q, l: {"ok": True, "source": "live", "entries": entries})
    monkeypatch.setattr(dv, "_openalex_provider",
                        lambda q, l: {"ok": False, "source": "none", "entries": []})
    r = dv.search_multi("q", ["arxiv", "s2", "openalex"], limit=1)
    assert len(r["entries"]) == 3
    assert [e["title"] for e in r["entries"]] == ["P0", "P1", "P2"]


# ---------- s2_metadata_batch ----------

def test_s2_metadata_batch_batches_and_skips_null_papers(monkeypatch):
    """S2 batch 元数据：按 batch_size 分块、null 论文跳过、返回 citation/venue/abstract/year。"""
    bodies = []

    def fake_post(url, **kw):
        bodies.append(kw["json"]["ids"])
        if len(bodies) == 1:
            return _Resp([_paper(title="P1", venue="NeurIPS", citations=10, year=2017),
                          None])
        return _Resp([_paper(title="P3", venue=None, citations=None, year=None,
                             abstract=None)])

    monkeypatch.setattr(dv.httpx, "post", fake_post)
    out = dv.s2_metadata_batch(["1706.03762", "1810.04805", "2001.00001"],
                               batch_size=2)
    assert bodies == [["ARXIV:1706.03762", "ARXIV:1810.04805"],
                      ["ARXIV:2001.00001"]]
    assert set(out) == {"1706.03762", "2001.00001"}
    assert out["1706.03762"] == {"citation_count": 10, "venue": "NeurIPS",
                                 "abstract": "an abstract", "year": 2017}
    assert out["2001.00001"] == {"citation_count": None, "venue": "",
                                 "abstract": "", "year": 0}


def test_s2_metadata_batch_stops_on_first_batch_failure(monkeypatch):
    """任一批失败即停：前面成功批次生效，后面不再请求（调用方按已有部分回填）。"""
    n = {"calls": 0}

    def fake_post(url, **kw):
        n["calls"] += 1
        if n["calls"] == 1:
            return _Resp([_paper(title="P1", citations=1, year=2020)])
        raise ConnectionError("rate limited")

    monkeypatch.setattr(dv.httpx, "post", fake_post)
    out = dv.s2_metadata_batch(["1706.03762", "1810.04805"], batch_size=1)
    assert n["calls"] == 2
    assert list(out) == ["1706.03762"]


def test_s2_metadata_batch_empty_input_no_request(monkeypatch):
    """空 id 列表：零请求返回空映射。"""
    monkeypatch.setattr(dv.httpx, "post",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应请求")))
    assert dv.s2_metadata_batch([]) == {}


# ---------- resolve_reference_items ----------

def test_resolve_reference_items_batch_then_per_item_fallback(monkeypatch):
    """DOI/arXiv 走 S2 batch（版本号剥离）；batch 返回 null 的条目逐条 resolve 回退。"""
    ids_seen = []
    resolve_calls = []

    def fake_post(url, **kw):
        ids_seen.append(kw["json"]["ids"])
        return _Resp([_paper(title="Resolved A", doi="10.1/a"),
                      None])

    def fake_resolve(*, title="", doi="", arxiv_id=""):
        resolve_calls.append({"title": title, "doi": doi, "arxiv_id": arxiv_id})
        if arxiv_id:
            return {"ok": True, "entries": [
                _entry(title="Resolved Arxiv", arxiv_id="1706.03762", sources=["s2"])]}
        if title == "Title C":
            return {"ok": True, "entries": [
                _entry(title="Title C", sources=["openalex"])]}
        return {"ok": False, "error": "not_found"}

    monkeypatch.setattr(dv.httpx, "post", fake_post)
    monkeypatch.setattr(dv, "resolve_identifier", fake_resolve)
    items = [
        {"raw": "A", "title": "", "doi": "10.1/a", "arxiv_id": "", "year": 0},
        {"raw": "B", "title": "", "doi": "", "arxiv_id": "1706.03762v7", "year": 2019},
        {"raw": "C", "title": "Title C", "doi": "", "arxiv_id": "", "year": 0},
        {"raw": "D", "title": "", "doi": "", "arxiv_id": "", "year": 2000},
    ]
    out = dv.resolve_reference_items(items)
    assert ids_seen == [["DOI:10.1/a", "ARXIV:1706.03762"]]
    assert out[0]["resolved"] is True and out[0]["title"] == "Resolved A"
    assert out[0]["raw"] == "A" and out[0]["sources"] == ["s2"]
    assert out[1]["resolved"] is True and out[1]["title"] == "Resolved Arxiv"
    assert out[2]["resolved"] is True and out[2]["title"] == "Title C"
    assert out[2]["sources"] == ["openalex"]
    assert out[3] == {
        "title": "D", "authors": [], "year": 2000, "venue": "", "doi": "",
        "arxiv_id": "", "citation_count": None, "abstract": "",
        "sources": ["unresolved"], "pdf_url": "", "raw": "D", "resolved": False}
    assert resolve_calls == [
        {"title": "", "doi": "", "arxiv_id": "1706.03762v7"},
        {"title": "Title C", "doi": "", "arxiv_id": ""},
    ]


def test_resolve_reference_items_batch_exception_falls_back_each_item(monkeypatch):
    """S2 batch 请求异常不致命：逐条 resolve_identifier 兜底，成功则 resolved=True。"""
    calls = []

    def fake_post(url, **kw):
        raise RuntimeError("batch down")

    def fake_resolve(*, title="", doi="", arxiv_id=""):
        calls.append(doi)
        if doi == "10.1/ok":
            return {"ok": True, "entries": [_entry(title="OK", doi=doi, sources=["s2"])]}
        return {"ok": False, "error": "not_found"}

    monkeypatch.setattr(dv.httpx, "post", fake_post)
    monkeypatch.setattr(dv, "resolve_identifier", fake_resolve)
    items = [
        {"raw": "a", "title": "", "doi": "10.1/ok", "arxiv_id": "", "year": 0},
        {"raw": "b", "title": "", "doi": "10.1/miss", "arxiv_id": "", "year": 0},
    ]
    out = dv.resolve_reference_items(items)
    assert calls == ["10.1/ok", "10.1/miss"]
    assert out[0]["resolved"] is True and out[0]["title"] == "OK"
    assert out[1]["resolved"] is False and out[1]["sources"] == ["unresolved"]


def test_resolve_reference_items_respects_batch_size(monkeypatch):
    """batch_size=2 时 3 条带标识符的条目拆成两批 POST，字段按原顺序回填。"""
    batches = []

    def fake_post(url, **kw):
        ids = kw["json"]["ids"]
        batches.append(ids)
        return _Resp([_paper(title=f"T-{x.split(':', 1)[-1]}",
                             doi=x.split(":", 1)[-1]) for x in ids])

    monkeypatch.setattr(dv.httpx, "post", fake_post)
    items = [{"raw": str(i), "title": "", "doi": f"10.1/{i}", "arxiv_id": "", "year": 0}
             for i in range(3)]
    out = dv.resolve_reference_items(items, batch_size=2)
    assert [len(b) for b in batches] == [2, 1]
    assert [e["title"] for e in out] == ["T-10.1/0", "T-10.1/1", "T-10.1/2"]
    assert all(e["resolved"] for e in out)
