/**
 * components/reader/Panes.tsx：ReaderPanes 布局与 pdf-bilingual 视图。
 * 覆盖：PDF 宽度占比默认 60%、点击 50/70 切换 + localStorage 持久化、预置值恢复与非法值回落、
 * localStorage 抛异常不崩；分组 role/aria；双语块渲染（译文含公式 / 公式块有 latex 与无 latex /
 * 未译块原文 dim / 格式回退 / 保真待核对徽标 / flash）；块点击与键盘锚定 bbox + flash；
 * 上一页/下一页边界；PdfScroller 块热点反向联动；pdf / compare / text 三个视图分支。
 */
import { fireEvent, render } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";

import ReaderPanes, { type ReaderPanesProps } from "../Panes";
import type { Annotation } from "@/lib/annotations";
import type { DisplayBlock } from "@/features/reader/docir-types";
import type { TranslationEntry } from "@/lib/api";

const mocks = vi.hoisted(() => ({
  scroller: null as Record<string, unknown> | null,
  anchored: null as Record<string, unknown> | null,
}));

vi.mock("@/components/reader/PdfScroller", async () => {
  const React = await import("react");
  return {
    default: React.forwardRef(function MockPdfScroller(
      props: Record<string, unknown>, ref: React.ForwardedRef<unknown>,
    ) {
      mocks.scroller = props;
      React.useImperativeHandle(ref, () => ({ scrollToPage: () => {}, getElement: () => null }));
      return React.createElement("div", { "data-testid": "pdf-scroller" });
    }),
  };
});

vi.mock("@/components/PdfAnchored", async () => {
  const React = await import("react");
  return {
    default: (props: Record<string, unknown>) => {
      mocks.anchored = props;
      return React.createElement("div", { "data-testid": "pdf-anchored" });
    },
  };
});

beforeEach(() => {
  window.localStorage.clear();
  mocks.scroller = null;
  mocks.anchored = null;
});

const blockOf = (over: Partial<DisplayBlock> = {}): DisplayBlock => ({
  id: "b1", type: "text", text: "原文内容", page: 1, bbox: [0, 0, 1, 1], section_path: "", ...over,
});

const annoOf = (over: Partial<Annotation> = {}): Annotation => ({
  id: "a1", block_id: "b1", page: 1, quote: "引文", note: "", bbox: [0, 0, 1, 1], created_at: 0, ...over,
});

const propsOf = (over: Partial<ReaderPanesProps> = {}): ReaderPanesProps => ({
  id: "p1", view: "pdf-bilingual", page: 1, pageCount: 3, blocks: [blockOf()], immersive: false,
  annos: [], bbox: undefined, focusBbox: undefined, setFocusBbox: vi.fn(), onTextMouseUp: vi.fn(),
  textPaneRef: { current: null }, origPaneRef: { current: null }, zhPaneRef: { current: null },
  pdfBiPaneRef: { current: null }, pdfScrollerRef: { current: null },
  onPageChange: vi.fn(), onPageStep: vi.fn(), onScrollTrack: vi.fn(),
  flashBid: null, flash: vi.fn(), trans: {}, onBlockEnter: vi.fn(), onBlockLeave: vi.fn(),
  renderBlockBody: vi.fn((b: DisplayBlock) => (
    <span data-testid={`body-${b.id}`}>{b.text}</span>
  )),
  renderTextBlocks: vi.fn((cite: boolean) => (
    <div data-testid="text-blocks">{cite ? "cite" : "nocite"}</div>
  )),
  ...over,
});

const ratioButtons = (container: HTMLElement) =>
  [...container.querySelectorAll(".rd-ratio-btn")] as HTMLButtonElement[];

