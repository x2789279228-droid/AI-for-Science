"""工具包（R5）：registry（注册表/协议）+ impls（实现）。

`app.agents.tools` 旧导入面全量保留（含 `_citation_graph`、`_reference_rows_by_paper`、
`_tool_cache_read/_write` 等历史别名与全部私有实现名——tests/scripts 导入面契约不变）。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from ... import db, jobs
from ...citation_graph import _reference_rows_by_paper
from ...citation_graph import citation_graph as _citation_graph
from ...rag import indexing
from ...tool_cache import tool_cache_read as _tool_cache_read
from ...tool_cache import tool_cache_write as _tool_cache_write
from .impls import (
                    _align_dimension,
                    _arxiv_search,
                    _aspect_terms,
                    _chart_spec_builder,
                    _extract_table,
                    _get_meta,
                    _github_repro,
                    _graph_metrics,
                    _kb_search,
                    _memory_save,
                    _pagerank_py,
                    _paper_download,
                    _parse_md_table,
                    _pdf_parse,
                    _python_sandbox,
                    _repro_score,
                    _translate_block,
                    _weak_match,
                    is_boilerplate_hit,
)
from .registry import (
                    TOOLS,
                    ToolDenied,
                    ToolSpec,
                    _doc_mode_ctx,
                    _emit_call,
                    _emit_result,
                    assert_allowed,
                    call_tool,
                    set_doc_mode,
)

__all__ = [
                    "TOOLS",
                    "Path",
                    "ToolDenied",
                    "ToolSpec",
                    "_align_dimension",
                    "_arxiv_search",
                    "_aspect_terms",
                    "_chart_spec_builder",
                    "_citation_graph",
                    "_doc_mode_ctx",
                    "_emit_call",
                    "_emit_result",
                    "_extract_table",
                    "_get_meta",
                    "_github_repro",
                    "_graph_metrics",
                    "_kb_search",
                    "_memory_save",
                    "_pagerank_py",
                    "_paper_download",
                    "_parse_md_table",
                    "_pdf_parse",
                    "_python_sandbox",
                    "_reference_rows_by_paper",
                    "_repro_score",
                    "_tool_cache_read",
                    "_tool_cache_write",
                    "_translate_block",
                    "_weak_match",
                    "assert_allowed",
                    "call_tool",
                    "db",
                    "hashlib",
                    "httpx",
                    "indexing",
                    "is_boilerplate_hit",
                    "jobs",
                    "json",
                    "re",
                    "set_doc_mode",
                    "shutil",
                    "subprocess",
                    "sys",
                    "tempfile",
                    "time",
]
