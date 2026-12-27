/**
 * useDiscover 第二波（A5b）：
 * 1) 回归修复 1：ingestTracked 下载成功但 trackingApi.dismiss 失败 → 下载结果仍按成功
 *    （dlState 保持「已入库…」、finalPaper 已写），另用追踪区状态栏 trackMsg 提示
 *    「已下载，但移除追踪项失败：…」，且不产生未处理 rejection；
 * 2) 回归修复 2：delSub / dismissItem 失败写入 trackMsg、不抛出、无未处理 rejection，
 *    成功后照常重拉追踪列表；
 * 3) 补齐 useDiscover.ts 未覆盖分支：listPapers / loadTrack / loadRecs 失败与空返回、
 *    run / runAuto 的请求 reject、旧流晚到 EOF/帧守卫、缺 published/paper_id/entries、
 *    runRefs 重入与 reject、refreshTrack 成功/失败、loadRepro 失败、importLibRefs
 *    的 ref-quality 非 ok 与空载荷、download 空标题兜底、addSub 单项空值守卫。
 * 所有网络层（@/lib/api、裸 fetch）打桩；island tsx 依赖打桩。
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
const islandEmitMock = vi.fn();

const allMocks = [
  listPapersMock, streamMultiSearchMock, streamDiscoverMock, multiDownloadMock,
  discoverDownloadMock, fetchReproMock, trackingSubsMock, trackingAddSubMock,
  trackingDelSubMock, trackingRefreshMock, trackingItemsMock, trackingDismissMock,
  recListMock, recVoteMock, fetchMock, islandEmitMock,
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
// island.tsx 是 tsx 依赖——只测状态机，打桩掉；emit 用稳定 spy 断言吐司
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: islandEmitMock, dismiss: vi.fn() }),
}));

import type { MultiEntry, Recommendation, TrackedItem, TrackingSub } from "@/lib/api";
import { useDiscover } from "../useDiscover";

type SseOn = {
  status?: (d: { stage?: string; note?: string; source?: string }) => void;
  results?: (d: { query?: string; entries: unknown[]; source: string }) => void;
  final?: (d: { note?: string; paper_id?: unknown }) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
};
interface Captured { on: SseOn; resolve: () => void; reject: (e: unknown) => void }

function capture(mock: typeof streamMultiSearchMock): Captured[] {
  const calls: Captured[] = [];
  mock.mockImplementation((_a: unknown, on: SseOn) => {
    let resolve!: () => void;
    let reject!: (e: unknown) => void;
    const p = new Promise<void>((res, rej) => { resolve = res; reject = rej; });
    calls.push({ on, resolve, reject });
    return p;
  });
  return calls;
}
const captureMulti = () => capture(streamMultiSearchMock);
const captureDiscover = () => capture(streamDiscoverMock);

const multiEntry = (over: Partial<MultiEntry> = {}): MultiEntry => ({
  title: "T", authors: [], year: 2024, venue: "", doi: "", arxiv_id: "2401.1",
  citation_count: null, abstract: "", sources: ["arxiv"], ...over,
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

// 未处理 rejection 监听：证明失败路径被 hook 内部消化
const unhandled: unknown[] = [];
const onUnhandled = (reason: unknown) => { unhandled.push(reason); };
const settleLoop = () => new Promise<void>((r) => setTimeout(r, 0));

beforeEach(() => {
  for (const m of allMocks) m.mockReset();
  listPapersMock.mockResolvedValue([]);
  trackingSubsMock.mockResolvedValue([]);
  trackingItemsMock.mockResolvedValue([]);
  vi.stubGlobal("fetch", fetchMock);
  unhandled.length = 0;
  process.on("unhandledRejection", onUnhandled);
});

afterEach(() => {
  process.off("unhandledRejection", onUnhandled);
  vi.unstubAllGlobals();
});

describe("A5b 修复 1：ingestTracked 下载成功但 dismiss 失败", () => {
  it("下载仍标成功（dlState/finalPaper 保持已入库），trackMsg 独立提示移除失败，且无未处理 rejection", async () => {
    discoverDownloadMock.mockResolvedValueOnce({ paper_id: "p_ok", job_id: "j1", dedup: "exact_file" });
    trackingDismissMock.mockRejectedValueOnce(new Error("dismiss 500"));
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));

    await act(async () => { await result.current.ingestTracked(tracked({ id: "it9", arxiv_id: "2109.9" })); });
    await act(async () => { await settleLoop(); });

    expect(discoverDownloadMock).toHaveBeenCalledWith("2109.9");
    expect(trackingDismissMock).toHaveBeenCalledWith("it9");
    // 下载成功状态保持
    expect(result.current.dlState).toEqual({ key: "2109.9", msg: "已入库（去重复用）" });
    expect(result.current.finalPaper).toBe("p_ok");
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "dl", kind: "success", title: "追踪条目已入库", detail: "被追踪论文",
    });
    expect(islandEmitMock).not.toHaveBeenCalledWith(expect.objectContaining({ title: "下载失败" }));
    // 独立提示文本（既有追踪区状态栏通道）
    expect(result.current.trackMsg).toBe("已下载，但移除追踪项失败：Error: dismiss 500");
    // 追踪列表仍重拉（条目还在服务端）
    expect(trackingItemsMock).toHaveBeenCalledTimes(2);
    expect(unhandled).toEqual([]);
  });

  it("下载本身失败仍标失败、不调 dismiss、不写 trackMsg（既有行为不回归）", async () => {
    discoverDownloadMock.mockRejectedValueOnce(new Error("HTTP 502"));
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));

    await act(async () => { await result.current.ingestTracked(tracked({ id: "it1", arxiv_id: "2101.1" })); });
    expect(trackingDismissMock).not.toHaveBeenCalled();
    expect(result.current.dlState).toEqual({ key: "2101.1", msg: "失败：Error: HTTP 502" });
    expect(result.current.trackMsg).toBe("");
    expect(result.current.finalPaper).toBe("");
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "dl", kind: "error", title: "下载失败", detail: "Error: HTTP 502",
    });
    expect(trackingItemsMock).toHaveBeenCalledTimes(1);   // 下载失败不重拉
  });
});

describe("A5b 修复 2：delSub / dismissItem 失败不产生未处理 rejection", () => {
  it("delSub 成功删除并重拉列表；trackMsg 不动", async () => {
    trackingDelSubMock.mockResolvedValueOnce(undefined);
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));

    await act(async () => { await result.current.delSub("s1"); });
    expect(trackingDelSubMock).toHaveBeenCalledWith("s1");
    expect(trackingItemsMock).toHaveBeenCalledTimes(2);
    expect(result.current.trackMsg).toBe("");
    expect(unhandled).toEqual([]);
  });

  it("delSub 失败：Promise 正常 resolve（不抛），trackMsg 写入错误文本，不重拉", async () => {
    trackingDelSubMock.mockRejectedValueOnce(new Error("del 403"));
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));

    let p!: Promise<void>;
    act(() => { p = result.current.delSub("s2"); });
    await act(async () => { await settleLoop(); });   // 未接 handler 前给 Node 触发 unhandledRejection 的机会
    expect(unhandled).toEqual([]);                    // 修复后 hook 内部已消化（修复前此处会收到 rejection）
    await act(async () => { await expect(p).resolves.toBeUndefined(); });
    await act(async () => { await settleLoop(); });
    expect(result.current.trackMsg).toBe("删除订阅失败：Error: del 403");
    expect(trackingItemsMock).toHaveBeenCalledTimes(1);   // 失败不重拉
    expect(unhandled).toEqual([]);
  });

  it("dismissItem 成功忽略并重拉；失败写入 trackMsg、不抛、不重拉、无未处理 rejection", async () => {
    trackingDismissMock.mockResolvedValueOnce(undefined);
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));

    await act(async () => { await result.current.dismissItem("it1"); });
    expect(trackingDismissMock).toHaveBeenCalledWith("it1");
    expect(trackingItemsMock).toHaveBeenCalledTimes(2);
    expect(result.current.trackMsg).toBe("");

    trackingDismissMock.mockRejectedValueOnce(new Error("ignore 500"));
    let p!: Promise<void>;
    act(() => { p = result.current.dismissItem("it2"); });
    await act(async () => { await settleLoop(); });   // 未接 handler 前给 unhandledRejection 触发机会
    expect(unhandled).toEqual([]);                    // 修复后 hook 内部已消化
    await act(async () => { await expect(p).resolves.toBeUndefined(); });
    await act(async () => { await settleLoop(); });
    expect(result.current.trackMsg).toBe("忽略条目失败：Error: ignore 500");
    expect(trackingItemsMock).toHaveBeenCalledTimes(2);   // 失败不重拉
    expect(unhandled).toEqual([]);
  });
});

describe("useDiscover 未覆盖分支补尾", () => {
  it("listPapers 失败静默；zone=track 的 loadTrack 失败保持空态", async () => {
    listPapersMock.mockRejectedValueOnce(new Error("papers down"));
    const first = renderHook(() => useDiscover("search"));
    await act(async () => { await settleLoop(); });
    expect(first.result.current.papers).toEqual([]);
    expect(unhandled).toEqual([]);

    trackingSubsMock.mockRejectedValueOnce(new Error("subs down"));
    const second = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));
    await act(async () => { await settleLoop(); });
    expect(second.result.current.subs).toEqual([]);
    expect(second.result.current.items).toEqual([]);
    expect(unhandled).toEqual([]);
  });

  it("loadRecs 失败写 recNote + 岛错误并释放 busy；空返回按 0 篇与空口径兜底", async () => {
    recListMock.mockRejectedValueOnce(new Error("rec 500"));
    const first = renderHook(() => useDiscover("rec"));
    await waitFor(() => expect(first.result.current.recNote).toBe("加载失败：Error: rec 500"));
    expect(first.result.current.recBusy).toBe(false);
    expect(first.result.current.recs).toEqual([]);
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "rec", kind: "error", title: "推荐生成失败", detail: "Error: rec 500",
    });
    expect(unhandled).toEqual([]);

    recListMock.mockResolvedValueOnce({});   // recommendations / note 都缺省
    const second = renderHook(() => useDiscover("rec"));
    await waitFor(() => expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "rec", kind: "success", title: "推荐已就绪 · 0 篇候选", detail: undefined,
    }));
    expect(recListMock).toHaveBeenLastCalledWith(false);
    expect(second.result.current.recs).toEqual([]);
    expect(second.result.current.recNote).toBe("");
    expect(second.result.current.recBusy).toBe(false);
  });

  it("run：旧流晚到 EOF / 旧请求 reject 一律丢弃；当前请求 reject 写请求失败文案", async () => {
    const calls = captureMulti();
    const { result } = renderHook(() => useDiscover("search"));

    act(() => { result.current.setQuery("Q1"); });
    act(() => { result.current.run(); });               // seq1 → calls[0]
    await act(async () => { calls[0].on.results?.({ entries: [], source: "s1" }); });
    expect(result.current.phase).toBe("done");          // 旧流已出结果但尚未 EOF
    act(() => { result.current.run("Q2"); });           // seq2 → calls[1]
    await act(async () => { calls[0].resolve(); });     // 旧流 EOF（无 terminal）→ 丢
    expect(result.current.phase).toBe("searching");
    expect(result.current.statusLine).toBe("多源检索中…");

    await act(async () => { calls[1].on.results?.({ entries: [], source: "s2" }); });
    act(() => { result.current.run("Q3"); });           // seq3 → calls[2]
    await act(async () => { calls[1].reject(new Error("old down")); });   // 旧请求 reject → 丢
    expect(result.current.phase).toBe("searching");
    expect(result.current.statusLine).toBe("多源检索中…");

    await act(async () => { calls[2].reject(new Error("net down")); });
    expect(result.current.phase).toBe("error");
    expect(result.current.statusLine).toBe("请求失败：Error: net down");
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "search", kind: "error", title: "检索请求失败", detail: "Error: net down",
    });
    expect(unhandled).toEqual([]);
  });

  it("run：results 缺 entries 按 0 篇展示；final 不带 paper_id 保持 finalPaper 原值", async () => {
    streamMultiSearchMock.mockImplementationOnce(async (_body: unknown, on: SseOn) => {
      on.results?.({ source: "s0" } as unknown as { entries: unknown[]; source: string });
      on.final?.({});
    });
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.setQuery("empty"); });
    await act(async () => { result.current.run(); });

    expect(result.current.phase).toBe("done");
    expect(result.current.statusLine).toBe("检索完成：0 篇（多源去重后）");
    expect(result.current.entries).toBeUndefined();
    expect(result.current.source).toBe("s0");
    expect(result.current.finalPaper).toBe("");
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "search", kind: "success", title: "检索完成：0 篇", detail: "多源去重后",
    });
  });

  it("runAuto：status / 缺 published 映射 / final 无 paper_id / searching 重入守卫", async () => {
    const calls = captureDiscover();
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.setQuery("diffusion"); });
    act(() => { result.current.runAuto(); });
    expect(calls).toHaveLength(1);
    expect(result.current.phase).toBe("searching");
    expect(result.current.statusLine).toBe("auto 闭环：改写检索词…");

    act(() => { result.current.runAuto(); });           // searching 中重入被拒
    expect(calls).toHaveLength(1);

    await act(async () => { calls[0].on.status?.({ stage: "arxiv", note: "检索中" }); });
    expect(result.current.statusLine).toBe("[arxiv] 检索中");

    await act(async () => {
      calls[0].on.results?.({
        source: "arxiv",
        entries: [{ arxiv_id: "2401.9", title: "无日期", authors: ["A"], abstract: "", pdf_url: "" }],
      });
      calls[0].on.final?.({});                          // 无 paper_id
    });
    expect(result.current.phase).toBe("done");
    expect(result.current.source).toBe("arxiv");
    expect(result.current.entries).toEqual([{
      title: "无日期", authors: ["A"], year: 0, venue: "", doi: "", arxiv_id: "2401.9",
      citation_count: null, abstract: "", sources: ["arxiv"], pdf_url: "",
    }]);
    expect(result.current.finalPaper).toBe("");

    await act(async () => { calls[0].resolve(); });     // terminal=true → 不误报断流
    expect(result.current.phase).toBe("done");
  });

  it("runAuto：旧流晚到 status/results/error/final/EOF 丢弃；当前流无终帧 EOF 报连接中断", async () => {
    const calls = captureDiscover();
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.setQuery("A"); });
    act(() => { result.current.runAuto(); });           // seq1 → calls[0]
    await act(async () => { calls[0].on.results?.({ source: "s1", entries: [] }); });
    expect(result.current.phase).toBe("done");
    act(() => { result.current.runAuto(); });           // seq2 → calls[1]

    await act(async () => {
      calls[0].on.status?.({ stage: "late", note: "旧状态" });
      calls[0].on.results?.({ source: "old", entries: [] });
      calls[0].on.error?.({ message: "旧错误" });
      calls[0].on.final?.({ paper_id: "p_old" });
      calls[0].resolve();
    });
    expect(result.current.phase).toBe("searching");
    expect(result.current.statusLine).toBe("auto 闭环：改写检索词…");
    expect(result.current.entries).toEqual([]);
    expect(result.current.finalPaper).toBe("");

    await act(async () => { calls[1].resolve(); });      // 当前流 EOF 无终帧
    expect(result.current.phase).toBe("error");
    expect(result.current.statusLine).toBe("连接中断：检索流未返回终态");
  });

  it("runAuto：error 帧 → 出错文案；当前请求 reject → 请求失败；旧请求 reject 丢弃", async () => {
    const calls = captureDiscover();
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.setQuery("E"); });
    act(() => { result.current.runAuto(); });           // seq1 → calls[0]
    await act(async () => { calls[0].on.results?.({ source: "s1", entries: [] }); });
    act(() => { result.current.runAuto(); });           // seq2 → calls[1]
    await act(async () => { calls[0].reject(new Error("old auto down")); });
    expect(result.current.phase).toBe("searching");
    expect(result.current.statusLine).toBe("auto 闭环：改写检索词…");

    await act(async () => {
      calls[1].on.error?.({ message: "上游 502" });
      calls[1].resolve();
    });
    expect(result.current.phase).toBe("error");
    expect(result.current.statusLine).toBe("出错：上游 502");

    act(() => { result.current.runAuto(); });           // phase=error → 允许重试 → calls[2]
    await act(async () => { calls[2].reject(new Error("auto net")); });
    expect(result.current.phase).toBe("error");
    expect(result.current.statusLine).toBe("请求失败：Error: auto net");
    expect(unhandled).toEqual([]);
  });

  it("runRefs：refsBusy 重入被拒；final 无 note 回退空串；流 reject → 请求失败并 finally 收 busy", async () => {
    const calls = captureMulti();
    const { result } = renderHook(() => useDiscover("search"));
    act(() => { result.current.setRefsText("[1] A"); });
    act(() => { result.current.runRefs(); });
    expect(result.current.refsBusy).toBe(true);
    act(() => { result.current.runRefs(); });           // refsBusy → 守卫
    expect(streamMultiSearchMock).toHaveBeenCalledTimes(1);

    await act(async () => { calls[0].on.final?.({}); });   // note 缺省
    expect(result.current.refsNote).toBe("");
    await act(async () => { calls[0].resolve(); });
    expect(result.current.refsBusy).toBe(false);

    streamMultiSearchMock.mockRejectedValueOnce(new Error("refs down"));
    act(() => { result.current.runRefs(); });
    await act(async () => { await settleLoop(); });
    expect(result.current.refsNote).toBe("请求失败：Error: refs down");
    expect(result.current.refsBusy).toBe(false);
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "refs", kind: "error", title: "补全请求失败", detail: "Error: refs down",
    });
    expect(unhandled).toEqual([]);
  });

  it("importLibRefs：ref-quality 非 ok → 导入失败；docir / ref-quality 空载荷 → 0 条且空口径兜底", async () => {
    fetchMock.mockImplementation((url: unknown) => {
      if (String(url).includes("/docir")) {
        return Promise.resolve(okJson({ references: [{ index: 1, title: "T" }] }));
      }
      return Promise.resolve({ ok: false, status: 500, json: () => Promise.resolve({ detail: "质量接口炸了" }) });
    });
    const { result } = renderHook(() => useDiscover("search"));
    await act(async () => { await result.current.importLibRefs("p_bad"); });
    expect(result.current.libRefs).toBe(null);
    expect(result.current.refsNote).toBe("导入失败：Error: HTTP 500：质量接口炸了");
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "librefs", kind: "error", title: "导入失败", detail: "Error: HTTP 500：质量接口炸了",
    });

    fetchMock.mockImplementation(() => Promise.resolve(okJson(null)));   // 两侧 JSON 都是 null
    await act(async () => { await result.current.importLibRefs("p_empty"); });
    expect(result.current.libRefs).toEqual({ entries: [], quality: {} });
    expect(result.current.entries).toEqual([]);
    expect(result.current.visibleLibRefs).toEqual([]);
    expect(result.current.refsNote).toBe(
      "已导入 0 条参考文献（含金量覆盖 0 条——有引用句的条目；其余为中性态）");
  });

  it("refreshTrack：成功汇总各通道并重拉；失败写 trackMsg + 岛错误且不重拉", async () => {
    trackingRefreshMock.mockResolvedValueOnce([
      { sub_id: "s1", channel: "arxiv", fetched: 10, added: 3 },
      { sub_id: "s2", channel: "crossref", fetched: 5, added: 1 },
    ]);
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));

    await act(async () => { await result.current.refreshTrack(); });
    expect(trackingRefreshMock).toHaveBeenCalledTimes(1);
    expect(result.current.trackMsg).toBe("刷新完成：+3（arxiv） · +1（crossref）");
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "track", kind: "progress", title: "arXiv 追踪刷新中", indeterminate: true,
    });
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "track", kind: "success", title: "追踪刷新完成", detail: "+3（arxiv） · +1（crossref）",
    });
    expect(trackingItemsMock).toHaveBeenCalledTimes(2);   // loadTrack 重拉

    trackingRefreshMock.mockRejectedValueOnce(new Error("refresh 503"));
    await act(async () => { await result.current.refreshTrack(); });
    expect(result.current.trackMsg).toBe("刷新失败：Error: refresh 503");
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "track", kind: "error", title: "追踪刷新失败", detail: "Error: refresh 503",
    });
    expect(trackingItemsMock).toHaveBeenCalledTimes(2);   // 失败不重拉
    expect(unhandled).toEqual([]);
  });

  it("loadRepro 失败弹岛错误并释放 busy；download 空标题用 key 兜底文案", async () => {
    fetchReproMock.mockRejectedValueOnce(new Error("repro 500"));
    const { result } = renderHook(() => useDiscover("search"));
    await act(async () => { await result.current.loadRepro("k1", "T"); });
    expect(result.current.reproBusy).toBe(false);
    expect(result.current.repros).toEqual({ k1: [] });
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "repro", kind: "error", title: "复现仓库查询失败", detail: "Error: repro 500",
    });
    expect(unhandled).toEqual([]);

    multiDownloadMock.mockResolvedValueOnce({ paper_id: "p_e", job_id: null });
    await act(async () => {
      await result.current.download(multiEntry({ title: "", arxiv_id: "a_empty" }));
    });
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "dl", kind: "progress", title: "下载解析《a_empty》", indeterminate: true,
    });
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "dl", kind: "success", title: "已入库并解析", detail: "a_empty",
    });
    expect(result.current.dlState).toEqual({ key: "a_empty", msg: "解析进行中" });
    expect(result.current.finalPaper).toBe("p_e");
  });

  it("addSub 单项空值守卫：仅订阅名或仅订阅值有内容都不发起请求", async () => {
    const { result } = renderHook(() => useDiscover("track"));
    await waitFor(() => expect(trackingItemsMock).toHaveBeenCalledTimes(1));

    act(() => { result.current.setSubName("只有名"); });
    await act(async () => { await result.current.addSub(); });
    expect(trackingAddSubMock).not.toHaveBeenCalled();

    act(() => { result.current.setSubName(""); result.current.setSubValue("只有值"); });
    await act(async () => { await result.current.addSub(); });
    expect(trackingAddSubMock).not.toHaveBeenCalled();
    expect(result.current.trackMsg).toBe("");
  });
});
