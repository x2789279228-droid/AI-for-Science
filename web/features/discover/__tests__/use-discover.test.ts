/**
 * useDiscover 检索发现域单测（四大区：① 多源搜索+auto 闭环 ② 参考文献下钻
 * ③ 追踪订阅 ④ 推荐流）。钉住的是域契约而非实现：
 * - 搜索序号守卫：只认最新一次流，旧流晚到帧（含 error 帧与 EOF 兜底）一律丢弃；
 * - SSE 帧状态转移：status/results/final/error 各帧的文案与 phase，EOF 无终帧按
 *   「连接中断」失败收尾；
 * - 下载：无开放链接如实标注、精确去重/解析三分支文案、同条目在途防重入且失败后
 *   释放可重试；
 * - 参考文献：粘贴列表与库内导入互斥展示（共用 entries 位），perfunctory 过滤按
 *   原 ref 序号（i+1）不错位且可逆；HTML 错误页不当 JSON 解析（导入失败路径）；
 * - 追踪：仅 zone=track 拉订阅与新条目；入库成功后 dismiss 并重拉；
 * - 推荐：zone=rec 且无数据时自动加载（refresh=false）；vote 乐观更新、提交失败
 *   按旧票回滚。
 * 网络层：@/lib/api 全量打桩；island tsx 依赖打桩（见 vitest.config 注）；
 * importLibRefs 的裸 fetch 以 stubGlobal 指向本地 mock——全程无真实网络。
 * httpError 不打桩（纯 JSON 解析，保留真实错误页语义）。
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const listPapersMock = vi.fn();
const streamMultiSearchMock = vi.fn();
const streamDiscoverMock = vi.fn();
const multiDownloadMock = vi.fn();
const discoverDownloadMock = vi.fn();
const fetchReproMock = vi.fn();
const trackingSubsMock = vi.fn();
const trackingAddSubMock = vi.fn();
const trackingDelSubMock = vi.fn();
const trackingRefreshMock = vi.fn();
const trackingItemsMock = vi.fn();
const trackingDismissMock = vi.fn();
const recListMock = vi.fn();
const recVoteMock = vi.fn();
const fetchMock = vi.fn();

const allMocks = [
  listPapersMock, streamMultiSearchMock, streamDiscoverMock, multiDownloadMock,
  discoverDownloadMock, fetchReproMock, trackingSubsMock, trackingAddSubMock,
  trackingDelSubMock, trackingRefreshMock, trackingItemsMock, trackingDismissMock,
  recListMock, recVoteMock, fetchMock,
];

vi.mock("@/lib/api", () => ({
  API: "http://api.test",
  listPapers: (...a: unknown[]) => listPapersMock(...a),
  streamMultiSearch: (...a: unknown[]) => streamMultiSearchMock(...a),
  streamDiscover: (...a: unknown[]) => streamDiscoverMock(...a),
  multiDownload: (...a: unknown[]) => multiDownloadMock(...a),
  discoverDownload: (...a: unknown[]) => discoverDownloadMock(...a),
  fetchRepro: (...a: unknown[]) => fetchReproMock(...a),
  trackingApi: {
    subs: (...a: unknown[]) => trackingSubsMock(...a),
    addSub: (...a: unknown[]) => trackingAddSubMock(...a),
    delSub: (...a: unknown[]) => trackingDelSubMock(...a),
    refresh: (...a: unknown[]) => trackingRefreshMock(...a),
    items: (...a: unknown[]) => trackingItemsMock(...a),
    dismiss: (...a: unknown[]) => trackingDismissMock(...a),
  },
  recommendApi: {
    list: (...a: unknown[]) => recListMock(...a),
    vote: (...a: unknown[]) => recVoteMock(...a),
  },
}));
// island.tsx 是 tsx 依赖（vitest 管线无法转换 tsx，见 vitest.config 注）——只测状态机，打桩掉
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: vi.fn(), dismiss: vi.fn() }),
}));

import type { MultiEntry, Recommendation, ReproRepo, TrackedItem, TrackingSub } from "@/lib/api";
import { useDiscover } from "../useDiscover";

// ---------------- SSE 脚本工具 ----------------

type SseOn = {
  status?: (d: { stage?: string; note?: string; source?: string }) => void;
  results?: (d: { query?: string; entries: unknown[]; source: string }) => void;
  final?: (d: { note?: string; paper_id?: unknown }) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
};
type SseStep = (on: SseOn) => void;

/** 同步脚本流：调用即按序推帧并 resolve（成功/错误终帧的快速路径）。 */
function scriptMulti(steps: SseStep[]) {
  streamMultiSearchMock.mockImplementationOnce(async (_body: unknown, on: SseOn) => {
    for (const s of steps) s(on);
  });
}
function scriptDiscover(steps: SseStep[]) {
  streamDiscoverMock.mockImplementationOnce(async (_q: unknown, on: SseOn) => {
    for (const s of steps) s(on);
  });
}

