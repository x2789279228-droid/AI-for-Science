/**
 * lib/api/discover.ts Discover 域单元测试：
 * streamDiscover / streamMultiSearch（内联 SSE）、discoverDownload / multiDownload、
 * fetchRepro、trackingApi（订阅/条目/刷新/忽略）与 recommendApi（带 X-User-Id 隔离头）。
 *
 * 全局 fetch 打桩（ReadableStream 假 SSE body）；localStorage 每例前清空并预置测试 uid。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-discover.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import {
  discoverDownload,
  fetchRepro,
  multiDownload,
  recommendApi,
  streamDiscover,
  streamMultiSearch,
  trackingApi,
} from "../api/discover.ts";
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

function jsonResp(data: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => data } as unknown as Response;
}

function errResp(status: number, body: unknown = { detail: "失败" }): Response {
  return { ok: false, status, json: async () => body } as unknown as Response;
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("scholar_uid", "u-test");
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------- streamDiscover ----------------

// 发现流（内联 SSE）：缺省 auto=false / max_results=6，五类事件分发到位。
test("streamDiscover：缺省请求体并分发 status/results/final/error/done", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"search","note":"检索 arXiv","query":"RAG"}\n\n',
    'event: discover_results\ndata: {"query":"RAG","entries":[],"source":"arxiv"}\n\n',
    'event: final\ndata: {"note":"完成","n":0}\n\n',
    'event: error\ndata: {"message":"上游超时"}\n\n',
    'event: done\ndata: {}\n\n',
  ]));
  const on = { status: vi.fn(), results: vi.fn(), final: vi.fn(), error: vi.fn(), done: vi.fn() };
  await streamDiscover("RAG", on);
  expect(on.status).toHaveBeenCalledWith({ stage: "search", note: "检索 arXiv", query: "RAG" });
  expect(on.results).toHaveBeenCalledWith({ query: "RAG", entries: [], source: "arxiv" });
  expect(on.final).toHaveBeenCalledWith({ note: "完成", n: 0 });
  expect(on.error).toHaveBeenCalledWith({ message: "上游超时" });
  expect(on.done).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/discover`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query: "RAG", auto: false, max_results: 6 }),
  });
});

// 发现流自定义 auto=true / maxResults=3，且未提供处理器：事件安全忽略、请求体正确。
test("streamDiscover：自定义 auto/maxResults 与缺省处理器", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"s","note":"n"}\n\n',
    'event: discover_results\ndata: {"query":"q","entries":[],"source":"s"}\n\n',
    'event: final\ndata: {}\n\n',
    'event: error\ndata: {"message":"m"}\n\n',
    'event: done\ndata: {}\n\n',
  ]));
  await expect(streamDiscover("q", {}, true, 3)).resolves.toBeUndefined();
  expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ query: "q", auto: true, max_results: 3 });
});

// 发现流非 2xx：抛 httpError，保留状态码并拼入后端 detail。
test("streamDiscover：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({ ok: false, status: 500, json: async () => ({ detail: "检索服务未配置" }) } as unknown as Response);
  await expect(streamDiscover("q", {})).rejects.toThrow("HTTP 500：检索服务未配置");
});

// 发现流 2xx 无 body：抛 HTTP 200。
test("streamDiscover：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null } as unknown as Response);
  await expect(streamDiscover("q", {})).rejects.toThrow("HTTP 200");
});

// ---------------- discoverDownload / multiDownload ----------------

// discoverDownload：POST {arxiv_id}，返回 paper_id/job_id。
test("discoverDownload：POST arxiv_id 并返回入库结果", async () => {
  const out = { paper_id: "p1", job_id: "j1" };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(discoverDownload("2401.00001")).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/discover/download`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ arxiv_id: "2401.00001" }),
  });
});

// discoverDownload 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("discoverDownload：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({ ok: false, status: 502, json: async () => ({ detail: "arXiv 下载失败" }) } as unknown as Response);
  await expect(discoverDownload("x")).rejects.toThrow("HTTP 502：arXiv 下载失败");
});

// multiDownload：arxiv_id 与 pdf_url 均透传（多源候选可只给 pdf_url）。
test("multiDownload：透传 arxiv_id 与 pdf_url", async () => {
  fetchMock.mockResolvedValue(jsonResp({ paper_id: "p2", job_id: null }));
  await expect(multiDownload("2401.2", "https://arxiv.org/pdf/2401.2")).resolves.toEqual({ paper_id: "p2", job_id: null });
  expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
    arxiv_id: "2401.2", pdf_url: "https://arxiv.org/pdf/2401.2",
  });
});

// multiDownload 缺省参数：两个字段归一为空串（不产生 undefined）。
test("multiDownload：缺省字段归一为空串", async () => {
  fetchMock.mockResolvedValue(jsonResp({ paper_id: "p3", job_id: null }));
  await multiDownload("2401.3");
  expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ arxiv_id: "2401.3", pdf_url: "" });

  fetchMock.mockResolvedValue(jsonResp({ paper_id: "p4", job_id: null }));
  await multiDownload("", undefined);
  expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ arxiv_id: "", pdf_url: "" });
});

// multiDownload 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("multiDownload：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({ ok: false, status: 404, json: async () => ({ detail: "PDF 直链不可用" }) } as unknown as Response);
  await expect(multiDownload("", "https://x/y.pdf")).rejects.toThrow("HTTP 404：PDF 直链不可用");
});

// ---------------- fetchRepro ----------------

// fetchRepro：title 转义进 query，no-store 拉取复现仓库列表。
test("fetchRepro：title 编码进入 query 并返回仓库列表", async () => {
  const out = { ok: true, repos: [{ repo: "a/b", stars: 10, pushed_at: "", license: "MIT", url: "u" }], source: "github" };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(fetchRepro("A & B")).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/discover/repro?title=A%20%26%20B`, { cache: "no-store" });
});

// fetchRepro 非 2xx：降级为 {ok:false,repos:[]}，不解析 body。
test("fetchRepro：非 2xx 降级返回空结果且不解析 body", async () => {
  const json = vi.fn();
  fetchMock.mockResolvedValue({ ok: false, status: 500, json } as unknown as Response);
  await expect(fetchRepro("x")).resolves.toEqual({ ok: false, repos: [] });
  expect(json).not.toHaveBeenCalled();
});

// ---------------- streamMultiSearch ----------------

// 多源检索流：body 原样序列化，事件分发与 streamDiscover 同协议。
test("streamMultiSearch：透传查询体并分发全部事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"multi","note":"多源检索","source":"openalex"}\n\n',
    'event: discover_results\ndata: {"query":"q","entries":[],"source":"multi"}\n\n',
    'event: final\ndata: {"note":"ok"}\n\n',
    'event: error\ndata: {"message":"坏 query"}\n\n',
    'event: done\ndata: {}\n\n',
  ]));
  const on = { status: vi.fn(), results: vi.fn(), final: vi.fn(), error: vi.fn(), done: vi.fn() };
  const body = { title: "Attention", doi: "10.1/x" };
  await streamMultiSearch(body, on);
  expect(on.status).toHaveBeenCalledWith({ stage: "multi", note: "多源检索", source: "openalex" });
  expect(on.results).toHaveBeenCalledWith({ query: "q", entries: [], source: "multi" });
  expect(on.final).toHaveBeenCalledWith({ note: "ok" });
  expect(on.error).toHaveBeenCalledWith({ message: "坏 query" });
  expect(on.done).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/discover/search`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
});

// 多源检索流缺省处理器：事件安全忽略。
test("streamMultiSearch：缺省处理器安全忽略事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"s","note":"n"}\n\n',
    'event: discover_results\ndata: {"query":"q","entries":[],"source":"s"}\n\n',
    'event: final\ndata: {}\n\n',
    'event: error\ndata: {"message":"m"}\n\n',
    'event: done\ndata: {}\n\n',
  ]));
  await expect(streamMultiSearch({ doi: "10.1/x" }, {})).resolves.toBeUndefined();
});

// 多源检索流非 2xx：抛 httpError，保留状态码并拼入后端 detail。
test("streamMultiSearch：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({ ok: false, status: 503, json: async () => ({ detail: "多源检索不可用" }) } as unknown as Response);
  await expect(streamMultiSearch({ query: "q" }, {})).rejects.toThrow("HTTP 503：多源检索不可用");
});

// 多源检索流 2xx 无 body：抛 HTTP 200。
test("streamMultiSearch：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null } as unknown as Response);
  await expect(streamMultiSearch({ query: "q" }, {})).rejects.toThrow("HTTP 200");
});

// ---------------- trackingApi ----------------

// 订阅列表：返回 subscriptions；响应缺字段 → 空数组兜底。
test("trackingApi.subs：返回订阅数组且缺字段兜底为空", async () => {
  const subs = [{ id: "s1", name: "RAG", query_type: "topic", value: "rag", enabled: 1 }];
  fetchMock.mockResolvedValueOnce(jsonResp({ subscriptions: subs }));
  await expect(trackingApi.subs()).resolves.toEqual(subs);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/tracking/subscriptions`);

  fetchMock.mockResolvedValueOnce(jsonResp({}));
  await expect(trackingApi.subs()).resolves.toEqual([]);
});

// 订阅列表非 2xx（HTML 错误页）：httpError 抛错不得把错误页解析成空列表假成功。
test("trackingApi.subs：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue({
    ok: false, status: 502,
    json: async () => {
      throw new SyntaxError("Unexpected token <");
    },
  } as unknown as Response);
  await expect(trackingApi.subs()).rejects.toThrow("HTTP 502");
});

// addSub：POST JSON {name, query_type, value}，成功 resolve undefined。
test("trackingApi.addSub：POST 订阅体并成功 resolve", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await expect(trackingApi.addSub("RAG", "topic", "rag")).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/tracking/subscriptions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: "RAG", query_type: "topic", value: "rag" }),
  });
});

// addSub 非 2xx：httpError 透出 detail。
test("trackingApi.addSub：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(400, { detail: "value 不能为空" }));
  await expect(trackingApi.addSub("RAG", "topic", "")).rejects.toThrow("HTTP 400：value 不能为空");
});

// delSub：DELETE 编码路径，成功 resolve。
test("trackingApi.delSub：DELETE 编码路径并成功 resolve", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await expect(trackingApi.delSub("s/1")).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/tracking/subscriptions/s%2F1`, { method: "DELETE" });
});

// delSub 非 2xx：httpError 抛错（删除失败不得被静默吞掉）。
test("trackingApi.delSub：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(404, { detail: "订阅不存在" }));
  await expect(trackingApi.delSub("gone")).rejects.toThrow("HTTP 404：订阅不存在");
});

// refresh：POST 触发抓取，返回 results 数组。
test("trackingApi.refresh：POST 刷新并返回 results", async () => {
  const results = [{ sub_id: "s1", channel: "arxiv", fetched: 3, added: 1 }];
  fetchMock.mockResolvedValue(jsonResp({ results }));
  await expect(trackingApi.refresh()).resolves.toEqual(results);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/tracking/refresh`, { method: "POST" });
});

// refresh 非 2xx：httpError 抛错。
test("trackingApi.refresh：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(500, { detail: "抓取失败" }));
  await expect(trackingApi.refresh()).rejects.toThrow("HTTP 500：抓取失败");
});

// items 缺省参数：URL 带空 query（?），返回 items；响应缺字段 → 空数组。
test("trackingApi.items：缺省参数与缺 items 字段兜底", async () => {
  const items = [{ id: "i1", sub_id: "s1", arxiv_id: "2401.1", title: "T", published: "", authors: [], status: "new", added_at: 1 }];
  fetchMock.mockResolvedValueOnce(jsonResp({ items }));
  await expect(trackingApi.items()).resolves.toEqual(items);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/tracking/items?`, { cache: "no-store" });

  fetchMock.mockResolvedValueOnce(jsonResp({}));
  await expect(trackingApi.items()).resolves.toEqual([]);
});

// items 带过滤参数：仅非空值进入 query 且编码；空串被剔除。
test("trackingApi.items：过滤空值并序列化 query", async () => {
  fetchMock.mockResolvedValue(jsonResp({ items: [] }));
  await trackingApi.items({ sub_id: "s/1", status: "new" });
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/tracking/items?sub_id=s%2F1&status=new`, { cache: "no-store" });

  fetchMock.mockResolvedValue(jsonResp({ items: [] }));
  await trackingApi.items({ sub_id: "", status: "new" });
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/tracking/items?status=new`, { cache: "no-store" });
});

// items 非 2xx：httpError 抛错。
test("trackingApi.items：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(500, { detail: "查询失败" }));
  await expect(trackingApi.items()).rejects.toThrow("HTTP 500：查询失败");
});

// dismiss：POST 编码路径 /dismiss，成功 resolve。
test("trackingApi.dismiss：POST dismiss 并成功 resolve", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await expect(trackingApi.dismiss("i/1")).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/tracking/items/i%2F1/dismiss`, { method: "POST" });
});

// dismiss 非 2xx：httpError 抛错。
test("trackingApi.dismiss：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(404, { detail: "条目不存在" }));
  await expect(trackingApi.dismiss("gone")).rejects.toThrow("HTTP 404：条目不存在");
});

// ---------------- recommendApi ----------------

// 推荐列表缺省 refresh=false：带 X-User-Id 隔离头 + no-store，返回完整推荐载荷。
test("recommendApi.list：缺省 refresh=false 且带 X-User-Id 头", async () => {
  const out = { recommendations: [{ id: null, title: "T", arxiv_id: "2401.1", scores: {}, reason: "r" }], note: "n" };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(recommendApi.list()).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/recommendations?refresh=false`, {
    headers: { "X-User-Id": "u-test" },
    cache: "no-store",
  });
});

// 推荐列表 refresh=true：query 透传 true。
test("recommendApi.list：refresh=true 写入 query", async () => {
  fetchMock.mockResolvedValue(jsonResp({ recommendations: [] }));
  await expect(recommendApi.list(true)).resolves.toEqual({ recommendations: [] });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/recommendations?refresh=true`, {
    headers: { "X-User-Id": "u-test" },
    cache: "no-store",
  });
});

// 推荐列表非 2xx（HTML 错误页）：抛 httpError，不把错误页当空数据假成功。
test("recommendApi.list：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue({
    ok: false, status: 503,
    json: async () => {
      throw new SyntaxError("Unexpected token <");
    },
  } as unknown as Response);
  await expect(recommendApi.list()).rejects.toThrow("HTTP 503");
});

// 推荐反馈：POST {vote}，带 Content-Type 与 X-User-Id 双头；成功 resolve。
test("recommendApi.vote：POST 反馈体并携带用户隔离头", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await expect(recommendApi.vote("rec-1", 1)).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/recommendations/rec-1/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-User-Id": "u-test" },
    body: JSON.stringify({ vote: 1 }),
  });

  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await recommendApi.vote("rec-2", -1);
  expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ vote: -1 });
});

// 推荐反馈：recId 走 encodeURIComponent（含 / 与空格的 id 不得破坏路径）。
test("recommendApi.vote：recId 编码后进入路径", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200 } as unknown as Response);
  await recommendApi.vote("rec/1 2", 1);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/recommendations/rec%2F1%202/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-User-Id": "u-test" },
    body: JSON.stringify({ vote: 1 }),
  });
});

// 推荐反馈非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("recommendApi.vote：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({ ok: false, status: 409, json: async () => ({ detail: "推荐条目已失效" }) } as unknown as Response);
  await expect(recommendApi.vote("rec-1", 1)).rejects.toThrow("HTTP 409：推荐条目已失效");
});
