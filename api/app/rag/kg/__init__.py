"""文献实体图（GraphRAG 层 2 / 层 3）包门面：lexicon → extract → store → litgraph → communities →
build → summaries；二档 LLM 抽取在 llm_extract。

rag 内不得导入 agents（分层守卫 test_architecture_layers）：社区摘要的生成链（Evidence Pack +
ClaimTrace）全在 rag 内（summaries 模块），不借 agents/insights。
"""
from __future__ import annotations

from . import build, communities, extract, lexicon, litgraph, llm_extract, store, summaries

__all__ = [
    "build",
    "build_all",
    "communities",
    "extract",
    "lexicon",
    "litgraph",
    "llm_extract",
    "store",
    "summaries",
]
build_all = build.build_all