/** 手控流：捕获每次调用的 handlers 与 deferred，测试里逐帧驱动（验证守卫/时序）。 */
function captureMulti() {
  const calls: Array<{ on: SseOn; resolve: () => void; reject: (e: unknown) => void }> = [];
  streamMultiSearchMock.mockImplementation((_body: unknown, on: SseOn) => {
    let resolve!: () => void;
    let reject!: (e: unknown) => void;
    const p = new Promise<void>((res, rej) => { resolve = res; reject = rej; });
    calls.push({ on, resolve, reject });
    return p;
  });
  return calls;
}

// ---------------- 夹具 ----------------

const multiEntry = (over: Partial<MultiEntry> = {}): MultiEntry => ({
  title: "T", authors: [], year: 2024, venue: "", doi: "", arxiv_id: "2401.1",
  citation_count: null, abstract: "", sources: ["arxiv"], ...over,
});
const repo = (name: string): ReproRepo => ({
  repo: name, stars: 10, pushed_at: "2024-01-01", license: "MIT",
  url: `https://github.com/x/${name}`,
});
const tracked = (over: Partial<TrackedItem> = {}): TrackedItem => ({
  id: "it1", sub_id: "s1", arxiv_id: "2101.9", title: "被追踪论文",
  published: "2021-01-01", authors: [], status: "new", added_at: 1, ...over,
});
const sub = (name: string): TrackingSub => ({
  id: `s_${name}`, name, query_type: "keyword", value: name, enabled: 1, new_count: 0,
});
const rec = (id: string | null, over: Partial<Recommendation> = {}): Recommendation => ({
  id, title: "R", arxiv_id: "a", scores: {}, reason: "", ...over,
});
const okJson = (v: unknown) => ({ ok: true, status: 200, json: () => Promise.resolve(v) });

