/**
 * lib/g6-loader.ts 惰性加载器单测：@antv/g6 动态导入成功、失败缓存（同一 rejected
 * Promise 不再重试）、重复调用共享同一模块 Promise 只加载一次。
 * 每个用例 resetModules 重载 loader 以清空模块级 _mod；@antv/g6 用轻量 doMock 替代。
 */
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  vi.doUnmock("@antv/g6");
  vi.resetModules();
});

describe("lib/g6-loader", () => {
  it("动态导入成功：返回含 Graph 的模块；重复调用返回同一 Promise，只加载一次", async () => {
    let loads = 0;
    vi.resetModules();
    vi.doMock("@antv/g6", () => {
      loads += 1;
      return { Graph: class GraphMock {}, marker: loads };
    });
    const { loadG6 } = await import("../g6-loader");
    const p1 = loadG6();
    const p2 = loadG6();
    expect(p2).toBe(p1);                       // 模块级 _mod 缓存同一 Promise
    const mod = await p1;
    expect(typeof mod.Graph).toBe("function");
    expect(loads).toBe(1);                     // 只触发一次动态 import

    const p3 = loadG6();
    expect(p3).toBe(p1);
    await expect(p3).resolves.toBe(mod);
    expect(loads).toBe(1);
  });

  it("动态导入失败：错误向外传播，且失败 Promise 被缓存（重复调用不重试加载）", async () => {
    let loads = 0;
    vi.resetModules();
    vi.doMock("@antv/g6", () => {
      loads += 1;
      throw new Error("g6 chunk load failed");
    });
    const { loadG6 } = await import("../g6-loader");
    const p1 = loadG6();
    // vitest 会把 mock 工厂抛错包成统一的「error when mocking a module」拒绝
    await expect(p1).rejects.toThrow(/error when mocking a module/i);
    const p2 = loadG6();
    expect(p2).toBe(p1);                       // 现状：_mod 保留 rejected Promise
    await expect(p2).rejects.toThrow(/error when mocking a module/i);
    expect(loads).toBe(1);
  });
});
