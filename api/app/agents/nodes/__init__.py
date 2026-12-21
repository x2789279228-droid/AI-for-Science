"""LangGraph 状态图节点包（R5）：nodes.py → nodes/ 包。

子模块：router / planner / executor / fuse / verifier / recover / responder / common；
事件出口在 agents/events.py（本包同名 re-export）。**全量 re-export**（含私有名）——
graph.py 的节点导入、tests 的 monkeypatch（fan_out/fuse_node/recover_node/_cap_steps/
_rule_steps）、specialists 的 _emit 引用面逐一不变。
react 子模块（Function Calling / ReAct 共享件）以模块形式导出：tests 经
`from app.agents.nodes import react` 导入即可，不新增导入面契约里的模块链。
"""
from __future__ import annotations

import json  # noqa: F401 —— 旧单模块全局消费面（tests patch nodes.indexing 等）
import time  # noqa: F401

from ... import db  # noqa: F401
from ...rag import indexing  # noqa: F401
from ..events import _emit, _emit_event, _queue
from . import react
from .common import _plan_step, graph_path
from .executor import (
    _citation_reference_hits,
    _merge,
    executor_entry_node,
    fan_out,
    react_refine_loop,
    retrieve_task_node,
    run_extra_calls,
)
from .fuse import fuse_node
from .planner import MAX_FANOUT, _cap_steps, _rule_steps, planner_node
from .recover import _rewrite_aspects, recover_node
from .responder import _compare_covered_papers, _inject_compare_eids, responder_node
from .router import _GREETINGS, _SUMMARY_HINTS, _is_fast_question, _rule_intent, router_node
from .verifier import _aspect_coverage, _aspect_judge, _check_sufficiency, verifier_node

__all__ = [
    "MAX_FANOUT",
    "_GREETINGS",
    "_SUMMARY_HINTS",
    "_aspect_coverage",
    "_aspect_judge",
    "_cap_steps",
    "_check_sufficiency",
    "_citation_reference_hits",
    "_compare_covered_papers",
    "_emit",
    "_emit_event",
    "_inject_compare_eids",
    "_is_fast_question",
    "_merge",
    "_plan_step",
    "_queue",
    "_rewrite_aspects",
    "_rule_intent",
    "_rule_steps",
    "executor_entry_node",
    "fan_out",
    "fuse_node",
    "graph_path",
    "planner_node",
    "react",
    "react_refine_loop",
    "recover_node",
    "responder_node",
    "retrieve_task_node",
    "router_node",
    "run_extra_calls",
    "verifier_node",
]