describe("pdf-bilingual 宽度占比", () => {
  test("默认 60%：容器类含 rd-pdf-ratio-60，三枚按钮 aria-pressed 为 false/true/false；分组带 role=group 与 aria-label", () => {
    const { container, getByRole } = render(<ReaderPanes {...propsOf()} />);
    const grid = container.querySelector(".rd-grid")!;
    expect(grid.classList.contains("rd-grid-pdf-bi")).toBe(true);
    expect(grid.classList.contains("rd-pdf-ratio-60")).toBe(true);
    const group = getByRole("group", { name: "PDF 宽度占比" });
    expect(group.classList.contains("rd-pdf-ratio")).toBe(true);
    const btns = ratioButtons(container);
    expect(btns.map((b) => b.textContent)).toEqual(["50%", "60%", "70%"]);
    expect(btns.map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "true", "false"]);
    expect(btns.map((b) => b.getAttribute("title"))).toEqual([
      "PDF 占 50% · 译文占 50%", "PDF 占 60% · 译文占 40%", "PDF 占 70% · 译文占 30%",
    ]);
    // 未设置 focusBbox 时左右栏标题用默认提示
    expect(container.querySelector(".rd-bi-pdf-head .rd-bi-head-text")!.textContent)
      .toBe("原版 PDF（p1） · 右栏滚动自动锚定");
    expect(container.textContent).toContain("译文（第 1 页 · 点击块锚定 PDF）");
  });

  test("点击 50% / 70%：类名切换、aria-pressed 跟随、localStorage 写入对应数字", () => {
    const { container } = render(<ReaderPanes {...propsOf()} />);
    const btns = ratioButtons(container);
    fireEvent.click(btns[0]);
    let grid = container.querySelector(".rd-grid")!;
    expect(grid.classList.contains("rd-pdf-ratio-50")).toBe(true);
    expect(grid.classList.contains("rd-pdf-ratio-60")).toBe(false);
    expect(ratioButtons(container).map((b) => b.getAttribute("aria-pressed")))
      .toEqual(["true", "false", "false"]);
    expect(window.localStorage.getItem("rd-pdf-bi-ratio")).toBe("50");

    fireEvent.click(ratioButtons(container)[2]);
    grid = container.querySelector(".rd-grid")!;
    expect(grid.classList.contains("rd-pdf-ratio-70")).toBe(true);
    expect(ratioButtons(container).map((b) => b.getAttribute("aria-pressed")))
      .toEqual(["false", "false", "true"]);
    expect(window.localStorage.getItem("rd-pdf-bi-ratio")).toBe("70");
  });

  test("预置 localStorage=50 时首屏即 50%；非法值（abc / 80 / 空串）回落 60%", () => {
    window.localStorage.setItem("rd-pdf-bi-ratio", "50");
    const { container, unmount } = render(<ReaderPanes {...propsOf()} />);
    expect(container.querySelector(".rd-grid")!.classList.contains("rd-pdf-ratio-50")).toBe(true);
    expect(ratioButtons(container).map((b) => b.getAttribute("aria-pressed")))
      .toEqual(["true", "false", "false"]);
    unmount();

    for (const bad of ["abc", "80", "", "0"]) {
      window.localStorage.setItem("rd-pdf-bi-ratio", bad);
      const v = render(<ReaderPanes {...propsOf()} />);
      expect(v.container.querySelector(".rd-grid")!.classList.contains("rd-pdf-ratio-60"))
        .toBe(true);
      v.unmount();
    }
  });

  test("localStorage 读 / 写都抛异常（隐私模式）：不崩，仍从 60% 开始且点击切换照常生效", () => {
    const getSpy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("SecurityError");
    });
    const setSpy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("SecurityError");
    });
    try {
      const { container } = render(<ReaderPanes {...propsOf()} />);
      expect(container.querySelector(".rd-grid")!.classList.contains("rd-pdf-ratio-60")).toBe(true);
      fireEvent.click(ratioButtons(container)[2]);
      expect(container.querySelector(".rd-grid")!.classList.contains("rd-pdf-ratio-70")).toBe(true);
      expect(ratioButtons(container)[2].getAttribute("aria-pressed")).toBe("true");
    } finally {
      getSpy.mockRestore();
      setSpy.mockRestore();
    }
  });
});

