/**
 * lib/api/chat.ts 问答流与会话管理域单元测试：
 * streamChat / resumeChat / stopChat 的 URL、body、signal 与错误口径；
 * 会话列表/轮次（cachedJSON + force 穿透）、改名/删除的缓存失效；Trace 回放兜底。
 *
 * 全局 fetch 打桩（含 ReadableStream 假 SSE body）；data-cache 用真实实现，
 * 仅用 spy 记录 invalidate 前缀；每例前清空缓存。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-chat.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

vi.mock("@/lib/data-cache", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/data-cache")>();
  return { ...actual, invalidate: vi.fn(actual.invalidate) };
});

import { invalidate as rawInvalidate } from "@/lib/data-cache";

import {
  deleteConversation,
  fetchQaTraceOrNull,
  getConversationTurns,
  listConversations,
  renameConversation,
  resumeChat,
  stopChat,
  streamChat,
} from "../api/chat.ts";
import { API } from "../api/client.ts";

const invalidateMock = vi.mocked(rawInvalidate);
const fetchMock = vi.fn();
const enc = new TextEncoder();

/** 按分片构造 SSE 假流。 */
function sseStream(chunks: string[]): ReadableStream<Uint8Array> {
  let i = 0;
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      if (i < chunks.length) controller.enqueue(enc.encode(chunks[i++]));
      else controller.close();
    },
  });
}

/** SSE 假响应：ok=true 且带 body。 */
function sseResp(chunks: string[]): Response {
  return { ok: true, status: 200, body: sseStream(chunks) } as unknown as Response;
}

/** JSON 假响应。 */
function jsonResp(data: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => data } as unknown as Response;
}

/** 非 2xx 假响应（json 返回 FastAPI detail）。 */
function errResp(status: number, body: unknown = { detail: "bad" }): Response {
  return { ok: false, status, json: async () => body } as unknown as Response;
}

beforeEach(() => {
  invalidateMock(); // 清空真实缓存
  invalidateMock.mockClear();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------- streamChat / resumeChat / stopChat ----------------

// streamChat 缺省参数：body 缺省 conversation_id=""、agent=auto、doc_mode=paper、thinking=true、
// thinking_effort=auto；SSE delta 文本回传。
test("streamChat：缺省参数拼出完整 body 并消费 SSE delta", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: delta\ndata: {"text":"你"}\n\nevent: delta\ndata: {"text":"好"}\n\n',
  ]));
  const deltas: string[] = [];
  await streamChat("问题", ["p1"], { delta: (t) => deltas.push(t) });
  expect(deltas).toEqual(["你", "好"]);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe(`${API}/api/chat`);
  expect(init.method).toBe("POST");
  expect(init.headers).toEqual({ "Content-Type": "application/json" });
  expect(init.signal).toBeUndefined();
  expect(JSON.parse(init.body)).toEqual({
    question: "问题",
    paper_ids: ["p1"],
    conversation_id: "",
    agent: "auto",
    doc_mode: "paper",
    thinking: true,
    thinking_effort: "auto",
  });
});

// streamChat 全量自定义参数：conversationId/agent/docMode/thinking/thinkingEffort/signal 均透传。
test("streamChat：自定义会话/Agent/模式/思考档位与 signal 透传", async () => {
  fetchMock.mockResolvedValue(sseResp(['event: final\ndata: {"answer":"完成"}\n\n']));
  const ac = new AbortController();
  let final: unknown = null;
  await streamChat("Q", ["p1", "p2"], { final: (d) => { final = d; } },
    "conv-1", "reader", "general", false, ac.signal, "deep");
  expect(final).toEqual({ answer: "完成" });
  const [, init] = fetchMock.mock.calls[0];
  expect(init.signal).toBe(ac.signal);
  expect(JSON.parse(init.body)).toEqual({
    question: "Q",
    paper_ids: ["p1", "p2"],
    conversation_id: "conv-1",
    agent: "reader",
    doc_mode: "general",
    thinking: false,
    thinking_effort: "deep",
  });
});

// streamChat 非 2xx：抛 httpError，detail 字符串拼入消息并保留状态码。
test("streamChat：非 2xx 抛出带 detail 的错误", async () => {
  fetchMock.mockResolvedValue(errResp(400, { detail: "问题为空" }));
  await expect(streamChat("", [], {})).rejects.toThrow("HTTP 400：问题为空");
});

// streamChat 2xx 但 body 为空（网关截断）：同样走 httpError 抛错，不得静默成功。
test("streamChat：2xx 但无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null, json: async () => ({}) } as unknown as Response);
  await expect(streamChat("Q", ["p1"], {})).rejects.toThrow("HTTP 200");
});

// resumeChat：POST /api/chat/{threadId}/resume，threadId 转义，signal 透传，SSE 正常消费。
test("resumeChat：编码 threadId、透传 signal 并消费 SSE", async () => {
  fetchMock.mockResolvedValue(sseResp(['event: delta\ndata: {"text":"续"}\n\n']));
  const ac = new AbortController();
  const deltas: string[] = [];
  await resumeChat("t/1", { delta: (t) => deltas.push(t) }, ac.signal);
  expect(deltas).toEqual(["续"]);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/chat/t%2F1/resume`, {
    method: "POST", signal: ac.signal,
  });
});

// resumeChat 非 2xx：抛 httpError（detail 数组消息拼接）。
test("resumeChat：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(404, { detail: [{ msg: "线程不存在" }] }));
  await expect(resumeChat("gone", {})).rejects.toThrow("HTTP 404：线程不存在");
});

// resumeChat 2xx 无 body：抛错而不是 TypeError。
test("resumeChat：2xx 但无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null, json: async () => ({}) } as unknown as Response);
  await expect(resumeChat("t1", {})).rejects.toThrow("HTTP 200");
});

// stopChat：POST /api/chat/{threadId}/stop，成功 resolve（无返回值）。
test("stopChat：POST stop 成功 resolve", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await expect(stopChat("t/1")).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/chat/t%2F1/stop`, { method: "POST" });
});