describe("useDiscover ① 多源搜索（run / streamMultiSearch）", () => {
  beforeEach(() => {
    for (const m of allMocks) m.mockReset();
    listPapersMock.mockResolvedValue([]);
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("空查询拒绝发起；searching 在途时重入被拒；查询词去空白后才入 state 与请求体", async () => {
    const { result } = renderHook(() => useDiscover("search"));
    await act(async () => {});   // 排空挂载期 listPapers 的落位（本用例后半为同步断言）
    act(() => { result.current.run(); });   // query 为空
    expect(streamMultiSearchMock).not.toHaveBeenCalled();
    expect(result.current.phase).toBe("idle");

    streamMultiSearchMock.mockImplementationOnce(() => new Promise<void>(() => { /* 悬在途 */ }));
    act(() => { result.current.setQuery("  transformers  "); });
    act(() => { result.current.run(); });
    expect(streamMultiSearchMock).toHaveBeenCalledTimes(1);
    expect(streamMultiSearchMock).toHaveBeenCalledWith({ query: "transformers" }, expect.any(Object));
    expect(result.current.query).toBe("transformers");
    expect(result.current.phase).toBe("searching");
    expect(result.current.statusLine).toBe("多源检索中…");

    act(() => { result.current.run(); });   // 在途重入：守卫直接拒绝
    expect(streamMultiSearchMock).toHaveBeenCalledTimes(1);
  });

  it("SSE 正常链路：status（source 优先于 stage）→ results（条目/来源/检索完成文案）→ final 定稿 finalPaper", async () => {
    const calls = captureMulti();
    const { result } = renderHook(() => useDiscover("search"));
    const e1 = multiEntry({ title: "A", arxiv_id: "a1" });
    const e2 = multiEntry({ title: "B", arxiv_id: "", pdf_url: "http://pdf/b" });

    act(() => { result.current.setQuery("q1"); });
    await act(async () => { result.current.run(); });
    expect(calls).toHaveLength(1);

    await act(async () => { calls[0].on.status?.({ source: "arxiv", stage: "arxiv_fetch", note: "正在检索 arXiv" }); });
    expect(result.current.statusLine).toBe("[arxiv] 正在检索 arXiv");

    await act(async () => {
      calls[0].on.results?.({ entries: [e1, e2], source: "arxiv+crossref" });
      calls[0].on.final?.({ note: "ok", paper_id: "p_final" });
      calls[0].resolve();
    });
    expect(result.current.phase).toBe("done");
    expect(result.current.entries).toEqual([e1, e2]);
    expect(result.current.source).toBe("arxiv+crossref");
    expect(result.current.statusLine).toBe("检索完成：2 篇（多源去重后）");
    expect(result.current.finalPaper).toBe("p_final");
  });

  it("error 帧：phase error + 「出错」文案，finalPaper 不误写", async () => {
    scriptMulti([(on) => on.error?.({ message: "上游超时" })]);
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.setQuery("bad"); });
    await act(async () => { result.current.run(); });
    expect(result.current.phase).toBe("error");
    expect(result.current.statusLine).toBe("出错：上游超时");
    expect(result.current.finalPaper).toBe("");
    expect(result.current.entries).toEqual([]);
  });

  it("EOF 无终帧（后端断流/代理截断）：按「连接中断」失败收尾，而非假成功", async () => {
    streamMultiSearchMock.mockImplementationOnce(async () => { /* 立即 EOF，零帧 */ });
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.setQuery("q"); });
    await act(async () => { result.current.run(); });
    expect(result.current.phase).toBe("error");
    expect(result.current.statusLine).toBe("连接中断：检索流未返回终态");
  });

  it("序号守卫：旧流晚到帧（status/results/error）与 EOF 兜底一律丢弃，只认最新一次搜索", async () => {
    const calls = captureMulti();
    const { result } = renderHook(() => useDiscover("search"));
    const late = multiEntry({ title: "晚到条目", arxiv_id: "late1" });
    const fresh = multiEntry({ title: "新流条目", arxiv_id: "fresh1" });

    act(() => { result.current.setQuery("Q1"); });
    await act(async () => { result.current.run(); });   // seq 1
    await act(async () => { calls[0].on.status?.({ stage: "s1", note: "旧流状态" }); });
    expect(result.current.statusLine).toBe("[s1] 旧流状态");   // 无 source → 退回 stage

    await act(async () => {
      calls[0].on.results?.({ entries: [late], source: "old" });
      calls[0].on.final?.({});   // terminal=true
    });
    expect(result.current.phase).toBe("done");
    await act(async () => { calls[0].resolve(); });   // EOF：terminal 已真 → 兜底不误报断流
    expect(result.current.phase).toBe("done");

    act(() => { result.current.run("Q2"); });   // seq 2：override 实参直接改写检索词
    expect(calls).toHaveLength(2);
    expect(streamMultiSearchMock).toHaveBeenLastCalledWith({ query: "Q2" }, expect.any(Object));
    expect(result.current.phase).toBe("searching");
    expect(result.current.entries).toEqual([]);   // 重发先清空旧结果

    await act(async () => {
      calls[0].on.status?.({ stage: "late", note: "晚到状态" });
      calls[0].on.results?.({ entries: [late, late], source: "late-src" });
      calls[0].on.error?.({ message: "晚到错误" });
      calls[0].resolve();   // 旧流 EOF 兜底同样不得越权
    });
    expect(result.current.statusLine).toBe("多源检索中…");
    expect(result.current.phase).toBe("searching");
    expect(result.current.entries).toEqual([]);

    await act(async () => { calls[1].on.results?.({ entries: [fresh], source: "new-src" }); });
    expect(result.current.phase).toBe("done");
    expect(result.current.entries).toEqual([fresh]);
    expect(result.current.source).toBe("new-src");
  });
});

