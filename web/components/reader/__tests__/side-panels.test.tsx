/**
 * components/reader/SidePanels.tsx：右栏附卡（批注与划线 / 图表索引 / 本页图与表）。
 * 覆盖：AnnoSidePanel 空态、倒序渲染、无文本回退、跳页与跳块回调、title 截 80、删除按钮；
 * FigureIndexPanel 空态、图注公式渲染、无 caption 显示 id、点条目跳页（同页不重复跳）、
 * 超长图注在公式内部截断不留半个 $；PageFiguresTables 无图跳过、默认展开缩略图卡、
 * 图片加载失败隐藏、表格三线表与 markdown 回退、仅当前页表格渲染。
 */
import { fireEvent, render } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import { AnnoSidePanel, FigureIndexPanel, PageFiguresTables } from "../SidePanels";
import type { Annotation } from "@/lib/annotations";
import type { Figure } from "@/features/reader/docir-types";
import { API } from "@/lib/api";

const annoOf = (over: Partial<Annotation> = {}): Annotation => ({
  id: "a1", block_id: "b1", page: 1, quote: "引用", note: "", bbox: [0, 0, 1, 1],
  created_at: 0, ...over,
});

const figOf = (over: Partial<Figure> = {}): Figure => ({
  id: "f1", page: 0, caption: "", ...over,
});

describe("AnnoSidePanel", () => {
  test("空列表：计数 0 并显示使用提示，无条目行", () => {
    const { container } = render(
      <AnnoSidePanel annos={[]} page={1} setPage={vi.fn()} onJumpBlock={vi.fn()} onRemove={vi.fn()} />,
    );
    expect(container.querySelector(".rd-side-head")!.textContent).toBe("批注与划线0");
    expect(container.querySelector(".rd-side-count")!.textContent).toBe("0");
    expect(container.querySelector(".kv.muted")!.textContent)
      .toContain("选中文本 → 划词浮窗「划线」，即可收藏到此");
    expect(container.querySelectorAll(".anno-item-row").length).toBe(0);
  });

  test("条目倒序渲染：跳页（同页不跳）+ 跳块（空 block_id → null）+ 删除回调；无文本回退；title 截 80", () => {
    const annos: Annotation[] = [
      annoOf({ id: "a1", block_id: "b1", page: 2, quote: "引用1" }),
      annoOf({ id: "a2", block_id: "", page: 3, note: "笔记2", quote: "" }),
      annoOf({ id: "a3", block_id: "b3", page: 1, note: "长".repeat(100), quote: "短引" }),
      annoOf({ id: "a4", block_id: "b4", page: 4, quote: "", note: "" }),
    ];
    const setPage = vi.fn();
    const onJumpBlock = vi.fn();
    const onRemove = vi.fn();
    const { container } = render(
      <AnnoSidePanel annos={annos} page={2} setPage={setPage} onJumpBlock={onJumpBlock}
        onRemove={onRemove} />,
    );
    expect(container.querySelector(".rd-side-count")!.textContent).toBe("4");
    const rows = [...container.querySelectorAll(".anno-item-row")];
    expect(rows.length).toBe(4);
    // 倒序：a4, a3, a2, a1
    const jumps = rows.map((r) => r.querySelector(".anno-item-jump") as HTMLButtonElement);
    const mains = rows.map((r) => r.querySelector(".rd-side-item-main")!.textContent);
    expect(mains).toEqual(["(无文本)", "长".repeat(100), "笔记2", "引用1"]);
    expect(rows.map((r) => r.querySelector(".rd-side-idx")!.textContent))
      .toEqual(["[p4]", "[p1]", "[p3]", "[p2]"]);
    // title = (quote || note || "").slice(0, 80)：a4 无文本 → ""；a3 quote 优先于 note
    expect(jumps.map((b) => b.getAttribute("title")))
      .toEqual(["", "短引", "笔记2", "引用1"]);

    // a4: page 4 ≠ 2 → setPage(4)；onJumpBlock("b4")
    fireEvent.click(jumps[0]);
    expect(setPage).toHaveBeenLastCalledWith(4);
    expect(onJumpBlock).toHaveBeenLastCalledWith("b4");
    // a3: page 1 ≠ 2 → setPage(1)
    fireEvent.click(jumps[1]);
    expect(setPage).toHaveBeenLastCalledWith(1);
    // a2: block_id 空 → onJumpBlock(null)；page 3 ≠ 2 → setPage(3)
    fireEvent.click(jumps[2]);
    expect(setPage).toHaveBeenLastCalledWith(3);
    expect(onJumpBlock).toHaveBeenLastCalledWith(null);
    // a1: 当前页 2 → 不再 setPage；仍跳块
    const callsBefore = setPage.mock.calls.length;
    fireEvent.click(jumps[3]);
    expect(setPage).toHaveBeenCalledTimes(callsBefore);
    expect(onJumpBlock).toHaveBeenLastCalledWith("b1");

    // 删除按钮独立于跳转按钮（不嵌套），逐个回调 id（倒序）
    const dels = [...container.querySelectorAll(".anno-del")] as HTMLButtonElement[];
    expect(dels.map((b) => b.getAttribute("aria-label"))).toEqual(Array(4).fill("删除这条划线"));
    fireEvent.click(dels[0]);
    fireEvent.click(dels[3]);
    expect(onRemove.mock.calls.map((c) => c[0])).toEqual(["a4", "a1"]);
  });

  test("长 note 无 quote 时 title 截到 80 字", () => {
    const note = "N".repeat(100);
    const { container } = render(
      <AnnoSidePanel annos={[annoOf({ note, quote: "" })]} page={1} setPage={vi.fn()}
        onJumpBlock={vi.fn()} onRemove={vi.fn()} />,
    );
    expect(container.querySelector(".anno-item-jump")!.getAttribute("title")).toBe("N".repeat(80));
    expect(container.querySelector(".rd-side-item-main")!.textContent).toBe(note);
  });
});

