/**
 * lib/data-cache.ts 真实实现单测（其余测试都 vi.mock 它，这里真跑）：
 * TTL 命中与边界、LRU 容量 60 与 touch 语义、invalidate 前缀 / 全清、
 * 在途请求去重、force 绕过缓存与在途且旧请求收尾不误删新在途、HTTP / JSON 异常回落。
 * 模块级 store / inflight 在每个用例前后经 invalidate() 与 await 收尾隔离；时钟用 Date.now 桩。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cachedJSON, invalidate } from "@/lib/data-cache";

const fetchMock = vi.fn();
let clock = 1_000_000;

/** 最小 Response 桩。 */
function resp(body: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: vi.fn().mockResolvedValue(body) };
}

/** 手控 Promise。 */
function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

describe("lib/data-cache", () => {
  beforeEach(() => {
    invalidate();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    clock = 1_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => clock);
  });

  afterEach(() => {
    invalidate();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("TTL 内命中内存：只发起一次带 no-cache 的 fetch，返回同一对象引用", async () => {
    const body = { items: [1, 2] };
    fetchMock.mockResolvedValue(resp(body));
    const a = await cachedJSON<typeof body>("http://x/api/a", 1000);
    expect(a).toBe(body);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith("http://x/api/a", { cache: "no-cache" });

    clock += 999;
    const b = await cachedJSON<typeof body>("http://x/api/a", 1000);
    expect(b).toBe(body);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("TTL 到期（含恰好等于 ttl 的边界）重新拉取并覆盖缓存", async () => {
    fetchMock.mockResolvedValueOnce(resp({ v: 1 })).mockResolvedValueOnce(resp({ v: 2 }));
    expect(await cachedJSON("u", 1000)).toEqual({ v: 1 });
    clock += 1000;   // now - ts === ttl → 已过期
    expect(await cachedJSON("u", 1000)).toEqual({ v: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    // 覆盖后从新时间起算
    clock += 999;
    expect(await cachedJSON("u", 1000)).toEqual({ v: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("ttl=0 永不命中缓存；不同 URL 各自独立", async () => {
    fetchMock.mockResolvedValue(resp({ v: 1 }));
    await cachedJSON("u1", 0);
    await cachedJSON("u1", 0);
    await cachedJSON("u2", 0);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual(["u1", "u1", "u2"]);
  });

  it("命中只做 LRU touch 不刷新 ts：自写入起算的 TTL 语义不变", async () => {
    fetchMock.mockResolvedValue(resp({ v: 1 }));
    await cachedJSON("u", 1000);       // t0 写入
    clock += 400;
    await cachedJSON("u", 1000);       // 命中（touch）
    clock += 700;                      // 距写入 1100 > 1000 → 仍应过期
    await cachedJSON("u", 1000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("容量上限 60（LRU）：超限淘汰最久未用；命中会挪到最新；同 URL 重写不增长", async () => {
    fetchMock.mockImplementation(async (url: string) => resp({ u: url }));
    const get = (u: string) => cachedJSON<{ u: string }>(u, 1e9);
    for (let i = 0; i < 60; i++) await get(`u${i}`);
    expect(fetchMock).toHaveBeenCalledTimes(60);

    await get("u0");                    // touch：u0 挪到最新
    expect(fetchMock).toHaveBeenCalledTimes(60);

    // 同 URL 重写（force）走 setEntry 的 delete+set，不占额外槽位
    fetchMock.mockResolvedValueOnce(resp({ u: "u0-new" }));
    await cachedJSON("u0", 1e9, { force: true });
    expect(fetchMock).toHaveBeenCalledTimes(61);

    await get("u60");                   // 第 61 条 → 淘汰当前最久未用的 u1（u0 已被 touch）
    expect(fetchMock).toHaveBeenCalledTimes(62);

    await get("u1");                    // 已被淘汰 → 重新拉取
    expect(fetchMock).toHaveBeenCalledTimes(63);
    await get("u0");                    // 仍在缓存（且是重写后的值）
    expect(fetchMock).toHaveBeenCalledTimes(63);
    expect((await get("u0")).u).toBe("u0-new");
    await get("u59");                   // 最近写入未淘汰
    expect(fetchMock).toHaveBeenCalledTimes(63);
  });

  it("invalidate(prefix) 按 key 包含前缀精准失效；invalidate() 全清", async () => {
    fetchMock.mockImplementation(async (url: string) => resp({ u: url }));
    await cachedJSON("http://h/api/papers", 1e9);
    await cachedJSON("http://h/api/papers/p1", 1e9);
    await cachedJSON("http://h/api/graph", 1e9);
    expect(fetchMock).toHaveBeenCalledTimes(3);

    invalidate("api/papers");
    await cachedJSON("http://h/api/graph", 1e9);          // 不动
    expect(fetchMock).toHaveBeenCalledTimes(3);
    await cachedJSON("http://h/api/papers", 1e9);         // 失效重拉
    await cachedJSON("http://h/api/papers/p1", 1e9);      // 失效重拉（includes 匹配）
    expect(fetchMock).toHaveBeenCalledTimes(5);

    invalidate();                                          // 缺省全清
    await cachedJSON("http://h/api/graph", 1e9);
    expect(fetchMock).toHaveBeenCalledTimes(6);
  });

  it("相同 URL 并发共享同一次网络往返（in-flight 去重）", async () => {
    const d = deferred<unknown>();
    fetchMock.mockReturnValue(d.promise);
    const p1 = cachedJSON<{ v: number }>("u", 5000);
    const p2 = cachedJSON<{ v: number }>("u", 5000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    d.resolve(resp({ v: 7 }));
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1).toEqual({ v: 7 });
    expect(r2).toBe(r1);

    clock += 100;   // 已写入缓存
    expect(await cachedJSON("u", 5000)).toEqual({ v: 7 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("force 绕过缓存重新拉取并覆盖", async () => {
    fetchMock.mockResolvedValueOnce(resp({ v: 1 })).mockResolvedValueOnce(resp({ v: 2 }));
    expect(await cachedJSON("u", 1e9)).toEqual({ v: 1 });
    expect(await cachedJSON("u", 1e9, { force: true })).toEqual({ v: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(await cachedJSON("u", 1e9)).toEqual({ v: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("force 与在途并存：旧请求收尾不误删新在途条目", async () => {
    const d1 = deferred<unknown>();
    const d2 = deferred<unknown>();
    fetchMock.mockResolvedValue(resp({ v: 3 }))
      .mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise);
    const p1 = cachedJSON<{ v: number }>("u", 0);                      // 在途 #1
    const p2 = cachedJSON<{ v: number }>("u", 0, { force: true });     // 绕过在途 → 在途 #2
    expect(fetchMock).toHaveBeenCalledTimes(2);

    d1.resolve(resp({ v: 1 }));
    expect(await p1).toEqual({ v: 1 });   // 旧请求 finally 不得删掉 #2 的 inflight

    // ttl=0 → 不走缓存；应加入仍在途的 #2，而不是发起第 3 次请求
    const p3 = cachedJSON<{ v: number }>("u", 0);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    d2.resolve(resp({ v: 2 }));
    expect(await p2).toEqual({ v: 2 });
    expect(await p3).toEqual({ v: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    // #2 收尾后 inflight 清空：再请求应发起新 fetch
    await cachedJSON("u", 0);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("HTTP 非 2xx 抛错且不写缓存；失败清掉在途，下次可重试成功", async () => {
    fetchMock.mockResolvedValueOnce(resp({ detail: "boom" }, 500))
      .mockResolvedValueOnce(resp({ v: 9 }));
    await expect(cachedJSON("u", 1e9)).rejects.toThrow("HTTP 500");
    expect(await cachedJSON("u", 1e9)).toEqual({ v: 9 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    clock += 10;
    expect(await cachedJSON("u", 1e9)).toEqual({ v: 9 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("响应 json 解析失败：异常向外传播、不写缓存、在途清空", async () => {
    const bad = { ok: true, status: 200, json: vi.fn().mockRejectedValue(new SyntaxError("bad json")) };
    fetchMock.mockResolvedValueOnce(bad).mockResolvedValueOnce(resp({ v: 5 }));
    await expect(cachedJSON("u", 1e9)).rejects.toThrow("bad json");
    expect(await cachedJSON("u", 1e9)).toEqual({ v: 5 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
