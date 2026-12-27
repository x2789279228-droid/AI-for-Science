/**
 * components/reader/Panes.tsx：双语视图句级对齐联动（AlignSegSpans 经 ReaderPanes 外部驱动）。
 * 覆盖：悬停/点击一侧句段 → 同组两侧加 rd-align-on；低置信组（<0.5）加 rd-align-low；
 * 落单句（unmatched）只弱化自身（rd-align-unmatched）；句间间隙不挂联动但仍渲染行内公式；
 * alignment 区间全部畸形时回落整段且公式仍渲染（不出现裸 $）；空文本走空切片兜底；
 * 旧行 alignment 为 null/空 → 静默关闭联动走 renderBlockBody / InlineMathText；公式块永不进联动；
 * 双语视图未译块 / 公式块 / 空页 / 格式回退与保真徽标。
 */
import { fireEvent, render } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";

import ReaderPanes, { type ReaderPanesProps } from "../Panes";
import type { DisplayBlock } from "@/features/reader/docir-types";
import type { TranslationAlignment, TranslationEntry } from "@/lib/api";

const mocks = vi.hoisted(() => ({ scroller: null as Record<string, unknown> | null }));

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
  return { default: () => React.createElement("div", { "data-testid": "pdf-anchored" }) };
});

beforeEach(() => {
  mocks.scroller = null;
});

const blockOf = (over: Partial<DisplayBlock> = {}): DisplayBlock => ({
  id: "b1", type: "text", text: "原文内容", page: 1, bbox: [0, 0, 1, 1], section_path: "", ...over,
});

const entryOf = (over: Partial<TranslationEntry> = {}): TranslationEntry => ({
  text: "译文内容", format_ok: true, ...over,
});

const alignmentOf = (over: Partial<TranslationAlignment> = {}): TranslationAlignment => ({
  pairs: [], unmatched_src: [], unmatched_dst: [], unmatched_src_spans: [], unmatched_dst_spans: [],
  n_src: 0, n_dst: 0, method: "dp", ...over,
});

const pairOf = (over: Partial<TranslationAlignment["pairs"][number]> = {}) => ({
  src: "", dst: "", confidence: 0.9, src_span: [0, 1] as [number, number],
  dst_span: [0, 1] as [number, number], n_src: 1, n_dst: 1, ...over,
});

const propsOf = (over: Partial<ReaderPanesProps> = {}): ReaderPanesProps => ({
  id: "p1", view: "bilingual", page: 1, pageCount: 1, blocks: [blockOf()], immersive: false,
  annos: [], bbox: undefined, focusBbox: undefined, setFocusBbox: vi.fn(), onTextMouseUp: vi.fn(),
  textPaneRef: { current: null }, origPaneRef: { current: null }, zhPaneRef: { current: null },
  pdfBiPaneRef: { current: null }, pdfScrollerRef: { current: null },
  onPageChange: vi.fn(), onPageStep: vi.fn(), onScrollTrack: vi.fn(),
  flashBid: null, flash: vi.fn(), trans: {}, onBlockEnter: vi.fn(), onBlockLeave: vi.fn(),
  renderBlockBody: vi.fn((b: DisplayBlock) => (
    <span data-testid={`body-${b.id}`}>{b.text}</span>
  )),
  renderTextBlocks: vi.fn(() => <div data-testid="text-blocks" />),
  ...over,
});

const segOf = (container: HTMLElement, key: string) =>
  container.querySelector(`[data-align-seg="${key}"]`) as HTMLElement;

/** 三段对齐文本：src "Alpha one. Beta two." / dst "甲一。乙二。"（pair0 高置信、pair1 低置信）。 */
function fixture() {
  const src = "Alpha one. Beta two.";
  const dst = "甲一。乙二。";
  const s0 = src.indexOf("Alpha one.");
  const s1 = src.indexOf("Beta two.");
  const d0 = dst.indexOf("甲一。");
  const d1 = dst.indexOf("乙二。");
  const al = alignmentOf({
    pairs: [
      pairOf({
        src: "Alpha one.", dst: "甲一。", confidence: 0.9,
        src_span: [s0, s0 + "Alpha one.".length], dst_span: [d0, d0 + "甲一。".length],
      }),
      pairOf({
        src: "Beta two.", dst: "乙二。", confidence: 0.3,
        src_span: [s1, s1 + "Beta two.".length], dst_span: [d1, d1 + "乙二。".length],
      }),
    ],
    n_src: 2, n_dst: 2,
  });
  return { src, dst, al };
}

