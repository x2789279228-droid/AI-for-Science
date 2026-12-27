/**
 * lib/api/papers.ts 论文域 API 单元测试：
 * 列表/详情/族视图/DocIR 分页/上传（XHR 进度 + FormData）/批量上传/CRUD/去重决策/全文搜索。
 *
 * 边界打桩：全局 fetch（cachedJSON 走真实 data-cache，仅用 spy 记录 invalidate 前缀）；
 * XMLHttpRequest 用可控 fake；非 2xx 上传错误路径的 Response 用最小 fake（jsdom 无实现）。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-papers.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

vi.mock("@/lib/data-cache", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/data-cache")>();
  return { ...actual, invalidate: vi.fn(actual.invalidate) };
});

import { invalidate as rawInvalidate } from "@/lib/data-cache";

import {
  batchUploadPapers,
  cancelJob,
  dedupDecision,
  deletePaper,
  fetchDocirOutline,
  fetchDocirPage,
  fetchFamilies,
  fetchHealth,
  getPaper,
  listPapers,
  reparsePaper,
  renamePaper,
  restorePaper,
  searchPaper,
  uploadPaperWithProgress,
} from "../api/papers.ts";
import { API } from "../api/client.ts";

const invalidateMock = vi.mocked(rawInvalidate);
const fetchMock = vi.fn();

/** 最小 Response 形状：JSON 载荷。 */
function jsonResp(data: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => data } as unknown as Response;
}

/** 最小 Response 形状：非 JSON 错误页（json() 抛错）。 */
function nonJsonResp(status: number): Response {
  return {
    ok: false,
    status,
    json: async () => {
      throw new SyntaxError("Unexpected token < in JSON");
    },
  } as unknown as Response;
}

/** 可控 XMLHttpRequest：测试逐例触发 onload / ontimeout / onerror / onprogress。 */
class FakeXHR {
  static instances: FakeXHR[] = [];
  method = "";
  url = "";
  timeout = 0;
  status = 0;
  responseText = "";
  sentBody: unknown = null;
  upload: {
    onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null;
  } = { onprogress: null };
  onload: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor() {
    FakeXHR.instances.push(this);
  }
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  send(body: unknown) {
    this.sentBody = body;
  }
}

/** uploadPaperWithProgress 错误路径内部 new Response(text, {status})：用可解析文本的最小实现。 */
class FakeResponse {
  status: number;
  private raw: string;
  constructor(body: string, init?: { status?: number }) {
    this.raw = body;
    this.status = init?.status ?? 200;
  }
  async json() {
    return JSON.parse(this.raw);
  }
}

function lastXhr(): FakeXHR {
  const xhr = FakeXHR.instances[FakeXHR.instances.length - 1];
  if (!xhr) throw new Error("FakeXHR 未被创建");
  return xhr;
}

beforeEach(() => {
  invalidateMock(); // 经包装器调用真实 invalidate：清空模块级缓存
  invalidateMock.mockClear();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  FakeXHR.instances = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------- 只读 / 缓存路径 ----------------

// fetchHealth 走 cachedJSON：URL 正确、TTL 内二次调用命中内存不再发请求。
test("fetchHealth：GET /api/health 且 TTL 内命中缓存", async () => {
  const health = { status: "ok", llm: { configured: true, available: true, provider: "x", model: "m" }, dense: true, papers: 2 };
  fetchMock.mockResolvedValue(jsonResp(health));
  await expect(fetchHealth()).resolves.toEqual(health);
  await expect(fetchHealth()).resolves.toEqual(health);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/health`, { cache: "no-cache" });
});

// fetchHealth 非 2xx：cachedJSON 抛 HTTP <status>。
test("fetchHealth：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 500));
  await expect(fetchHealth()).rejects.toThrow("HTTP 500");
});

// listPapers 缺省不带 query 参数，响应取 papers 数组。
test("listPapers：缺省无 query，返回 papers 数组", async () => {
  fetchMock.mockResolvedValue(jsonResp({ papers: [{ id: "p1" }] }));
  await expect(listPapers()).resolves.toEqual([{ id: "p1" }]);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers`, { cache: "no-cache" });
});

// listPapers 两个开关都开：query 顺序 include_archived 在前 doc_type 在后。
test("listPapers：includeArchived + docType 组合 query 序列化", async () => {
  fetchMock.mockResolvedValue(jsonResp({ papers: [] }));
  await expect(listPapers(true, "general")).resolves.toEqual([]);
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/papers?include_archived=1&doc_type=general`, { cache: "no-cache" });
});

// listPapers 只开 includeArchived：只带 include_archived=1（覆盖两个 if 的另一分支组合）。
test("listPapers：仅 includeArchived 时只带 include_archived", async () => {
  fetchMock.mockResolvedValue(jsonResp({ papers: [] }));
  await listPapers(true);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers?include_archived=1`, { cache: "no-cache" });
});

