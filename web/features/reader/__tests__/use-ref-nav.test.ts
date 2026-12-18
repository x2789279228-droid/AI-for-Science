/**
 * useRefNav 单测：钉住 References 双向跳转契约——
 * ① gotoRef：高亮 + 自动展开手风琴 + pdf 视图切回 text；60ms 后在 refs 面板内定位
 *    [data-refidx]（滚动依赖可见高度，故延迟）；
 * ② jumpFromRef 本页命中：按视图选 pane（bilingual→原文 pane，否则文本 pane）直接
 *    scrollIntoView——不发请求、不换页、不 flash；
 * ③ 跨页反向跳转：懒加载全量 docir（GET /papers/{id}/docir，一次缓存）→ 命中他页 →
 *    setPage(0 基页+1) + setPendingBid 交接；同页命中 → 滚动+flash；编号不在正文 →
 *    非阻塞 toast；HTTP 非 2xx / 网络异常 → 诚实降级保持当前页；
 * ④ 库内 arXiv id 集合：listPapers 缓存口径、版本号剥离，失败静默保持空集。
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const listPapersMock = vi.fn();
const fetchMock = vi.fn();

vi.mock("@/lib/api", () => ({
  API: "http://api.test",
  listPapers: (...a: unknown[]) => listPapersMock(...a),
}));

import type { RefNavOpts } from "../useRefNav";
import { useRefNav } from "../useRefNav";

const elProto = Element.prototype as unknown as Record<string, unknown>;
const scrollIntoViewMock = vi.fn();

const makePane = (): { current: HTMLDivElement | null } => ({ current: null });

/** RefObject.current 只读口径（hook 形参类型）下的可变赋值口。 */
const setPane = (ref: { current: HTMLDivElement | null }, el: HTMLDivElement | null) => {
  ref.current = el;
};

const paneWithBid = (bid: string): HTMLDivElement => {
  const pane = document.createElement("div");
  const child = document.createElement("span");
  child.dataset.bid = bid;
  pane.appendChild(child);
  return pane;
};

const baseOpts = (over: Partial<RefNavOpts> = {}): RefNavOpts => ({
  id: "p_x", view: "text", page: 1,
  fullRefsIndex: new Map(),
  origPaneRef: makePane(), textPaneRef: makePane(),
  setPage: vi.fn(), setPendingBid: vi.fn(), setView: vi.fn(),
  showToast: vi.fn(), flash: vi.fn(),
  ...over,
});