describe("useDiscover ① auto 闭环（runAuto / streamDiscover）", () => {
  beforeEach(() => {
    for (const m of allMocks) m.mockReset();
    listPapersMock.mockResolvedValue([]);
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("空查询拒绝；arXiv 条目映射为 MultiEntry（年份取 published 前四位、来源 arxiv、paper_id 转字符串）", async () => {
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.runAuto(); });   // query 为空
    expect(streamDiscoverMock).not.toHaveBeenCalled();

    scriptDiscover([
      (on) => on.results?.({
        query: "diffusion", source: "arxiv",
        entries: [
          { arxiv_id: "2401.1", title: "D1", authors: ["A"], abstract: "abs1",
            pdf_url: "http://pdf/1", published: "2024-03-05T00:00:00Z" },
          { arxiv_id: "2402.2", title: "D2", authors: [], abstract: "", pdf_url: "", published: "" },
        ],
      }),
      (on) => on.final?.({ paper_id: 777 }),
    ]);
    act(() => { result.current.setQuery("diffusion"); });
    await act(async () => { result.current.runAuto(); });
    expect(streamDiscoverMock).toHaveBeenCalledTimes(1);
    expect(streamDiscoverMock).toHaveBeenCalledWith("diffusion", expect.any(Object), true);   // auto=true
    expect(result.current.phase).toBe("done");
    expect(result.current.entries).toEqual([
      { title: "D1", authors: ["A"], year: 2024, venue: "", doi: "", arxiv_id: "2401.1",
        citation_count: null, abstract: "abs1", sources: ["arxiv"], pdf_url: "http://pdf/1" },
      { title: "D2", authors: [], year: 0, venue: "", doi: "", arxiv_id: "2402.2",
        citation_count: null, abstract: "", sources: ["arxiv"], pdf_url: "" },   // published 空 → 年份 0
    ]);
    expect(result.current.finalPaper).toBe("777");   // 数字 paper_id → String
  });
});