// listPapers 只开 docType：只带 doc_type。
test("listPapers：仅 docType 时只带 doc_type", async () => {
  fetchMock.mockResolvedValue(jsonResp({ papers: [] }));
  await listPapers(false, "paper");
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers?doc_type=paper`, { cache: "no-cache" });
});

// listPapers 网络异常：异常原样向上抛（调用方决定重试/提示）。
test("listPapers：网络异常向上传播", async () => {
  fetchMock.mockRejectedValue(new Error("offline"));
  await expect(listPapers()).rejects.toThrow("offline");
});

// fetchFamilies 正常返回 families 数组。
test("fetchFamilies：返回 families 数组", async () => {
  const families = [{ family_id: "f1", canonical_id: "p1", canonical_title: "T", canonical_version: "v1", pending_alerts: 0, versions: [] }];
  fetchMock.mockResolvedValue(jsonResp({ families }));
  await expect(fetchFamilies()).resolves.toEqual(families);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/families`, { cache: "no-cache" });
});

// fetchFamilies 响应缺 families 字段（旧后端/降级）→ 空数组兜底。
test("fetchFamilies：缺 families 字段时返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp({}));
  await expect(fetchFamilies()).resolves.toEqual([]);
});

// fetchFamilies 响应字段非数组（异常形状）→ 空数组兜底。
test("fetchFamilies：families 非数组时返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp({ families: "bad" }));
  await expect(fetchFamilies()).resolves.toEqual([]);
});

// fetchFamilies 端点 404（旧后端）→ 吞错返回空数组，不阻塞页面。
test("fetchFamilies：非 2xx 时吞错返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 404));
  await expect(fetchFamilies()).resolves.toEqual([]);
});

// fetchFamilies 网络异常 → 同样吞错返回空数组。
test("fetchFamilies：网络异常返回空数组", async () => {
  fetchMock.mockRejectedValue(new Error("net down"));
  await expect(fetchFamilies()).resolves.toEqual([]);
});

// getPaper 对 id 做 encodeURIComponent，返回详情对象。
test("getPaper：id 转义后请求并返回详情", async () => {
  fetchMock.mockResolvedValue(jsonResp({ id: "p/1 x", title: "论文" }));
  await expect(getPaper("p/1 x")).resolves.toEqual({ id: "p/1 x", title: "论文" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p%2F1%20x`, { cache: "no-cache" });
});

// getPaper 404：cachedJSON 抛 HTTP 404（调用方据此展示「不存在」）。
test("getPaper：404 抛出 HTTP 404", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 404));
  await expect(getPaper("missing")).rejects.toThrow("HTTP 404");
});

// fetchDocirOutline：outline=1 载荷。
test("fetchDocirOutline：GET docir?outline=1", async () => {
  fetchMock.mockResolvedValue(jsonResp({ meta: {}, pages: [] }));
  await expect(fetchDocirOutline("p1")).resolves.toEqual({ meta: {}, pages: [] });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p1/docir?outline=1`, { cache: "no-cache" });
});

// fetchDocirOutline 非 2xx：cachedJSON 抛 HTTP <status>（阅读器据此展示大纲加载失败）。
test("fetchDocirOutline：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 404));
  await expect(fetchDocirOutline("missing")).rejects.toThrow("HTTP 404");
});

