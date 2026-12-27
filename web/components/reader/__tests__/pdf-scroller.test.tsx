/**
 * components/reader/PdfScroller.tsx：PDF 连续滚动容器（PdfAnchored / useFitWidth 打桩；rAF / IO / 几何打桩）。
 * 覆盖：页占位高度与渲染窗口（当前页 ±1 挂 PdfAnchored，其余占位）；className/style/width 覆盖；
 * 当前页才传 blocks/bbox；批注按页过滤；事件透传；首屏 rAF 定位与 suppress 屏蔽；
 * scroll rAF 节流 + IntersectionObserver 中线判定回传页码与去重；受控 page 外部变化才滚动；
 * 自适应宽度变化重对齐（2 帧屏蔽）；imperative scrollToPage 夹取/bbox/smooth 与 getElement；
 * onSize 比例锁（首次有效、后续忽略、非法比例锁定、0 尺寸不锁）与占位高度更新；卸载清理 rAF/observer。
 */
import { act, render } from "@testing-library/react";
import { createRef } from "react";
import { beforeAll, beforeEach, describe, expect, test, vi } from "vitest";

import PdfScroller, { type PdfScrollerHandle } from "../PdfScroller";
import type { Annotation } from "@/lib/annotations";

const mocks = vi.hoisted(() => ({
  fit: vi.fn(() => 600 as number | null),
  anchored: new Map<number, Record<string, unknown>>(),
}));

vi.mock("@/features/reader/useFitWidth", () => ({ useFitWidth: mocks.fit }));

vi.mock("@/components/PdfAnchored", async () => {
  const React = await import("react");
  return {
    default: (props: Record<string, unknown>) => {
      const pg = props.page as number;
      mocks.anchored.set(pg, props);
      return React.createElement("div", { "data-testid": `anchored-${pg}` });
    },
  };
});

const rAF = { seq: 0, cbs: new Map<number, FrameRequestCallback>() };
const scrollToSpy = vi.fn();
const cancelSpy = vi.fn((id: number) => { rAF.cbs.delete(id); });
const ioInstances: Array<{ cb: () => void; observed: Element[]; disconnected: boolean; opts: unknown }> = [];

function flushRAF() {
  const cbs = [...rAF.cbs.values()];
  rAF.cbs.clear();
  for (const cb of cbs) cb(0);
}

beforeAll(() => {
  window.requestAnimationFrame = vi.fn((cb: FrameRequestCallback) => {
    const id = ++rAF.seq;
    rAF.cbs.set(id, cb);
    return id;
  }) as unknown as typeof window.requestAnimationFrame;
  window.cancelAnimationFrame = cancelSpy as unknown as typeof window.cancelAnimationFrame;
  Element.prototype.scrollTo = scrollToSpy as unknown as typeof Element.prototype.scrollTo;
  Object.defineProperty(HTMLElement.prototype, "offsetTop", {
    configurable: true,
    get(this: HTMLElement) {
      const pg = this.dataset?.pdfPage;
      return pg ? (Number(pg) - 1) * 1000 : 0;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement) { return this.dataset?.pdfPage ? 1000 : 0; },
  });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get(this: HTMLElement) { return this.classList?.contains("rd-pdf-scroller") ? 800 : 0; },
  });
  globalThis.IntersectionObserver = class {
    cb: () => void;
    observed: Element[] = [];
    disconnected = false;
    opts: unknown;
    constructor(cb: () => void, opts?: unknown) {
      this.cb = cb;
      this.opts = opts;
      ioInstances.push(this as unknown as typeof ioInstances[number]);
    }
    observe(el: Element) { this.observed.push(el); }
    unobserve() { /* noop */ }
    disconnect() { this.disconnected = true; }
  } as unknown as typeof IntersectionObserver;
});

beforeEach(() => {
  rAF.cbs.clear();
  rAF.seq = 0;
  scrollToSpy.mockClear();
  cancelSpy.mockClear();
  ioInstances.length = 0;
  mocks.fit.mockReset().mockReturnValue(600);
  mocks.anchored.clear();
});
// 让 tsc 不报 vi.fn 初始化类型
void mocks.fit;

