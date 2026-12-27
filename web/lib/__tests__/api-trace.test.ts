/**
 * lib/api/trace.ts Trace 回放与健康报告域单元测试：
 * fetchHealthReport（可传 AbortSignal）/ fetchQaRecent（items 数组兜底）/ fetchQaTrace。
 *
 * 全局 fetch 打桩；不触真实网络。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-trace.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { fetchHealthReport, fetchQaRecent, fetchQaTrace } from "../api/trace.ts";
import { API } from "../api/client.ts";

const fetchMock = vi.fn();

/** 最小 Response：JSON 载荷（status 决定 ok）。 */
function jsonResp(data: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => data } as unknown as Response;
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// fetchHealthReport 无 signal：no-store 拉取健康聚合，返回完整报告对象。
test("fetchHealthReport：无 signal 时 GET health-report 并返回报告", async () => {
  const report = { total: 88, greyed: false, scores: {} };
  fetchMock.mockResolvedValue(jsonResp(report));
  await expect(fetchHealthReport()).resolves.toEqual(report);
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/health-report`, { cache: "no-store", signal: undefined });
});

// fetchHealthReport 传入 AbortSignal：同一 signal 对象原样传给 fetch（卸载中断）。
test("fetchHealthReport：AbortSignal 原样透传给 fetch", async () => {
  const ac = new AbortController();
  fetchMock.mockResolvedValue(jsonResp({ total: null }));
  await fetchHealthReport(ac.signal);
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/health-report`, { cache: "no-store", signal: ac.signal });
});

// fetchHealthReport 非 2xx：抛 httpError，保留状态码并拼入后端 detail。
test("fetchHealthReport：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 503,
    json: async () => ({ detail: "健康快照尚在写入" }),
  } as unknown as Response);
  await expect(fetchHealthReport()).rejects.toThrow("HTTP 503：健康快照尚在写入");
});

// fetchHealthReport 网络异常：原样向上传播。
test("fetchHealthReport：网络异常向上传播", async () => {
  fetchMock.mockRejectedValue(new Error("net down"));
  await expect(fetchHealthReport()).rejects.toThrow("net down");
});

// fetchQaRecent 缺省 limit=3：返回 items 数组。
test("fetchQaRecent：缺省 limit=3 返回 items 数组", async () => {
  const items = [{ thread_id: "t1", question: "Q", status: "done", ts: 1, claims: { supported: 1, needs_check: 0, unsupported: 0, absent: 0 } }];
  fetchMock.mockResolvedValue(jsonResp({ items }));
  await expect(fetchQaRecent()).resolves.toEqual(items);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/qa/recent?limit=3`, { cache: "no-store" });
});

// fetchQaRecent 自定义 limit：limit 写入 query。
test("fetchQaRecent：自定义 limit 写入 query", async () => {
  fetchMock.mockResolvedValue(jsonResp({ items: [] }));
  await expect(fetchQaRecent(10)).resolves.toEqual([]);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/qa/recent?limit=10`, { cache: "no-store" });
});

// fetchQaRecent 响应缺 items 字段：返回空数组兜底（旧后端/异常形状）。
test("fetchQaRecent：缺 items 字段返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp({}));
  await expect(fetchQaRecent()).resolves.toEqual([]);
});

// fetchQaRecent items 为 null（非数组）：返回空数组。
test("fetchQaRecent：items 非数组返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp({ items: null }));
  await expect(fetchQaRecent()).resolves.toEqual([]);
});

// fetchQaRecent 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("fetchQaRecent：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 500,
    json: async () => ({ detail: "recent 查询失败" }),
  } as unknown as Response);
  await expect(fetchQaRecent()).rejects.toThrow("HTTP 500：recent 查询失败");
});

// fetchQaTrace：trace_id 转义进路径，no-store 返回回放对象。
test("fetchQaTrace：trace_id 转义并返回回放载荷", async () => {
  const trace = { thread_id: "t/1", final: { answer: "ok" } };
  fetchMock.mockResolvedValue(jsonResp(trace));
  await expect(fetchQaTrace("t/1")).resolves.toEqual(trace);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/qa/t%2F1`, { cache: "no-store" });
});

// fetchQaTrace 404：抛 httpError 带 detail（fetchQaTraceOrNull 依赖此异常转 null）。
test("fetchQaTrace：404 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 404,
    json: async () => ({ detail: "trace 不存在" }),
  } as unknown as Response);
  await expect(fetchQaTrace("gone")).rejects.toThrow("HTTP 404：trace 不存在");
});
