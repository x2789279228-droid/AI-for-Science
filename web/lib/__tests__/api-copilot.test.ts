/**
 * lib/api/copilot.ts Copilot 域单元测试：
 * streamWriting / streamWritingDraft（_consumeSse 流转发）、datasetApi（上传/列表/预览）、
 * buildChart / generateDiagram / zh2enTranslate / planWriting / getWritingDraft。
 *
 * 全局 fetch 打桩（ReadableStream 假 SSE body）；不触真实网络。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-copilot.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import {
  buildChart,
  datasetApi,
  generateDiagram,
  getWritingDraft,
  planWriting,
  streamWriting,
  streamWritingDraft,
  zh2enTranslate,
} from "../api/copilot.ts";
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
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------- streamWriting ----------------

// 写作流：POST {idea, paper_ids}，status/final/error 三类事件按事件名分发。
test("streamWriting：发送 idea/paper_ids 并分发 status/final/error", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"draft","note":"起草中"}\n\n',
    'event: final\ndata: {"outline":{},"sections":[],"references":{"used":[],"unused_count":0,"whitelist_size":0},"content_md":"# 文","guardrails":[]}\n\n',
    'event: error\ndata: {"message":"白名单为空"}\n\n',
  ]));
  const on = { status: vi.fn(), final: vi.fn(), error: vi.fn() };
  await streamWriting("研究想法", ["p1", "p2"], on);
  expect(on.status).toHaveBeenCalledWith({ stage: "draft", note: "起草中" });
  expect(on.final).toHaveBeenCalledWith({
    outline: {}, sections: [],
    references: { used: [], unused_count: 0, whitelist_size: 0 },
    content_md: "# 文", guardrails: [],
  });
  expect(on.error).toHaveBeenCalledWith({ message: "白名单为空" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/writing`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idea: "研究想法", paper_ids: ["p1", "p2"] }),
  });
});

// 写作流缺省处理器 + 未知事件：安全忽略并正常 resolve。
test("streamWriting：缺省处理器安全忽略事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"s","note":"n"}\n\n',
    'event: final\ndata: {"outline":{},"sections":[],"references":{"used":[],"unused_count":0,"whitelist_size":0},"content_md":"","guardrails":[]}\n\n',
    'event: error\ndata: {"message":"m"}\n\n',
    'event: unknown\ndata: {"x":1}\n\n',
  ]));
  await expect(streamWriting("i", ["p1"], {})).resolves.toBeUndefined();
});

// 写作流非 2xx：httpError 拼接 detail 数组。
test("streamWriting：非 2xx 抛 httpError（detail 数组）", async () => {
  fetchMock.mockResolvedValue(errResp(422, { detail: [{ msg: "idea 不能为空" }, { msg: "paper_ids 非法" }] }));
  await expect(streamWriting("", [], {})).rejects.toThrow("HTTP 422：idea 不能为空；paper_ids 非法");
});

// 写作流 2xx 无 body：抛 httpError（只报状态码）。
test("streamWriting：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null, json: async () => ({}) } as unknown as Response);
  await expect(streamWriting("i", ["p1"], {})).rejects.toThrow("HTTP 200");
});

// ---------------- datasetApi ----------------

// 数据集上传：FormData 带 file，POST /api/copilot/datasets，返回 DatasetMeta。
test("datasetApi.upload：FormData 上传并返回数据集元信息", async () => {
  const meta = { id: "ds1", name: "data.csv", row_count: 3, columns: [{ name: "a", dtype: "str" }], created_at: 1 };
  fetchMock.mockResolvedValue(jsonResp(meta));
  const file = new File(["a,b\n1,2"], "data.csv", { type: "text/csv" });
  await expect(datasetApi.upload(file)).resolves.toEqual(meta);
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe(`${API}/api/copilot/datasets`);
  expect(init.method).toBe("POST");
  const fd = init.body as FormData;
  expect(fd.get("file")).toBeTruthy();
  expect((fd.get("file") as File).name).toBe("data.csv");
});

// 数据集上传非 2xx：httpError 抛后端 detail。
test("datasetApi.upload：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(400, { detail: "仅支持 CSV" }));
  await expect(datasetApi.upload(new File(["x"], "a.txt"))).rejects.toThrow("HTTP 400：仅支持 CSV");
});

// 数据集列表：no-store 拉取 datasets；缺字段 → 空数组。
test("datasetApi.list：返回 datasets 数组且缺字段兜底为空", async () => {
  const rows = [{ id: "ds1", name: "a.csv", row_count: 1, columns: [], created_at: 1 }];
  fetchMock.mockResolvedValueOnce(jsonResp({ datasets: rows }));
  await expect(datasetApi.list()).resolves.toEqual(rows);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/datasets`, { cache: "no-store" });

  fetchMock.mockResolvedValueOnce(jsonResp({}));
  await expect(datasetApi.list()).resolves.toEqual([]);
});

// 数据集列表非 2xx（含 HTML 错误页）：httpError 抛错，不把错误页当空数据集假成功。
test("datasetApi.list：非 2xx 抛 httpError 且不解析 HTML", async () => {
  fetchMock.mockResolvedValue({
    ok: false, status: 502,
    json: async () => {
      throw new SyntaxError("Unexpected token <");
    },
  } as unknown as Response);
  await expect(datasetApi.list()).rejects.toThrow("HTTP 502");
});

// 数据集预览：id 转义进路径，no-store 返回 name/columns/rows。
test("datasetApi.preview：id 转义并返回预览载荷", async () => {
  const preview = { name: "a.csv", columns: [{ name: "a", dtype: "str" }], rows: [["1"]] };
  fetchMock.mockResolvedValue(jsonResp(preview));
  await expect(datasetApi.preview("ds/1")).resolves.toEqual(preview);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/datasets/ds%2F1`, { cache: "no-store" });
});

// 数据集预览非 2xx：httpError 抛 detail。
test("datasetApi.preview：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(404, { detail: "数据集不存在" }));
  await expect(datasetApi.preview("missing")).rejects.toThrow("HTTP 404：数据集不存在");
});

// ---------------- 图表 / 拓扑图 / 短译 ----------------

// buildChart：请求体原样序列化，POST /api/copilot/chart，返回 ChartOut。
test("buildChart：POST 图表规格并返回 ChartOut", async () => {
  const out = { id: "c1", caption: "图", spec: { type: "bar", title: "T" } };
  fetchMock.mockResolvedValue(jsonResp(out));
  const body = { dataset_id: "ds1", chart_type: "bar", x: "a", y: ["b"], title: "T", with_caption: true };
  await expect(buildChart(body)).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/chart`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
});

// buildChart 非 2xx：httpError 抛错。
test("buildChart：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(400, { detail: "列不存在" }));
  await expect(buildChart({ dataset_id: "ds1", chart_type: "bar" })).rejects.toThrow("HTTP 400：列不存在");
});

// generateDiagram：POST {description}，返回拓扑图三份源码与校验结果。
test("generateDiagram：POST description 并返回 DiagramOut", async () => {
  const out = {
    spec: { nodes: [{ id: "a", label: "A" }], edges: [] },
    sources: { mermaid: "graph TD", dot: "digraph{}", tikz: "\\node{}" },
    matplotlib: { ok: true, image_url: "/img/x.png" },
    validation: { dot: { ok: true, checker: "dot" } },
  };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(generateDiagram("A → B")).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/diagram`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ description: "A → B" }),
  });
});

// generateDiagram 非 2xx：httpError 抛错。
test("generateDiagram：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(500, { detail: "渲染失败" }));
  await expect(generateDiagram("x")).rejects.toThrow("HTTP 500：渲染失败");
});

// zh2enTranslate：POST {text}，返回翻译与 ok 标记。
test("zh2enTranslate：POST text 并返回翻译结果", async () => {
  const out = { translation: "Graph neural network", ok: true };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(zh2enTranslate("图神经网络")).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/translate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: "图神经网络" }),
  });
});

// zh2enTranslate 非 2xx：httpError 抛错。
test("zh2enTranslate：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(429, { detail: "模型限流" }));
  await expect(zh2enTranslate("x")).rejects.toThrow("HTTP 429：模型限流");
});

// ---------------- V6 可验证写作：提纲 / 起草 / 拉取草稿 ----------------

// planWriting：POST {idea, paper_ids}，返回提纲（含 perspectives/guardrails）。
test("planWriting：POST 提纲请求并返回 WritingPlanOut", async () => {
  const plan = {
    draft_id: "d1", status: "planned", idea: "想法", sections: [], perspectives: ["p"], guardrails: ["g"],
  };
  fetchMock.mockResolvedValue(jsonResp(plan));
  await expect(planWriting("想法", ["p1"])).resolves.toEqual(plan);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/writing/plan`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idea: "想法", paper_ids: ["p1"] }),
  });
});

// planWriting 非 2xx：httpError 抛错。
test("planWriting：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(422, { detail: "paper_ids 不存在" }));
  await expect(planWriting("x", ["bad"])).rejects.toThrow("HTTP 422：paper_ids 不存在");
});

// streamWritingDraft 缺省：POST /writing/{id}/draft（无请求体），分发 status/final/error。
test("streamWritingDraft：缺省 action=draft 并分发事件", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"sec1","note":"第 1 节"}\n\n',
    'event: final\ndata: {"outline":{},"sections":[],"references":{"used":[],"unused_count":0,"whitelist_size":0},"guardrails":[],"content_md":"全文"}\n\n',
    'event: error\ndata: {"message":"节失败"}\n\n',
  ]));
  const on = { status: vi.fn(), final: vi.fn(), error: vi.fn() };
  await streamWritingDraft("d/1", {}, on);
  expect(on.status).toHaveBeenCalledWith({ stage: "sec1", note: "第 1 节" });
  expect(on.final).toHaveBeenCalledWith({
    outline: {}, sections: [],
    references: { used: [], unused_count: 0, whitelist_size: 0 },
    guardrails: [], content_md: "全文",
  });
  expect(on.error).toHaveBeenCalledWith({ message: "节失败" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/writing/d%2F1/draft`, { method: "POST" });
});

// streamWritingDraft resume=true：action 切到 resume；缺省处理器安全忽略事件。
test("streamWritingDraft：resume=true 走 resume 且缺省处理器安全忽略", async () => {
  fetchMock.mockResolvedValue(sseResp([
    'event: status\ndata: {"stage":"s","note":"n"}\n\n',
    'event: final\ndata: {"outline":{},"sections":[],"references":{"used":[],"unused_count":0,"whitelist_size":0},"guardrails":[],"content_md":""}\n\n',
    'event: error\ndata: {"message":"m"}\n\n',
  ]));
  await expect(streamWritingDraft("d1", { resume: true }, {})).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/writing/d1/resume`, { method: "POST" });
});

// streamWritingDraft 非 2xx：httpError 抛错。
test("streamWritingDraft：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(404, { detail: "草稿不存在" }));
  await expect(streamWritingDraft("missing", {}, {})).rejects.toThrow("HTTP 404：草稿不存在");
});

// streamWritingDraft 2xx 无 body：抛 httpError。
test("streamWritingDraft：2xx 无 body 时抛错", async () => {
  fetchMock.mockResolvedValue({ ok: true, status: 200, body: null, json: async () => ({}) } as unknown as Response);
  await expect(streamWritingDraft("d1", {}, {})).rejects.toThrow("HTTP 200");
});

// getWritingDraft：GET 编码路径（no-store），返回任意草稿对象。
test("getWritingDraft：GET 编码路径并返回草稿", async () => {
  const draft = { draft_id: "d/1", status: "drafting" };
  fetchMock.mockResolvedValue(jsonResp(draft));
  await expect(getWritingDraft("d/1")).resolves.toEqual(draft);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/copilot/writing/d%2F1`, { cache: "no-store" });
});

// getWritingDraft 非 2xx：httpError 抛错。
test("getWritingDraft：非 2xx 抛 httpError", async () => {
  fetchMock.mockResolvedValue(errResp(404, { detail: "草稿不存在" }));
  await expect(getWritingDraft("missing")).rejects.toThrow("HTTP 404：草稿不存在");
});
