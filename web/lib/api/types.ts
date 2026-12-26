/** 协议类型（R10 自 api.ts 逐字迁出）：chat SSE 事件协议 + 跨域共享形状。
 *  纯类型叶子模块——不 import 任何运行时值。
 *  GraphNode：原 api.ts 有两处同名 interface（chat 度量版 + 图谱页版）经声明合并
 *  生效，拆包后合并为单一超集定义（结构等价，见方案 F13）。 */

export interface Hit {
  chunk_id: string;
  paper_id: string;
  page: number;            // 1 基人读页码（后端 SSE 统一输出）
  section_path: string;
  score: number;
  rrf?: number;
  rerank?: number;         // bge-reranker 精排分（配置了 rerank key 时存在）
  kind?: string;           // detail | summary | table
  aspect?: string;
  aspects?: string[];      // v2.3.0 多面归并：同块支撑的全部检索面
  text: string;
}

export interface Support {
  eid?: string;            // 证据编号（E1..En）
  page: number;            // 1 基人读页码
  section_path: string;
  chunk_id: string;
  quote: string;
  match_score?: number;
  block_id?: string;       // 原句块级锚点（quote 定位回 DocIR 具体块）
  block_bbox?: number[];   // 原句块归一化 bbox（优先于 chunk 级高亮）
  quote_coverages?: number[];  // L2 逐 support 覆盖率（修订后逐项校验）
}

export interface Claim {
  text: string;
  status: "supported" | "needs_check" | "unsupported" | "absent";
  support: Support[];
  quote_status?: "verified" | "unverified";   // L2 引文子串校验结果
  quote_coverage?: number;
  unverified_numbers?: string[];              // L3：未在证据中命中的数值/型号
  semantic_status?: "partial" | "unchecked";  // L4：partial=部分支撑；unchecked=语义判定未执行（诚实标注）
}

/** final.anchors：E# → 块级溯源锚点（页码 1 基，bbox 归一化 0-1）。 */
export interface Anchor {
  page: number;
  section_path: string;
  paper_id: string;
  paper_label: string;
  bbox: number[];
  chunk_id: string;
  block_ids: string[];
  // 深挖工程 3.5：图块锚点（kind=figure 时带 figure_id，证据卡出缩略图）
  kind?: string;
  figure_id?: string;
  // V7 方针：证据卡来源标签（caption=图注 / vlm_readout=模型读数 / table / formula / text）+
  // 含模型读数段标记（读数由模型从图上读出，未经图注/正文佐证不作数值依据）。旧锚点缺省。
  source_label?: string;
  has_readout?: boolean;
  // V7 cell 级溯源：表格锚点随 compare 格子下发（后端无格子级 bbox，高亮仍用锚点自身 bbox）；
  // cell_row 是 0 基数据行下标（不含表头，见后端 find_cell 口径），cell_anchor_fallback=只
  // 定位到表格区域、格子未精确（不假装精确）。旧锚点缺省。
  cell_row?: number;
  cell_col?: number;
  cell_text?: string;
  cell_anchor_fallback?: boolean;
  // 时序生态（第 2 步）：仅命中带窗打标/时效画像时出现（旧会话回放无这些键）
  year?: number | null;          // 证据所在论文的发表年份
  in_window?: boolean | null;    // 是否落在所问时间窗内（null=未知年份，中性）
  version?: string;              // 论文版本
  superseded_by?: string;        // 有新版时的后继论文 id
  cited_by_newer?: number;       // 库内更晚论文引用它的边数
}

export interface TraceCard {
  node: string;
  title: string;
  summary: string;
  payload: Record<string, unknown>;
}

export interface FinalEvent {
  answer: string;
  claims: Claim[];
  mode: "generative" | "extractive" | "refusal" | "none";
  guardrails: string[];
  trace?: TraceCard[];
  elapsed?: number;
  thread_id?: string;      // 断点续跑：本轮线程 id（"{conversation_id}:{turn}"）
  conversation_id?: string;
  resumable?: boolean;     // 失败收尾时为 true，可 POST /api/chat/{thread_id}/resume 恢复
  // 多智能体（协议向后兼容新增键）
  agent?: string;          // 实际承接的 Agent（reader/compare/…）
  handoffs?: Handoff[];    // Agent 交接日志
  anchors?: Record<string, Anchor>;  // E# → 块级锚点（引用点击跳 PDF + bbox 高亮）
  partial_missing?: string[];        // v2.3.0 部分回答：证据缺失的子问题面（「部分回答」徽标）
  compare_table?: CompareTable;
  graph_data?: GraphData;
  outline?: Outline;
  chart_spec?: ChartSpec;
  // 模块七：M# → 会话轮次回放锚点（点击跳"你当时说了什么"）
  memory_anchors?: Record<string, MemoryAnchor>;
  // 时序生态（第 2 步）：有窗问题才下发
  time_window?: TimeWindowInfo;   // 时间窗 + 本轮论文窗内/窗外/未知清单
  time_check?: { outside: string[]; undated: string[] };   // 引用后验（E# 级）
  // V1 校验总线：本轮回答的证据清单 id（GET /api/artifacts/{id}/manifest 导出 .evidence.json）
  artifact_id?: string;
  // V3 数值不一致：同主体同指标同模板、单数值位不同（规则口径 source=rule；并列呈现待核对）
  conflicts?: {
    claim_a: number; claim_b: number;
    text_a: string; text_b: string;
    evidence_a?: { eid?: string; chunk_id?: string; page?: number };
    evidence_b?: { eid?: string; chunk_id?: string; page?: number };
    confidence?: number; source?: string;
  }[];
  // V8 记忆冲突：时间线记忆 × 论文证据不一致（并列 [M#]/[E#] 与时间，裁决权在用户）
  memory_conflicts?: {
    memory_id?: string; memory_text?: string; memory_origin?: string;
    memory_time?: number; claim_index?: number; claim_text?: string;
    evidence?: { eid?: string; chunk_id?: string; page?: number };
    relation?: string; confidence?: number; source?: string;
  }[];
  // V3 结构化充分性：多跳题覆盖面（单跳题不下发）
  sufficiency?: {
    verdict: "sufficient" | "partial" | "insufficient";
    covered: string[]; missing: string[]; confidence: number;
  };
  // P6：答案级缓存命中的回放轮（0 次 LLM；伴随 cache_hit 事件）
  cached?: boolean;
}

