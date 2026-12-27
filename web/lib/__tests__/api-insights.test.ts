/**
 * lib/api/insights.ts 学术洞察域单元测试：
 * streamSurvey / streamFutureChecks（经 _consumeSse 分发）与
 * streamCommunitySummary / streamIdeas（内联 SSE 帧循环）。
 *
 * 全局 fetch 打桩（ReadableStream 假 SSE body）；不触真实网络。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-insights.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import {
  streamCommunitySummary,
  streamFutureChecks,
  streamIdeas,
  streamSurvey,
} from "../api/insights.ts";
import { API } from "../api/client.ts";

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

function sseResp(chunks: string[]): Response {
  return { ok: true, status: 200, body: sseStream(chunks) } as unknown as Response;
}

function errResp(status: number, body: unknown): Response {
  return { ok: false, status, json: async () => body } as unknown as Response;
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------- streamSurvey ----------------

// 综述流：POST paper_ids + refresh，_consumeSse 将 status/delta/final/error 逐类送达。
test("streamSurvey：请求体缺省 refresh=false，四类事件全部分发", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"outline","note":"列提纲"}\n\n',
    'event: delta\ndata: {"section":"s1","text":"增"}\n\n',
    'event: final\ndata: {"sections":[],"stats":{"n":1}}\n\n',
    'event: error\ndata: {"message":"上游失败"}\n\n',
  ]));
  const on = { status: vi.fn(), delta: vi.fn(), final: vi.fn(), error: vi.fn() };
  await streamSurvey(["p1", "p2"], on);
  expect(on.status).toHaveBeenCalledWith({ stage: "outline", note: "列提纲" });
  expect(on.delta).toHaveBeenCalledWith({ section: "s1", text: "增" });
  expect(on.final).toHaveBeenCalledWith({ sections: [], stats: { n: 1 } });
  expect(on.error).toHaveBeenCalledWith({ message: "上游失败" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/graph/survey`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paper_ids: ["p1", "p2"], refresh: false }),
  });
});

// 综述流 refresh=true 且未提供任何处理器：请求体 refresh 透传，未知事件被忽略不抛错。
test("streamSurvey：refresh=true 透传且缺省处理器安全忽略事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"s","note":"n"}\n\n',
    'event: delta\ndata: {"section":"s","text":"t"}\n\n',
    'event: final\ndata: {"sections":[],"stats":{}}\n\n',
    'event: error\ndata: {"message":"m"}\n\n',
    'event: unknown\ndata: {"x":1}\n\n',
  ]));
  await expect(streamSurvey(["p1"], {}, true)).resolves.toBeUndefined();
  expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ paper_ids: ["p1"], refresh: true });
});

// 综述流非 2xx：httpError 拼接 detail 数组（FastAPI 校验错误）。
test("streamSurvey：非 2xx 抛 httpError 并拼接 detail 数组", async () => {
  fetchMock.mockResolvedValue(errResp(422, { detail: [{ msg: "paper_ids 为空" }, { msg: "refresh 非法" }] }));
  await expect(streamSurvey([], {})).rejects.toThrow("HTTP 422：paper_ids 为空；refresh 非法");
});

// 综述流 2xx 但 body 为空：同样走 httpError（只报状态码）。
test("streamSurvey：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null, json: async () => ({}) } as unknown as Response);
  await expect(streamSurvey(["p1"], {})).rejects.toThrow("HTTP 200");
});

// ---------------- streamFutureChecks ----------------

// 进展核查流：status/final/error 分发，请求体带 paper_ids。
test("streamFutureChecks：分发 status/final/error 并发送 paper_ids", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"check","note":"逐条核查"}\n\n',
    'event: final\ndata: {"items":[],"total":0}\n\n',
    'event: error\ndata: {"message":"超时"}\n\n',
  ]));
  const on = { status: vi.fn(), final: vi.fn(), error: vi.fn() };
  await streamFutureChecks(["p1"], on);
  expect(on.status).toHaveBeenCalledWith({ stage: "check", note: "逐条核查" });
  expect(on.final).toHaveBeenCalledWith({ items: [], total: 0 });
  expect(on.error).toHaveBeenCalledWith({ message: "超时" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/future-checks`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paper_ids: ["p1"] }),
  });
});

// 进展核查流缺省处理器：事件都被忽略，正常 resolve。
test("streamFutureChecks：缺省处理器安全忽略事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"s","note":"n"}\n\n',
    'event: final\ndata: {"items":[],"total":0}\n\n',
    'event: error\ndata: {"message":"m"}\n\n',
  ]));
  await expect(streamFutureChecks(["p1"], {})).resolves.toBeUndefined();
});

// 进展核查流非 2xx：抛 httpError，保留状态码并拼入后端 detail。
test("streamFutureChecks：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({ ok: false, status: 500, json: async () => ({ detail: "核查服务异常" }) } as unknown as Response);
  await expect(streamFutureChecks(["p1"], {})).rejects.toThrow("HTTP 500：核查服务异常");
});

// 进展核查流 2xx 无 body：抛 HTTP 200。
test("streamFutureChecks：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null } as unknown as Response);
  await expect(streamFutureChecks(["p1"], {})).rejects.toThrow("HTTP 200");
});

// ---------------- streamCommunitySummary ----------------

// 社区综述流（内联 SSE）：status/delta/final/error/done 全部分发，请求体含 community_id。
test("streamCommunitySummary：内联帧循环分发五类事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"sum","note":"生成中"}\n\n',
    'event: delta\ndata: {"text":"句子"}\n\n',
    'event: final\ndata: {"summary":"综述","claims":[],"anchors":{},"guardrails":[]}\n\n',
    'event: error\ndata: {"message":"断了"}\n\n',
    'event: done\ndata: {}\n\n',
  ]));
  const on = { status: vi.fn(), delta: vi.fn(), final: vi.fn(), error: vi.fn(), done: vi.fn() };
  await streamCommunitySummary(["p1"], 7, on);
  expect(on.status).toHaveBeenCalledWith({ stage: "sum", note: "生成中" });
  expect(on.delta).toHaveBeenCalledWith({ text: "句子" });
  expect(on.final).toHaveBeenCalledWith({ summary: "综述", claims: [], anchors: {}, guardrails: [] });
  expect(on.error).toHaveBeenCalledWith({ message: "断了" });
  expect(on.done).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/graph/summary`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paper_ids: ["p1"], community_id: 7 }),
  });
});

// 社区综述流缺省处理器：所有事件安全忽略。
test("streamCommunitySummary：缺省处理器安全忽略事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"s","note":"n"}\n\n',
    'event: delta\ndata: {"text":"t"}\n\n',
    'event: final\ndata: {"summary":"x","claims":[],"anchors":{},"guardrails":[]}\n\n',
    'event: error\ndata: {"message":"m"}\n\n',
    'event: done\ndata: {}\n\n',
  ]));
  await expect(streamCommunitySummary(["p1"], 1, {})).resolves.toBeUndefined();
});

// 社区综述流非 2xx：抛 httpError，保留状态码并拼入后端 detail。
test("streamCommunitySummary：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({ ok: false, status: 502, json: async () => ({ detail: "综述服务不可达" }) } as unknown as Response);
  await expect(streamCommunitySummary(["p1"], 1, {})).rejects.toThrow("HTTP 502：综述服务不可达");
});

// 社区综述流 2xx 无 body：抛 HTTP 200。
test("streamCommunitySummary：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null } as unknown as Response);
  await expect(streamCommunitySummary(["p1"], 1, {})).rejects.toThrow("HTTP 200");
});

// ---------------- streamIdeas ----------------

// Future Work 去重流（内联 SSE）：status/final/error/done 分发，请求体带 paper_ids。
test("streamIdeas：内联帧循环分发四类事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"dedup","note":"去重中"}\n\n',
    'event: final\ndata: {"solved":[],"open":[],"total":0}\n\n',
    'event: error\ndata: {"message":"失败"}\n\n',
    'event: done\ndata: {}\n\n',
  ]));
  const on = { status: vi.fn(), final: vi.fn(), error: vi.fn(), done: vi.fn() };
  await streamIdeas(["p1", "p2"], on);
  expect(on.status).toHaveBeenCalledWith({ stage: "dedup", note: "去重中" });
  expect(on.final).toHaveBeenCalledWith({ solved: [], open: [], total: 0 });
  expect(on.error).toHaveBeenCalledWith({ message: "失败" });
  expect(on.done).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/ideas`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paper_ids: ["p1", "p2"] }),
  });
});

// streamIdeas 缺省处理器：事件安全忽略。
test("streamIdeas：缺省处理器安全忽略事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"s","note":"n"}\n\n',
    'event: final\ndata: {"solved":[],"open":[],"total":0}\n\n',
    'event: error\ndata: {"message":"m"}\n\n',
    'event: done\ndata: {}\n\n',
  ]));
  await expect(streamIdeas(["p1"], {})).resolves.toBeUndefined();
});

// streamIdeas 非 2xx：抛 httpError，保留状态码并拼入后端 detail。
test("streamIdeas：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({ ok: false, status: 500, json: async () => ({ detail: "去重服务异常" }) } as unknown as Response);
  await expect(streamIdeas(["p1"], {})).rejects.toThrow("HTTP 500：去重服务异常");
});

// streamIdeas 2xx 无 body：抛 HTTP 200。
test("streamIdeas：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null } as unknown as Response);
  await expect(streamIdeas(["p1"], {})).rejects.toThrow("HTTP 200");
});