describe("useDiscover ① 下载与复现（download / loadRepro）", () => {
  beforeEach(() => {
    for (const m of allMocks) m.mockReset();
    listPapersMock.mockResolvedValue([]);
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("无 arxiv_id 且无 pdf_url：如实标注不可下载，不发请求、不置 picked", async () => {
    const { result } = renderHook(() => useDiscover("search"));
    const e = multiEntry({ title: "只有标题", arxiv_id: "" });
    await act(async () => { await result.current.download(e); });
    expect(multiDownloadMock).not.toHaveBeenCalled();
    expect(result.current.dlState).toEqual({
      key: "只有标题", msg: "无开放 PDF 链接（该条目不可下载，如实标注）",
    });
    expect(result.current.picked).toBe(null);
  });

  it("成功文案三分支：精确去重复用 / 解析完成 / 解析进行中；picked 与 finalPaper 跟随", async () => {
    const { result } = renderHook(() => useDiscover("search"));

    multiDownloadMock.mockResolvedValueOnce({ paper_id: "p_dup", job_id: null, dedup: "exact_file" });
    await act(async () => { await result.current.download(multiEntry({ title: "A", arxiv_id: "a1" })); });
    expect(multiDownloadMock).toHaveBeenNthCalledWith(1, "a1", undefined);
    expect(result.current.picked).toBe("a1");
    expect(result.current.dlState).toEqual({ key: "a1", msg: "库中已有同一文件（精确去重复用）" });
    expect(result.current.finalPaper).toBe("p_dup");

    multiDownloadMock.mockResolvedValueOnce({ paper_id: "p_new", job_id: "j1", parse: { status: "done" } });
    await act(async () => { await result.current.download(multiEntry({ title: "B", arxiv_id: "", pdf_url: "http://pdf/b" })); });
    expect(multiDownloadMock).toHaveBeenNthCalledWith(2, "", "http://pdf/b");   // pdf 直链入口
    expect(result.current.dlState).toEqual({ key: "B", msg: "解析完成" });
    expect(result.current.finalPaper).toBe("p_new");

    multiDownloadMock.mockResolvedValueOnce({ paper_id: "p3", job_id: null });   // 无 parse 载荷
    await act(async () => { await result.current.download(multiEntry({ title: "C", arxiv_id: "", pdf_url: "http://pdf/c" })); });
    expect(result.current.dlState).toEqual({ key: "C", msg: "解析进行中" });
    expect(result.current.finalPaper).toBe("p3");
  });

  it("同条目在途重入被忽略；失败后释放 busy 可重试成功", async () => {
    const { result } = renderHook(() => useDiscover("search"));
    const e = multiEntry({ title: "R", arxiv_id: "a9" });
    let resolveDl!: (v: { paper_id: string; job_id: string | null }) => void;
    multiDownloadMock.mockReturnValueOnce(new Promise((res) => { resolveDl = res; }));

    let p1!: Promise<void>;
    act(() => { p1 = result.current.download(e); });
    expect(result.current.dlState).toEqual({ key: "a9", msg: "下载中…" });

    await act(async () => { await result.current.download(e); });   // 在途重入：静默忽略
    expect(multiDownloadMock).toHaveBeenCalledTimes(1);
    expect(result.current.dlState).toEqual({ key: "a9", msg: "下载中…" });

    await act(async () => { resolveDl({ paper_id: "p9", job_id: null }); await p1; });
    expect(result.current.dlState).toEqual({ key: "a9", msg: "解析进行中" });   // 无 parse 载荷 → 进行中
    expect(result.current.finalPaper).toBe("p9");

    multiDownloadMock.mockRejectedValueOnce(new Error("HTTP 502"));
    await act(async () => { await result.current.download(e); });
    expect(result.current.dlState).toEqual({ key: "a9", msg: "失败：Error: HTTP 502" });

    multiDownloadMock.mockResolvedValueOnce({ paper_id: "p10", job_id: null, parse: { status: "done" } });
    await act(async () => { await result.current.download(e); });   // busy 已释放 → 第三次真实发起
    expect(multiDownloadMock).toHaveBeenCalledTimes(3);
    expect(result.current.dlState).toEqual({ key: "a9", msg: "解析完成" });
    expect(result.current.finalPaper).toBe("p10");
  });

  it("loadRepro：在途防连点、占位空数组；ok 写入仓库，ok:false 不覆盖已有结果", async () => {
    const { result } = renderHook(() => useDiscover("search"));
    let resolveR!: (v: { ok: boolean; repos: ReproRepo[] }) => void;
    fetchReproMock.mockReturnValueOnce(new Promise((res) => { resolveR = res; }));

    act(() => { void result.current.loadRepro("k1", "Paper One"); });
    expect(result.current.reproBusy).toBe(true);
    expect(result.current.repros).toEqual({ k1: [] });   // 在途先占位空态

    await act(async () => { await result.current.loadRepro("k1", "Paper One"); });   // 防连点：静默返回
    expect(fetchReproMock).toHaveBeenCalledTimes(1);
    expect(fetchReproMock).toHaveBeenCalledWith("Paper One");

    await act(async () => { resolveR({ ok: true, repos: [repo("r1")] }); });
    expect(result.current.reproBusy).toBe(false);
    expect(result.current.repros).toEqual({ k1: [repo("r1")] });

    fetchReproMock.mockResolvedValueOnce({ ok: false, repos: [] });
    await act(async () => { await result.current.loadRepro("k1", "Paper One"); });
    expect(result.current.repros).toEqual({ k1: [repo("r1")] });   // ok:false 不覆盖
    expect(result.current.reproBusy).toBe(false);
  });
});

describe("useDiscover ② 参考文献下钻（runRefs / importLibRefs / visibleLibRefs）", () => {
  beforeEach(() => {
    for (const m of allMocks) m.mockReset();
    listPapersMock.mockResolvedValue([]);
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("runRefs：空文本拒绝；帧驱动 refsNote/entries（复用搜索区 entries 位）；错误路径 busy 经 finally 收起", async () => {
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.runRefs(); });   // 空文本
    expect(streamMultiSearchMock).not.toHaveBeenCalled();

    const eA = multiEntry({ title: "RA" });
    const eB = multiEntry({ title: "RB" });
    scriptMulti([
      (on) => on.status?.({ note: "解析 3 条引用…" }),
      (on) => on.results?.({ entries: [eA, eB], source: "refs" }),
      (on) => on.final?.({ note: "补全 2/3" }),
    ]);
    act(() => { result.current.setRefsText("  [1] A; [2] B  "); });
    act(() => { result.current.runRefs(); });
    expect(result.current.refsBusy).toBe(true);   // 同步置位
    await act(async () => { /* 排空流收尾 */ });
    expect(streamMultiSearchMock).toHaveBeenCalledWith({ references_text: "[1] A; [2] B" }, expect.any(Object));
    expect(result.current.entries).toEqual([eA, eB]);   // 与搜索区共用 entries 展示位
    expect(result.current.refsNote).toBe("补全 2/3");
    expect(result.current.libRefs).toBe(null);          // 粘贴路径清掉库内导入

    scriptMulti([(on) => on.error?.({ message: "网关超时" })]);
    act(() => { result.current.runRefs(); });   // refsText 未被清空，仍可重发
    await act(async () => { /* 排空 */ });
    expect(result.current.refsBusy).toBe(false);   // finally 收起
    expect(result.current.refsNote).toBe("出错：网关超时");
    expect(result.current.entries).toEqual([]);    // 重发先清空
  });

  it("importLibRefs：docir/ref-quality 实参、条目映射（标题回退/authors 拆分/library 来源/raw 截断）、与搜索结果互斥", async () => {
    fetchMock.mockImplementation((url: unknown) => {
      if (String(url).includes("/docir")) {
        return Promise.resolve(okJson({ references: [
          { index: 1, title: "Ref T", authors: "X and Y", year: 2020, venue: "Nature",
            doi: "10.1/abc", arxiv_id: "2020.1", raw: "x".repeat(300) },
          { index: 2, raw: "raw text only" },
          { index: 3 },
        ] }));
      }
      return Promise.resolve(okJson({ qualities: {
        1: { cls: "substantive", weight: 2, mention_count: 3, examples: ["句1"] },
      } }));
    });
    const { result } = renderHook(() => useDiscover("search"));

    // 先让搜索区有结果 → 导入后必须清空（互斥展示）
    const calls = captureMulti();
    const searchHit = multiEntry({ title: "搜索命中" });
    act(() => { result.current.setQuery("q"); });
    await act(async () => {
      result.current.run();
      calls[0].on.results?.({ entries: [searchHit], source: "s" });
    });
    expect(result.current.entries).toEqual([searchHit]);

    await act(async () => { await result.current.importLibRefs("p_9"); });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://api.test/api/papers/p_9/docir?outline=1");
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://api.test/api/papers/p_9/ref-quality");
    expect(result.current.entries).toEqual([]);   // 互斥展示：清掉搜索结果
    const lr = result.current.libRefs!;
    expect(lr.entries).toEqual([
      { title: "Ref T", authors: ["X", "Y"], year: 2020, venue: "Nature", doi: "10.1/abc",
        arxiv_id: "2020.1", citation_count: null, abstract: "", sources: ["library"],
        pdf_url: "", raw: "x".repeat(160), resolved: true },
      { title: "raw text only", authors: [], year: 0, venue: "", doi: "", arxiv_id: "",
        citation_count: null, abstract: "", sources: ["library"], pdf_url: "",
        raw: "raw text only", resolved: true },   // 无 title → raw 充当标题
      { title: "（未解析标题 #3）", authors: [], year: 0, venue: "", doi: "", arxiv_id: "",
        citation_count: null, abstract: "", sources: ["library"], pdf_url: "",
        resolved: true },   // title/raw 皆缺 → 按 index 回退
    ]);
    expect(lr.quality).toEqual({ 1: { cls: "substantive", weight: 2, mention_count: 3, examples: ["句1"] } });
    expect(result.current.refsNote).toBe("已导入 3 条参考文献（含金量覆盖 1 条——有引用句的条目；其余为中性态）");
  });

  it("importLibRefs：docir 非 ok（网关错误页）→ 「导入失败」文案，libRefs 保持 null", async () => {
    fetchMock.mockImplementation((url: unknown) => {
      if (String(url).includes("/docir")) {
        return Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({ detail: "网关错误" }) });
      }
      return Promise.resolve(okJson({ qualities: {} }));
    });
    const { result } = renderHook(() => useDiscover("search"));
    await act(async () => { await result.current.importLibRefs("p_x"); });
    expect(result.current.libRefs).toBe(null);
    expect(result.current.refsNote).toBe("导入失败：Error: HTTP 503：网关错误");   // HTML 错误页不当 JSON 解析
    expect(result.current.entries).toEqual([]);
  });

  it("visibleLibRefs：perfunctory 过滤按原 ref 序号（i+1）不错位，且可逆", async () => {
    fetchMock.mockImplementation((url: unknown) => {
      if (String(url).includes("/docir")) {
        return Promise.resolve(okJson({ references: [
          { index: 1, title: "凑数一", raw: "r1" },
          { index: 2, title: "实质二", raw: "r2" },
          { index: 3, title: "凑数三", raw: "r3" },
        ] }));
      }
      return Promise.resolve(okJson({ qualities: {
        1: { cls: "perfunctory", weight: 0, mention_count: 0, examples: [] },
        3: { cls: "perfunctory", weight: 0, mention_count: 0, examples: [] },
      } }));
    });
    const { result } = renderHook(() => useDiscover("search"));
    await act(async () => { await result.current.importLibRefs("p_y"); });
    expect(result.current.hideCheap).toBe(true);   // 默认自动剔除凑数引用
    expect(result.current.visibleLibRefs.map((v) => v.refIdx)).toEqual([2]);
    expect(result.current.visibleLibRefs.map((v) => v.entry.title)).toEqual(["实质二"]);

    act(() => { result.current.setHideCheap(false); });
    expect(result.current.visibleLibRefs.map((v) => v.refIdx)).toEqual([1, 2, 3]);   // 过滤可逆
  });
});

