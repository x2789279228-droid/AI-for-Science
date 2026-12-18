/** 记忆域 API（R10 自 api.ts 逐字迁出，模块七）：/memory 页数据源——
 *  研究时间线 / 假设 FSM / 按需简报。MemoryBriefEvent 形状在 types.ts。 */
import { API } from "./client";
import type { MemoryBriefEvent } from "./types";

/** memory_events 行的公开形态（时间已转 ISO 8601，见后端 _dump_public）。 */
export interface MemoryEvent {
  id: string;
  kind: string;            // hypothesis | experiment_result | finding | decision | preference | topic
  content: string;
  subject: string;
  conversation_id: string;
  turn: number;
  thread_id: string;
  ts_iso: string;
  status: string;          // proposed | active | supported | refuted | superseded（hypothesis FSM）
  importance: number;
  strength: number;
  layer: string;           // LML | SML（FadeMem 双层，P1 起迁移）
  source: string;          // llm | rule | manual | agent
  /** 来源纪律：user=用户本人的陈述（假设/决定/偏好只认这一种）；literature=所引论文的
   *  摘录（带 e_refs）。旧事件缺此字段时后端按 user 兜底。 */
  origin?: "user" | "literature";
  entities: string[];
  meta: Record<string, unknown>;
  t_valid_from_iso: string | null;
  t_valid_to_iso: string | null;
}

/** 因果/时序边（UPSERT confirm_count 为确认次数）。 */
export interface MemoryEdge {
  id: string;
  src: string;
  dst: string;
  relation: string;        // refutes | supersedes | supports | elaborates | same_topic | cause
  kind: string;            // rule（P0）| llm（P1 升级）
  confirm_count: number;
  status: string;
}

export interface TimelineResp {
  events: MemoryEvent[];
  edges: MemoryEdge[];
  meta: {
    n_events: number;
    n_edges: number;
    time_range?: { expr: string; start_iso: string; end_iso: string } | null;
  };
}

export interface HypothesisItem extends MemoryEvent {
  transitions: { from: string; to: string; at: number; why: string; verdict_source: string }[];
  legal_next: string[];
}

/** 研究时间线：自然语言时间表达式（expr）或 kind/会话过滤。 */
export async function fetchMemoryTimeline(
  params: { expr?: string; kind?: string; conversation_id?: string; limit?: number } = {}
): Promise<TimelineResp> {
  const q = new URLSearchParams();
  if (params.expr) q.set("expr", params.expr);
  if (params.kind) q.set("kind", params.kind);
  if (params.conversation_id) q.set("conversation_id", params.conversation_id);
  if (params.limit) q.set("limit", String(params.limit));
  const r = await fetch(`${API}/api/memory/timeline?${q.toString()}`, { cache: "no-store" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

/** 假设 FSM 状态板数据。 */
export async function fetchMemoryHypotheses(): Promise<{ hypotheses: HypothesisItem[] }> {
  const r = await fetch(`${API}/api/memory/hypotheses`, { cache: "no-store" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

/** 按需构建开场研究简报（/chat 简报卡的挂载取数通道；SSE 为主通道）。 */
export async function postMemoryBrief(
  conversationId = "", useJudge = false
): Promise<MemoryBriefEvent> {
  const r = await fetch(`${API}/api/memory/brief`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ conversation_id: conversationId, use_judge: useJudge }),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
