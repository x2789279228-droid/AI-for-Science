"""Agent 类型化 State（LangGraph TypedDict）。

主图与 executor 子图共享键名（子图键 ⊆ 主图键），挂载时无需 schema 映射。
带 reducer 的键（trace/guardrails/evidence/raw_hits/branch_stats）在节点间累加。
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, Literal, NotRequired, TypedDict

IntentType = Literal["qa_single", "qa_compare", "summarize", "graph_query", "writing", "viz", "chitchat"]

AgentName = Literal["reader", "compare", "graph", "writer", "viz", "none"]

# ---- 多智能体路由表（单一事实源：router 决策与 graph 条件边共用） ----
INTENT_AGENT: dict[str, AgentName] = {
    "qa_single": "reader", "summarize": "reader",
    "qa_compare": "compare",
    "graph_query": "graph", "writing": "writer", "viz": "viz",
}
AGENT_INTENT: dict[str, IntentType] = {   # 强制指定时回填意图（免一次 LLM 分类，演示确定性）
    "reader": "qa_single", "compare": "qa_compare",
    "graph": "graph_query", "writer": "writing", "viz": "viz",
}
READY_AGENTS: set[str] = {"reader", "compare", "graph", "writer", "viz"}   # 五 Agent 全实装
AGENT_LABEL: dict[str, str] = {
    "reader": "Reader Agent · 单篇精读", "compare": "Compare Agent · 跨文对比",
    "graph": "Graph Agent · 图谱综述", "writer": "Writer Agent · 写作",
    "viz": "Viz Agent · 数据出图", "none": "闲聊应答",
}
FORCED_AGENT_VALUES = {"auto", "reader", "compare", "graph", "writer", "viz"}

# ---- 双模式（doc_mode）：general=普通文档（教材/报告等），学术专属能力关闭 ----
# 普通模式意图枚举：去 graph_query（引用图谱）/writing（学术写作）
GENERAL_INTENTS: set[str] = {"qa_single", "qa_compare", "summarize", "viz", "chitchat"}
# 普通模式 UI 可强制指定的 Agent 子集（graph/writer 由条件边改道 reader）
GENERAL_FORCED_AGENTS = {"auto", "reader", "compare", "viz"}
# 普通模式禁用工具（assert_allowed 硬兜底，防 forced_agent/图外路径绕过）
GENERAL_DISABLED_TOOLS = {"arxiv_search", "paper_download", "citation_graph",
                          "graph_dynamics", "graph_metrics", "github_repro"}


class Intent(TypedDict, total=False):
    type: IntentType
    aspects: list[str]          # 检索面（中文/英文随问题语言）
    language: str


class Step(TypedDict):
    paper_id: str
    query: str
    aspect: str
    step_id: str      # Trace 时间线：步骤唯一标识（"s{round}-{序号}"，planner 与 recover① 分配）
    # Function Calling 规划的步骤附带（规则/legacy 步骤不带这些键——下游读不到即零影响）
    tool: NotRequired[str]        # 该步执行的工具（目前恒 kb_search）
    call_id: NotRequired[str]     # 模型 tool_calls 里的 id（ReAct 回喂对账用）
    decision: NotRequired[str]    # 谁定的这一步：model=模型 Function Calling；rule=规则补底
    top_k: NotRequired[int]       # 模型指定的 top_k（缺省由 executor 按 retries 推导）


class Plan(TypedDict, total=False):
    steps: list[Step]
    mode: Literal["single", "compare", "summary"]
    time_window: dict[str, Any] | None   # 发表时间窗（时序生态第 2 步；general 模式不解析；
                                         # PubWindow.to_dict() JSON 安全投影，随 Send 载荷下发）
    # Function Calling 规划附带（仅 plan.source == "model" 时出现；其余路径键集合不变）
    source: str                        # model=模型经 tool_calls 自主规划（legacy/rule 不写此键）
    extra_calls: list[dict[str, Any]]  # 模型选的非检索类工具调用（executor 包装节点执行）
    round: int                         # 计划轮次（= retries+1）


class AgentState(TypedDict, total=False):
    # 输入
    question: str
    paper_ids: list[str]
    doc_mode: str                                             # paper（学术）| general（普通文档）
    thinking: bool                                            # 深度思考开关（UI per-request；进 checkpoint，续跑保留）
    thinking_effort: str                                      # P2 四态 auto/off/low/deep（进 checkpoint）；空=旧前端仅传 bool（true→deep / false→off）
    use_memory: bool                                          # 模块七：记忆时间线注入开关（默认 True）
    eval_run: bool                                            # F5：评测/跑批标记（不入 claims 图谱；artifacts 照写）
    fast_path: bool                                           # TTFT 快路径：跳过 Router/Planner 前置 LLM
    # 路由 / 规划
    intent: Intent
    plan: Plan
    # 多智能体分发（本轮新增；与 recover 机制正交）
    agent: AgentName                                          # router 分发结果（当前承接 Agent）
    forced_agent: str                                         # UI 强制指定（auto/reader/…；"" 等同 auto）
    handoffs: Annotated[list[dict[str, Any]], operator.add]   # Agent 交接日志（前端渲染协作流）
    compare_table: dict[str, Any]                             # Compare Agent 维度对齐表（align 产出）
    graph_data: dict[str, Any]                                # Graph Agent：引用图 + 指标（graph_build 产出）
    outline: dict[str, Any]                                   # Writer Agent：写作大纲（responder 产出）
    chart_spec: dict[str, Any]                                # Viz Agent：声明式图表 spec（viz_extract 产出）
    # 执行
    raw_hits: Annotated[list[dict[str, Any]], operator.add]   # 每路分支原始结果
    branch_stats: Annotated[list[dict[str, Any]], operator.add]
    evidence: list[dict[str, Any]]                            # fuse 后 top-8
    # 应答
    answer: str
    claims: list[dict[str, Any]]
    mode: Literal["generative", "extractive", "refusal", "none"]
    anchors: dict[str, dict[str, Any]]                        # E# → 块级溯源锚点（responder 产出，final 事件下发）
    memory_anchors: dict[str, dict[str, Any]]                 # M# → 会话轮次回放锚点（模块七，responder 产出）
    # V1/V3/V8 final 超集字段（responder 产出，runner._push_success 透传）。必须在 AgentState 里声明：
    # LangGraph 只写声明过的通道，节点返回的未声明键会被静默丢弃——修复一轮 S3 的 e2e 抓到：
    # 产物已落库、final 里却没有 artifact_id（直接调节点的单测看不到图这一层）。
    artifact_id: str                                           # V1：证据清单 id（前端「导出证据清单」）
    conflicts: list[dict[str, Any]]                            # V3：回答内冲突对（双方论断+证据定位）
    sufficiency: dict[str, Any]                                # V3：结构化充分性（多跳题下发）
    memory_conflicts: list[dict[str, Any]]                     # V8：记忆×论文冲突对
    # 分级作答（v2.3.0）：复合问题子问题覆盖状态（verifier 产出，responder 消费）
    aspect_verdicts: dict[str, Any] | None                    # LLM 可答性 judge：{"answerable": {面: [E#]}, "unanswerable": [...]}
    partial_missing: list[str]                                # 证据缺失面清单（final 下发前端「部分回答」徽标）
    # 时序生态（第 2 步）：responder 产出，final 事件下发
    time_window: dict[str, Any]                               # 时间窗 + 本轮论文窗内/窗外/未知清单
    time_check: dict[str, Any]                                # 引用后验：{"outside": [E#], "undated": [E#]}
    # 防线与轨迹
    guardrails: Annotated[list[str], operator.add]
    trace: Annotated[list[dict[str, Any]], operator.add]
    retries: int                                              # 重检索轮次（retrieve_task 放宽 top_k）
    # 失败恢复（recover 统一调度，三种策略见 recover_node）
    failures: Annotated[list[dict[str, Any]], operator.add]   # 失败审计日志（只增不改）
    pending_failure: dict[str, Any] | None                    # 待恢复失败（recover 消费后置 None）
    recover_route: str                                        # recover 的路由决策（executor/responder/end）
    recover_count: int                                        # 全局恢复预算（≤MAX_RECOVER）
    re_retrieve_count: int                                    # 策略①证据不足重检索计数
    regen_count: int                                          # 策略③格式非法重生成计数
    retry_prompt: str                                         # recover 组装的纠错反馈指令
    degraded: bool                                            # 策略②工具失败降级标记（→抽取式）
    # Function Calling / ReAct（planner 产出，executor 包装节点消费）
    react: dict[str, Any] | None                              # ReAct 对话（messages），executor 消费后置 None
    tool_results: Annotated[list[dict[str, Any]], operator.add]   # 模型选的非检索类工具结果（外部工具结果供 responder 引用）


class ExecutorState(TypedDict, total=False):
    """Executor 子图独立 schema：不含父级 trace，避免父图卡片经子图回流重复；
    failures/guardrails 为子图自产（工具降级），经 wrapper 回传父图。"""
    question: str
    plan: Plan
    retries: int
    agent: str                                                # 发起调用的 Agent（call_tool 白名单用）
    thinking: bool                                            # P2：透传给 fuse（重排通道路由；此前被 schema 过滤恒 True）
    thinking_effort: str                                      # P2 四态档位（空=fuse 内按 thinking bool 迁移推导）
    paper_ids: list[str]                                      # P2：auto 分档信号（多篇 → low）
    raw_hits: Annotated[list[dict[str, Any]], operator.add]
    branch_stats: Annotated[list[dict[str, Any]], operator.add]
    evidence: list[dict[str, Any]]
    trace: Annotated[list[dict[str, Any]], operator.add]      # 子图内部从零累积
    guardrails: Annotated[list[str], operator.add]
    failures: Annotated[list[dict[str, Any]], operator.add]


# 恢复预算：全局 ≤3 次；其中证据不足重检索 ≤2 次、格式非法重生成 ≤2 次
MAX_RECOVER = 3
MAX_RE_RETRIEVE = 2
MAX_REGEN = 2


def trace_card(node: str, title: str, summary: str, payload: dict | None = None) -> dict:
    """节点即卡片：一张执行卡（SSE trace 事件与 state.trace 共用此形状）。"""
    return {"node": node, "title": title, "summary": summary, "payload": payload or {}}
