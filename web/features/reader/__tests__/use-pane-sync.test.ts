/**
 * usePaneSync 单测：钉住双栏联动契约（jsdom 无布局，几何量以可写属性桩入）——
 * ① bilingual：挂载建两个 IntersectionObserver（root=原文/译文 pane，rootMargin ±45%，
 *   threshold 0）并 observe 两侧 [data-bid] 块；跨中线块触发对侧同 bid 块按「顶偏保持」
 *   映射滚动（dst.scrollTop = max(0, dst.offsetTop - (src.offsetTop - srcPane.scrollTop))，
 *   rAF 后落值）；同步进行中（markSync 120ms 窗口）忽略新触发；卸载断开 observer。
 * ② pdf-bilingual：右栏跨中线块 → 左侧 bbox 红框跟随（setFocusBbox），无 bbox 块跳过
 *   且 break（不落到后续命中项），仅建单 observer、不写对侧 scrollTop。
 * ③ text 视图不建 observer；trackSection 150ms 节流推导当前章节（首个可见块的
 *   section_id），节流窗内重复调用被合并（只落地首调口径）。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PagePayload } from "../docir-types";
import { usePaneSync } from "../usePaneSync";

const setFocusBboxMock = vi.fn();

class FakeIntersectionObserver {
  static instances: FakeIntersectionObserver[] = [];
  observed: Element[] = [];
  disconnected = false;
  constructor(public cb: IntersectionObserverCallback, public opts?: IntersectionObserverInit) {
    FakeIntersectionObserver.instances.push(this);
  }
  observe(el: Element) { this.observed.push(el); }
  unobserve(_el: Element) {}
  takeRecords() { return []; }
  disconnect() { this.disconnected = true; }
  fire(entries: IntersectionObserverEntry[]) { this.cb(entries, this as unknown as IntersectionObserver); }
}

const pageDataOf = (defs: { id: string; section_id?: string; bbox?: number[] }[]): PagePayload => ({
  blocks: defs.map((d) => ({
    id: d.id, type: "paragraph", text: d.id, page: 0,
    bbox: d.bbox ?? [], section_path: "", section_id: d.section_id,
  })),
  tables: [], figures: [],
});

const makeEl = (tag = "div"): HTMLElement => document.createElement(tag);

const withBid = (parent: HTMLElement, bid: string): HTMLElement => {
  const el = makeEl("span");
  el.dataset.bid = bid;
  parent.appendChild(el);
  return el;
};

/** jsdom 无布局：scrollTop/offsetTop 用自有可写属性桩入；getBoundingClientRect 按 stub 返回。 */
const setGeom = (
  el: HTMLElement,
  props: { scrollTop?: number; offsetTop?: number; top?: number; bottom?: number },
) => {
  if (props.scrollTop !== undefined) {
    Object.defineProperty(el, "scrollTop", { value: props.scrollTop, writable: true, configurable: true });
  }
  if (props.offsetTop !== undefined) {
    Object.defineProperty(el, "offsetTop", { value: props.offsetTop, configurable: true });
  }
  if (props.top !== undefined || props.bottom !== undefined) {
    Object.defineProperty(el, "getBoundingClientRect", {
      configurable: true,
      value: () => ({ top: props.top ?? 0, bottom: props.bottom ?? 0 }) as DOMRect,
    });
  }
  return el;
};

const dom: Record<"orig" | "zh" | "pdfBi" | "text", HTMLElement> = {
  orig: makeEl(), zh: makeEl(), pdfBi: makeEl(), text: makeEl(),
};

let rafQueue: FrameRequestCallback[] = [];
const flushRaf = () => act(() => {
  const q = rafQueue;
  rafQueue = [];
  q.forEach((cb) => cb(16));
});

interface SyncProps { view: string; page: number; pageData: PagePayload | null }

const renderSync = (initial: SyncProps) => {
  const utils = renderHook((p: SyncProps) => {
    const r = usePaneSync(p.view, p.page, p.pageData, setFocusBboxMock);
    // 页面 JSX 在 commit 时挂 pane ref——测试在渲染期直挂，保证挂载 effect 可见
    r.origPaneRef.current = dom.orig as HTMLDivElement;
    r.zhPaneRef.current = dom.zh as HTMLDivElement;
    r.pdfBiPaneRef.current = dom.pdfBi as HTMLDivElement;
    r.textPaneRef.current = dom.text as HTMLDivElement;
    return r;
  }, { initialProps: initial });
  const rerenderWith = (over: Partial<SyncProps>) => utils.rerender({ ...initial, ...over });
  return { ...utils, rerenderWith };
};