describe("useDiscover ③ 追踪订阅（trackingApi）", () => {
  beforeEach(() => {
    for (const m of allMocks) m.mockReset();
    listPapersMock.mockResolvedValue([]);
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("仅 zone=track 拉订阅与新条目（items 按 status:new）；同 zone 无关重渲染不重拉", async () => {
    const s = sub("kw");
    const it1 = tracked();
    trackingSubsMock.mockResolvedValue([s]);
    trackingItemsMock.mockResolvedValue([it1]);
    const { result, rerender } = renderHook(
      ({ zone }: { zone: string }) => useDiscover(zone),
      { initialProps: { zone: "search" } },
    );
    expect(trackingSubsMock).not.toHaveBeenCalled();   // 非 track 区不拉
    expect(trackingItemsMock).not.toHaveBeenCalled();

    await act(async () => { rerender({ zone: "track" }); });
    expect(result.current.subs).toEqual([s]);
    expect(result.current.items).toEqual([it1]);
    expect(trackingSubsMock).toHaveBeenCalledTimes(1);
    expect(trackingItemsMock).toHaveBeenCalledTimes(1);
    expect(trackingItemsMock).toHaveBeenCalledWith({ status: "new" });

    rerender({ zone: "track" });   // effect 依赖（zone）未变：不重拉
    expect(trackingSubsMock).toHaveBeenCalledTimes(1);
    expect(trackingItemsMock).toHaveBeenCalledTimes(1);
  });

  it("addSub：空输入拒绝；成功 trim 后提交、清空表单并重拉列表；失败保留输入并提示", async () => {
    trackingSubsMock.mockResolvedValue([]);
    trackingItemsMock.mockResolvedValue([]);
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingSubsMock).toHaveBeenCalledTimes(1));   // 挂载拉取

    await act(async () => { await result.current.addSub(); });   // name/value 均空
    expect(trackingAddSubMock).not.toHaveBeenCalled();

    act(() => {
      result.current.setSubName("  扩散模型  ");
      result.current.setSubValue(" diffusion ");
      result.current.setSubType("keyword");
    });
    trackingAddSubMock.mockResolvedValueOnce(undefined);
    await act(async () => { await result.current.addSub(); });
    expect(trackingAddSubMock).toHaveBeenCalledWith("扩散模型", "keyword", "diffusion");
    expect(result.current.subName).toBe("");
    expect(result.current.subValue).toBe("");
    expect(result.current.trackMsg).toBe("订阅已添加，可立即刷新");
    expect(trackingSubsMock).toHaveBeenCalledTimes(2);   // 成功后重拉

    act(() => { result.current.setSubName("N2"); result.current.setSubValue("V2"); });
    trackingAddSubMock.mockRejectedValueOnce(new Error("boom"));
    await act(async () => { await result.current.addSub(); });
    expect(result.current.trackMsg).toBe("添加失败：Error: boom");
    expect(result.current.subName).toBe("N2");    // 失败不清空输入
    expect(result.current.subValue).toBe("V2");
    expect(trackingSubsMock).toHaveBeenCalledTimes(2);   // 失败不重拉
  });

  it("ingestTracked：下载→dismiss→重拉；dedup 决定文案后缀；下载失败则不 dismiss 且标注失败", async () => {
    trackingSubsMock.mockResolvedValue([]);
    trackingItemsMock.mockResolvedValue([]);
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));   // 挂载拉取

    discoverDownloadMock.mockResolvedValueOnce({ paper_id: "p_in", job_id: "j1", dedup: "exact_file" });
    trackingDismissMock.mockResolvedValueOnce(undefined);
    await act(async () => { await result.current.ingestTracked(tracked()); });
    expect(discoverDownloadMock).toHaveBeenCalledWith("2101.9");
    expect(trackingDismissMock).toHaveBeenCalledWith("it1");
    expect(trackingItemsMock).toHaveBeenCalledTimes(2);   // 入库后重拉新条目
    expect(result.current.dlState).toEqual({ key: "2101.9", msg: "已入库（去重复用）" });
    expect(result.current.finalPaper).toBe("p_in");

    discoverDownloadMock.mockResolvedValueOnce({ paper_id: "p2", job_id: null });
    trackingDismissMock.mockResolvedValueOnce(undefined);
    await act(async () => { await result.current.ingestTracked(tracked({ id: "it2", arxiv_id: "2102.2" })); });
    expect(result.current.dlState).toEqual({ key: "2102.2", msg: "已入库" });   // 无 dedup → 无后缀

    discoverDownloadMock.mockRejectedValueOnce(new Error("HTTP 500"));
    await act(async () => { await result.current.ingestTracked(tracked({ id: "it3", arxiv_id: "2103.3" })); });
    expect(trackingDismissMock).toHaveBeenCalledTimes(2);   // 失败不 dismiss（条目保留）
    expect(result.current.dlState).toEqual({ key: "2103.3", msg: "失败：Error: HTTP 500" });
  });
});