// fetchDocirPage：page 为 0 基页码，0 也必须出现在 query 中。
test("fetchDocirPage：GET docir?page=<page0>（含 0）", async () => {
  fetchMock.mockResolvedValue(jsonResp({ page: 0 }));
  await expect(fetchDocirPage("p 2", 0)).resolves.toEqual({ page: 0 });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p%202/docir?page=0`, { cache: "no-cache" });
});

// fetchDocirPage 非 2xx（页码越界）：cachedJSON 抛 HTTP <status>。
test("fetchDocirPage：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 416));
  await expect(fetchDocirPage("p1", 99)).rejects.toThrow("HTTP 416");
});

// ---------------- uploadPaperWithProgress（XHR） ----------------

// 上传成功：POST 表单带 file + doc_type，进度按 loaded/total 回调，成功后失效列表/族缓存。
test("uploadPaperWithProgress：成功解析 JSON 并上报进度、失效列表缓存", async () => {
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
  const file = new File(["abc"], "paper.pdf", { type: "application/pdf" });
  const onProgress = vi.fn();
  const p = uploadPaperWithProgress(file, onProgress, "general");
  const xhr = lastXhr();
  expect(xhr.method).toBe("POST");
  expect(xhr.url).toBe(`${API}/api/papers`);
  expect(xhr.timeout).toBe(120_000);
  const fd = xhr.sentBody as FormData;
  expect(fd.get("doc_type")).toBe("general");
  expect((fd.get("file") as File).name).toBe("paper.pdf");

  xhr.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 200 });
  expect(onProgress).toHaveBeenCalledWith(0.25);
  xhr.upload.onprogress?.({ lengthComputable: false, loaded: 1, total: 2 });
  expect(onProgress).toHaveBeenCalledTimes(1);

  xhr.status = 200;
  xhr.responseText = JSON.stringify({ paper_id: "p1", job_id: "j1" });
  xhr.onload?.();
  await expect(p).resolves.toEqual({ paper_id: "p1", job_id: "j1" });
  expect(invalidateMock).toHaveBeenCalledWith("api/papers");
  expect(invalidateMock).toHaveBeenCalledWith("api/families");
});

// 缺省 docType 为 paper；2xx 但响应非 JSON → reject HTTP <status>，且不失效缓存。
test("uploadPaperWithProgress：缺省 doc_type=paper，成功码响应非 JSON 时拒绝", async () => {
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
  const p = uploadPaperWithProgress(new File(["x"], "a.pdf"), vi.fn());
  const xhr = lastXhr();
  expect((xhr.sentBody as FormData).get("doc_type")).toBe("paper");
  xhr.status = 200;
  xhr.responseText = "<html>gateway</html>";
  xhr.onload?.();
  await expect(p).rejects.toThrow("HTTP 200");
  expect(invalidateMock).not.toHaveBeenCalled();
});

// 非 2xx 且 detail 为 FastAPI 校验数组：错误信息拼接各 msg，保留状态码。
test("uploadPaperWithProgress：非 2xx 的 detail 数组拼成可读错误", async () => {
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
  vi.stubGlobal("Response", FakeResponse);
  const p = uploadPaperWithProgress(new File(["x"], "a.pdf"), vi.fn());
  const xhr = lastXhr();
  xhr.status = 422;
  xhr.responseText = JSON.stringify({ detail: [{ msg: "bad file" }, { msg: "too large" }] });
  xhr.onload?.();
  await expect(p).rejects.toThrow("HTTP 422：bad file；too large");
  expect(invalidateMock).not.toHaveBeenCalled();
});

// 非 2xx 且网关返回 HTML：只报状态码，不因 JSON.parse 再抛 SyntaxError。
test("uploadPaperWithProgress：非 2xx 的 HTML 错误页只报状态码", async () => {
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
  vi.stubGlobal("Response", FakeResponse);
  const p = uploadPaperWithProgress(new File(["x"], "a.pdf"), vi.fn());
  const xhr = lastXhr();
  xhr.status = 500;
  xhr.responseText = "<html>500 Internal Server Error</html>";
  xhr.onload?.();
  await expect(p).rejects.toThrow("HTTP 500");
});

// xhr.status 为 0（某些代理/中止）→ httpError 按 599 兜底。
test("uploadPaperWithProgress：status 为 0 时错误状态兜底 599", async () => {
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
  vi.stubGlobal("Response", FakeResponse);
  const p = uploadPaperWithProgress(new File(["x"], "a.pdf"), vi.fn());
  const xhr = lastXhr();
  xhr.status = 0;
  xhr.responseText = "";
  xhr.onload?.();
  await expect(p).rejects.toThrow("HTTP 599");
});

// 120s 超时：给出明确的中文超时错误。
test("uploadPaperWithProgress：超时给出 120 秒提示", async () => {
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
  const p = uploadPaperWithProgress(new File(["x"], "a.pdf"), vi.fn());
  lastXhr().ontimeout?.();
  await expect(p).rejects.toThrow("上传超时：120 秒无响应，请检查网络后重试");
});

// 网络层失败：统一 reject「网络错误」。
test("uploadPaperWithProgress：网络错误提示", async () => {
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
  const p = uploadPaperWithProgress(new File(["x"], "a.pdf"), vi.fn());
  lastXhr().onerror?.();
  await expect(p).rejects.toThrow("网络错误");
});

// ---------------- batchUploadPapers ----------------

// 批量上传：FormData 含多个 files 与 doc_type，逐项进度回调，返回 results 并失效缓存。
test("batchUploadPapers：多文件表单、逐项进度回调与缓存失效", async () => {
  const results = [{ filename: "a.pdf", paper_id: "p1" }, { filename: "b.pdf", error: "bad" }];
  fetchMock.mockResolvedValue(jsonResp({ results }));
  const onProgress = vi.fn();
  const files = [new File(["a"], "a.pdf"), new File(["b"], "b.pdf")];
  await expect(batchUploadPapers(files, onProgress, "general")).resolves.toEqual(results);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe(`${API}/api/papers/batch`);
  expect(init.method).toBe("POST");
  const fd = init.body as FormData;
  expect(fd.getAll("files").map((f) => (f as File).name)).toEqual(["a.pdf", "b.pdf"]);
  expect(fd.get("doc_type")).toBe("general");
  expect(onProgress).toHaveBeenNthCalledWith(1, 1, 2, results[0]);
  expect(onProgress).toHaveBeenNthCalledWith(2, 2, 2, results[1]);
  expect(invalidateMock).toHaveBeenCalledWith("api/papers");
  expect(invalidateMock).toHaveBeenCalledWith("api/families");
});

// 未传 onProgress 且未传 docType：默认 paper 且不回调（不得因 undefined 调用抛错）。
test("batchUploadPapers：缺省 onProgress 与 docType=paper", async () => {
  fetchMock.mockResolvedValue(jsonResp({ results: [{ filename: "a.pdf" }] }));
  await expect(batchUploadPapers([new File(["a"], "a.pdf")])).resolves.toEqual([{ filename: "a.pdf" }]);
  const fd = fetchMock.mock.calls[0][1].body as FormData;
  expect(fd.get("doc_type")).toBe("paper");
});

// 批量上传非 2xx：走 httpError 抛错且不失效缓存。
test("batchUploadPapers：非 2xx 抛 httpError 且不失效缓存", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 413,
    json: async () => ({ detail: "文件过大" }),
  } as unknown as Response);
  await expect(batchUploadPapers([new File(["a"], "a.pdf")])).rejects.toThrow("HTTP 413：文件过大");
  expect(invalidateMock).not.toHaveBeenCalled();
});

// ---------------- 删除 / 改名 / 恢复 / 重解析 / 取消任务 ----------------

// deletePaper：DELETE 编码路径，成功返回 deleted/title 并失效三类缓存。
test("deletePaper：DELETE 成功返回结果并失效 papers/families/graph", async () => {
  fetchMock.mockResolvedValue(jsonResp({ deleted: "p1", title: "标题" }));
  await expect(deletePaper("p/1")).resolves.toEqual({ deleted: "p1", title: "标题" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p%2F1`, { method: "DELETE" });
  expect(invalidateMock).toHaveBeenCalledWith("api/papers");
  expect(invalidateMock).toHaveBeenCalledWith("api/families");
  expect(invalidateMock).toHaveBeenCalledWith("api/graph");
});

