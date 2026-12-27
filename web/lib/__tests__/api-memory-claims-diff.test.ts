/**
 * lib/api/memory.ts、lib/api/claims.ts、lib/api/diff.ts 单元测试：
 * 记忆域（时间线过滤参数 / 假设板 / 按需简报）、
 * 论断图域（清单 limit 钳制 + 单篇过滤 / 详情 / 冲突面）、
 * DiffLens（启动任务 / 拉取结果）。
 *
 * 全局 fetch 打桩；data-cache 用真实实现，每例前清空缓存。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-memory-claims-diff.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { invalidate } from "@/lib/data-cache";

import { fetchClaim, fetchClaimConflicts, fetchClaims } from "../api/claims.ts";
import { API } from "../api/client.ts";
import { fetchVersionDiff, startVersionDiff } from "../api/diff.ts";
import {
  fetchMemoryHypotheses,
  fetchMemoryTimeline,
  postMemoryBrief,
} from "../api/memory.ts";

const fetchMock = vi.fn();

function jsonResp(data: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => data } as unknown as Response;
}

function errResp(status: number, body: unknown): Response {
  return { ok: false, status, json: async () => body } as unknown as Response;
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

// ---------------- memory.ts ----------------

// fetchMemoryTimeline 缺省：无过滤参数仍带 ?，no-store 返回时间线载荷。
test("fetchMemoryTimeline：缺省参数返回时间线", async () => {
  const timeline = { events: [], edges: [], meta: { n_events: 0, n_edges: 0 } };
  fetchMock.mockResolvedValue(jsonResp(timeline));
  await expect(fetchMemoryTimeline()).resolves.toEqual(timeline);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/memory/timeline?`, { cache: "no-store" });
});

// fetchMemoryTimeline 全参数：expr/kind/conversation_id/limit 按序编码进 query。
test("fetchMemoryTimeline：四个过滤参数按序序列化并编码", async () => {
  fetchMock.mockResolvedValue(jsonResp({ events: [], edges: [], meta: {} }));
  await fetchMemoryTimeline({ expr: "上周 3 天", kind: "hypothesis", conversation_id: "c/1", limit: 20 });
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/memory/timeline?expr=%E4%B8%8A%E5%91%A8+3+%E5%A4%A9&kind=hypothesis&conversation_id=c%2F1&limit=20`,
    { cache: "no-store" });
});

// fetchMemoryTimeline 非 2xx：抛 httpError，保留状态码并拼入后端 detail。
test("fetchMemoryTimeline：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 422,
    json: async () => ({ detail: "无法解析时间表达式：bad" }),
  } as unknown as Response);
  await expect(fetchMemoryTimeline({ kind: "bad" })).rejects.toThrow("HTTP 422：无法解析时间表达式：bad");
});

// fetchMemoryHypotheses：no-store 拉取假设状态板。
test("fetchMemoryHypotheses：返回 hypotheses 载荷", async () => {
  const out = { hypotheses: [{ id: "h1", kind: "hypothesis", content: "C", transitions: [], legal_next: [] }] };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(fetchMemoryHypotheses()).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/memory/hypotheses`, { cache: "no-store" });
});

// fetchMemoryHypotheses 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("fetchMemoryHypotheses：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 500,
    json: async () => ({ detail: "假设状态板读取失败" }),
  } as unknown as Response);
  await expect(fetchMemoryHypotheses()).rejects.toThrow("HTTP 500：假设状态板读取失败");
});

// postMemoryBrief 缺省：body 为 conversation_id="" / use_judge=false，返回简报事件。
test("postMemoryBrief：缺省 body 与返回简报载荷", async () => {
  const brief = { empty: true };
  fetchMock.mockResolvedValue(jsonResp(brief));
  await expect(postMemoryBrief()).resolves.toEqual(brief);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/memory/brief`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ conversation_id: "", use_judge: false }),
  });
});

// postMemoryBrief 自定义会话与 useJudge=true：字段透传。
test("postMemoryBrief：会话 id 与 use_judge 透传", async () => {
  fetchMock.mockResolvedValue(jsonResp({ empty: false }));
  await postMemoryBrief("c/9", true);
  expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ conversation_id: "c/9", use_judge: true });
});

// postMemoryBrief 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("postMemoryBrief：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue({
    ok: false,
    status: 503,
    json: async () => ({ detail: "简报服务暂不可用" }),
  } as unknown as Response);
  await expect(postMemoryBrief("c1", false)).rejects.toThrow("HTTP 503：简报服务暂不可用");
});

// ---------------- claims.ts ----------------

// fetchClaims 缺省：limit 缺省 200，无 paper_id / q，返回 claims 数组。
test("fetchClaims：缺省 limit=200 并返回 claims", async () => {
  const claims = [{ id: "clm_1", text_norm: "X", polarity: "positive", paper_id: "p1", support_count: 1, conflict_count: 0, last_seen: 1 }];
  fetchMock.mockResolvedValue(jsonResp({ claims }));
  await expect(fetchClaims()).resolves.toEqual(claims);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims?limit=200`, { cache: "no-cache" });
});

// fetchClaims 恰选一篇 + q + 自定义 limit：paper_id/q/limit 三项进 query。
test("fetchClaims：单篇 paperId、q 与 limit 序列化", async () => {
  fetchMock.mockResolvedValue(jsonResp({ claims: [] }));
  await fetchClaims({ paperIds: ["p1"], q: "trans former", limit: 50 });
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/claims?paper_id=p1&q=trans+former&limit=50`, { cache: "no-cache" });
});

// fetchClaims 多篇 paperIds：后端只收单篇 → paper_id 省略（由投影层过滤）。
test("fetchClaims：多篇 paperIds 时省略 paper_id 参数", async () => {
  fetchMock.mockResolvedValue(jsonResp({ claims: [] }));
  await fetchClaims({ paperIds: ["p1", "p2"] });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims?limit=200`, { cache: "no-cache" });
});

// fetchClaims limit 钳制：>200 归 200、<1 归 1（与后端护栏一致）。
test("fetchClaims：limit 钳制到 [1,200]", async () => {
  fetchMock.mockResolvedValue(jsonResp({ claims: [] }));
  await fetchClaims({ q: "hi", limit: 999 });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims?q=hi&limit=200`, { cache: "no-cache" });

  fetchMock.mockResolvedValue(jsonResp({ claims: [] }));
  await fetchClaims({ q: "lo", limit: 0 });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims?q=lo&limit=1`, { cache: "no-cache" });

  fetchMock.mockResolvedValue(jsonResp({ claims: [] }));
  await fetchClaims({ q: "neg", limit: -5 });
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims?q=neg&limit=1`, { cache: "no-cache" });
});

// fetchClaims 响应缺 claims 字段：空数组兜底。
test("fetchClaims：缺 claims 字段返回空数组", async () => {
  fetchMock.mockResolvedValue(jsonResp({}));
  await expect(fetchClaims()).resolves.toEqual([]);
});

// fetchClaims 非 2xx：cachedJSON 抛 HTTP 状态错误。
test("fetchClaims：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 500));
  await expect(fetchClaims()).rejects.toThrow("HTTP 500");
});

// fetchClaim：claimId 转义进路径（clm_ 含下划线不转义）并返回详情本体。
test("fetchClaim：id 转义并返回详情本体", async () => {
  const detail = { id: "clm/1", text_norm: "X", evidence: [], edges_out: [], edges_in: [], aliases: [] };
  fetchMock.mockResolvedValue(jsonResp(detail));
  await expect(fetchClaim("clm/1")).resolves.toEqual(detail);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims/clm%2F1`, { cache: "no-cache" });
});

// fetchClaim 404：cachedJSON 抛 HTTP 404。
test("fetchClaim：404 抛出 HTTP 404", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 404));
  await expect(fetchClaim("missing")).rejects.toThrow("HTTP 404");
});

// fetchClaimConflicts 缺省：limit=200，返回 conflicts 数组。
test("fetchClaimConflicts：缺省 limit=200 并返回冲突面", async () => {
  const conflicts = [{ src_claim_id: "a", dst_claim_id: "b", confidence: 0.8, relation_source: "rule", src_text: "A", dst_text: "B", src_paper: "p1", dst_paper: "p2" }];
  fetchMock.mockResolvedValue(jsonResp({ conflicts }));
  await expect(fetchClaimConflicts()).resolves.toEqual(conflicts);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims/conflicts?limit=200`, { cache: "no-cache" });
});

// fetchClaimConflicts 自定义 limit 与响应缺 conflicts：URL 带 limit，缺字段空数组兜底。
test("fetchClaimConflicts：自定义 limit 与缺字段兜底", async () => {
  fetchMock.mockResolvedValue(jsonResp({}));
  await expect(fetchClaimConflicts(30)).resolves.toEqual([]);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims/conflicts?limit=30`, { cache: "no-cache" });
});

// fetchClaimConflicts limit 钳制：0 → 1、999 → 200。
test("fetchClaimConflicts：limit 钳制到 [1,200]", async () => {
  fetchMock.mockResolvedValue(jsonResp({ conflicts: [] }));
  await fetchClaimConflicts(0);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims/conflicts?limit=1`, { cache: "no-cache" });

  fetchMock.mockResolvedValue(jsonResp({ conflicts: [] }));
  await fetchClaimConflicts(999);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/claims/conflicts?limit=200`, { cache: "no-cache" });
});

// fetchClaimConflicts 非 2xx：cachedJSON 抛 HTTP <status>（论断图加载失败提示由此触发）。
test("fetchClaimConflicts：非 2xx 抛出 HTTP 状态错误", async () => {
  fetchMock.mockResolvedValue(jsonResp(null, 500));
  await expect(fetchClaimConflicts()).rejects.toThrow("HTTP 500");
});

// ---------------- diff.ts ----------------

// startVersionDiff：POST /api/papers/{target}/version-diff，body 带 base_id。
test("startVersionDiff：POST base_id 并返回任务信息", async () => {
  const out = { cached: false, job_id: "j1" };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(startVersionDiff("t/1", "b/1")).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/t%2F1/version-diff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ base_id: "b/1" }),
  });
});

// startVersionDiff 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("startVersionDiff：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue(errResp(409, { detail: "版本链不相连" }));
  await expect(startVersionDiff("t1", "b1")).rejects.toThrow("HTTP 409：版本链不相连");
});

// fetchVersionDiff：GET version-diff?base_id=<编码>，no-store 返回 diff 载荷。
test("fetchVersionDiff：query 带编码 base_id 并返回差异载荷", async () => {
  const out = { diff_id: "d1", stats: { sections_added: 0 }, payload: { sections: [] } };
  fetchMock.mockResolvedValue(jsonResp(out));
  await expect(fetchVersionDiff("t1", "b/1")).resolves.toEqual(out);
  expect(fetchMock).toHaveBeenCalledWith(
    `${API}/api/papers/t1/version-diff?base_id=b%2F1`, { cache: "no-store" });
});

// fetchVersionDiff 非 2xx：抛 httpError，保留状态码并透出后端 detail。
test("fetchVersionDiff：非 2xx 抛 httpError 并透出 detail", async () => {
  fetchMock.mockResolvedValue(errResp(404, { detail: "差异结果不存在" }));
  await expect(fetchVersionDiff("t1", "b1")).rejects.toThrow("HTTP 404：差异结果不存在");
});