describe("pdf-bilingual 右栏译文块", () => {
  const transOf = (over: Partial<TranslationEntry> = {}): TranslationEntry => ({
    text: "译文内容", format_ok: true, ...over,
  });

  test("译文含行内公式经 InlineMathText；公式块按 latex 有无渲染 FormulaBlock 或提示；未译块显原文并 dim；保真/格式徽标", () => {
    const blocks: DisplayBlock[] = [
      blockOf({ id: "b1", text: "原文一" }),
      blockOf({ id: "b2", type: "formula", text: "", latex: "E=mc^2" }),
      blockOf({ id: "b3", type: "formula", text: "", latex: null }),
      blockOf({ id: "b4", text: "原文四 $y$" }),
      blockOf({ id: "b5", text: "原文五" }),
    ];
    const trans: Record<string, TranslationEntry> = {
      b1: transOf({ text: "译文一 $x$" }),
      b5: transOf({
        text: "回退原文", format_ok: false, fidelity_ok: false,
        fidelity_warnings: [{ code: "number_lost", detail: "数值 12 丢失", severity: "high" }],
      }),
    };
    const { container } = render(<ReaderPanes {...propsOf({ blocks, trans, flashBid: "b2" })} />);
    const items = [...container.querySelectorAll(".rd-bi-block")];
    expect(items.length).toBe(5);
    expect(items[0].classList.contains("rd-block-dim")).toBe(false);
    expect(items[0].querySelector(".rd-inline-math .katex")).toBeTruthy();
    expect(items[0].querySelector(".rd-inline-math")!.textContent).toContain("x");
    expect(items[0].querySelector("p")!.className).toBe("");

    expect(items[1].querySelector(".formula-block .katex")).toBeTruthy();
    expect(items[1].classList.contains("rd-block-dim")).toBe(false);
    expect(items[1].classList.contains("flash")).toBe(true);

    expect(items[2].textContent).toContain("（公式块不翻译 · 原样见左栏 PDF）");
    expect(items[2].querySelector(".formula-block")).toBeNull();
    expect(items[2].classList.contains("rd-block-dim")).toBe(false);

    expect(items[3].classList.contains("rd-block-dim")).toBe(true);
    expect(items[3].querySelector(".rd-inline-math .katex")).toBeTruthy();
    expect(items[3].querySelector("p")!.getAttribute("title"))
      .toBe("未翻译（点上方「翻译本页」）——暂显原文");
    expect(items[4].querySelector("p")!.className).toBe("rd-tr-warn");
    expect(items[4].querySelector(".chip.warn")!.textContent).toBe("占位符校验未过 · 已回退原文");
    const fidelity = items[4].querySelector("[data-testid='fidelity-check']")!;
    expect(fidelity.textContent).toBe("待核对");
    expect(fidelity.getAttribute("title")).toBe("待核对：数值 12 丢失");
    expect(items[0].querySelector("[data-testid='fidelity-check']")).toBeNull();
  });

  test("点击 / 键盘 Enter / Space 锚定：bbox 满 4 个数才 setFocusBbox，始终 flash；其它键不响应", () => {
    const blocks: DisplayBlock[] = [
      blockOf({ id: "b1", bbox: [0.1, 0.2, 0.3, 0.4] }),
      blockOf({ id: "b2", bbox: [0, 0, 1] }),
    ];
    const props = propsOf({ blocks, trans: { b1: transOf(), b2: transOf() } });
    const { container } = render(<ReaderPanes {...props} />);
    const items = [...container.querySelectorAll(".rd-bi-block")];
    expect(items[0].getAttribute("role")).toBe("button");
    expect(items[0].getAttribute("tabIndex")).toBe("0");

    fireEvent.click(items[0]);
    expect(props.setFocusBbox).toHaveBeenLastCalledWith([0.1, 0.2, 0.3, 0.4]);
    expect(props.flash).toHaveBeenLastCalledWith("b1");

    fireEvent.click(items[1]);
    expect(props.setFocusBbox).toHaveBeenCalledTimes(1);
    expect(props.flash).toHaveBeenLastCalledWith("b2");

    const enter = fireEvent.keyDown(items[0], { key: "Enter" });
    expect(enter).toBe(false);
    expect(props.setFocusBbox).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(items[1], { key: " " });
    expect(props.setFocusBbox).toHaveBeenCalledTimes(2);
    expect(props.flash).toHaveBeenCalledTimes(4);
    fireEvent.keyDown(items[0], { key: "a" });
    expect(props.flash).toHaveBeenCalledTimes(4);
  });

  test("focusBbox 满 4 数时标题显示「已锚定滚动块」并透传给 PdfScroller；空页显示「本页无内容。」", () => {
    const { container, rerender } = render(
      <ReaderPanes {...propsOf({ focusBbox: [0.2, 0.2, 0.8, 0.8] })} />,
    );
    expect(container.querySelector(".rd-bi-pdf-head .rd-bi-head-text")!.textContent)
      .toBe("原版 PDF（p1） · 已锚定滚动块");
    expect(mocks.scroller!.bbox).toEqual([0.2, 0.2, 0.8, 0.8]);
    expect(mocks.scroller!.bboxPage).toBe(1);

    // focusBbox 长度非 4：不向 PdfScroller 透传 bbox
    rerender(<ReaderPanes {...propsOf({ focusBbox: [0.2, 0.2] })} />);
    expect(mocks.scroller!.bbox).toBeUndefined();
    // 无 focusBbox：标题回落默认提示
    rerender(<ReaderPanes {...propsOf({ focusBbox: undefined })} />);
    expect(container.querySelector(".rd-bi-pdf-head .rd-bi-head-text")!.textContent)
      .toBe("原版 PDF（p1） · 右栏滚动自动锚定");

    rerender(<ReaderPanes {...propsOf({ blocks: [] })} />);
    expect(container.textContent).toContain("本页无内容。");
  });

  test("上一页 / 下一页按钮：边界禁用、点击回调 onPageStep；PdfScroller 反向联动：块热点点击滚动到译文块并 flash", () => {
    const scrollSpy = vi.fn();
    const proto = Element.prototype as unknown as Record<string, unknown>;
    const had = Object.prototype.hasOwnProperty.call(proto, "scrollIntoView");
    const prev = proto.scrollIntoView;
    proto.scrollIntoView = scrollSpy;
    try {
      const props = propsOf({ page: 1, pageCount: 2, blocks: [blockOf({ id: "b1" })] });
      const { container, getByTestId, rerender } = render(<ReaderPanes {...props} />);
      const prevBtn = getByTestId("bi-prev-page") as HTMLButtonElement;
      const nextBtn = getByTestId("bi-next-page") as HTMLButtonElement;
      expect(prevBtn.disabled).toBe(true);
      expect(nextBtn.disabled).toBe(false);
      expect(prevBtn.getAttribute("aria-label")).toBe("译文上一页");
      expect(nextBtn.getAttribute("aria-label")).toBe("译文下一页");
      fireEvent.click(nextBtn);
      expect(props.onPageStep).toHaveBeenLastCalledWith(1);

      // 反向联动：右侧译文块在 pdfBiPaneRef 内，PNG 热点点击 → scrollIntoView + flash
      expect(mocks.scroller!.blocks).toEqual([{ id: "b1", bbox: [0, 0, 1, 1] }]);
      (mocks.scroller!.onBlockClick as (bid: string) => void)("b1");
      expect(scrollSpy).toHaveBeenCalledWith({ block: "center", behavior: "smooth" });
      expect(props.flash).toHaveBeenCalledWith("b1");

      rerender(<ReaderPanes {...propsOf({ ...props, page: 2, pageCount: 2 })} />);
      expect((getByTestId("bi-prev-page") as HTMLButtonElement).disabled).toBe(false);
      expect((getByTestId("bi-next-page") as HTMLButtonElement).disabled).toBe(true);
      fireEvent.click(getByTestId("bi-prev-page"));
      expect(props.onPageStep).toHaveBeenLastCalledWith(-1);
      expect(container.querySelector(".rd-pane")).toBeTruthy();
    } finally {
      if (had) proto.scrollIntoView = prev;
      else delete proto.scrollIntoView;
    }
  });
});