describe("FigureIndexPanel", () => {
  test("空列表：显示未解析出图表的提示，列表为空", () => {
    const { container } = render(<FigureIndexPanel figures={[]} page={1} setPage={vi.fn()} />);
    expect(container.querySelector("h2")!.textContent).toBe("图表索引（0）");
    expect(container.querySelector(".kv.muted")!.textContent).toBe("本文档未解析出图表。");
    expect(container.querySelectorAll(".anno-item").length).toBe(0);
  });

  test("图注含公式经 InlineMathText 渲染；无 caption 显示 id；点击跳页但同页不重复跳", () => {
    const setPage = vi.fn();
    const figures = [
      figOf({ id: "f1", page: 0, caption: "图 $x^2$ 说明" }),
      figOf({ id: "f2", page: 2 }),
    ];
    const { container } = render(
      <FigureIndexPanel figures={figures} page={1} setPage={setPage} />,
    );
    expect(container.querySelector("h2")!.textContent).toBe("图表索引（2）");
    const btns = [...container.querySelectorAll(".anno-item")] as HTMLButtonElement[];
    expect(btns.length).toBe(2);
    expect(btns[0].querySelector(".rd-side-idx")!.textContent).toBe("[p1]");
    expect(btns[0].querySelector(".rd-inline-math .katex")).toBeTruthy();
    expect(btns[0].querySelector(".rd-side-item-main")!.textContent).not.toContain("$");
    expect(btns[0].getAttribute("title")).toBe("图 $x^2$ 说明");

    expect(btns[1].querySelector(".rd-side-idx")!.textContent).toBe("[p3]");
    expect(btns[1].querySelector(".rd-side-item-main")!.textContent).toBe("f2");
    expect(btns[1].getAttribute("title")).toBe("f2");

    // f1 在第 1 页（当前页）→ 不调用 setPage；f2 在第 3 页 → 跳页
    fireEvent.click(btns[0]);
    expect(setPage).not.toHaveBeenCalled();
    fireEvent.click(btns[1]);
    expect(setPage).toHaveBeenCalledWith(3);
  });

  test("超长图注：索引不做截断，完整图注经 InlineMathText 渲染（无裸 $），title 保留完整原文", () => {
    const caption = "a".repeat(55) + " $x+y+z$ tail";
    const { container } = render(
      <FigureIndexPanel figures={[figOf({ id: "f3", page: 0, caption })]} page={2} setPage={vi.fn()} />,
    );
    const main = container.querySelector(".rd-side-item-main")!;
    expect(main.querySelector(".rd-inline-math .katex")).toBeTruthy();
    expect(main.textContent).not.toContain("$");
    expect(main.textContent).toContain("a".repeat(55));
    expect(main.textContent).toContain("tail");
    // title 保留完整图注（悬停可读全文）
    expect(container.querySelector(".anno-item")!.getAttribute("title")).toBe(caption);
  });
});

