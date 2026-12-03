"""洞察包（R6）：insights.py → insights/ 包。

子模块（依赖无环）：common → {citations, future} → {ideas, survey}。
**全量 re-export**（含私有名）——graph_routes / tests / scripts 的导入面契约不变。
"""
from __future__ import annotations

from .citations import (  # noqa: F401 —— 导入面契约
    _CITE_LLM_BATCH,
    _CITE_LLM_TOTAL_CAP,
    _INTENT_WEIGHT,
    _lookup_ay,
    _name_norm,
    _ref_context,
    _resolve_ay_chunk,
    _rule_class,
    _rule_intent,
    _scan_citation_refs,
    classify_citations,
    reference_quality,
)
from .common import (  # noqa: F401
    _external_citation_counts,
    _load_docir,
    _percentile,
    _time_rank,
    _year_info,
    _year_of,
    enrich,
)
from .future import (  # noqa: F401
    _anchor_of,
    _extract_future_ideas,
    _is_actionable_future_sentence,
    _split_sentences,
    _tail_blocks,
    community_summary,
    future_works,
    llm_claims_safe,
)
from .ideas import (  # noqa: F401
    _dedup_ideas,
    _ext_year,
    _idea_sig,
    _idea_tokens,
    _rule_overlap,
    _rule_tokens,
    _rule_verdict,
    future_checks,
)
from .survey import _evidence_pack, survey  # noqa: F401
from . import citations, common, future, ideas, survey  # noqa: F401 —— ins.<子模块> patch 面
from ... import db as db  # noqa: F401 —— ins.db
from ...llm import client as llm  # noqa: F401 —— ins.llm
from .survey import _SURVEY_SECTIONS  # noqa: F401
from .citations import INTENT_TO_CLASS  # noqa: F401

ins = None  # 占位说明：包自身即测试的 ins（见 tests/test_insights.py 顶部 ins = insights）