const annoOf = (over: Partial<Annotation> = {}): Annotation => ({
  id: "a1", block_id: "b1", page: 1, quote: "q", note: "", bbox: [0, 0, 1, 1], created_at: 0, ...over,
});

const baseProps = () => ({
  paperId: "p1", page: 2, totalPages: 4, onPageChange: vi.fn(),
  annotations: [annoOf({ id: "a1", page: 2 }), annoOf({ id: "a2", page: 1 })],
  bbox: [0.1, 0.2, 0.9, 0.8], bboxPage: 2,
  blocks: [{ id: "b1", bbox: [0, 0, 1, 1] }],
  onBlockClick: vi.fn(), onMouseUp: vi.fn(),
  className: "extra", style: { maxHeight: 999 },
});

const rectOf = (top: number, height: number) => ({
  top, bottom: top + height, height, left: 0, right: 0, width: 0, x: 0, y: top,
  toJSON: () => ({}),
}) as DOMRect;

describe("渲染窗口与占位", () => {
  test("totalPages 页数占位：首页 ±1 挂 PdfAnchored、其余占位；占位高 = 宽度×宽高比；仅当前页传 blocks/bbox；事件透传", () => {
    const props = baseProps();
    const { container } = render(<PdfScroller {...props} />);
    const root = container.querySelector(".rd-pdf-scroller")!;
    expect(root.getAttribute("data-testid")).toBe("pdf-scroller");
    expect(root.className).toBe("rd-pdf-scroller extra");
    expect(root.getAttribute("style")).toContain("max-height: 999px");
    expect(mocks.fit).toHaveBeenCalledWith(expect.objectContaining({ current: root }), true, true);

    const pageDivs = [...container.querySelectorAll(".rd-pdf-page")] as HTMLElement[];
    expect(pageDivs.map((d) => d.getAttribute("data-pdf-page"))).toEqual(["1", "2", "3", "4"]);
    // 默认宽 600 × DEFAULT_ASPECT 1.414 = 848
    expect(pageDivs[0].style.minHeight).toBe("848px");
    expect(container.querySelector("[data-testid='anchored-1']")).toBeTruthy();
    expect(container.querySelector("[data-testid='anchored-2']")).toBeTruthy();
    expect(container.querySelector("[data-testid='anchored-3']")).toBeTruthy();
    expect(container.querySelector("[data-testid='anchored-4']")).toBeNull();
    expect(pageDivs[3].querySelector(".rd-pdf-ph")!.textContent).toContain("第 4 页");
    expect(pageDivs[3].querySelector(".rd-pdf-ph")!.getAttribute("aria-hidden")).toBe("true");
    expect(pageDivs[3].querySelector(".rd-pdf-ph")!.getAttribute("style")).toContain("height: 848px");

    const a2 = mocks.anchored.get(2)!;
    expect(a2).toMatchObject({
      paperId: "p1", page: 2, width: 600, bbox: [0.1, 0.2, 0.9, 0.8],
      blocks: [{ id: "b1", bbox: [0, 0, 1, 1] }],
    });
    expect((a2.highlights as Annotation[]).map((a) => a.id)).toEqual(["a1"]);
    const a1 = mocks.anchored.get(1)!;
    expect(a1.bbox).toBeUndefined();          // 非 bboxPage
    expect(a1.blocks).toBeUndefined();        // 非当前页
    expect((a1.highlights as Annotation[]).map((a) => a.id)).toEqual(["a2"]);
    const a3 = mocks.anchored.get(3)!;
    expect(a3.bbox).toBeUndefined();
    expect(a3.blocks).toBeUndefined();
    // 事件透传
    (a2.onBlockClick as (id: string) => void)("b1");
    expect(props.onBlockClick).toHaveBeenCalledWith("b1");
    (a2.onMouseUp as () => void)();
    expect(props.onMouseUp).toHaveBeenCalledTimes(1);
  });

  test("width 显式传入时不用自适应结果（useFitWidth 第二参 false）；totalPages 非法时保底 1 页；bPage 匹配才传 bbox", () => {
    const { container } = render(
      <PdfScroller paperId="p1" page={1} totalPages={0} onPageChange={vi.fn()} width={700}
        bbox={[0, 0, 1, 1]} bboxPage={2} />,
    );
    expect(mocks.fit).toHaveBeenLastCalledWith(expect.objectContaining({ current: expect.anything() }), false, true);
    const pages = [...container.querySelectorAll<HTMLElement>(".rd-pdf-page")];
    expect(pages.length).toBe(1);
    expect(pages[0].style.minHeight).toBe("990px");   // 700 * 1.414 = 989.8 → 990
    expect(mocks.anchored.get(1)!.width).toBe(700);
    expect(mocks.anchored.get(1)!.bbox).toBeUndefined();   // bboxPage=2 ≠ 1
  });
});