describe("PageFiguresTables", () => {
  const tables = [
    {
      id: "t1", page: 0, markdown: "|a|b|", headers: ["H1", "H2"],
      rows: [["a", "b"], ["c", "d"]],
    },
    { id: "t2", page: 1, markdown: "|x|y|", headers: undefined, rows: undefined },
    { id: "t3", page: 0, markdown: "|raw|table|" },
  ];

  test("带 image_path 的图渲染默认展开的缩略图卡（图注公式/无图注），无 image_path 的图跳过；图片加载失败隐藏", () => {
    const figures = [
      figOf({ id: "f1", page: 1, caption: "图注 $a$", image_path: "img/img1.png" }),
      figOf({ id: "f2", page: 1, caption: "无图", image_path: "" }),
      figOf({ id: "f3", page: 0, caption: "", image_path: "img/img3.png" }),
    ];
    const { container } = render(
      <PageFiguresTables id="p1" figures={figures} tables={[]} page={1} />,
    );
    const cards = [...container.querySelectorAll(".card.acc")];
    expect(cards.length).toBe(2);
    expect(cards.every((c) => c.classList.contains("open"))).toBe(true);

    // f1：标题含页码 + 图注（公式渲染）
    const title1 = cards[0].querySelector(".acc-head-btn")!;
    expect(title1.textContent).toContain("图 f1（第 2 页）");
    expect(title1.querySelector(".rd-inline-math .katex")).toBeTruthy();
    expect(title1.textContent).not.toContain("$");
    const img1 = cards[0].querySelector("img.rd-fig-img") as HTMLImageElement;
    expect(img1.getAttribute("src")).toBe(`${API}/api/papers/p1/figure/f1`);
    expect(img1.getAttribute("alt")).toBe("图注 $a$");
    fireEvent.error(img1);
    expect(img1.style.display).toBe("none");

    // f3：无图注 → 标题不带「·」，无公式
    const title3 = cards[1].querySelector(".acc-head-btn")!;
    expect(title3.textContent).toBe("图 f3（第 1 页）");
    expect(title3.querySelector(".rd-inline-math")).toBeNull();
    const img3 = cards[1].querySelector("img.rd-fig-img") as HTMLImageElement;
    expect(img3.getAttribute("alt")).toBe("f3");
    expect(title3.textContent).not.toContain("f2");
  });

  test("本页图注标题超长且截点落在行内公式内部：退到公式起点前，不留半个 $ 与半截公式", () => {
    const caption = "a".repeat(55) + " $x+y+z$ tail";
    const figures = [figOf({ id: "f4", page: 0, caption, image_path: "img4.png" })];
    const { container } = render(
      <PageFiguresTables id="p1" figures={figures} tables={[]} page={1} />,
    );
    const btn = container.querySelector(".acc-head-btn")!;
    expect(btn.textContent).toContain("图 f4（第 1 页）");
    expect(btn.textContent).toContain("a".repeat(55));
    expect(btn.textContent).not.toContain("$");
    expect(btn.textContent).not.toContain("tail");
    expect(btn.querySelector(".rd-inline-math")).toBeNull();
  });

  test("表格：只渲染当前页（page-1）的表；有 headers 画三线表，无 headers 回落 markdown 原文；默认折叠", () => {
    const { container } = render(
      <PageFiguresTables id="p1" figures={[]} tables={tables} page={1} />,
    );
    const cards = [...container.querySelectorAll(".card.acc")];
    expect(cards.length).toBe(2);
    expect(cards.every((c) => !c.classList.contains("open"))).toBe(true);
    expect(container.textContent).not.toContain("表格 t2");

    const t1 = cards[0];
    expect(t1.querySelector(".acc-head-btn")!.textContent).toBe("表格 t1（第 1 页）");
    const table = t1.querySelector("table.three-line")!;
    expect([...table.querySelectorAll("thead th")].map((th) => th.textContent)).toEqual(["H1", "H2"]);
    const rows = [...table.querySelectorAll("tbody tr")];
    expect(rows.length).toBe(2);
    expect([...rows[0].querySelectorAll("td")].map((td) => td.textContent)).toEqual(["a", "b"]);
    expect([...rows[1].querySelectorAll("td")].map((td) => td.textContent)).toEqual(["c", "d"]);

    const t3 = cards[1];
    expect(t3.querySelector(".acc-head-btn")!.textContent).toBe("表格 t3（第 1 页）");
    expect(t3.querySelector("table")).toBeNull();
    expect(t3.querySelector("pre.rd-table-pre")!.textContent).toBe("|raw|table|");

    // 翻到第 2 页（page-1=1）→ 只剩 t2（无 headers 走 markdown 分支）
    const v2 = render(<PageFiguresTables id="p1" figures={[]} tables={tables} page={2} />);
    expect(v2.container.querySelectorAll(".card.acc").length).toBe(1);
    expect(v2.container.textContent).toContain("表格 t2（第 2 页）");
    expect(v2.container.querySelector("pre.rd-table-pre")!.textContent).toBe("|x|y|");
  });
});