// deletePaper 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("deletePaper：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 404,
    json: async () => ({ detail: "论文不存在" }),
  } as unknown as Response);
  await expect(deletePaper("missing")).rejects.toThrow("HTTP 404：论文不存在");
});

// renamePaper：PATCH JSON title，成功返回 id 并失效列表缓存。
test("renamePaper：PATCH JSON 并失效 papers 缓存", async () => {
  fetchMock.mockResolvedValue(jsonResp({ id: "p1" }));
  await expect(renamePaper("p1", "新标题")).resolves.toEqual({ id: "p1" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p1`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: "新标题" }),
  });
  expect(invalidateMock).toHaveBeenCalledWith("api/papers");
  expect(invalidateMock).toHaveBeenCalledTimes(1);
});

// renamePaper 失败：httpError 带出后端 detail。
test("renamePaper：非 2xx 透出后端 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 400,
    json: async () => ({ detail: "标题不能为空" }),
  } as unknown as Response);
  await expect(renamePaper("p1", "")).rejects.toThrow("HTTP 400：标题不能为空");
  expect(invalidateMock).not.toHaveBeenCalled();
});

// restorePaper：POST /restore，成功失效列表与族缓存。
test("restorePaper：POST restore 并失效 papers/families", async () => {
  fetchMock.mockResolvedValue(jsonResp({ id: "p1", status: "active" }));
  await expect(restorePaper("p1")).resolves.toEqual({ id: "p1", status: "active" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p1/restore`, { method: "POST" });
  expect(invalidateMock).toHaveBeenCalledWith("api/papers");
  expect(invalidateMock).toHaveBeenCalledWith("api/families");
});

// restorePaper 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("restorePaper：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 409,
    json: async () => ({ detail: "论文不是归档状态" }),
  } as unknown as Response);
  await expect(restorePaper("p1")).rejects.toThrow("HTTP 409：论文不是归档状态");
});

