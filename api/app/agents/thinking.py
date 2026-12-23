"""P2 思考档位统一解析（性能优化方针 12-23）。

responder（流式思考）与 fuse（重排模型路由）共用同一决策源，避免「正文不思考、
重排却按思考档选慢模型」这类跨节点口径漂移。档位语义：

- ``off``  不思考（流式显式 thinking:disabled；重排走快通道）
- ``low``  思考 + reasoning_effort=low（供应商不支持该字段时等价 enabled）
- ``deep`` 思考、不传 reasoning_effort（用户显式深度；重排走 thinking 模型）
- ``auto`` 按题面分档：单篇·单面·非恢复 → off；对比/综述/写作/图谱/多篇/恢复轮 → low

兼容：旧 checkpoint / 旧请求只有 thinking bool —— true→deep、false→off，
显式选择行为不变。全局熔断 ``llm_qa_thinking=False`` 一律 off。
"""
from __future__ import annotations

VALID_EFFORTS = ("auto", "off", "low", "deep")

# auto 判「复杂题」的信号：这些意图/承接 Agent 天然多面或多篇，思考档升 low
_COMPLEX_INTENTS = {"qa_compare", "summarize", "graph_query", "writing"}
_COMPLEX_AGENTS = {"compare", "graph", "writer"}


def resolve_effort(state: dict) -> str:
    """从 AgentState 解析生效档位（纯读取，无副作用；调用方保证 settings 可导入）。"""
    from ..config import settings
    effort = str(state.get("thinking_effort") or "").strip().lower()
    if effort not in VALID_EFFORTS:
        effort = "deep" if state.get("thinking", True) else "off"
    if effort == "auto":
        intent_type = (state.get("intent") or {}).get("type", "qa_single")
        complex_q = (intent_type in _COMPLEX_INTENTS
                     or state.get("agent", "") in _COMPLEX_AGENTS
                     or len(state.get("paper_ids") or []) > 1
                     or bool(state.get("retry_prompt"))
                     or state.get("recover_count", 0) > 0)
        effort = "low" if complex_q else "off"
    if not settings.llm_qa_thinking:
        effort = "off"   # 全局熔断：与旧版口径一致，一律直出
    return effort