// stopChat 非 2xx：抛 httpError 透出 detail。
test("stopChat：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(409, { detail: "线程已结束" }));
  await expect(stopChat("t1")).rejects.toThrow("HTTP 409：线程已结束");
});

// ---------------- 会话管理 ----------------

// listConversations 缺省：limit=50、无 doc_mode；返回 conversations 数组。
test("listConversations：缺省 limit=50 且不带 doc_mode", async () => {
  const conversations = [{ id: "c1", title: "会话", turns: 2, updated_at: 1 }];
  fetchMock.mockResolvedValue(jsonResp({ conversations }));
  await expect(listConversations()).resolves.toEqual(conversations);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/conversations?limit=50`, { cache: "no-cache" });
});

// listConversations 带 docMode：query 追加 doc_mode；TTL 内二次调用命中缓存。
test("listConversations：docMode 进入 query 且 TTL 内命中缓存", async () => {
  fetchMock.mockResolvedValue(jsonResp({ conversations: [] }));
  await expect(listConversations(10, false, "general")).resolves.toEqual([]);
  await listConversations(10, false, "general");
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/conversations?limit=10&doc_mode=general`, { cache: "no-cache" });
});

// listConversations force=true：绕过缓存强制回源（切页/写后刷新）。
test("listConversations：force=true 绕过缓存再次请求", async () => {
  fetchMock.mockResolvedValueOnce(jsonResp({ conversations: [{ id: "c1" }] }));
  fetchMock.mockResolvedValueOnce(jsonResp({ conversations: [{ id: "c2" }] }));
  await expect(listConversations()).resolves.toEqual([{ id: "c1" }]);
  await expect(listConversations(50, true)).resolves.toEqual([{ id: "c2" }]);
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

// listConversations 非 2xx：cachedJSON 抛 HTTP <status>。
test("listConversations：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 500));
  await expect(listConversations()).rejects.toThrow("HTTP 500");
});

// getConversationTurns：id 转义进路径，返回 turns 数组。
test("getConversationTurns：id 转义并返回 turns", async () => {
  const turns = [{ thread_id: "t1", turn: 1, question: "Q", answer: "A", status: "done", created_at: 1 }];
  fetchMock.mockResolvedValue(jsonResp({ turns }));
  await expect(getConversationTurns("c/1")).resolves.toEqual(turns);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/conversations/c%2F1/turns`, { cache: "no-cache" });
});

// getConversationTurns force=true：在途轮次轮询必须绕过 10s 缓存回源。
test("getConversationTurns：force=true 绕过缓存回源", async () => {
  fetchMock.mockResolvedValueOnce(jsonResp({ turns: [] }));
  fetchMock.mockResolvedValueOnce(jsonResp({ turns: [{ turn: 2 }] }));
  await getConversationTurns("c1");
  await expect(getConversationTurns("c1", true)).resolves.toEqual([{ turn: 2 }]);
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

// getConversationTurns 非 2xx：cachedJSON 抛 HTTP <status>（会话页据此走本地兜底）。
test("getConversationTurns：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 404));
  await expect(getConversationTurns("missing")).rejects.toThrow("HTTP 404");
});

// renameConversation：PATCH JSON title，成功失效 api/conversations 前缀。
test("renameConversation：PATCH 标题并失效会话缓存", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await expect(renameConversation("c/1", "新名")).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/conversations/c%2F1`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: "新名" }),
  });
  expect(invalidateMock).toHaveBeenCalledWith("api/conversations");
});

// renameConversation 非 2xx：抛 httpError 且不失效缓存。
test("renameConversation：非 2xx 抛 httpError 且不失效缓存", async () => {
  fetchMock.mockResolvedValue(errResp(404, { detail: "会话不存在" }));
  await expect(renameConversation("c1", "x")).rejects.toThrow("HTTP 404：会话不存在");
  expect(invalidateMock).not.toHaveBeenCalled();
});

// deleteConversation：DELETE 路径，成功失效 api/conversations 前缀。
test("deleteConversation：DELETE 并失效会话缓存", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await expect(deleteConversation("c/2")).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/conversations/c%2F2`, { method: "DELETE" });
  expect(invalidateMock).toHaveBeenCalledWith("api/conversations");
});

// deleteConversation 非 2xx：抛 httpError（HTML 错误页也只报状态码）。
test("deleteConversation：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 500,
    json: async () => {
      throw new SyntaxError("Unexpected token <");
    },
  } as unknown as Response);
  await expect(deleteConversation("c1")).rejects.toThrow("HTTP 500");
});

// fetchQaTraceOrNull：回放存在时透传 trace 对象。
test("fetchQaTraceOrNull：回放成功返回 trace", async () => {
  const trace = { thread_id: "t1", final: { answer: "A" } };
  fetchMock.mockResolvedValue(jsonResp(trace));
  await expect(fetchQaTraceOrNull("t1")).resolves.toEqual(trace);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/qa/t1`, { cache: "no-store" });
});

// fetchQaTraceOrNull：回放缺失（404）时返回 null，调用方走纯文本兜底。
test("fetchQaTraceOrNull：404 时返回 null 不抛错", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 404));
  await expect(fetchQaTraceOrNull("gone")).resolves.toBeNull();
});