// reparsePaper：POST /reparse，成功失效 docir 与列表缓存。
test("reparsePaper：POST reparse 并失效 docir/papers", async () => {
  fetchMock.mockResolvedValue(jsonResp({ paper_id: "p1", job_id: "j1" }));
  await expect(reparsePaper("p1")).resolves.toEqual({ paper_id: "p1", job_id: "j1" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p1/reparse`, { method: "POST" });
  expect(invalidateMock).toHaveBeenCalledWith("docir");
  expect(invalidateMock).toHaveBeenCalledWith("api/papers");
});

// reparsePaper 非 2xx：httpError 透出 detail。
test("reparsePaper：非 2xx 透出后端 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 409,
    json: async () => ({ detail: "已有解析任务在跑" }),
  } as unknown as Response);
  await expect(reparsePaper("p1")).rejects.toThrow("HTTP 409：已有解析任务在跑");
});

// cancelJob：POST /api/jobs/{id}/cancel，返回更新后的任务状态。
test("cancelJob：POST 取消任务并返回 Job", async () => {
  const job = { id: "j/1", status: "cancel_requested", progress: 0.5, message: "" };
  fetchMock.mockResolvedValue(jsonResp(job));
  await expect(cancelJob("j/1")).resolves.toEqual(job);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/jobs/j%2F1/cancel`, { method: "POST" });
});

// cancelJob 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("cancelJob：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 404,
    json: async () => ({ detail: "任务不存在或已结束" }),
  } as unknown as Response);
  await expect(cancelJob("gone")).rejects.toThrow("HTTP 404：任务不存在或已结束");
});

// ---------------- 去重决策 ----------------

// dedupDecision：POST 决策与目标 id，成功返回新/旧两侧结果并失效 papers/families。
test("dedupDecision：POST 决策体、返回结果并失效两处缓存", async () => {
  const out = { decision: "cover", diff_available: true };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(dedupDecision("new-1", "cover", "old-1")).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/new-1/dedup-decision`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision: "cover", target_id: "old-1" }),
  });
  expect(invalidateMock).toHaveBeenCalledWith("api/papers");
  expect(invalidateMock).toHaveBeenCalledWith("api/families");
});

// dedupDecision 非 2xx：httpError 透出 detail，且不失效缓存。
test("dedupDecision：非 2xx 透出后端 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 422,
    json: async () => ({ detail: [{ msg: "decision 非法" }] }),
  } as unknown as Response);
  await expect(dedupDecision("p1", "keep", "p2")).rejects.toThrow("HTTP 422：decision 非法");
  expect(invalidateMock).not.toHaveBeenCalled();
});

// ---------------- searchPaper ----------------

// searchPaper：q 与 paperId 均编码，缺省 top_k=10，no-store 不进缓存。
test("searchPaper：缺省 top_k=10 且 q 编码、no-store", async () => {
  const body = { results: [{ chunk_id: "c1" }], total: 1 };
  fetchMock.mockResolvedValue(jsonResp(body));
  await expect(searchPaper("p 1", "a&b")).resolves.toEqual(body);
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/papers/p%201/search?q=a%26b&top_k=10`, { cache: "no-store" });
});

// searchPaper 自定义 topK：top_k 使用传入值。
test("searchPaper：自定义 topK 写入 query", async () => {
  fetchMock.mockResolvedValue(jsonResp({ results: [], total: 0 }));
  await expect(searchPaper("p1", "术语", 3)).resolves.toEqual({ results: [], total: 0 });
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/papers/p1/search?q=%E6%9C%AF%E8%AF%AD&top_k=3`, { cache: "no-store" });
});

// searchPaper 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("searchPaper：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 400,
    json: async () => ({ detail: "查询词非法" }),
  } as unknown as Response);
  await expect(searchPaper("p1", "x")).rejects.toThrow("HTTP 400：查询词非法");
});