/** final.time_window：解析出的发表时间窗与论文清单。 */
export interface TimeWindowInfo {
  expr: string;
  mode: "since" | "until" | "range" | "recent";
  y_from: number | null;
  y_to: number | null;
  label?: string;                 // 展示口径（2019→ / →2018 / 2019–2023 / 近3年 2024→）
  papers?: { in: string[]; outside: string[]; undated: string[] };
}

/** 模块七：记忆锚点（M# 回放数据源；memory_events 行的溯源投影）。 */
export interface MemoryAnchor {
  memory_id: string;
  kind: string;
  conversation_id: string;
  turn: number;
  thread_id: string;
  content: string;
  ts: number;
}

/** 模块七：开场研究简报（memory_brief SSE 事件 / POST /api/memory/brief 共用形状）。 */
export interface MemoryBriefEvent {
  empty?: boolean;
  generated_at?: string;
  engine?: string;
  items?: BriefItem[];
  past_hypotheses?: { id: string; content: string; status: string; ts_iso: string }[];
  /** ATLAS 漂移降级口径：文字提示（借思想，非隐层干预）。 */
  drift_hint?: string;
}

export interface BriefItem {
  hypothesis: {
    id: string; content: string; subject?: string; status: string;
    ts_iso: string; conversation_id: string; turn: number; thread_id: string;
  };
  verdict: "supported" | "refuted" | "neutral" | "unverified";
  verdict_source: string;
  reasoning: string;
  confidence: number;
  evidence: BriefEvidence[];
  transitions_applied?: string[];
  // 时序生态（第 5 步）：证据时效画像（只陈述事实；无清单时缺省，前端行隐藏）
  evidence_freshness?: {
    n_papers: number;          // 只统计有年份的论文（评审 D4）
    n_papers_undated?: number; // 年份未知数量单列（旧载荷无此键：无年份时前端按 n_papers 计）
    years: [number, number] | null;
    newer_cited: { title: string; cited_by_newer: number }[];
    superseded: { title: string }[];
  };
}

export interface BriefEvidence {
  source: string; kind: string; content: string;
  memory_id: string; conversation_id: string; turn: number; thread_id: string;
  e_refs: string[]; ts_iso?: string; relation?: string;
}

/** chat 度量 + 图谱页字段的原声明合并超集（结构等价替代，见文件头 F13 注）。 */
export interface GraphNode {
  paper_id: string;
  title: string;
  pagerank: number;
  in_degree: number;
  out_degree: number;
  betweenness: number;
  year: number | null;
  community: number;
  role: string;
  time_rank?: number | null;
  year_source?: "arxiv" | "pub_year" | "created" | "unknown";   // 时序生态（第 3 步）：created=入库年，时间语义按未知
  role_reason?: string;   // 模块五 P1：角色判定解释（年份/分位/跨社区比）
  label?: string;         // 图谱页实体图模式（GraphRAG）：画布标签直出——实体名不走标题缩写规则；引用图节点没有该字段
}

export interface GraphData {
  nodes: { id: string; title: string; arxiv_id: string }[];
  edges: { source: string; target: string }[];
  external_count?: number;
  metrics?: { backend: string; nodes: GraphNode[]; edge_count: number };
  titles?: Record<string, string>;
}

export interface Outline {
  title: string;
  sections: string[];
}

export interface ChartSpec {
  type: "bar" | "line" | "pie";
  title: string;
  x_label: string;
  y_label: string;
  data: { label: string; value: number }[];
  provenance?: { paper_id?: string; page?: number; table_id?: string; skipped_rows?: number };
}

export interface Handoff {
  from: string;
  to: string;
  note: string;
}

