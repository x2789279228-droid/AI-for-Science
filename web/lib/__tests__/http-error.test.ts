/**
 * lib/api/http-error.ts 统一错误口径 + data-cache.cachedJSON 接入回归。
 *
 * 覆盖：字符串 detail / FastAPI 数组 detail（含混入非对象项）/ HTML 错误页回退 /
 * 空响应与缺 json 方法；cachedJSON 非 2xx 走 httpError 带 detail、HTML 回退、失败不写缓存；
 * client.ts 的 re-export 与原函数同一引用（既有导入路径不断）。
 *
 * 全局 fetch 打桩；不触真实网络。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/http-error.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { cachedJSON, invalidate } from "@/lib/data-cache";

import { API, httpError as clientHttpError } from "../api/client.ts";
import { httpError } from "../api/http-error.ts";

const fetchMock = vi.fn();

/** 最小 Response 形状：只暴露 status / json。 */
function errResp(status: number, json: () => Promise<unknown>): Response {
  return { status, json } as unknown as Response;
}

beforeEach(() => {
  invalidate();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  invalidate();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// 字符串 detail：消息形如「HTTP <status>：<detail>」，返回 Error 实例。
test("httpError：字符串 detail 拼入消息并保留状态码", async () => {
  const err = await httpError(errResp(400, async () => ({ detail: "参数非法" })));
  expect(err).toBeInstanceOf(Error);
  expect(err.message).toBe("HTTP 400：参数非法");
});

// FastAPI 校验错误 detail 为 [{loc,msg}] 数组：取各条 msg 用「；」拼接。
test("httpError：数组 detail 拼接各条 msg", async () => {
  const err = await httpError(errResp(422, async () => ({
    detail: [
      { loc: ["body", "q"], msg: "field required" },
      { loc: ["body", "top_k"], msg: "must be a positive integer" },
    ],
  })));
  expect(err.message).toBe("HTTP 422：field required；must be a positive integer");
});

// 数组 detail 混入非对象 / 无 msg 项：基本类型 String 化，无 msg 对象退化为 [object Object]。
test("httpError：数组 detail 混入非对象项时逐项字符串化", async () => {
  const err = await httpError(errResp(400, async () => ({
    detail: ["raw", null, { x: 1 }, { msg: "last" }],
  })));
  expect(err.message).toBe("HTTP 400：raw；null；[object Object]；last");
});

// 网关 HTML 错误页：json() 抛 SyntaxError 被吞掉，回退为只有状态码的错误，不得再抛。
test("httpError：非 JSON 响应回退为 HTTP 状态码", async () => {
  const err = await httpError(errResp(502, async () => {
    throw new SyntaxError("Unexpected token < in JSON at position 0");
  }));
  expect(err.message).toBe("HTTP 502");
});

// 空响应：json() 返回 null / 无 detail 的 {} / 缺 json 方法，都只报状态码而不抛 TypeError。
test("httpError：空响应与缺失 json 方法均回退状态码", async () => {
  expect((await httpError(errResp(503, async () => null))).message).toBe("HTTP 503");
  expect((await httpError(errResp(500, async () => ({})))).message).toBe("HTTP 500");
  expect((await httpError({ status: 599 } as unknown as Response)).message).toBe("HTTP 599");
});

// client.ts 保留 `export { httpError }`：既有 `from "./client"` / `@/lib/api/client` 导入仍是同一函数。
test("client.ts：re-export 的 httpError 与独立模块为同一引用", () => {
  expect(clientHttpError).toBe(httpError);
});

// cachedJSON 非 2xx 接进 httpError：错误信息带后端 detail，失败不写缓存、下次可重试成功。
test("cachedJSON：非 2xx 抛带 detail 的错误且不写缓存", async () => {
  fetchMock
    .mockResolvedValueOnce({ ok: false, status: 404, json: async () => ({ detail: "论文不存在" }) })
    .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ v: 9 }) });
  await expect(cachedJSON(`${API}/api/papers/missing`, 1e9)).rejects.toThrow("HTTP 404：论文不存在");
  await expect(cachedJSON(`${API}/api/papers/missing`, 1e9)).resolves.toEqual({ v: 9 });
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

// cachedJSON 非 2xx 且 detail 为 FastAPI 数组：同样拼接 msg。
test("cachedJSON：非 2xx 的数组 detail 拼接提示", async () => {
  fetchMock.mockResolvedValue({
    ok: false, status: 422, json: async () => ({ detail: [{ msg: "paper_ids 非法" }, { msg: "limit 越界" }] }),
  });
  await expect(cachedJSON("u-array", 1e9)).rejects.toThrow("HTTP 422：paper_ids 非法；limit 越界");
});

// cachedJSON 非 2xx 且响应为 HTML 错误页：回退为 HTTP <status>，不抛 SyntaxError。
test("cachedJSON：HTML 错误页只报状态码", async () => {
  fetchMock.mockResolvedValue({
    ok: false, status: 502, json: async () => {
      throw new SyntaxError("Unexpected token <");
    },
  });
  await expect(cachedJSON("u-html", 1e9)).rejects.toThrow("HTTP 502");
});
