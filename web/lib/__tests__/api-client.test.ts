/**
 * lib/api/client.ts 底层基础设施单元测试：
 * API 基址 / uuid / copyText / invalidateApiCache / userId / _uidHeaders / httpError。
 *
 * 全局 fetch 不涉及（本文件不直连网络）；data-cache 的 invalidate 用 spy 断言透传，
 * localStorage 用 jsdom 真实实现（每例前清空）。
 *
 * 运行：cd web && pnpm exec vitest run lib/__tests__/api-client.test.ts
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest";

vi.mock("@/lib/data-cache", () => ({
  invalidate: vi.fn(),
  cachedJSON: vi.fn(),
}));

import { invalidate } from "@/lib/data-cache";

import {
  _uidHeaders,
  copyText,
  httpError,
  invalidateApiCache,
  userId,
  uuid,
} from "../api/client.ts";

const invalidateMock = vi.mocked(invalidate);

beforeEach(() => {
  invalidateMock.mockClear();
  localStorage.clear();
  // jsdom 默认可能缺 clipboard / execCommand：每例由用例自行装桩
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

// ---------------- API 基址 ----------------

// 设置 NEXT_PUBLIC_API_BASE 后模块初始化读取该值（相对部署路径也应原样采用）。
test("API：NEXT_PUBLIC_API_BASE 覆盖缺省基址", async () => {
  vi.stubEnv("NEXT_PUBLIC_API_BASE", "https://api.example.com/prefix");
  vi.resetModules();
  const mod = await import("../api/client.ts");
  expect(mod.API).toBe("https://api.example.com/prefix");
});

// 绝对基址去首尾空白与末尾所有斜杠：带尾斜杠/空白不再拼出 //api/。
test("API：绝对基址 trim 并去掉末尾斜杠", async () => {
  vi.stubEnv("NEXT_PUBLIC_API_BASE", "  https://api.example.com/prefix///  ");
  vi.resetModules();
  const mod = await import("../api/client.ts");
  expect(mod.API).toBe("https://api.example.com/prefix");
});

// 相对基址去末尾斜杠后保持相对（/backend/ → /backend）。
test("API：相对基址去末尾斜杠保持相对", async () => {
  vi.stubEnv("NEXT_PUBLIC_API_BASE", "/backend//");
  vi.resetModules();
  const mod = await import("../api/client.ts");
  expect(mod.API).toBe("/backend");
});

// 纯空白环境变量等同未设：回落本机 8100（空串同理）。
test("API：纯空白环境变量回落缺省基址", async () => {
  vi.stubEnv("NEXT_PUBLIC_API_BASE", "   ");
  vi.resetModules();
  const mod = await import("../api/client.ts");
  expect(mod.API).toBe("http://localhost:8100");
});

// ---------------- uuid ----------------

// 安全上下文下 crypto.randomUUID 可用：直接返回其值，不触碰 getRandomValues。
test("uuid：crypto.randomUUID 可用时直接采用", () => {
  const getRandomValues = vi.fn();
  vi.stubGlobal("crypto", { randomUUID: () => "11111111-2222-4333-8444-555555555555", getRandomValues });
  expect(uuid()).toBe("11111111-2222-4333-8444-555555555555");
  expect(getRandomValues).not.toHaveBeenCalled();
});

// 非安全上下文无 randomUUID：用 getRandomValues 手工拼装并强制 version 4 / variant 10。
test("uuid：无 randomUUID 时手工拼装 v4 并修正版本位/变体位", () => {
  const bytes = new Uint8Array(16).fill(0xff);
  const getRandomValues = vi.fn((arr: Uint8Array) => {
    arr.set(bytes.subarray(0, arr.length));
    return arr;
  });
  vi.stubGlobal("crypto", { getRandomValues });
  const u = uuid();
  expect(getRandomValues).toHaveBeenCalledTimes(1);
  expect(u).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  expect(u).toBe("ffffffff-ffff-4fff-bfff-ffffffffffff");
});

// ---------------- copyText ----------------

// navigator.clipboard 可用：写入成功返回 true，不触碰降级通道。
test("copyText：clipboard 写入成功返回 true", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const execCommand = vi.fn();
  (document as unknown as { execCommand: typeof execCommand }).execCommand = execCommand;
  await expect(copyText("hello")).resolves.toBe(true);
  expect(writeText).toHaveBeenCalledWith("hello");
  expect(execCommand).not.toHaveBeenCalled();
});

// clipboard 写入被拒（权限/非安全上下文）：降级 textarea + execCommand，且用完移除节点。
test("copyText：clipboard 抛错时降级 execCommand 并清理 textarea", async () => {
  const writeText = vi.fn().mockRejectedValue(new Error("denied"));
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const execCommand = vi.fn().mockReturnValue(true);
  (document as unknown as { execCommand: typeof execCommand }).execCommand = execCommand;
  await expect(copyText("fallback")).resolves.toBe(true);
  expect(writeText).toHaveBeenCalledWith("fallback");
  expect(execCommand).toHaveBeenCalledWith("copy");
  expect(document.querySelectorAll("textarea")).toHaveLength(0);
});

// clipboard 不存在（HTTP 部署）：直接走降级通道，execCommand 返回 false 时如实返回 false。
test("copyText：无 clipboard 走降级，execCommand 返回 false 时返回 false", async () => {
  vi.stubGlobal("navigator", {});
  const execCommand = vi.fn().mockReturnValue(false);
  (document as unknown as { execCommand: typeof execCommand }).execCommand = execCommand;
  await expect(copyText("x")).resolves.toBe(false);
  expect(execCommand).toHaveBeenCalledWith("copy");
});

// 降级通道本身抛错（执行环境不支持）：返回 false，且 finally 必须移除占位 textarea（不泄漏）。
test("copyText：execCommand 抛错时兜底返回 false 且清理 textarea", async () => {
  vi.stubGlobal("navigator", {});
  (document as unknown as { execCommand: () => boolean }).execCommand = () => {
    throw new Error("not supported");
  };
  await expect(copyText("x")).resolves.toBe(false);
  expect(document.querySelectorAll("textarea")).toHaveLength(0);
});

// ---------------- invalidateApiCache ----------------

// 带前缀时原样透传给 data-cache.invalidate（前缀匹配在缓存层完成）。
test("invalidateApiCache：带前缀透传", () => {
  invalidateApiCache("api/papers");
  expect(invalidateMock).toHaveBeenCalledWith("api/papers");
});

// 不带参数时透传 undefined（缓存层语义为全清）。
test("invalidateApiCache：缺省参数透传 undefined", () => {
  invalidateApiCache();
  expect(invalidateMock).toHaveBeenCalledWith(undefined);
});

// ---------------- userId / _uidHeaders ----------------

// 首次访问生成 u- 前缀 id 并持久化到 localStorage；后续调用复用同一个值。
test("userId：首次生成并落库，同页重复读取稳定", () => {
  const first = userId();
  expect(first).toMatch(/^u-[a-z0-9]+$/);
  expect(localStorage.getItem("scholar_uid")).toBe(first);
  expect(userId()).toBe(first);
  expect(localStorage.getItem("scholar_uid")).toBe(first);
});

// localStorage 已有值时直接返回，不覆盖用户既有 id。
test("userId：localStorage 已有值时直接返回", () => {
  localStorage.setItem("scholar_uid", "u-existing");
  expect(userId()).toBe("u-existing");
  expect(localStorage.getItem("scholar_uid")).toBe("u-existing");
});

// 存储被禁用（getItem/setItem 抛 SecurityError）：降级为会话内临时 id，不得抛错。
test("userId：localStorage 不可用时降级返回临时 id", () => {
  const getItem = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("SecurityError");
  });
  const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("SecurityError");
  });
  expect(() => userId()).not.toThrow();
  expect(userId()).toMatch(/^u-[a-z0-9]+$/);
  expect(getItem).toHaveBeenCalled();
  expect(setItem).toHaveBeenCalled();
});

// 非浏览器环境（SSR）没有 window：返回 anonymous，避免渲染期崩掉。
test("userId：无 window 时返回 anonymous", () => {
  vi.stubGlobal("window", undefined);
  expect(userId()).toBe("anonymous");
});

// 用户隔离头 = { X-User-Id: userId() }，与 localStorage 中持久化的 id 一致。
test("_uidHeaders：携带当前用户 id 的 X-User-Id 头", () => {
  localStorage.setItem("scholar_uid", "u-header");
  expect(_uidHeaders()).toEqual({ "X-User-Id": "u-header" });
});

// ---------------- httpError ----------------

// 普通 FastAPI HTTPException：detail 为字符串，拼进「HTTP <status>：<detail>」。
test("httpError：detail 字符串拼入错误信息并保留状态码", async () => {
  const resp = { status: 404, json: async () => ({ detail: "论文不存在" }) } as unknown as Response;
  const err = await httpError(resp);
  expect(err).toBeInstanceOf(Error);
  expect(err.message).toBe("HTTP 404：论文不存在");
});

// 参数校验错误：detail 为 [{loc,msg}] 数组，逐项取 msg 并以「；」连接（不再 [object Object]）。
test("httpError：detail 数组拼接各条 msg", async () => {
  const resp = {
    status: 422,
    json: async () => ({
      detail: [
        { loc: ["body", "q"], msg: "field required" },
        { loc: ["body", "top_k"], msg: "must be a positive integer" },
      ],
    }),
  } as unknown as Response;
  const err = await httpError(resp);
  expect(err.message).toBe("HTTP 422：field required；must be a positive integer");
});

// detail 数组混入非对象项：对象无 msg 时字符串化，基本类型直接 String。
test("httpError：detail 数组混入非对象项", async () => {
  const resp = {
    status: 400,
    json: async () => ({ detail: ["raw", null, { x: 1 }, { msg: "last" }] }),
  } as unknown as Response;
  const err = await httpError(resp);
  expect(err.message).toBe("HTTP 400：raw；null；[object Object]；last");
});

// 网关错误页（HTML 非 JSON）：json() 抛 SyntaxError，只报状态码不得再抛。
test("httpError：响应不是 JSON 时只报状态码", async () => {
  const resp = {
    status: 502,
    json: async () => {
      throw new SyntaxError("Unexpected token < in JSON at position 0");
    },
  } as unknown as Response;
  const err = await httpError(resp);
  expect(err.message).toBe("HTTP 502");
});

// detail 缺失 / null / 空串：均只报状态码。
test("httpError：detail 缺失或为空时只报状态码", async () => {
  for (const body of [{}, { detail: null }, { detail: "" }]) {
    const resp = { status: 503, json: async () => body } as unknown as Response;
    const err = await httpError(resp);
    expect(err.message).toBe("HTTP 503");
  }
});

// detail 为数字等非字符串非数组值：String 化后拼入。
test("httpError：detail 为数字时字符串化", async () => {
  const resp = { status: 400, json: async () => ({ detail: 42 }) } as unknown as Response;
  const err = await httpError(resp);
  expect(err.message).toBe("HTTP 400：42");
});