export interface CompareCell {
  paper_id: string;
  found: boolean;
  chunk_id?: string;
  eid?: string;            // 格级证据编号（Evidence Pack 内的 E#，点击直通原文）
  page?: number;
  section_path?: string;
  quote?: string;
  score?: number;
}

export interface CompareRow {
  dimension: string;
  cells: CompareCell[];
  conflict?: boolean;      // 行级数值冲突启发（双侧数字集合不相交 → 双侧并列人工裁决）
}

export interface CompareTable {
  papers: string[];
  titles?: Record<string, string>;
  rows: CompareRow[];
}

export interface ArtifactEvent {
  kind: "compare_table";
  table: CompareTable;
}

// ---------------- 协议 v1.1：Trace 时间线结构化事件 ----------------

export interface PlanStep {
  step_id: string;   // "s{round}-{序号}"
  title: string;     // 检索面（人读标题）
  aspect: string;
  paper_id: string;
  query: string;
}

export interface PlanEvent {
  round: number;
  mode: string;
  steps: PlanStep[];
  time_window?: { label?: string; mode: string };   // 时序生态（第 2 步）：规划卡时间窗
  // Agent 编排（可选；规则/legacy 规划与旧回放不带）：model=模型经 Function Calling 自主规划，
  // react=模型查看工具结果后自主追加的复盘轮
  source?: "model" | "react";
  thought?: string;             // 模型的一句规划理由
}

export interface ToolCallEvent {
  step_id?: string;    // 计划内步骤 id（"s1-1"）；计划外工具（get_meta/align）缺省
  tool: string;
  agent?: string;      // 发起调用的 Agent（注册表工具事件携带）
  args: Record<string, unknown>;
  decision?: "model" | "rule";   // 谁定的这次调用：model=模型 Function Calling；rule=代码规则
  call_id?: string;             // 模型 tool_calls 里的 id
}

export interface ToolResultEvent {
  step_id?: string;
  tool?: string;
  agent?: string;
  ok: boolean;
  degraded?: string;   // "bm25_only"：混合检索故障降级
  summary: string;
  refs: string[];      // 命中 chunk_id 列表
  elapsed_ms: number;
  error?: string;      // 工具失败详情（白名单拒绝/业务异常）
  payload?: Record<string, unknown>;
}

export interface EvidenceEvent {
  channels: string[];
  bm25_count: number;
  dense_count: number;
  hits: Hit[];
}

export interface VerifierEvent {
  verdict: "pass" | "partial" | "insufficient";   // partial=v2.3.0 部分覆盖（缺面仍补检索）
  missing: string[];
  evidence_count: number;
  action: "respond" | "recover";
}

/** Trace 时间线事件（有序流）：kind=trace 时 data 为节点卡片，其余为结构化事件。 */
export type TLEvent = {
  kind: "plan" | "tool_call" | "tool_result" | "evidence" | "verifier" | "trace"
      // V4 轨迹评测（2026-12-24）：失败分类与恢复决策事件（超集新增）
      | "failure" | "recover";
  data: PlanEvent | ToolCallEvent | ToolResultEvent | EvidenceEvent
      | VerifierEvent | TraceCard | { kind?: string; [k: string]: unknown };
};

export interface QaTrace {
  trace_id: string;
  question: string;
  status: string;
  // 宽类型：回放账本含 trace/plan/…/delta/reasoning_delta/final/done 全量事件
  //（超出 TLEvent 时间线 kind 的部分由消费方按需收窄）
  events: { kind: string; data: Record<string, unknown> }[];
}

export interface SSEHandlers {
  trace?: (d: TraceCard) => void;
  guardrail?: (d: { message?: string; kind?: string }) => void;
  retrieval?: (d: { channels: string[]; hits: Hit[] }) => void;
  delta?: (t: string) => void;
  final?: (d: FinalEvent) => void;
  done?: (d: Record<string, unknown>) => void;
  // 协议 v1.1：Trace 时间线结构化事件（右侧 TracePanel 数据源）
  plan?: (d: PlanEvent) => void;
  toolCall?: (d: ToolCallEvent) => void;
  toolResult?: (d: ToolResultEvent) => void;
  evidence?: (d: EvidenceEvent) => void;
  verifier?: (d: VerifierEvent) => void;
  // 多智能体：结构化产物（compare_table 等）
  artifact?: (d: ArtifactEvent) => void;
  // ChatGLM 式深度思考：meta 先行下发 thread_id（流式中可发起停止）；
  // reasoning_delta 为思维链增量（reasoning_content），先于 delta 到达
  meta?: (d: { thread_id: string; conversation_id?: string }) => void;
  reasoningDelta?: (t: string) => void;
  // 模块七：开场研究简报（meta 后直发；{empty:true} 前端不渲染卡片）
  memoryBrief?: (d: MemoryBriefEvent) => void;
  // P6：答案级缓存命中（final 前直发，0 次 LLM；前端渲染「缓存答案」徽标）
  cacheHit?: (d: { age_s?: number; data_revision?: number }) => void;
}