describe("useRefNav References 双向跳转", () => {
  beforeEach(() => {
    listPapersMock.mockReset().mockResolvedValue([]);
    fetchMock.mockReset();
    scrollIntoViewMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    elProto.scrollIntoView = scrollIntoViewMock;
  });
  afterEach(() => {
    elProto.scrollIntoView = undefined;
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("gotoRef：高亮+展开手风琴，pdf 视图自动切 text；60ms 后在面板内定位 [data-refidx]", async () => {
    vi.useFakeTimers();
    const panel = document.createElement("div");
    const item = document.createElement("div");
    item.dataset.refidx = "7";
    panel.appendChild(item);
    const opts = baseOpts({ view: "pdf" });
    const { result } = renderHook(() => useRefNav(opts));
    result.current.refsPanelRef.current = panel;
    act(() => { result.current.gotoRef(7); });
    expect(result.current.highlightRef).toBe(7);
    expect(result.current.refsOpen).toBe(true);
    expect(opts.setView).toHaveBeenCalledWith("text");
    expect(scrollIntoViewMock).not.toHaveBeenCalled();     // 滚动延后 60ms
    act(() => { vi.advanceTimersByTime(60); });
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(scrollIntoViewMock).toHaveBeenCalledWith({ block: "center", behavior: "smooth" });
    await act(async () => {});
  });

  it("gotoRef：text 视图不触发 setView", async () => {
    vi.useFakeTimers();
    const opts = baseOpts({ view: "text" });
    const { result } = renderHook(() => useRefNav(opts));
    act(() => { result.current.gotoRef(3); });
    expect(opts.setView).not.toHaveBeenCalled();
    expect(result.current.highlightRef).toBe(3);
    expect(result.current.refsOpen).toBe(true);
    await act(async () => {});
  });

  it("jumpFromRef 本页命中（text 视图）：文本 pane 滚动定位，不请求不换页不 flash", async () => {
    const opts = baseOpts({ view: "text", fullRefsIndex: new Map([[3, ["b2"]]]) });
    setPane(opts.textPaneRef, paneWithBid("b2"));
    const { result } = renderHook(() => useRefNav(opts));
    act(() => { result.current.jumpFromRef(3); });
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(scrollIntoViewMock).toHaveBeenCalledWith({ block: "center", behavior: "smooth" });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(opts.setPage).not.toHaveBeenCalled();
    expect(opts.setPendingBid).not.toHaveBeenCalled();
    expect(opts.flash).not.toHaveBeenCalled();
    await act(async () => {});   // 让挂载期 listPapers 拉取在 act 内落定
  });

  it("jumpFromRef 本页命中（bilingual 视图）：用原文 pane 定位", async () => {
    const opts = baseOpts({ view: "bilingual", fullRefsIndex: new Map([[3, ["b2"]]]) });
    setPane(opts.origPaneRef, paneWithBid("b2"));     // 只有原文 pane 有目标块
    setPane(opts.textPaneRef, paneWithBid("other"));
    const { result } = renderHook(() => useRefNav(opts));
    act(() => { result.current.jumpFromRef(3); });
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).not.toHaveBeenCalled();
    await act(async () => {});   // 让挂载期 listPapers 拉取在 act 内落定
  });

  it("jumpFromRef 跨页命中：懒加载全量 docir 建索引 → setPage+setPendingBid 交接", async () => {
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ blocks: [{ id: "bx", page: 1, text: "如 [9] 所述" }] }) });
    const opts = baseOpts({ page: 1 });   // 命中块在 0 基第 1 页 → 人读第 2 页 ≠ 当前 1
    const { result } = renderHook(() => useRefNav(opts));
    act(() => { result.current.jumpFromRef(9); });
    await act(async () => {});
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith("http://api.test/api/papers/p_x/docir");
    expect(opts.setPage).toHaveBeenCalledWith(2);
    expect(opts.setPendingBid).toHaveBeenCalledWith("bx");
    expect(opts.flash).not.toHaveBeenCalled();
  });

  it("jumpFromRef 命中块就在当前页 → 滚动+flash，不换页不挂 pendingBid", async () => {
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ blocks: [{ id: "bx", page: 0, text: "[4] 引" }] }) });
    const opts = baseOpts({ page: 1 });
    setPane(opts.textPaneRef, paneWithBid("bx"));
    const { result } = renderHook(() => useRefNav(opts));
    act(() => { result.current.jumpFromRef(4); });
    await act(async () => {});
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(opts.flash).toHaveBeenCalledWith("bx");
    expect(opts.setPage).not.toHaveBeenCalled();
    expect(opts.setPendingBid).not.toHaveBeenCalled();
  });

  it("全量索引一次缓存：再次反向跳转不再请求；编号不在正文 → 非阻塞 toast", async () => {
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ blocks: [{ id: "bx", page: 3, text: "[5] 引" }] }) });
    const opts = baseOpts({ page: 1 });
    const { result } = renderHook(() => useRefNav(opts));
    act(() => { result.current.jumpFromRef(5); });       // 建索引，人读第 4 页 ≠ 当前 → 换页
    await act(async () => {});
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(opts.setPage).toHaveBeenCalledWith(4);
    act(() => { result.current.jumpFromRef(6); });       // 索引里无 6 → 走缓存，不再 fetch
    await act(async () => {});
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(opts.showToast).toHaveBeenCalledWith("未在正文中定位到引用 [6]（可能仅为参考文献独有条目）");
  });

  it("docir HTTP 非 2xx → toast 带 HTTP 码并保持当前页", async () => {
    fetchMock.mockResolvedValue({ ok: false, status: 503, json: async () => ({}) });
    const opts = baseOpts();
    const { result } = renderHook(() => useRefNav(opts));
    act(() => { result.current.jumpFromRef(2); });
    await act(async () => {});
    expect(opts.showToast).toHaveBeenCalledWith("引用 [2] 跨页定位暂不可用（docir HTTP 503），已保持当前页");
    expect(opts.setPage).not.toHaveBeenCalled();
    expect(opts.setPendingBid).not.toHaveBeenCalled();
  });

  it("docir 拉取抛错 → toast 降级提示保持当前页", async () => {
    fetchMock.mockRejectedValue(new Error("net down"));
    const opts = baseOpts();
    const { result } = renderHook(() => useRefNav(opts));
    act(() => { result.current.jumpFromRef(9); });
    await act(async () => {});
    expect(opts.showToast).toHaveBeenCalledWith("引用 [9] 跨页定位失败，已保持当前页");
    expect(opts.setPage).not.toHaveBeenCalled();
  });

  it("库内 arXiv 集合：剥离版本号后入集；listPapers 失败静默保持空集", async () => {
    listPapersMock.mockResolvedValue([
      { id: "a", arxiv_id: "2401.00001v3" },
      { id: "b", arxiv_id: "2401.00002" },
      { id: "c", arxiv_id: "" },
    ]);
    const { result } = renderHook(() => useRefNav(baseOpts()));
    await waitFor(() => expect(result.current.libraryArxivIds.size).toBe(2));
    expect(result.current.libraryArxivIds.has("2401.00001")).toBe(true);
    expect(result.current.libraryArxivIds.has("2401.00002")).toBe(true);
    expect(result.current.libraryArxivIds.has("2401.00001v3")).toBe(false);

    listPapersMock.mockReset().mockRejectedValue(new Error("boom"));
    const r2 = renderHook(() => useRefNav(baseOpts()));
    await act(async () => {});
    expect(r2.result.current.libraryArxivIds.size).toBe(0);
  });
});