describe("滚动判定与回传", () => {
  test("首屏 rAF 定位：两帧后解除屏蔽；第一帧滚动到初始页，第二帧按中线页回传（与当前不同才回传）", () => {
    const onPageChange = vi.fn();
    render(<PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={onPageChange} />);
    expect(rAF.cbs.size).toBe(1);
    act(() => { flushRAF(); });
    // scrollToPage(2)：pageTop 1000 - 8
    expect(scrollToSpy).toHaveBeenCalledWith({ top: 992, behavior: "auto" });
    expect(rAF.cbs.size).toBe(1);   // 第二帧
    // 第二帧前即使触发 scroll 也被 suppress 屏蔽
    act(() => { flushRAF(); });
    expect(onPageChange).not.toHaveBeenCalled();
  });

  test("scroll 事件 rAF 节流：多次 scroll 合并一次；中线页变化才回传 onPageChange 且去重", () => {
    const onPageChange = vi.fn();
    const { container } = render(
      <PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={onPageChange} />,
    );
    const root = container.querySelector(".rd-pdf-scroller") as HTMLElement;
    const p3 = container.querySelector("[data-pdf-page='3']") as HTMLElement;
    const p1 = container.querySelector("[data-pdf-page='1']") as HTMLElement;
    act(() => { flushRAF(); });
    act(() => { flushRAF(); });   // 在布局桩就位前解除 suppress（无矩形 → 不回传）
    onPageChange.mockClear();
    root.getBoundingClientRect = () => rectOf(0, 800);   // 中线 400
    p3.getBoundingClientRect = () => rectOf(300, 1000);   // 中线落在 p3
    p1.getBoundingClientRect = () => rectOf(-1500, 1000);

    root.dispatchEvent(new Event("scroll"));
    root.dispatchEvent(new Event("scroll"));
    root.dispatchEvent(new Event("scroll"));
    expect(rAF.cbs.size).toBe(1);   // 节流合并
    act(() => { flushRAF(); });
    expect(onPageChange).toHaveBeenCalledWith(3);

    // 再次 scroll 仍在中线 p3（== reported）→ 不重复回传
    root.dispatchEvent(new Event("scroll"));
    act(() => { flushRAF(); });
    expect(onPageChange).toHaveBeenCalledTimes(1);

    // 中线回到 p1 → 回传 1
    p1.getBoundingClientRect = () => rectOf(-200, 800);
    p3.getBoundingClientRect = () => rectOf(1500, 1000);
    root.dispatchEvent(new Event("scroll"));
    act(() => { flushRAF(); });
    expect(onPageChange).toHaveBeenLastCalledWith(1);
    expect(onPageChange).toHaveBeenCalledTimes(2);
  });

  test("IntersectionObserver：以容器为 root、中线带 rootMargin 观察已渲染页；回调触发同一位置判定；卸载断开", () => {
    const onPageChange = vi.fn();
    const { container, unmount } = render(
      <PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={onPageChange} />,
    );
    expect(ioInstances.length).toBe(1);
    const io = ioInstances[0];
    expect(io.opts).toMatchObject({ rootMargin: "-50% 0px -50% 0px", threshold: 0 });
    expect(io.observed.length).toBe(4);   // 观察全部页占位（含未渲染页，进入中线即可触发）
    act(() => { flushRAF(); });
    act(() => { flushRAF(); });
    onPageChange.mockClear();
    const root = container.querySelector(".rd-pdf-scroller") as HTMLElement;
    root.getBoundingClientRect = () => rectOf(0, 800);
    const p3 = container.querySelector("[data-pdf-page='3']") as HTMLElement;
    p3.getBoundingClientRect = () => rectOf(300, 1000);
    act(() => { io.cb(); });
    expect(onPageChange).toHaveBeenCalledWith(3);   // 中线落在第 3 页（≠ 初始页 2）才回传
    unmount();
    expect(io.disconnected).toBe(true);
  });

  test("IntersectionObserver 不可用时仍可工作（无 IO 环境）", () => {
    const saved = globalThis.IntersectionObserver;
    // @ts-expect-error 模拟浏览器不支持 IO
    delete globalThis.IntersectionObserver;
    try {
      const { container } = render(
        <PdfScroller paperId="p1" page={1} totalPages={2} onPageChange={vi.fn()} />,
      );
      expect(container.querySelectorAll(".rd-pdf-page").length).toBe(2);
      expect(ioInstances.length).toBe(0);
    } finally {
      globalThis.IntersectionObserver = saved;
    }
  });
});

