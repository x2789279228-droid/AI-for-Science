/**
 * useFullTextSearch 单测：钉住 FTS 防抖检索契约——
 * ① 非 full 模式与 trim 后 <2 字符的查询一律清空结果（null=未查询）且不发请求；
 * ② full 模式 300ms 防抖后才检索，参数 (id, trim 后查询词, topK=12)；
 *    键入过程重置计时器（旧 timer 作废，只按最后输入发一次）；
 * ③ 在途 searching 置位、结果落定/失败收位；失败 → 结果落为空数组（非 null）；
 * ④ 防抖重叠序号守卫：旧查询晚到不得覆盖新结果，也不得替新查询关 searching；
 * ⑤ clearHits 与 full→page 模式切回均清空结果。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const searchPaperMock = vi.fn();

vi.mock("@/lib/api", () => ({
  searchPaper: (...a: unknown[]) => searchPaperMock(...a),
}));

import type { SearchHit } from "@/lib/api";
import { useFullTextSearch } from "../useFullTextSearch";

const hit = (id: string, page: number): SearchHit => ({
  chunk_id: id, page, section_path: "1", snippet: "命中片段", score: 1, block_ids: [id],
});

interface SearchProps { id: string; mode: "page" | "full"; query: string }

const renderSearch = (raw: Partial<SearchProps> & { query: string }) => {
  const initial: SearchProps = { id: raw.id ?? "p_a", mode: raw.mode ?? "full", query: raw.query };
  const utils = renderHook(
    (p: SearchProps) => useFullTextSearch(p.id, p.mode, p.query),
    { initialProps: initial },
  );
  const rerenderWith = (over: Partial<SearchProps>) => utils.rerender({ ...initial, ...over });
  return { ...utils, rerenderWith };
};

describe("useFullTextSearch 防抖检索", () => {
  beforeEach(() => {
    searchPaperMock.mockReset().mockResolvedValue({ results: [hit("c1", 1)], total: 1 });
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("page 模式不检索且清空结果；切到 full 后才按 300ms 发出", async () => {
    const { result, rerenderWith } = renderSearch({ mode: "page", query: "足够长的查询词" });
    act(() => { vi.advanceTimersByTime(1000); });
    expect(searchPaperMock).not.toHaveBeenCalled();
    expect(result.current.searchHits).toBeNull();
    expect(result.current.searching).toBe(false);
    rerenderWith({ mode: "full" });
    act(() => { vi.advanceTimersByTime(300); });
    expect(searchPaperMock).toHaveBeenCalledTimes(1);
    await act(async () => {});   // 让检索 promise 在 act 内落定
  });

  it("trim 后不足 2 字符清空不发；判长按 trim 口径，请求带 trim 后词", async () => {
    let release!: (v: { results: SearchHit[]; total: number }) => void;
    searchPaperMock.mockImplementationOnce(() => new Promise((r) => { release = r; }));
    const { result, rerenderWith } = renderSearch({ mode: "full", query: "  a " });   // trim 后 1 字符
    act(() => { vi.advanceTimersByTime(1000); });
    expect(searchPaperMock).not.toHaveBeenCalled();
    expect(result.current.searchHits).toBeNull();
    rerenderWith({ query: " neural " });   // trim 后 6 字符
    act(() => { vi.advanceTimersByTime(300); });
    expect(searchPaperMock).toHaveBeenCalledWith("p_a", "neural", 12);
    await act(async () => { release({ results: [], total: 0 }); });   // 在 act 内收尾
  });

  it("300ms 防抖后才检索；在途 searching 置位、结果落定收位且写入 searchHits", async () => {
    let release!: (v: { results: SearchHit[]; total: number }) => void;
    searchPaperMock.mockImplementationOnce(() => new Promise((r) => { release = r; }));
    const { result } = renderSearch({ mode: "full", query: "transformer" });
    act(() => { vi.advanceTimersByTime(299); });
    expect(searchPaperMock).not.toHaveBeenCalled();
    expect(result.current.searching).toBe(false);
    act(() => { vi.advanceTimersByTime(1); });     // t=300
    expect(searchPaperMock).toHaveBeenCalledTimes(1);
    expect(searchPaperMock).toHaveBeenCalledWith("p_a", "transformer", 12);
    expect(result.current.searching).toBe(true);   // 在途
    await act(async () => { release({ results: [hit("c1", 2)], total: 1 }); });   // 结果落定
    expect(result.current.searching).toBe(false);
    expect(result.current.searchHits).toEqual([hit("c1", 2)]);
  });

  it("键入过程重置计时器：旧 timer 作废，只按最后输入发一次", async () => {
    const { rerenderWith } = renderSearch({ mode: "full", query: "ne" });
    rerenderWith({ query: "neu" });
    act(() => { vi.advanceTimersByTime(200); });
    rerenderWith({ query: "neural" });   // 清旧 timer，重新排 300ms
    act(() => { vi.advanceTimersByTime(299); });
    expect(searchPaperMock).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1); });     // 距最后一次输入恰 300ms
    expect(searchPaperMock).toHaveBeenCalledTimes(1);
    expect(searchPaperMock).toHaveBeenCalledWith("p_a", "neural", 12);
    await act(async () => {});   // 让默认 resolved promise 在 act 内落定
  });

  it("检索失败 → 结果落为空数组（非 null），searching 收位", async () => {
    searchPaperMock.mockRejectedValueOnce(new Error("HTTP 500"));
    const { result } = renderSearch({ mode: "full", query: "oops query" });
    act(() => { vi.advanceTimersByTime(300); });
    await act(async () => {});
    expect(result.current.searchHits).toEqual([]);
    expect(result.current.searching).toBe(false);
  });

  it("防抖重叠序号守卫：旧查询晚到不覆盖新结果，也不替新查询关 searching", async () => {
    let resolveA!: (v: { results: SearchHit[]; total: number }) => void;
    let resolveB!: (v: { results: SearchHit[]; total: number }) => void;
    searchPaperMock.mockReset();
    searchPaperMock.mockImplementationOnce(() => new Promise((r) => { resolveA = r; }))
      .mockImplementationOnce(() => new Promise((r) => { resolveB = r; }));
    const { result, rerenderWith } = renderSearch({ mode: "full", query: "aaa" });
    act(() => { vi.advanceTimersByTime(300); });      // A 发出
    rerenderWith({ query: "bbb" });                   // 重排计时器
    act(() => { vi.advanceTimersByTime(300); });      // B 发出
    expect(searchPaperMock).toHaveBeenCalledTimes(2);
    expect(result.current.searching).toBe(true);
    act(() => { resolveA({ results: [hit("old", 1)], total: 1 }); });   // 旧结果先晚到
    await act(async () => {});
    expect(result.current.searchHits).toBeNull();     // 不落旧结果
    expect(result.current.searching).toBe(true);      // 旧请求不得关新 searching
    act(() => { resolveB({ results: [hit("new", 2)], total: 1 }); });
    await act(async () => {});
    expect(result.current.searchHits).toEqual([hit("new", 2)]);
    expect(result.current.searching).toBe(false);
  });

  it("clearHits 清空结果（回 null=未查询）", async () => {
    const { result } = renderSearch({ mode: "full", query: "query" });
    act(() => { vi.advanceTimersByTime(300); });
    await act(async () => {});
    expect(result.current.searchHits).not.toBeNull();
    act(() => { result.current.clearHits(); });
    expect(result.current.searchHits).toBeNull();
  });

  it("full→page 模式切回立即清空结果", async () => {
    const { result, rerenderWith } = renderSearch({ mode: "full", query: "query" });
    act(() => { vi.advanceTimersByTime(300); });
    await act(async () => {});
    expect(result.current.searchHits).not.toBeNull();
    rerenderWith({ mode: "page" });
    expect(result.current.searchHits).toBeNull();
  });
});