const entry = (isIntersecting: boolean, target: Element): IntersectionObserverEntry =>
  ({ isIntersecting, target }) as IntersectionObserverEntry;

describe("usePaneSync 双栏联动", () => {
  beforeEach(() => {
    setFocusBboxMock.mockReset();
    FakeIntersectionObserver.instances = [];
    rafQueue = [];
    dom.orig = makeEl();
    dom.zh = makeEl();
    dom.pdfBi = makeEl();
    dom.text = makeEl();
    vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver as unknown as typeof IntersectionObserver);
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      rafQueue.push(cb);
      return rafQueue.length;
    });
    // 只假 setTimeout/clearTimeout（markSync 120ms / trackSection 150ms）——
    // rAF 保留上面手控桩（useFakeTimers 默认会连 rAF 一起假掉并覆盖该桩）
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("bilingual：挂载建两个 observer（root=原文/译文，rootMargin ±45%）并 observe 两侧块", () => {
    withBid(dom.orig, "b1");
    withBid(dom.orig, "b2");
    withBid(dom.zh, "b1");
    withBid(dom.zh, "b2");
    renderSync({ view: "bilingual", page: 1, pageData: null });
    expect(FakeIntersectionObserver.instances).toHaveLength(2);
    const [o1, o2] = FakeIntersectionObserver.instances;
    expect(o1.opts?.root).toBe(dom.orig);
    expect(o2.opts?.root).toBe(dom.zh);
    expect(o1.opts?.rootMargin).toBe("-45% 0px -45% 0px");
    expect(o1.opts?.threshold).toBe(0);
    expect(o1.observed).toHaveLength(2);   // 原文侧两个块均被 observe
    expect(o2.observed).toHaveLength(2);
  });

  it("bilingual：跨中线块 → 对侧同 bid 块按顶偏保持映射滚动（rAF 后落值）", () => {
    setGeom(dom.orig, { scrollTop: 100 });
    const src = withBid(dom.orig, "b1");
    setGeom(src, { offsetTop: 160 });
    setGeom(dom.zh, { scrollTop: 0 });
    const dst = withBid(dom.zh, "b1");
    setGeom(dst, { offsetTop: 200 });
    renderSync({ view: "bilingual", page: 1, pageData: null });
    const o1 = FakeIntersectionObserver.instances[0];
    act(() => { o1.fire([entry(true, src)]); });
    flushRaf();
    expect(dom.zh.scrollTop).toBe(140);   // 200 - (160 - 100)
  });

  it("同步进行中（markSync 120ms 窗口）忽略新触发；120ms 后恢复联动", () => {
    setGeom(dom.orig, { scrollTop: 100 });
    const src = withBid(dom.orig, "b1");
    setGeom(src, { offsetTop: 160 });
    setGeom(dom.zh, { scrollTop: 0 });
    const dst = withBid(dom.zh, "b1");
    setGeom(dst, { offsetTop: 200 });
    renderSync({ view: "bilingual", page: 1, pageData: null });
    const o1 = FakeIntersectionObserver.instances[0];
    act(() => { o1.fire([entry(true, src)]); });          // 触发同步
    act(() => { o1.fire([entry(true, src)]); });          // 同步窗内 → 被忽略
    expect(rafQueue).toHaveLength(1);                     // 只有首次触发排了 rAF
    flushRaf();
    expect(dom.zh.scrollTop).toBe(140);
    act(() => { vi.advanceTimersByTime(120); });          // syncingRef 复位
    setGeom(dom.orig, { scrollTop: 300 });
    act(() => { o1.fire([entry(true, src)]); });
    flushRaf();
    expect(dom.zh.scrollTop).toBe(340);                   // 200 - (160 - 300)
  });

  it("非 intersecting 与无 bid 的条目被忽略；多个有效命中只取第一个", () => {
    setGeom(dom.orig, { scrollTop: 0 });
    const src1 = withBid(dom.orig, "b1");
    setGeom(src1, { offsetTop: 0 });
    const src2 = withBid(dom.orig, "b2");
    setGeom(src2, { offsetTop: 500 });
    const noBid = makeEl("span");
    dom.orig.appendChild(noBid);
    setGeom(dom.zh, { scrollTop: 0 });
    const dst1 = withBid(dom.zh, "b1");
    setGeom(dst1, { offsetTop: 300 });
    const dst2 = withBid(dom.zh, "b2");
    setGeom(dst2, { offsetTop: 700 });
    renderSync({ view: "bilingual", page: 1, pageData: null });
    const o1 = FakeIntersectionObserver.instances[0];
    act(() => { o1.fire([entry(false, src1), entry(true, noBid), entry(true, src2), entry(true, src1)]); });
    flushRaf();
    expect(dom.zh.scrollTop).toBe(200);   // 命中 src2（700-500），src1 的映射（300-0）未生效
  });

  it("卸载断开两个 observer", () => {
    withBid(dom.orig, "b1");
    withBid(dom.zh, "b1");
    const { unmount } = renderSync({ view: "bilingual", page: 1, pageData: null });
    expect(FakeIntersectionObserver.instances).toHaveLength(2);
    unmount();
    for (const io of FakeIntersectionObserver.instances) expect(io.disconnected).toBe(true);
  });

  it("text 视图不建 IntersectionObserver", () => {
    renderSync({ view: "text", page: 1, pageData: null });
    expect(FakeIntersectionObserver.instances).toHaveLength(0);
  });

  it("pdf-bilingual：跨中线块驱动 bbox 跟随；无 bbox 块跳过且不落到后续命中；单 observer", () => {
    const pd = pageDataOf([
      { id: "b1", bbox: [1, 2, 3, 4] },
      { id: "b2", bbox: [9, 9, 9] },      // 非 4 元素 → 无效
    ]);
    const b1el = withBid(dom.pdfBi, "b1");
    const b2el = withBid(dom.pdfBi, "b2");
    renderSync({ view: "pdf-bilingual", page: 1, pageData: pd });
    expect(FakeIntersectionObserver.instances).toHaveLength(1);
    const io = FakeIntersectionObserver.instances[0];
    expect(io.opts?.root).toBe(dom.pdfBi);
    act(() => { io.fire([entry(false, b1el), entry(true, b2el), entry(true, b1el)]); });
    expect(setFocusBboxMock).not.toHaveBeenCalled();   // b2 无效 bbox → 不设框且 break
    act(() => { io.fire([entry(true, b1el)]); });
    expect(setFocusBboxMock).toHaveBeenCalledWith([1, 2, 3, 4]);
  });

  it("trackSection：150ms 节流推导当前章节；节流窗内重复调用被合并（只落地首调口径）", () => {
    setGeom(dom.text, { top: 0 });
    const el1 = withBid(dom.text, "b1");
    const el2 = withBid(dom.text, "b2");
    setGeom(el1, { bottom: 100 });
    setGeom(el2, { bottom: 500 });
    const pd1 = pageDataOf([{ id: "b1", section_id: "s1" }, { id: "b2" }]);
    const pd2 = pageDataOf([{ id: "b1", section_id: "s2" }, { id: "b2" }]);
    const { result, rerenderWith } = renderSync({ view: "text", page: 1, pageData: pd1 });
    expect(result.current.activeSectionId).toBeNull();
    act(() => { result.current.trackSection(); });                 // T1（闭包=pd1 → s1）
    rerenderWith({ pageData: pd2 });
    act(() => { result.current.trackSection(); });                 // 节流窗内 → 被忽略（否则终值=s2）
    act(() => { vi.advanceTimersByTime(150); });
    expect(result.current.activeSectionId).toBe("s1");
    act(() => { vi.advanceTimersByTime(150); });                   // 无新计时器
    expect(result.current.activeSectionId).toBe("s1");
    act(() => { result.current.trackSection(); });                 // 计时器已清 → 重新计算（闭包=pd2 → s2）
    act(() => { vi.advanceTimersByTime(150); });
    expect(result.current.activeSectionId).toBe("s2");
  });

  it("bilingual 缺对侧 ref：只建单侧 observer（root=null 不 observe）；双侧都缺则不建 observer，卸载不抛", () => {
    const partial = renderHook(() => {
      const r = usePaneSync("bilingual", 1, null, setFocusBboxMock);
      r.origPaneRef.current = dom.orig as HTMLDivElement;
      // zhPaneRef 保持 null
      return r;
    });
    // makeObserver(orig, null) → null；makeObserver(null, orig) 建实例但 bind(null) 跳过 observe
    expect(FakeIntersectionObserver.instances).toHaveLength(1);
    expect(FakeIntersectionObserver.instances[0].opts?.root).toBeNull();
    expect(FakeIntersectionObserver.instances[0].observed).toHaveLength(0);
    partial.unmount();
    expect(FakeIntersectionObserver.instances[0].disconnected).toBe(true);

    FakeIntersectionObserver.instances = [];
    const none = renderHook(() => {
      const r = usePaneSync("bilingual", 1, null, setFocusBboxMock);
      // 两侧 ref 都是 null
      return r;
    });
    expect(FakeIntersectionObserver.instances).toHaveLength(0);
    expect(() => none.unmount()).not.toThrow();   // o1/o2 都为 null 的清理路径
  });

  it("bilingual：对侧找不到同 bid 块 → rAF 回调早退（不写 scrollTop、不抛）", () => {
    setGeom(dom.orig, { scrollTop: 10 });
    const src = withBid(dom.orig, "only-left");
    setGeom(src, { offsetTop: 50 });
    setGeom(dom.zh, { scrollTop: 0 });
    renderSync({ view: "bilingual", page: 1, pageData: null });
    const o1 = FakeIntersectionObserver.instances[0];
    act(() => { o1.fire([entry(true, src)]); });
    flushRaf();
    expect(dom.zh.scrollTop).toBe(0);      // dst=null → return，不崩不改滚动
  });

  it("trackSection：bilingual 视图取原文 pane；低于阈值的块跳过；首个可见块决定章节", () => {
    setGeom(dom.orig, { top: 0 });
    const el1 = withBid(dom.orig, "b1");
    const el2 = withBid(dom.orig, "b2");
    setGeom(el1, { bottom: 40 });          // 恰好 40 → 不满足 > paneTop+40
    setGeom(el2, { bottom: 100 });
    const pd = pageDataOf([{ id: "b1", section_id: "s1" }, { id: "b2", section_id: "s2" }]);
    const { result } = renderSync({ view: "bilingual", page: 1, pageData: pd });
    act(() => { result.current.trackSection(); });
    act(() => { vi.advanceTimersByTime(150); });
    expect(result.current.activeSectionId).toBe("s2");   // b1 被阈值跳过，b2 命中
  });

  it("trackSection：首块可见但无 section_id → break 不落到后续块；pane 缺失早退", () => {
    setGeom(dom.text, { top: 0 });
    const el1 = withBid(dom.text, "b1");
    const el2 = withBid(dom.text, "b2");
    setGeom(el1, { bottom: 100 });
    setGeom(el2, { bottom: 200 });
    const pd = pageDataOf([{ id: "b1" }, { id: "b2", section_id: "s2" }]);
    const { result } = renderSync({ view: "text", page: 1, pageData: pd });
    act(() => { result.current.trackSection(); });
    act(() => { vi.advanceTimersByTime(150); });
    expect(result.current.activeSectionId).toBeNull();    // b1 无 section_id → break，不再看 b2

    // pane 缺失：150ms 回调内早退（不抛）
    result.current.textPaneRef.current = null;
    act(() => { result.current.trackSection(); });
    expect(() => act(() => { vi.advanceTimersByTime(150); })).not.toThrow();
    expect(result.current.activeSectionId).toBeNull();
  });

  it("pdf-bilingual：pdfBiPaneRef 缺失不建 observer；pageData 为空或 bid 未命中时不设框", () => {
    const noPane = renderHook(() => {
      const r = usePaneSync("pdf-bilingual", 1, null, setFocusBboxMock);
      r.origPaneRef.current = dom.orig as HTMLDivElement;
      // pdfBiPaneRef 保持 null
      return r;
    });
    expect(FakeIntersectionObserver.instances).toHaveLength(0);
    noPane.unmount();

    // pageData=null：命中块也拿不到 bbox → 不设框（(pageData?.blocks ?? []) 右分支）
    withBid(dom.pdfBi, "b1");
    const empty = renderSync({ view: "pdf-bilingual", page: 1, pageData: null });
    expect(FakeIntersectionObserver.instances).toHaveLength(1);
    const io = FakeIntersectionObserver.instances[0];
    act(() => { io.fire([entry(true, dom.pdfBi.querySelector('[data-bid="b1"]')!)]); });
    expect(setFocusBboxMock).not.toHaveBeenCalled();
    empty.unmount();

    // pageData 有数据但 bid 未命中 → 不设框；随后合法命中仍可设框
    FakeIntersectionObserver.instances = [];
    const pd = pageDataOf([{ id: "b1", bbox: [1, 2, 3, 4] }]);
    const b1el = withBid(dom.pdfBi, "b1");
    const unknown = withBid(dom.pdfBi, "zzz");
    renderSync({ view: "pdf-bilingual", page: 1, pageData: pd });
    const io2 = FakeIntersectionObserver.instances[0];
    act(() => { io2.fire([entry(true, unknown)]); });
    expect(setFocusBboxMock).not.toHaveBeenCalled();
    act(() => { io2.fire([entry(true, b1el)]); });
    expect(setFocusBboxMock).toHaveBeenCalledWith([1, 2, 3, 4]);
  });
});
