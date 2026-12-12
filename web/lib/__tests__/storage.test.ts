/**
 * lib/storage.ts：localStorage 不可用（站点数据被阻止 / 隐私模式 / 配额满）时读写不抛。
 * storage 可用时行为与原生一致。
 */
import assert from "node:assert/strict";
import { afterEach, test, vi } from "vitest";

import { lsGet, lsRemove, lsSet } from "@/lib/storage";

afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); });

test("可用时：读写删与原生 localStorage 一致", () => {
  lsSet("k", "v");
  assert.equal(lsGet("k"), "v");
  assert.equal(localStorage.getItem("k"), "v");
  lsRemove("k");
  assert.equal(lsGet("k"), null);
});

test("存储被禁止（访问即抛 SecurityError）：三个调用都不抛，读返回 null", () => {
  const denied = () => { throw new DOMException("The operation is insecure.", "SecurityError"); };
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(denied);
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(denied);
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(denied);
  assert.doesNotThrow(() => lsSet("k", "v"));
  assert.equal(lsGet("k"), null);
  assert.doesNotThrow(() => lsRemove("k"));
});

test("配额写满：写入失败不抛，已有值保持可读", () => {
  lsSet("k", "old");
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("QuotaExceededError");
  });
  assert.doesNotThrow(() => lsSet("k", "new"));
  assert.equal(lsGet("k"), "old");
});
