/**
 * lib/api/graph.ts 与 lib/api/kg.ts 单元测试：
 * fetchGraph / fetchGraphSky（paper_ids 逗号拼接 + cachedJSON TTL）；
 * fetchKg（paper_ids / top_n / type 三参数序列化与缺省省略）、fetchKgEntity（id 转义）。
 *
 * 全局 fetch 打桩；data-cache 用真实实现，每例前清空缓存。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-graph-kg.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { invalidate } from "@/lib/data-cache";

import { fetchGraph, fetchGraphSky } from "../api/graph.ts";
import { fetchKg, fetchKgEntity } from "../api/kg.ts";
import { API } from "../api/client.ts";

const fetchMock = vi.fn();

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

// ---------------- graph.ts ----------------

// fetchGraph 缺省：无 query 参数，走 cachedJSON（no-cache 重验证）并返回全图。
test("fetchGraph：缺省无 query 并返回全图", async () => {
  const graph = { backend: "local", edge_count: 1, nodes: [], edges: [], communities: [] };
  fetchMock.mockResolvedValue(jsonResp(graph));
  await expect(fetchGraph()).resolves.toEqual(graph);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/graph`, { cache: "no-cache" });
});

// fetchGraph 传 paperIds：逗号拼接进 paper_ids；空数组视为缺省不带 query。
test("fetchGraph：paperIds 逗号拼接，空数组不带 query", async () => {
  fetchMock.mockResolvedValue(jsonResp({ nodes: [] }));
  await fetchGraph(["p1", "p2"]);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/graph?paper_ids=p1,p2`, { cache: "no-cache" });

  fetchMock.mockResolvedValue(jsonResp({ nodes: [] }));
  await fetchGraph([]);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/graph`, { cache: "no-cache" });
});

// fetchGraph TTL 内二次调用命中内存缓存（不重复发请求）。
test("fetchGraph：TTL 内命中缓存", async () => {
  fetchMock.mockResolvedValue(jsonResp({ nodes: [] }));
  await fetchGraph(["p1"]);
  await fetchGraph(["p1"]);
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

// fetchGraph 非 2xx：cachedJSON 抛 HTTP <status>。
test("fetchGraph：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 500));
  await expect(fetchGraph()).rejects.toThrow("HTTP 500");
});

// fetchGraphSky 缺省：GET /api/graph/sky 无 query，返回星野数据。
test("fetchGraphSky：缺省无 query 并返回星野", async () => {
  const sky = { refs: [], stats: { papers: 0, total_refs: 0, multi_cited: 0, unresolved: 0, min_cited: 2 } };
  fetchMock.mockResolvedValue(jsonResp(sky));
  await expect(fetchGraphSky()).resolves.toEqual(sky);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/graph/sky`, { cache: "no-cache" });
});

// fetchGraphSky 传 paperIds：逗号拼接进 paper_ids；空数组不带 query。
test("fetchGraphSky：paperIds 拼接与空数组省略", async () => {
  fetchMock.mockResolvedValue(jsonResp({ refs: [] }));
  await fetchGraphSky(["a", "b"]);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/graph/sky?paper_ids=a,b`, { cache: "no-cache" });

  fetchMock.mockResolvedValue(jsonResp({ refs: [] }));
  await fetchGraphSky([]);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/graph/sky`, { cache: "no-cache" });
});

// fetchGraphSky 非 2xx：cachedJSON 抛 HTTP <status>（调用方 catch 后星野置空）。
test("fetchGraphSky：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 500));
  await expect(fetchGraphSky()).rejects.toThrow("HTTP 500");
});

// ---------------- kg.ts ----------------

// fetchKg 缺省：无任何 query 参数，返回实体图载荷。
test("fetchKg：缺省无 query 并返回载荷", async () => {
  const payload = { nodes: [], edges: [], communities: [], stats: { built: false } };
  fetchMock.mockResolvedValue(jsonResp(payload));
  await expect(fetchKg()).resolves.toEqual(payload);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/kg`, { cache: "no-cache" });
});

// fetchKg 三参数齐备：paper_ids 逗号拼接（URLSearchParams 编码逗号）、top_n、type 按插入序序列化。
test("fetchKg：paperIds/topN/type 三参数序列化", async () => {
  fetchMock.mockResolvedValue(jsonResp({ nodes: [] }));
  await fetchKg({ paperIds: ["p1", "p2"], topN: 10, type: "method,model" });
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/kg?paper_ids=p1%2Cp2&top_n=10&type=method%2Cmodel`, { cache: "no-cache" });
});

// fetchKg 空 paperIds / topN=0 / 空 type：都视为缺省不写入 query。
test("fetchKg：空 paperIds、topN=0、空 type 均省略", async () => {
  fetchMock.mockResolvedValue(jsonResp({ nodes: [] }));
  await fetchKg({ paperIds: [], topN: 0, type: "" });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/kg`, { cache: "no-cache" });
});

// fetchKg TTL 内二次调用命中缓存。
test("fetchKg：TTL 内命中缓存", async () => {
  fetchMock.mockResolvedValue(jsonResp({ nodes: [] }));
  await fetchKg({ topN: 5 });
  await fetchKg({ topN: 5 });
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

// fetchKg 非 2xx：cachedJSON 抛 HTTP <status>。
test("fetchKg：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 503));
  await expect(fetchKg()).rejects.toThrow("HTTP 503");
});

// fetchKgEntity：entityId 转义进路径，返回实体详情。
test("fetchKgEntity：entityId 转义并返回详情", async () => {
  const detail = { id: "kge_1", name: "BERT", papers: [], neighbors: [], chunks: [], community_info: null };
  fetchMock.mockResolvedValue(jsonResp(detail));
  await expect(fetchKgEntity("kge/1 2")).resolves.toEqual(detail);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/kg/entity/kge%2F1%202`, { cache: "no-cache" });
});

// fetchKgEntity 非 2xx：cachedJSON 抛 HTTP <status>。
test("fetchKgEntity：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 404));
  await expect(fetchKgEntity("missing")).rejects.toThrow("HTTP 404");
});