describe("useDiscover ④ 推荐流（recommendApi）", () => {
  beforeEach(() => {
    for (const m of allMocks) m.mockReset();
    listPapersMock.mockResolvedValue([]);
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("zone=rec 且无数据时自动加载一次（refresh=false）；vote 乐观更新、失败按旧票回滚、无 id 拒绝", async () => {
    recListMock.mockResolvedValue({
      recommendations: [rec("r1", { title: "R1" }), rec("r2", { title: "R2" })],
      note: "画像打分完成",
    });
    const { result } = renderHook(() => useDiscover("rec"));
    await waitFor(() => expect(result.current.recs).toHaveLength(2));
    expect(recListMock).toHaveBeenCalledTimes(1);
    expect(recListMock).toHaveBeenCalledWith(false);
    expect(result.current.recNote).toBe("画像打分完成");
    expect(result.current.recBusy).toBe(false);

    recVoteMock.mockRejectedValueOnce(new Error("net down"));
    await act(async () => { await result.current.vote(result.current.recs[1], 1); });
    expect(recVoteMock).toHaveBeenCalledWith("r2", 1);
    expect(result.current.voted).toEqual({});   // 原无票 → 回滚为无票

    recVoteMock.mockResolvedValueOnce(undefined);
    await act(async () => { await result.current.vote(result.current.recs[0], -1); });
    expect(result.current.voted).toEqual({ r1: -1 });   // 成功：乐观态落定

    recVoteMock.mockRejectedValueOnce(new Error("net down"));
    await act(async () => { await result.current.vote(result.current.recs[0], 1); });
    expect(result.current.voted).toEqual({ r1: -1 });   // 有旧票 → 回滚为旧票而非清空

    await act(async () => { await result.current.vote(rec(null), 1); });   // 无 id：直接拒绝
    expect(recVoteMock).toHaveBeenCalledTimes(3);
  });
});