test("句级联动：悬停一侧句段 → 同组两侧加 rd-align-on；低置信组加 rd-align-low；移出/点击互斥切换", () => {
  const { src, dst, al } = fixture();
  const trans = {
    b1: entryOf({
      text: dst, format_ok: false, fidelity_ok: false,
      fidelity_warnings: [{ code: "negation_lost", detail: "否定丢失", severity: "high" }],
      alignment: al,
    }),
  };
  const { container } = render(
    <ReaderPanes {...propsOf({ view: "bilingual", blocks: [blockOf({ text: src })], trans })} />,
  );
  // 两侧切片：原文 3 段（含 1 个句间间隙），译文 2 段
  const segs = [...container.querySelectorAll<HTMLElement>("[data-align-seg]")];
  expect(segs.map((s) => s.getAttribute("data-align-seg")))
    .toEqual(["src0", "src2", "dst0", "dst1"]);
  expect(segs.map((s) => s.getAttribute("data-group"))).toEqual(["0", "1", "0", "1"]);
  expect(segs.map((s) => s.getAttribute("data-unaligned"))).toEqual([null, null, null, null]);
  expect(segOf(container, "src0").textContent).toBe("Alpha one.");
  expect(segOf(container, "dst0").textContent).toBe("甲一。");

  // 右侧格式回退与保真徽标仍跟在句段后
  const right = container.querySelectorAll(".block-item")[1];
  expect(right.querySelector("p")!.className).toBe("rd-tr-warn");
  expect(right.querySelector(".chip.warn")!.textContent).toBe("占位符校验未过 · 已回退原文");
  expect(right.querySelector("[data-testid='fidelity-check']")!.getAttribute("title"))
    .toBe("待核对：否定丢失");

  // 悬停原文第一句 → 原文第一段与译文第一段同时高亮
  fireEvent.mouseEnter(segOf(container, "src0"));
  expect(segOf(container, "src0").className).toBe("rd-align-on");
  expect(segOf(container, "dst0").className).toBe("rd-align-on");
  expect(segOf(container, "src2").className).toBe("");
  expect(segOf(container, "dst1").className).toBe("");

  // 移出 → 高亮清除
  fireEvent.mouseLeave(segOf(container, "src0"));
  expect(container.querySelectorAll("[class*='rd-align']").length).toBe(0);

  // 悬停译文第二句（低置信 0.3）→ 两侧第二段加 rd-align-low
  fireEvent.mouseEnter(segOf(container, "dst1"));
  expect(segOf(container, "src2").className).toBe("rd-align-low");
  expect(segOf(container, "dst1").className).toBe("rd-align-low");
  expect(segOf(container, "src0").className).toBe("");

  // 点击另一侧第一句 → 切到高置信组（on）
  fireEvent.click(segOf(container, "src0"));
  expect(segOf(container, "src0").className).toBe("rd-align-on");
  expect(segOf(container, "dst0").className).toBe("rd-align-on");
  expect(segOf(container, "dst1").className).toBe("");
  expect(container.querySelector("[data-align-seg='dst0']")!.className).toBe("rd-align-on");
});

test("落单句：data-unaligned=1 无 data-group，悬停只弱化自身；悬停普通句后落单句不再弱化", () => {
  const src = "Alpha one. Orphan. Beta two.";
  const dst = "甲一。乙二。";
  const s0 = [0, "Alpha one.".length] as [number, number];
  const orphan = src.indexOf("Orphan.");
  const s1 = src.indexOf("Beta two.");
  const al = alignmentOf({
    pairs: [
      pairOf({ src_span: s0, dst_span: [0, 3] }),
      pairOf({ src_span: [s1, s1 + "Beta two.".length], dst_span: [3, 6] }),
    ],
    unmatched_src: ["Orphan."],
    unmatched_src_spans: [[orphan, orphan + "Orphan.".length]],
    n_src: 3, n_dst: 2,
  });
  const trans = { b1: entryOf({ text: dst, alignment: al }) };
  const { container } = render(
    <ReaderPanes {...propsOf({ blocks: [blockOf({ text: src })], trans })} />,
  );
  const segs = [...container.querySelectorAll<HTMLElement>("[data-align-seg]")];
  // src 侧：pair0 / gap / unmatched / gap / pair1 → key 0,2,4；译文 pair0/pair1 → 0,1
  expect(segs.map((s) => s.getAttribute("data-align-seg")))
    .toEqual(["src0", "src2", "src4", "dst0", "dst1"]);
  const orphanSeg = segOf(container, "src2");
  expect(orphanSeg.getAttribute("data-unaligned")).toBe("1");
  expect(orphanSeg.getAttribute("data-group")).toBeNull();
  expect(orphanSeg.textContent).toBe("Orphan.");

  // 悬停落单句：只弱化自己，不带 on/low；译文侧无变化
  fireEvent.mouseEnter(orphanSeg);
  expect(orphanSeg.className).toBe("rd-align-unmatched");
  expect(segOf(container, "src0").className).toBe("");
  expect(segOf(container, "dst0").className).toBe("");
  expect(segOf(container, "dst1").className).toBe("");

  // 悬停普通句：落单句弱化样式消失，同组高亮
  fireEvent.mouseEnter(segOf(container, "src0"));
  expect(orphanSeg.className).toBe("");
  expect(segOf(container, "dst0").className).toBe("rd-align-on");
  fireEvent.mouseLeave(segOf(container, "src0"));
  expect(container.querySelectorAll("[class*='rd-align']").length).toBe(0);
});

