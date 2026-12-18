"""分块包（R7）：chunking.py → chunking/ 包。

子模块：structural（chunk_docir 主流程）→ sections（层级章节路径/表格上下文）→
context（index/display 双套索引文本）。跨切缝调用经 `_pkg.<name>`。
**全量 re-export**（含常量与私有名）。"""
from __future__ import annotations

from .context import build_index_text, chunk_block_key, chunk_context_guard, chunk_context_llm
from .sections import (
                      _chunk_section_hier,
                      _is_noise_toc,
                      _split_long,
                      _table_prev_text,
                      _table_section,
                      _table_section_hier,
                      hierarchical_path,
)
from .structural import (
                      ENUM_MIN,
                      FIGURE_CAP,
                      FIGURE_MIN_PX,
                      MIN_LEN,
                      OVERLAP,
                      SECTION_GAP_PAGES,
                      SUMMARY_TOC_TOL_PAGES,
                      TARGET,
                      build_index_chunks,
                      chunk_docir,
                      toc_layer_chunks,
)

__all__ = [
                      "ENUM_MIN",
                      "FIGURE_CAP",
                      "FIGURE_MIN_PX",
                      "MIN_LEN",
                      "OVERLAP",
                      "SECTION_GAP_PAGES",
                      "SUMMARY_TOC_TOL_PAGES",
                      "TARGET",
                      "_chunk_section_hier",
                      "_is_noise_toc",
                      "_split_long",
                      "_table_prev_text",
                      "_table_section",
                      "_table_section_hier",
                      "build_index_chunks",
                      "build_index_text",
                      "chunk_block_key",
                      "chunk_context_guard",
                      "chunk_context_llm",
                      "chunk_docir",
                      "hierarchical_path",
                      "toc_layer_chunks",
]
