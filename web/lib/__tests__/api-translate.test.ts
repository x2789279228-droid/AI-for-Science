/**
 * lib/api/translate.ts 翻译域单元测试：
 * streamTranslate（内联 SSE：t_delta/final/error/done、fidelity/alignment 透传、signal）；
 * fetchTranslation（cachedJSON + blocks 兜底 + 失败静默）；划词翻译与术语表。
 *
 * 全局 fetch 打桩；data-cache 用真实实现，每例前清空缓存。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-translate.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { invalidate } from "@/lib/data-cache";

import {
  addTerm,
  fetchTerminology,
  fetchTranslation,
  streamTranslate,
  translateSelection,
} from "../api/translate.ts";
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

beforeEach(() => {
  invalidate();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------- streamTranslate ----------------

// 完整事件流：t_delta（含 fidelity_ok / alignment 透传）、final、error、done 全部送达；
// 请求体与 AbortSignal 原样传给 fetch。
test("streamTranslate：派发 t_delta/final/error/done 并透传 fidelity 与 alignment", async () => {
  const alignment = {
    pairs: [{ src: "A", dst: "甲", confidence: 0.9, src_span: [0, 1], dst_span: [0, 1], n_src: 1, n_dst: 1 }],
    unmatched_src: [], unmatched_dst: [], unmatched_src_spans: [], unmatched_dst_spans: [],
    n_src: 1, n_dst: 1, method: "rule",
  };
  const delta = {
    block_id: "b1", text: "译文", format_ok: true, done: 1, total: 2,
    fidelity_ok: false,
    fidelity_warnings: [{ code: "number_changed", detail: "数值缺失", severity: "high" }],
    alignment,
  };
  const final = { done: 2, total: 2, cached: 0, failed: 0, format_bad: 0 };
  fetchMock.mockResolvedValue(sseResp([
    `event: t_delta\ndata: ${JSON.stringify(delta)}\n\n`,
    `event: final\ndata: ${JSON.stringify(final)}\n\n`,
    `event: error\ndata: {"message":"上游超时"}\n\n`,
    `event: done\ndata: {}\n\n`,
  ]));
  const got = { tDelta: vi.fn(), final: vi.fn(), error: vi.fn(), done: vi.fn() };
  const ac = new AbortController();
  const body = { lang: "en", page: 2, section: "intro", block_ids: ["b1", "b2"], include_extras: true };
  await streamTranslate("p/1", body, got, ac.signal);

  expect(got.tDelta).toHaveBeenCalledWith(delta);
  expect(got.final).toHaveBeenCalledWith(final);
  expect(got.error).toHaveBeenCalledWith({ message: "上游超时" });
  expect(got.done).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p%2F1/translate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: ac.signal,
  });
});

// 空请求体 + 空处理器：未提供任何回调时事件被静默忽略，不得因 undefined 调用抛错。
test("streamTranslate：空 body 与缺省处理器可正常结束", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: t_delta\ndata: {"block_id":"b1","text":"x","format_ok":true,"done":1,"total":1}\n\n',
    'event: final\ndata: {"done":1,"total":1,"cached":0,"failed":0,"format_bad":0}\n\n',
    'event: error\ndata: {"message":"x"}\n\n',
    "event: done\ndata: {}\n\n",
  ]));
  await expect(streamTranslate("p1", {}, {})).resolves.toBeUndefined();
  const [, init] = fetchMock.mock.calls[0];
  expect(init.body).toBe("{}");
  expect(init.signal).toBeUndefined();
});

// 非 2xx：抛 httpError，保留状态码并拼入后端 detail。
test("streamTranslate：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 422,
    json: async () => ({ detail: "page 越界" }),
  } as unknown as Response);
  await expect(streamTranslate("p1", {}, {})).rejects.toThrow("HTTP 422：page 越界");
});

// 2xx 但无 body（代理截断）：抛 HTTP 200，不进入读流。
test("streamTranslate：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null } as unknown as Response);
  await expect(streamTranslate("p1", {}, {})).rejects.toThrow("HTTP 200");
});

// ---------------- fetchTranslation ----------------

// fetchTranslation：缺省 lang=zh，返回 blocks；TTL 内二次调用命中内存缓存不再请求。
test("fetchTranslation：缺省 lang=zh 且 TTL 内命中缓存", async () => {
  const blocks = { b1: { text: "译文", format_ok: true } };
  fetchMock.mockResolvedValue(jsonResp({ blocks }));
  await expect(fetchTranslation("p/1")).resolves.toEqual(blocks);
  await expect(fetchTranslation("p/1")).resolves.toEqual(blocks);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/papers/p%2F1/translation?lang=zh`, { cache: "no-cache" });
});

// fetchTranslation 自定义 lang：lang 进入 query；响应缺 blocks → 空对象兜底。
test("fetchTranslation：自定义 lang 且缺 blocks 时返回空对象", async () => {
  fetchMock.mockResolvedValue(jsonResp({}));
  await expect(fetchTranslation("p1", "en")).resolves.toEqual({});
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p1/translation?lang=en`, { cache: "no-cache" });
});

// fetchTranslation 非 2xx：吞错返回空对象（页面可继续触发整篇翻译）。
test("fetchTranslation：非 2xx 吞错返回空对象", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 404));
  await expect(fetchTranslation("p1")).resolves.toEqual({});
});

// fetchTranslation 网络异常：吞错返回空对象。
test("fetchTranslation：网络异常返回空对象", async () => {
  fetchMock.mockRejectedValue(new Error("offline"));
  await expect(fetchTranslation("p1")).resolves.toEqual({});
});

// ---------------- translateSelection ----------------

// 划词翻译缺省参数：context=""、target_lang=zh；成功返回译文/术语命中。
test("translateSelection：缺省 context 与 targetLang 并返回结果", async () => {
  const out = { translation: "transformer", term_hit: { term: "Transformer", translation: "Transformer" }, ok: true };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(translateSelection("变换器")).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/translate/selection`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: "变换器", context: "", target_lang: "zh" }),
  });
});

// 划词翻译自定义上下文与方向（en=中→英）：字段原样序列化。
test("translateSelection：自定义 context 与 targetLang 透传", async () => {
  fetchMock.mockResolvedValue(jsonResp({ translation: "attention", ok: true }));
  await expect(translateSelection("注意力", "上下文", "en")).resolves.toEqual({ translation: "attention", ok: true });
  expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
    text: "注意力", context: "上下文", target_lang: "en",
  });
});

// 划词翻译非 2xx：返回 { translation: "", ok: false } 且不解析 body（HTML 错误页不抛）。
test("translateSelection：非 2xx 返回降级结果且不解析 body", async () => {
  const json = vi.fn();
  fetchMock.mockResolvedValue({ ok: false, status: 502, json } as unknown as Response);
  await expect(translateSelection("x")).resolves.toEqual({ translation: "", ok: false });
  expect(json).not.toHaveBeenCalled();
});

// ---------------- 术语表 ----------------

// fetchTerminology：no-store 拉取术语，返回 terms 数组。
test("fetchTerminology：返回 terms 数组", async () => {
  const terms = [{ id: 1, term: "LLM", translation: "大语言模型", source: "manual" }];
  fetchMock.mockResolvedValue(jsonResp({ terms }));
  await expect(fetchTerminology()).resolves.toEqual(terms);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/terminology`, { cache: "no-store" });
});

// fetchTerminology 缺 terms 字段：空数组兜底。
test("fetchTerminology：缺 terms 字段返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp({}));
  await expect(fetchTerminology()).resolves.toEqual([]);
});

// fetchTerminology 非 2xx：吞错返回空数组。
test("fetchTerminology：非 2xx 返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 500));
  await expect(fetchTerminology()).resolves.toEqual([]);
});

// addTerm 成功：POST {term, translation}，返回新术语表。
test("addTerm：POST 术语且返回 terms", async () => {
  const terms = [{ id: 2, term: "RAG", translation: "检索增强生成", source: "manual" }];
  fetchMock.mockResolvedValue(jsonResp({ terms }));
  await expect(addTerm("RAG", "检索增强生成")).resolves.toEqual(terms);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/terminology`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ term: "RAG", translation: "检索增强生成" }),
  });
});

// addTerm 成功但响应缺 terms：空数组兜底。
test("addTerm：响应缺 terms 返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp({}));
  await expect(addTerm("RAG", "检索")).resolves.toEqual([]);
});

// addTerm 400（term/translation 为空）：必须 reject 并带后端 detail，不得静默返回空数组假成功。
test("addTerm：400 拒绝并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 400,
    json: async () => ({ detail: "term/translation 均不能为空" }),
  } as unknown as Response);
  await expect(addTerm("", "")).rejects.toThrow("HTTP 400：term/translation 均不能为空");
});

// addTerm 413（上限/体积拒绝）：必须 reject 并带后端 detail。
test("addTerm：413 拒绝并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 413,
    json: async () => ({ detail: "术语表已达上限" }),
  } as unknown as Response);
  await expect(addTerm("LLM", "大语言模型")).rejects.toThrow("HTTP 413：术语表已达上限");
});

// addTerm 500（FastAPI detail 数组）：reject 并拼接各条 msg。
test("addTerm：500 拒绝并拼接 detail 数组", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 500,
    json: async () => ({ detail: [{ msg: "数据库锁超时" }, { msg: "请重试" }] }),
  } as unknown as Response);
  await expect(addTerm("RAG", "检索增强生成")).rejects.toThrow("HTTP 500：数据库锁超时；请重试");
});
