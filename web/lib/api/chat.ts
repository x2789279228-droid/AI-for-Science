/** Chat 域 API（R10 自 api.ts 逐字迁出）：流式问答/续跑/停止 + 会话管理 +
 *  Trace 回放兜底。SSE 帧解析复用 sse.consumeSSE。 */
import { cachedJSON, invalidate as _invalidate } from "@/lib/data-cache";

import { API, httpError } from "./client";
import { fetchQaTrace } from "./trace";
import type { QaTrace, SSEHandlers } from "./types";
import { consumeSSE } from "./sse";

/** POST SSE 流式问答。conversationId 可选：断点续跑按会话归属，缺省由后端生成。
 * agent 为 UI 强制指定的 Agent（auto/reader/…），最高路由优先级，缺省 auto。
 * docMode：paper（学术文献）| general（普通文档）——决定后端工具/意图白名单。
 * thinking：旧布尔开关（保留兼容）；P2 新增 thinkingEffort ∈ auto/off/low/deep，
 * 缺省 auto（后端按题面分档）。旧布尔由后端迁移推导（true→deep / false→off）。
 * signal：卸载/取消时中断下载（useChatStream 按 run 传入）。 */
export async function streamChat(
  question: string,
  paperIds: string[],
  on: SSEHandlers,
  conversationId?: string,
  agent: string = "auto",
  docMode: "paper" | "general" = "paper",
  thinking: boolean = true,
  signal?: AbortSignal,
  thinkingEffort: string = "auto"
): Promise<void> {
  const resp = await fetch(`${API}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      paper_ids: paperIds,
      conversation_id: conversationId ?? "",
      agent,
      doc_mode: docMode,
      thinking,
      thinking_effort: thinkingEffort,
    }),
    signal,
  });
  if (!resp.ok || !resp.body) throw await httpError(resp);
  await consumeSSE(resp, on);
}

/** 断点续跑：从最近 checkpoint 继续失败的线程，SSE 事件协议与 streamChat 一致。 */
export async function resumeChat(threadId: string, on: SSEHandlers, signal?: AbortSignal): Promise<void> {
  const resp = await fetch(
    `${API}/api/chat/${encodeURIComponent(threadId)}/resume`, { method: "POST", signal });
  if (!resp.ok || !resp.body) throw await httpError(resp);
  await consumeSSE(resp, on);
}

/** 停止生成（协作式）：后端置位取消标志，responder 中断并以已生成部分收尾。 */
export async function stopChat(threadId: string): Promise<void> {
  const r = await fetch(`${API}/api/chat/${encodeURIComponent(threadId)}/stop`, { method: "POST" });
  if (!r.ok) throw await httpError(r);
}

// ---------------- 会话管理（ChatGLM 式会话侧栏数据源） ----------------

export interface ConversationInfo {
  id: string;
  title: string;
  turns: number;
  last_question?: string;
  updated_at: number;
}

/** 会话指针 localStorage 键：按模式隔离（专业/普通各自记住活跃会话，互不串历史）。 */
export const convKeyFor = (docMode: "paper" | "general"): string =>
  `meridian_conversation_id:${docMode === "general" ? "general" : "paper"}`;

export interface TurnRecord {
  thread_id: string;
  turn: number;
  question: string;
  answer: string;
  status: "running" | "done" | "failed";
  created_at: number;
}

export async function listConversations(
  limit = 50, force = false, docMode?: "paper" | "general"
): Promise<ConversationInfo[]> {
  const p = new URLSearchParams({ limit: String(limit) });
  if (docMode) p.set("doc_mode", docMode);
  const d = await cachedJSON<{ conversations: ConversationInfo[] }>(
    `${API}/api/conversations?${p}`, 3000, { force });
  return d.conversations;
}

/** 会话轮次。force=true 绕过 10s 缓存：在途轮次（running）的轮询必须每次都回源。 */
export async function getConversationTurns(conversationId: string, force = false): Promise<TurnRecord[]> {
  const d = await cachedJSON<{ turns: TurnRecord[] }>(
    `${API}/api/conversations/${encodeURIComponent(conversationId)}/turns`, 10000, { force });
  return d.turns;
}

export async function renameConversation(conversationId: string, title: string): Promise<void> {
  const r = await fetch(`${API}/api/conversations/${encodeURIComponent(conversationId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  if (!r.ok) throw await httpError(r);
  _invalidate("api/conversations");
}

export async function deleteConversation(conversationId: string): Promise<void> {
  const r = await fetch(`${API}/api/conversations/${encodeURIComponent(conversationId)}`, {
    method: "DELETE",
  });
  if (!r.ok) throw await httpError(r);
  _invalidate("api/conversations");
}

/** Trace 回放（thread_id 即 trace_id）：会话历史还原 final 元数据的数据源。 */
export async function fetchQaTraceOrNull(traceId: string): Promise<QaTrace | null> {
  try {
    return await fetchQaTrace(traceId);
  } catch {
    return null;   // 回放缺失（旧数据/降级）→ 调用方走纯文本兜底
  }
}
