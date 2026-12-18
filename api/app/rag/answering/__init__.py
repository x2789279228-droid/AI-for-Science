"""溯源应答包（R7）：answering.py → answering/ 包。

子模块：prompts（常量/版本化）→ compose（组装/校验）→ generate（生成）→
support（原句块锚点）。跨切缝调用经 `_pkg.<name>`——打桩语义不变。
**全量 re-export**（含提示词常量与私有名）。"""
from __future__ import annotations

from .compose import (
                      _with_language,
                      build_anchors,
                      build_compare_messages,
                      build_graph_messages,
                      build_paper_labels,
                      build_writer_messages,
                      format_context,
                      near_evidence_block,
                      validate_citations,
                      validate_memory_citations,
)
from .generate import _parse_eid, build_qa_messages, extractive_answer, hit_summary, llm_claims
from .prompts import (
                      _FIGURE_READOUT_NOTE,
                      _TIME_WINDOW_NOTE,
                      CIT,
                      CIT_M,
                      COMPARE_REFUSAL,
                      COMPARE_REFUSAL_GENERAL,
                      NO_EVIDENCE,
                      NO_EVIDENCE_GENERAL,
                      REFUSAL_CHITCHAT,
                      REFUSAL_CHITCHAT_GENERAL,
                      SYSTEM_CLAIMS,
                      SYSTEM_QA,
                      SYSTEM_QA_COMPARE,
                      SYSTEM_QA_COMPARE_GENERAL,
                      SYSTEM_QA_GENERAL,
                      SYSTEM_QA_GRAPH,
                      SYSTEM_QA_WRITER,
                      WRITER_MIN_EVIDENCE,
                      WRITER_REFUSAL,
                      time_window_note,
)
from .support import _union_bbox, refine_support_blocks

__all__ = [
                      "CIT",
                      "CIT_M",
                      "COMPARE_REFUSAL",
                      "COMPARE_REFUSAL_GENERAL",
                      "NO_EVIDENCE",
                      "NO_EVIDENCE_GENERAL",
                      "REFUSAL_CHITCHAT",
                      "REFUSAL_CHITCHAT_GENERAL",
                      "SYSTEM_CLAIMS",
                      "SYSTEM_QA",
                      "SYSTEM_QA_COMPARE",
                      "SYSTEM_QA_COMPARE_GENERAL",
                      "SYSTEM_QA_GENERAL",
                      "SYSTEM_QA_GRAPH",
                      "SYSTEM_QA_WRITER",
                      "WRITER_MIN_EVIDENCE",
                      "WRITER_REFUSAL",
                      "_FIGURE_READOUT_NOTE",
                      "_TIME_WINDOW_NOTE",
                      "_parse_eid",
                      "_union_bbox",
                      "_with_language",
                      "build_anchors",
                      "build_compare_messages",
                      "build_graph_messages",
                      "build_paper_labels",
                      "build_qa_messages",
                      "build_writer_messages",
                      "extractive_answer",
                      "format_context",
                      "hit_summary",
                      "llm_claims",
                      "near_evidence_block",
                      "refine_support_blocks",
                      "time_window_note",
                      "validate_citations",
                      "validate_memory_citations",
]