test("句间间隙段落：不挂联动（无 data-align-seg），但仍渲染行内公式", () => {
  const src = "One. $x$ Two.";
  const dst = "甲。乙。";
  const s1 = src.indexOf("Two.");
  const al = alignmentOf({
    pairs: [
      pairOf({ src_span: [0, 4], dst_span: [0, 2] }),
      pairOf({ src_span: [s1, s1 + 4], dst_span: [2, 4] }),
    ],
    n_src: 2, n_dst: 2,
  });
  const trans = { b1: entryOf({ text: dst, alignment: al }) };
  const { container } = render(
    <ReaderPanes {...propsOf({ blocks: [blockOf({ text: src })], trans })} />,
  );
  const origP = container.querySelectorAll(".block-item")[0].querySelector("p")!;
  const gap = [...origP.children].find((el) => !el.hasAttribute("data-align-seg")) as HTMLElement;
  expect(gap).toBeTruthy();
  expect([...gap.childNodes].filter((n) => n.nodeType === Node.TEXT_NODE).map((n) => n.textContent))
    .toEqual([" ", " "]);
  expect(gap.querySelector(".rd-inline-math .katex")).toBeTruthy();
  expect(gap.textContent).not.toContain("$");

  // 间隙段不响应悬停：不产生任何 rd-align 类
  fireEvent.mouseEnter(gap);
  expect(container.querySelectorAll("[class*='rd-align']").length).toBe(0);
  // 另一侧组高亮时，间隙段仍不参与
  fireEvent.mouseEnter(segOf(container, "src0"));
  expect(segOf(container, "dst0").className).toBe("rd-align-on");
  expect(gap.className).toBe("");
});

test("兜底：alignment 区间全部畸形被丢弃 → 整段回落渲染，行内公式仍渲染且没有裸 $；空文本走空切片兜底不抛", () => {
  const src = "Broken $x^2$ text.";
  const badAl = alignmentOf({
    pairs: [pairOf({ src_span: [100, 200], dst_span: [100, 200] })],
    unmatched_src_spans: [[50, 10]],
    unmatched_dst_spans: [[5, 5]],
    n_src: 1, n_dst: 0,
  });
  const { container, unmount } = render(
    <ReaderPanes {...propsOf({
      blocks: [blockOf({ text: src })],
      trans: { b1: entryOf({ text: "坏译文", alignment: badAl }) },
    })} />,
  );
  expect(container.querySelectorAll("[data-align-seg]").length).toBe(0);
  expect(container.querySelectorAll("[class*='rd-align']").length).toBe(0);
  const origP = container.querySelectorAll(".block-item")[0].querySelector("p")!;
  expect(origP.querySelector(".rd-inline-math .katex")).toBeTruthy();
  expect(origP.textContent).toContain("Broken");
  expect(origP.textContent).toContain("text.");
  expect(origP.textContent).not.toContain("$");
  unmount();

  // 空文本 + 有 alignment：buildSideSegments 返回空 → AlignSegSpans 走 !segs.length 兜底渲染空内容
  const emptyAl = alignmentOf({ pairs: [pairOf({ src_span: [0, 1], dst_span: [0, 1] })] });
  const v2 = render(
    <ReaderPanes {...propsOf({
      blocks: [blockOf({ text: "" })],
      trans: { b1: entryOf({ text: "", alignment: emptyAl }) },
    })} />,
  );
  expect(v2.container.querySelectorAll("[data-align-seg]").length).toBe(0);
  expect(v2.container.querySelector("[data-testid='body-b1']")).toBeNull();
  const p = v2.container.querySelectorAll(".block-item")[0].querySelector("p")!;
  expect(p.textContent).toBe("");
  expect(v2.container.textContent).not.toContain("$");
});

