/**
 * useDocir 单测：钉住 DocIR 按需加载链路的对外契约（行为口径，非实现）——
 * ① 挂载并发拉详情+大纲，互不影响：各自失败只暴露自身错误态，重试计数（setPaperRetry/
 *    setOutlineRetry）重跑对应请求；
 * ② 详情回调 onPaperLoaded 走 latest-ref：effect 依赖 [id]，晚到的详情调用当次渲染的回调；
 * ③ 大纲就绪后才按人读页拉正文（0 基参数=页码-1），载荷缺省 tables/figures 归一化为空数组，
 *    loadedPage/pageLoading 状态随在途迁移；
 * ④ 正文落定即预取下一页（预取越界失败静默，不产生未处理拒绝）；
 * ⑤ 快速翻页序号守卫：旧页晚到响应不得覆盖新页数据，也不得替新请求关 loading；
 * ⑥ ?page= 深链（urlPage>0）驱动 page 与正文页，urlPage=0 不干预。
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const getPaperMock = vi.fn();
const fetchDocirOutlineMock = vi.fn();
const fetchDocirPageMock = vi.fn();

vi.mock("@/lib/api", () => ({
  getPaper: (...a: unknown[]) => getPaperMock(...a),
  fetchDocirOutline: (...a: unknown[]) => fetchDocirOutlineMock(...a),
  fetchDocirPage: (...a: unknown[]) => fetchDocirPageMock(...a),
}));

import type { Paper } from "@/lib/api";
import type { OutlinePayload, PagePayload } from "../docir-types";
import { useDocir } from "../useDocir";

const paper: Paper = {
  id: "p_a", title: "论文A", arxiv_id: "2401.00001", page_count: 6,
  supersedes: "", parsed: true, docir_path: "docirs/p_a.json", created_at: 1,
};

const outline: OutlinePayload = {
  meta: { title: "论文A", arxiv_id: "2401.00001", page_count: 6 },
  toc: [], references: [], figures: [], pages: [0, 1, 2, 3, 4, 5],
  block_count: 10, tables_count: 0,
};

const blocksOf = (ids: string[]): PagePayload["blocks"] =>
  ids.map((id) => ({ id, type: "paragraph", text: `文本${id}`, page: 0, bbox: [0, 0, 1, 1], section_path: "" }));

const deferred = <T,>() => {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
};

const flush = async () => { await act(async () => {}); };

describe("useDocir DocIR 按需加载", () => {
  beforeEach(() => {
    getPaperMock.mockReset().mockResolvedValue(paper);
    fetchDocirOutlineMock.mockReset().mockResolvedValue(outline);
    fetchDocirPageMock.mockReset().mockResolvedValue({ blocks: blocksOf(["b1"]), tables: [], figures: [] });
  });

  it("挂载并发拉详情与大纲；详情落定写入 paper 并回调 onPaperLoaded", async () => {
    const onLoaded = vi.fn();
    const { result } = renderHook(() => useDocir("p_a", 0, onLoaded));
    expect(result.current.paper).toBeNull();
    expect(result.current.page).toBe(1);           // urlPage=0 不改页
    await waitFor(() => expect(result.current.paper).not.toBeNull());
    await waitFor(() => expect(result.current.outline).not.toBeNull());
    expect(getPaperMock).toHaveBeenCalledTimes(1);
    expect(getPaperMock).toHaveBeenCalledWith("p_a");
    expect(fetchDocirOutlineMock).toHaveBeenCalledTimes(1);
    expect(fetchDocirOutlineMock).toHaveBeenCalledWith("p_a");
    expect(onLoaded).toHaveBeenCalledTimes(1);
    expect(onLoaded).toHaveBeenCalledWith(paper);
    expect(result.current.paper).toEqual(paper);
  });

  it("详情/大纲失败互不影响：各自暴露错误态，重试计数重跑对应请求并清错", async () => {
    getPaperMock.mockRejectedValueOnce(new Error("详情网络断"));
    fetchDocirOutlineMock.mockRejectedValueOnce(new Error("大纲404"));
    const { result } = renderHook(() => useDocir("p_a", 0, vi.fn()));
    await waitFor(() => expect(result.current.paperErr).toBe("详情网络断"));
    await waitFor(() => expect(result.current.outlineErr).toBe("大纲404"));
    expect(result.current.paper).toBeNull();
    expect(result.current.outline).toBeNull();
    act(() => { result.current.setPaperRetry(1); result.current.setOutlineRetry(1); });
    await waitFor(() => expect(result.current.paper).toEqual(paper));
    await waitFor(() => expect(result.current.outline).toEqual(outline));
    expect(result.current.paperErr).toBeNull();
    expect(result.current.outlineErr).toBeNull();
    expect(getPaperMock).toHaveBeenCalledTimes(2);
    expect(fetchDocirOutlineMock).toHaveBeenCalledTimes(2);
  });

  it("大纲就绪后按人读页拉正文（0 基参数）；在途 pageLoading 置位、落定收位", async () => {
    const d = deferred<PagePayload>();
    fetchDocirPageMock.mockReturnValueOnce(d.promise);
    const { result } = renderHook(() => useDocir("p_a", 0, vi.fn()));
    expect(result.current.pageLoading).toBe(false);
    await waitFor(() => expect(result.current.outline).not.toBeNull());
    expect(fetchDocirPageMock).toHaveBeenCalledWith("p_a", 0);   // 第 1 页 → 0 基 0
    expect(result.current.pageLoading).toBe(true);               // 在途
    act(() => { d.resolve({ blocks: blocksOf(["b1", "b2"]), tables: [], figures: [] }); });
    await waitFor(() => expect(result.current.loadedPage).toBe(1));
    expect(result.current.pageLoading).toBe(false);
  });

  it("载荷缺省 tables/figures 键 → 归一化为空数组写入 pageData", async () => {
    fetchDocirPageMock.mockResolvedValue({ blocks: blocksOf(["b1", "b2"]) });   // 无 tables/figures
    const { result } = renderHook(() => useDocir("p_a", 0, vi.fn()));
    await waitFor(() => expect(result.current.loadedPage).toBe(1));
    expect(result.current.pageData).toEqual({ blocks: blocksOf(["b1", "b2"]), tables: [], figures: [] });
  });

  it("正文落定即预取下一页（0 基当前页）；预取失败静默不产生未处理拒绝", async () => {
    fetchDocirPageMock.mockResolvedValueOnce({ blocks: blocksOf(["b1"]), tables: [], figures: [] })
      .mockRejectedValueOnce(new Error("预取越界"));
    const { result } = renderHook(() => useDocir("p_a", 0, vi.fn()));
    await waitFor(() => expect(result.current.loadedPage).toBe(1));
    expect(fetchDocirPageMock).toHaveBeenNthCalledWith(1, "p_a", 0);   // 当前页正文
    expect(fetchDocirPageMock).toHaveBeenNthCalledWith(2, "p_a", 1);   // 下一页预取
    await flush();                                                     // 让预取 rejection 走 .catch 落地
    expect(result.current.pageLoading).toBe(false);
  });

  it("快速翻页序号守卫：旧页晚到响应不覆盖新页数据，也不替新请求关 loading", async () => {
    const d1 = deferred<PagePayload>();   // 第 1 页正文，悬着
    const d2 = deferred<PagePayload>();   // 第 2 页正文，悬着
    fetchDocirPageMock.mockReturnValueOnce(d1.promise)
      .mockReturnValueOnce(d2.promise)
      .mockResolvedValue({ blocks: blocksOf(["b9"]), tables: [], figures: [] });   // 第 2 页的预取
    const { result } = renderHook(() => useDocir("p_a", 0, vi.fn()));
    await waitFor(() => expect(result.current.outline).not.toBeNull());
    expect(result.current.pageLoading).toBe(true);       // 第 1 页在途
    act(() => { result.current.setPage(2); });           // 快速翻到第 2 页
    await waitFor(() => expect(fetchDocirPageMock).toHaveBeenCalledTimes(2));
    act(() => { d1.resolve({ blocks: blocksOf(["b1"]), tables: [], figures: [] }); });   // 旧页晚到
    await flush();
    expect(result.current.pageData).toBeNull();          // 不落旧页数据
    expect(result.current.loadedPage).toBe(0);
    expect(result.current.pageLoading).toBe(true);       // 旧请求不得替新请求关 loading
    act(() => { d2.resolve({ blocks: blocksOf(["b2", "b3"]), tables: [], figures: [] }); });
    await waitFor(() => expect(result.current.loadedPage).toBe(2));
    expect(result.current.pageData?.blocks.map((b) => b.id)).toEqual(["b2", "b3"]);
    expect(fetchDocirPageMock).toHaveBeenLastCalledWith("p_a", 2);   // 第 2 页落定后才预取第 3 页
    expect(result.current.pageLoading).toBe(false);
  });

  it("?page= 深链：urlPage>0 驱动 page 并按其拉正文；urlPage=0 不干预", async () => {
    const { result, rerender } = renderHook(
      ({ urlPage }: { urlPage: number }) => useDocir("p_a", urlPage, vi.fn()),
      { initialProps: { urlPage: 0 } },
    );
    await waitFor(() => expect(result.current.outline).not.toBeNull());
    expect(result.current.page).toBe(1);
    expect(fetchDocirPageMock).toHaveBeenNthCalledWith(1, "p_a", 0);   // 首次=当前页正文（预取可能已跟进）
    rerender({ urlPage: 3 });
    expect(result.current.page).toBe(3);
    await waitFor(() => expect(result.current.loadedPage).toBe(3));
    expect(fetchDocirPageMock).toHaveBeenCalledWith("p_a", 2);         // 深链页 → 0 基 2
  });

  it("详情回调 latest-ref：rerender 换回调后，晚到的详情走新回调（旧回调不调）", async () => {
    const cb1 = vi.fn();
    const cb2 = vi.fn();
    const d = deferred<Paper>();
    getPaperMock.mockReturnValueOnce(d.promise);
    const { rerender } = renderHook(
      ({ cb }: { cb: (p: Paper) => void }) => useDocir("p_a", 0, cb),
      { initialProps: { cb: cb1 } },
    );
    rerender({ cb: cb2 });
    act(() => { d.resolve(paper); });
    await flush();
    expect(cb2).toHaveBeenCalledTimes(1);
    expect(cb2).toHaveBeenCalledWith(paper);
    expect(cb1).not.toHaveBeenCalled();
  });
});