describe("其它视图分支", () => {
  test("view=pdf：仅渲染 PdfScroller 卡片，bbox 优先于 focusBbox，透传回调", () => {
    const props = propsOf({
      view: "pdf", page: 2, pageCount: 5, annos: [annoOf()],
      bbox: [1, 2, 3, 4], focusBbox: [9, 9, 9, 9],
    });
    const { container } = render(<ReaderPanes {...props} />);
    expect(container.querySelector(".card.rd-pane.rd-pane-pdf")).toBeTruthy();
    expect(container.querySelector(".rd-pdf-ratio")).toBeNull();
    expect(mocks.scroller).toMatchObject({
      paperId: "p1", page: 2, totalPages: 5, bbox: [1, 2, 3, 4], bboxPage: 2,
      annotations: props.annos,
    });
    (mocks.scroller!.onPageChange as (p: number) => void)(3);
    expect(props.onPageChange).toHaveBeenCalledWith(3);
    (mocks.scroller!.onMouseUp as () => void)();
    expect(props.onTextMouseUp).toHaveBeenCalledTimes(1);
  });

  test("view=compare：左栏 PdfAnchored 只传当前页批注；右栏渲染结构化文本并显示公式联动提示；滚动/涂选回调", () => {
    const props = propsOf({
      view: "compare", page: 2,
      annos: [annoOf({ id: "a1", page: 2 }), annoOf({ id: "a2", page: 1 })],
      focusBbox: [0, 0, 1, 1],
    });
    const { container } = render(<ReaderPanes {...props} />);
    const heads = [...container.querySelectorAll(".rd-pane-head")].map((h) => h.textContent);
    expect(heads).toEqual(["原版 PDF（p2）", "结构化文本（DocIR） · 公式已联动定位"]);
    expect(mocks.anchored).toMatchObject({
      paperId: "p1", page: 2, bbox: [0, 0, 1, 1],
    });
    expect((mocks.anchored!.highlights as Annotation[]).map((a) => a.id)).toEqual(["a1"]);
    expect(container.querySelector("[data-testid='text-blocks']")!.textContent).toBe("cite");
    expect(props.renderTextBlocks).toHaveBeenCalledWith(true);

    const textPane = container.querySelectorAll(".rd-pane")[1];
    fireEvent.mouseUp(textPane);
    fireEvent.scroll(textPane);
    expect(props.onTextMouseUp).toHaveBeenCalledTimes(1);
    expect(props.onScrollTrack).toHaveBeenCalledTimes(1);
    (mocks.anchored!.onMouseUp as () => void)();
    expect(props.onTextMouseUp).toHaveBeenCalledTimes(2);
  });

  test("view=text：单卡片承载 renderTextBlocks(true)，无 focusBbox 时不显示联动提示", () => {
    const props = propsOf({ view: "text" });
    const { container } = render(<ReaderPanes {...props} />);
    expect(container.querySelectorAll(".rd-pane").length).toBe(1);
    expect(container.querySelector("[data-testid='text-blocks']")!.textContent).toBe("cite");
    expect(container.querySelector(".rd-pane-head")).toBeNull();
    expect(mocks.scroller).toBeNull();
    expect(mocks.anchored).toBeNull();
    const pane = container.querySelector(".rd-pane")!;
    fireEvent.mouseUp(pane);
    fireEvent.scroll(pane);
    expect(props.onTextMouseUp).toHaveBeenCalledTimes(1);
    expect(props.onScrollTrack).toHaveBeenCalledTimes(1);
  });
});
