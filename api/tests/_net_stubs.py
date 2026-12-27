"""外部元数据固定桩（canned arXiv Atom XML / Crossref JSON）。

按 `app/rag/metadata.py` 实际解析的字段构造，供仍需走元数据链路的测试使用：
- `fetch_arxiv_meta` 解析 Atom：`{Atom}entry` / `title` / `author/name` /
  `{arXiv}affiliation` / `summary` / `published`（取前 4 位年份） / `{arXiv}doi` /
  `{arXiv}journal_ref` / `category@term`；
- `_fetch_crossref` 解析 JSON：`message.items[]` 的 `title[0]` / `DOI` /
  `container-title[0]` / `issued.date-parts[0][0]`（标题相似度须 ≥0.6 才采信）。

默认覆盖测试 PDF 使用的 `1706.03762`（Attention Is All You Need）；未知 arXiv id 返回
空 `<feed>`（与真实 API 查无此 id 的行为一致），未知标题返回空 items（不误配）。
"""
from __future__ import annotations

import httpx

ATTENTION_ARXIV_BASE = "1706.03762"
ATTENTION_TITLE = "Attention Is All You Need"
ATTENTION_ABSTRACT = (
    "The dominant sequence transduction models are based on complex recurrent or "
    "convolutional neural networks that include an encoder and a decoder. We propose "
    "the Transformer, based solely on attention mechanisms."
)
ATTENTION_AUTHORS = ("Ashish Vaswani", "Noam Shazeer", "Niki Parmar", "Jakob Uszkoreit")

_ARXIV_ATOM = "http://www.w3.org/2005/Atom"
_ARXIV_SCHEMA = "http://arxiv.org/schemas/atom"


def arxiv_atom_xml(arxiv_base: str) -> str:
    """按 metadata.fetch_arxiv_meta 的解析字段生成 Atom XML；未知 id 返回空 feed。"""
    if arxiv_base != ATTENTION_ARXIV_BASE:
        return (f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<feed xmlns="{_ARXIV_ATOM}" xmlns:arxiv="{_ARXIV_SCHEMA}"></feed>')
    authors = "".join(f"<author><name>{name}</name></author>"
                      for name in ATTENTION_AUTHORS)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<feed xmlns="{_ARXIV_ATOM}" xmlns:arxiv="{_ARXIV_SCHEMA}">'
        "<entry>"
        f"<id>http://arxiv.org/abs/{ATTENTION_ARXIV_BASE}v7</id>"
        f"<title>{ATTENTION_TITLE}</title>"
        f"<summary>{ATTENTION_ABSTRACT}</summary>"
        "<published>2017-06-12T17:57:34Z</published>"
        f"{authors}"
        '<category term="cs.CL"/>'
        '<category term="cs.LG"/>'
        "</entry>"
        "</feed>"
    )


CROSSREF_ATTENTION_JSON = {
    "message": {
        "items": [
            {
                "title": [ATTENTION_TITLE],
                "DOI": f"10.48550/arXiv.{ATTENTION_ARXIV_BASE}",
                "container-title": ["Advances in Neural Information Processing Systems"],
                "issued": {"date-parts": [[2017]]},
            }
        ]
    }
}
_CROSSREF_EMPTY_JSON = {"message": {"items": []}}


def install_metadata_stubs(monkeypatch, calls: list[str] | None = None) -> None:
    """把 `metadata.httpx.get` 换成固定桩：返回 canned Atom XML / Crossref JSON，不触网。

    `calls` 传入列表时记录每次 (url, params) 便于断言/排查。
    """
    from app.rag import metadata

    def _get(url, *args, **kwargs):
        params = kwargs.get("params") or {}
        if calls is not None:
            calls.append(f"{url} {params}")
        request = httpx.Request("GET", url, params=params)
        if "export.arxiv.org" in url:
            base = str(params.get("id_list", ""))
            return httpx.Response(200, text=arxiv_atom_xml(base), request=request)
        if "api.crossref.org" in url:
            query = str(params.get("query.bibliographic", "")).strip().casefold()
            payload = (CROSSREF_ATTENTION_JSON
                       if query == ATTENTION_TITLE.casefold() else _CROSSREF_EMPTY_JSON)
            return httpx.Response(200, json=payload, request=request)
        raise AssertionError(f"测试固定桩未覆盖的元数据 URL：{url}")

    monkeypatch.setattr(metadata.httpx, "get", _get)
