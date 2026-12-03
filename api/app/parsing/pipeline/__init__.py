"""DocIR 解析管道包（R8）：pipeline.py → pipeline/ 包。

子模块：tools（工具件）→ reading_order（双栏重排）→ toc（标题树/section 锚点）→
references（三通道切分）→ main（parse_pdf 主流程）。
跨切缝调用经 `_pkg.<name>`——`from app.parsing.pipeline import parse_pdf` 与
tests/scripts 的 `parse_pdf/_ARXIV_ID/_ref_year/_parse_references/_raw_order_perm`
导入面契约不变。**全量 re-export**。"""
from __future__ import annotations

import re

from .main import (
                   _author_candidates,
                   _extract_meta,
                   _figures_dir,
                   _find_refs_start,
                   _merge_cross_page_tables,
                   page_char_counts,
                   parse_pdf,
)
from .reading_order import _pymupdf_page_blocks, _raw_order_perm, _reading_order
from .references import (
                   _authoryear_cuts,
                   _parse_references,
                   _ref_block_texts,
                   _ref_year,
                   _split_ref_items,
                   _strip_meta_tail,
                   _title_candidates,
                   normalize_reference,
)
from .toc import _build_toc, _ensure_toc_ids, _page_y_of_title, backfill_sections
from .tools import (
                   _LEAD_NUM,
                   _has_text_layer,
                   _mark_appendix,
                   _norm_title,
                   _title_match,
                   file_sha256,
)

_ARXIV_ID = re.compile(r"arXiv:(\d{4}\.\d{4,5})(?:v(\d+))?", re.IGNORECASE)  # 兼容旧名

__all__ = [
                   "_ARXIV_ID",
                   "_LEAD_NUM",
                   "_author_candidates",
                   "_authoryear_cuts",
                   "_build_toc",
                   "_ensure_toc_ids",
                   "_extract_meta",
                   "_figures_dir",
                   "_find_refs_start",
                   "_has_text_layer",
                   "_mark_appendix",
                   "_merge_cross_page_tables",
                   "_norm_title",
                   "_page_y_of_title",
                   "_parse_references",
                   "_pymupdf_page_blocks",
                   "_raw_order_perm",
                   "_reading_order",
                   "_ref_block_texts",
                   "_ref_year",
                   "_split_ref_items",
                   "_strip_meta_tail",
                   "_title_candidates",
                   "_title_match",
                   "backfill_sections",
                   "file_sha256",
                   "normalize_reference",
                   "page_char_counts",
                   "parse_pdf",
]