test("旧行 alignment 为 null / 空载荷：静默关闭联动，原文走 renderBlockBody、译文直接 InlineMathText；公式块永不进联动", () => {
  const blocks = [
    blockOf({ id: "b1", text: "旧块 $a$" }),
    blockOf({ id: "b2", type: "formula", text: "E=mc^2", latex: "E=mc^2" }),
    blockOf({ id: "b3", text: "空对齐块 $b$" }),
  ];
  const emptyAl = alignmentOf();   // pairs 与 unmatched 都为空的真·空载荷 → hasAlignment=false
  const trans = {
    b1: entryOf({ text: "旧译文 $y$", alignment: null }),
    b3: entryOf({ text: "空对齐译文 $z$", alignment: emptyAl }),
  };
  const props = propsOf({ blocks, trans });
  const { container } = render(<ReaderPanes {...props} />);
  expect(container.querySelectorAll("[data-align-seg]").length).toBe(0);
  // 原文：三块都走 renderBlockBody(b, false)（含带 alignment 字段但 hasAlignment=false 的 b3 与公式块 b2）
  expect(props.renderBlockBody).toHaveBeenCalledTimes(3);
  for (const b of blocks) expect(props.renderBlockBody).toHaveBeenCalledWith(b, false);
  expect(container.querySelector("[data-testid='body-b1']")).toBeTruthy();
  expect(container.querySelector("[data-testid='body-b2']")).toBeTruthy();
  expect(container.querySelector("[data-testid='body-b3']")).toBeTruthy();

  // 译文侧：旧行/空对齐直接 InlineMathText（公式仍渲染），无联动
  const rightItems = [...container.querySelectorAll(".block-item")].slice(3);
  expect(rightItems.length).toBe(3);
  expect(rightItems[0].querySelector(".rd-inline-math .katex")).toBeTruthy();
  expect(rightItems[0].textContent).not.toContain("$");
  // b2 公式块（无 trans）→ FormulaBlock
  expect(rightItems[1].querySelector(".formula-block .katex")).toBeTruthy();
  expect(rightItems[2].querySelector(".rd-inline-math .katex")).toBeTruthy();
  // b3 有 trans 但无 format 警告
  expect(rightItems[2].querySelector("p")!.className).toBe("");
  expect(container.textContent).toContain("译文（block 级对齐）");
});

test("公式块即使带 alignment 也不进联动；未译块显原文并带 rd-block-pending；无 latex 的公式块显示 KaTeX 提示；空页提示", () => {
  const al = alignmentOf({
    pairs: [pairOf({ src_span: [0, 1], dst_span: [0, 1] })],
  });
  const blocks = [
    blockOf({ id: "b1", type: "formula", text: "x", latex: "x^2" }),
    blockOf({ id: "b2", type: "formula", text: "y", latex: null }),
    blockOf({ id: "b3", text: "未译 $w$" }),
  ];
  const trans = { b1: entryOf({ text: "公式译文", alignment: al }) };
  const props = propsOf({ blocks, trans });
  const { container, unmount } = render(<ReaderPanes {...props} />);
  expect(container.querySelectorAll("[data-align-seg]").length).toBe(0);
  expect(props.renderBlockBody).toHaveBeenCalledWith(blocks[0], false);

  // 原文侧（bilingual 视图）统一走 renderBlockBody(b, false)，公式块也不在此处渲染 FormulaBlock
  const leftItems = [...container.querySelectorAll(".block-item")].slice(0, 3);
  expect(leftItems[0].querySelector("[data-testid='body-b1']")).toBeTruthy();
  expect(leftItems[1].querySelector("[data-testid='body-b2']")).toBeTruthy();
  expect(leftItems[2].querySelector("[data-testid='body-b3']")).toBeTruthy();
  expect(leftItems[0].querySelector(".formula-block")).toBeNull();

  const rightItems = [...container.querySelectorAll(".block-item")].slice(3);
  expect(rightItems[0].querySelector(".formula-block .katex")).toBeTruthy();
  expect(rightItems[1].textContent).toContain("（公式块不翻译 · KaTeX 见左栏）");
  expect(rightItems[2].classList.contains("rd-block-pending")).toBe(true);
  expect(rightItems[2].querySelector(".rd-inline-math .katex")).toBeTruthy();
  expect(rightItems[2].querySelector("p")!.getAttribute("title"))
    .toBe("未翻译（点上方「翻译本页」）——暂显原文");
  unmount();

  const empty = render(<ReaderPanes {...propsOf({ blocks: [] })} />);
  expect(empty.container.textContent).toContain("本页无内容。");
});