describe("受控页码与命令式接口", () => {
  test("受控 page 外部变化才滚动：prevPage 变化且与被报页码不同 → scrollToPage；等于已报页码不重复滚", () => {
    const { container, rerender } = render(
      <PdfScroller paperId="p1" page={1} totalPages={4} onPageChange={vi.fn()} />,
    );
    act(() => { flushRAF(); });
    act(() => { flushRAF(); });
    scrollToSpy.mockClear();

    rerender(<PdfScroller paperId="p1" page={3} totalPages={4} onPageChange={vi.fn()} />);
    expect(scrollToSpy).toHaveBeenCalledWith({ top: 1992, behavior: "auto" });
    scrollToSpy.mockClear();

    rerender(<PdfScroller paperId="p1" page={3} totalPages={4} onPageChange={vi.fn()} />);
    expect(scrollToSpy).not.toHaveBeenCalled();

    // 用户滚动先把 reported 报成 4，再外部把 page 设为 4 → 不重复滚
    const root = container.querySelector(".rd-pdf-scroller") as HTMLElement;
    root.getBoundingClientRect = () => rectOf(0, 800);
    const p4 = container.querySelector("[data-pdf-page='4']") as HTMLElement;
    p4.getBoundingClientRect = () => rectOf(300, 1000);
    root.dispatchEvent(new Event("scroll"));
    act(() => { flushRAF(); });
    scrollToSpy.mockClear();
    rerender(<PdfScroller paperId="p1" page={4} totalPages={4} onPageChange={vi.fn()} />);
    expect(scrollToSpy).not.toHaveBeenCalled();
  });

  test("ref.scrollToPage：夹取 [1,total]、bbox 定位、smooth 行为、getElement 返回根元素", () => {
    const ref = createRef<PdfScrollerHandle>();
    render(<PdfScroller ref={ref} paperId="p1" page={1} totalPages={4} onPageChange={vi.fn()} />);
    act(() => { flushRAF(); });
    act(() => { flushRAF(); });
    scrollToSpy.mockClear();
    const root = document.querySelector(".rd-pdf-scroller");

    expect(ref.current!.getElement()).toBe(root);
    ref.current!.scrollToPage(3);
    expect(scrollToSpy).toHaveBeenLastCalledWith({ top: 1992, behavior: "auto" });
    ref.current!.scrollToPage(2, { bbox: [0, 0.25, 1, 1], smooth: true });
    // pageTop 1000 + 0.25*1000 - 800/2 = 850
    expect(scrollToSpy).toHaveBeenLastCalledWith({ top: 850, behavior: "smooth" });
    ref.current!.scrollToPage(0);
    expect(scrollToSpy).toHaveBeenLastCalledWith({ top: 0, behavior: "auto" });
    ref.current!.scrollToPage(99, { bbox: null });
    expect(scrollToSpy).toHaveBeenLastCalledWith({ top: 2992, behavior: "auto" });
  });

  test("自适应宽度变化：重对齐当前页并在 2 帧内屏蔽误报，占位高度按新宽度重算", () => {
    const onPageChange = vi.fn();
    const { container, rerender } = render(
      <PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={onPageChange} />,
    );
    act(() => { flushRAF(); });
    act(() => { flushRAF(); });
    onPageChange.mockClear();
    scrollToSpy.mockClear();

    mocks.fit.mockReturnValue(500);
    rerender(<PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={onPageChange} />);
    // 新占位高度 500 * 1.414 = 707
    expect((container.querySelector("[data-pdf-page='1']") as HTMLElement).style.minHeight).toBe("707px");
    expect(scrollToSpy).toHaveBeenCalledWith({ top: 992, behavior: "auto" });
    expect(rAF.cbs.size).toBe(1);
    act(() => { flushRAF(); });   // 第一帧内先滚一次再排第二帧
    expect(scrollToSpy.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(rAF.cbs.size).toBe(1);
    act(() => { flushRAF(); });   // 第二帧解除屏蔽
    expect(onPageChange).not.toHaveBeenCalled();   // 期间无中线误报
  });
});

describe("onSize 宽高比锁定", () => {
  test("首次有效 onSize 更新宽高比与占位高度并重排；随后 onSize 忽略；非法比例锁定后不再接受", () => {
    const onPageChange = vi.fn();
    const { container } = render(
      <PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={onPageChange} />,
    );
    act(() => { flushRAF(); });
    act(() => { flushRAF(); });
    const a2 = mocks.anchored.get(2)!;
    const onSize = a2.onSize as (w: number, h: number) => void;

    // 0 尺寸：忽略且不锁定（后续有效值仍生效）
    onSize(0, 0);
    expect((container.querySelector("[data-pdf-page='1']") as HTMLElement).style.minHeight).toBe("848px");

    act(() => { onSize(600, 900); });   // ratio=1.5 → 占位 900
    expect((container.querySelector("[data-pdf-page='1']") as HTMLElement).style.minHeight).toBe("900px");
    // 已锁定：再调不同比例无效
    onSize(600, 1200);
    expect((container.querySelector("[data-pdf-page='1']") as HTMLElement).style.minHeight).toBe("900px");
  });

  test("非法比例（<0.3 或 >4）不更新但会锁定", () => {
    const { container, rerender } = render(
      <PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={vi.fn()} />,
    );
    act(() => { flushRAF(); });
    act(() => { flushRAF(); });
    const onSize = mocks.anchored.get(2)!.onSize as (w: number, h: number) => void;
    onSize(600, 5000);   // ratio 8.3 非法 → 忽略并锁定
    expect((container.querySelector("[data-pdf-page='1']") as HTMLElement).style.minHeight).toBe("848px");
    onSize(600, 900);    // 已锁定 → 仍忽略
    rerender(<PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={vi.fn()} />);
    expect((container.querySelector("[data-pdf-page='1']") as HTMLElement).style.minHeight).toBe("848px");
  });

  test("首次比例到达后按「当前中线页」对齐（不改变页码、抑制窗口内不误报）", () => {
    const onPageChange = vi.fn();
    const { container } = render(
      <PdfScroller paperId="p1" page={2} totalPages={4} onPageChange={onPageChange} />,
    );
    act(() => { flushRAF(); });
    act(() => { flushRAF(); });
    const onSize = mocks.anchored.get(2)!.onSize as (w: number, h: number) => void;
    scrollToSpy.mockClear();
    act(() => { onSize(600, 1200); });   // ratio 2 → 占位 1200；aspectTarget = currentMidlinePage() ?? reported
    expect((container.querySelector("[data-pdf-page='1']") as HTMLElement).style.minHeight).toBe("1200px");
    expect(scrollToSpy).toHaveBeenCalled();
  });
});

test("卸载：移除滚动监听、断开观察、取消在飞 rAF", () => {
  const { container, unmount } = render(
    <PdfScroller paperId="p1" page={1} totalPages={3} onPageChange={vi.fn()} />,
  );
  const root = container.querySelector(".rd-pdf-scroller") as HTMLElement;
  const io = ioInstances[0];
  unmount();
  expect(io.disconnected).toBe(true);
  expect(cancelSpy).toHaveBeenCalled();
  // 卸载后滚动不再触发 rAF 回传
  const calls = scrollToSpy.mock.calls.length;
  root.dispatchEvent(new Event("scroll"));
  act(() => { flushRAF(); });
  expect(scrollToSpy.mock.calls.length).toBe(calls);
});
