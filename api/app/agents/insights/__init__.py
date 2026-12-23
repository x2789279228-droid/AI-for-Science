"""洞察包（R6）：insights.py → insights/ 包。

子模块（依赖无环）：common → dynamics → {citations, future} → {ideas, survey}。
**全量 re-export**（含私有名）——graph_routes / tests / scripts 的导入面契约不变。
dynamics（图谱动态化：社区演化 / 研究谱系 / 主题爆发）的汇总入口经 ins.dynamics.compute 调用。
"""
from __future__ import annotations

from ... import db as db
from ...llm import client as llm  # noqa: F401 —— ins.llm
from . import citations, common, dynamics, future, ideas, survey  # noqa: F401 —— ins.<子模块> patch 面
from .citations import (  # noqa: F401 —— 导入面契约
    _CITE_LLM_BATCH,
    _CITE_LLM_TOTAL_CAP,
    _INTENT_WEIGHT,
    INTENT_TO_CLASS,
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
from .dynamics import (  # noqa: F401
    community_evolution,
    dynamics_text,
    extract_terms,
    kleinberg_bursts,
    lite,
    load_corpus,
    research_lineage,
    topic_bursts,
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
from .survey import (  # noqa: F401
    _SURVEY_SECTIONS,
    _evidence_pack,
    survey,  # noqa: F811 —— 双绑定刻意：包属性=survey 函数（ins.survey() 调用面），
    # 模块对象经 from . import survey 的后续行可达（patch 面）
)

