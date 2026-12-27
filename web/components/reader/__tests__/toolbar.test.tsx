/**
 * components/reader/Toolbar.tsx：阅读器顶栏。
 * 覆盖：返回书架/标题/三视图 + PDF·对照入口与 aria-pressed；右栏开关；页码步进夹取与下拉选页；
 * 章节导航显隐/首尾禁用/跳转回调；翻译方向切换；本页/全文/悬停即译/停止整篇按钮与状态文案；
 * 页内/全文搜索模式与输入框；沉浸按钮；⋯ 菜单项（导出 MD/HTML/服务端 PDF 原位·双语、
 * 文献/文档信息、解析报告）与导出中禁用、Esc/外部点击/内部点击/重复点击关闭。
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, test, vi } from "vitest";

import ReaderToolbar, { type ReaderToolbarProps } from "../Toolbar";
import type { TocEntry, ViewMode } from "@/features/reader/docir-types";

const TOC: TocEntry[] = [
  { level: 1, title: "1 引言", page: 0, id: "s1" },
  { level: 2, title: "1.1 背景", page: 0, id: "s2" },
  { level: 1, title: "2 方法", page: 1, id: "s3" },
];

type Extra = Partial<ReaderToolbarProps>;

function Harness({ extra = {}, initial }: {
  extra?: Extra;
  initial?: { view?: ViewMode; page?: number; sideOpen?: boolean; moreOpen?: boolean; query?: string };
}) {
  const [view, setView] = useState<ViewMode>(initial?.view ?? "bilingual");
  const [page, setPage] = useState(initial?.page ?? 2);
  const [sideOpen, setSideOpen] = useState(initial?.sideOpen ?? true);
  const [moreOpen, setMoreOpen] = useState(initial?.moreOpen ?? false);
  const [query, setQuery] = useState(initial?.query ?? "");
  const base: ReaderToolbarProps = {
    title: "测试论文", view, setView, sideOpen, setSideOpen, page, setPage, pages: [0, 1, 2],
    toc: [], activeToc: null, tocKey: (t) => t.id ?? `${t.page}:${t.title}`,
    gotoSection: vi.fn(), transLang: "zh", onSwitchLang: vi.fn(),
    translating: null, translatingAll: false, autoHover: false,
    onTranslatePage: vi.fn(), onTranslateAll: vi.fn(), onStopTranslateAll: vi.fn(),
    onToggleAutoHover: vi.fn(), searchMode: "page", onToggleSearchMode: vi.fn(),
    query, setQuery, searchInputRef: { current: null }, immersive: false, setImmersive: vi.fn(),
    moreOpen, setMoreOpen, exporting: false, onExportDoc: vi.fn(), onExportServerPdf: vi.fn(),
    onToggleMeta: vi.fn(), onToggleReport: vi.fn(), isPaperDoc: true, parseEngine: "mineru",
    ...extra,
  };
  return <ReaderToolbar {...base} />;
}

test("头部与视图切换：返回书架链接、标题、三视图与 PDF/对照入口的 on 类与 aria-pressed", () => {
  const { container } = render(<Harness />);
  const back = screen.getByRole("link", { name: "返回书架" });
  expect(back.getAttribute("href")).toBe("/reader");
  expect(back.getAttribute("title")).toBe("返回书架");
  const h1 = container.querySelector("h1.rd-toolbar-title")!;
  expect(h1.textContent).toBe("测试论文");
  expect(h1.getAttribute("title")).toBe("测试论文");

  const group = screen.getByRole("group", { name: "视图切换" });
  const btns = [...group.querySelectorAll("button")];
  expect(btns.map((b) => b.textContent)).toEqual(["双语", "DocIR", "PDF↔译文"]);
  expect(btns.map((b) => b.getAttribute("aria-pressed"))).toEqual(["true", "false", "false"]);
  expect(btns[0].classList.contains("on")).toBe(true);

  fireEvent.click(screen.getByTestId("view-text"));
  expect(screen.getByTestId("view-text").getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByTestId("view-bilingual").getAttribute("aria-pressed")).toBe("false");

  const pdfBtn = screen.getByTestId("view-pdf");
  expect(pdfBtn.getAttribute("aria-label")).toBe("PDF 原文");
  expect(pdfBtn.getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(pdfBtn);
  expect(pdfBtn.getAttribute("aria-pressed")).toBe("true");
  expect(pdfBtn.classList.contains("on")).toBe(true);

  fireEvent.click(screen.getByTestId("view-compare"));
  expect(screen.getByTestId("view-compare").getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByTestId("view-compare").getAttribute("aria-label")).toBe("原版对照");
});

test("右栏开关：aria-label/aria-pressed 随状态变化并切换", () => {
  render(<Harness />);
  const toggle = screen.getByTestId("side-toggle");
  expect(toggle.getAttribute("aria-label")).toBe("收起右栏");
  expect(toggle.getAttribute("title")).toBe("收起右栏");
  expect(toggle.getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(toggle);
  expect(toggle.getAttribute("aria-label")).toBe("展开右栏");
  expect(toggle.getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(toggle);
  expect(toggle.getAttribute("aria-pressed")).toBe("true");
});

test("页码：上一页/下一页步进夹取到 [1, pages.at(-1)+1]；下拉选页回调 setPage", () => {
  const { container } = render(<Harness />);
  const select = container.querySelector("select.rd-page-select") as HTMLSelectElement;
  expect(select.getAttribute("aria-label")).toBe("页码");
  expect([...select.options].map((o) => [o.textContent, o.value]))
    .toEqual([["p1", "1"], ["p2", "2"], ["p3", "3"]]);
  expect(select.value).toBe("2");

  fireEvent.click(screen.getByRole("button", { name: "上一页" }));
  expect(select.value).toBe("1");
  fireEvent.click(screen.getByRole("button", { name: "上一页" }));   // 夹在 1
  expect(select.value).toBe("1");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  expect(select.value).toBe("2");
  fireEvent.change(select, { target: { value: "1" } });
  expect(select.value).toBe("1");
  fireEvent.change(select, { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));   // 夹在 3
  expect(select.value).toBe("3");
});

test("章节导航：无 toc 不渲染；按 activeToc 定位上一章/下一章、首尾禁用与 title 提示、跳转回调", () => {
  const gotoSection = vi.fn();
  const { container, unmount } = render(<Harness extra={{ toc: [], gotoSection }} />);
  expect(container.querySelector(".rd-chapter-nav")).toBeNull();
  unmount();

  const tocKey = (t: TocEntry) => t.id ?? `${t.page}:${t.title}`;
  const v = render(<Harness extra={{ toc: TOC, activeToc: TOC[1], tocKey, gotoSection }} />);
  let btns = [...v.container.querySelectorAll(".rd-chapter-nav button")] as HTMLButtonElement[];
  expect(btns.map((b) => b.textContent!.replace(/\s+/g, " ").trim()))
    .toEqual(["上一章", "下一章"]);
  expect(btns[0].disabled).toBe(false);
  expect(btns[1].disabled).toBe(false);
  expect(btns[0].getAttribute("title")).toBe("上一章：1 引言");
  expect(btns[1].getAttribute("title")).toBe("下一章：2 方法");
  fireEvent.click(btns[0]);
  expect(gotoSection).toHaveBeenLastCalledWith(TOC[0]);
  fireEvent.click(btns[1]);
  expect(gotoSection).toHaveBeenLastCalledWith(TOC[2]);
  v.unmount();

  const v2 = render(<Harness extra={{ toc: TOC, activeToc: TOC[0], tocKey, gotoSection }} />);
  btns = [...v2.container.querySelectorAll(".rd-chapter-nav button")] as HTMLButtonElement[];
  expect(btns[0].disabled).toBe(true);
  expect(btns[0].getAttribute("title")).toBe("已在最早章节");
  expect(btns[1].disabled).toBe(false);
  v2.unmount();

  const v3 = render(<Harness extra={{ toc: TOC, activeToc: TOC[2], tocKey, gotoSection }} />);
  btns = [...v3.container.querySelectorAll(".rd-chapter-nav button")] as HTMLButtonElement[];
  expect(btns[0].disabled).toBe(false);
  expect(btns[1].disabled).toBe(true);
  expect(btns[1].getAttribute("title")).toBe("已在最后章节");
  v3.unmount();

  // activeToc 为 null → idx=-1 → 两枚都禁用
  const v4 = render(<Harness extra={{ toc: TOC, activeToc: null, tocKey, gotoSection }} />);
  btns = [...v4.container.querySelectorAll(".rd-chapter-nav button")] as HTMLButtonElement[];
  expect(btns.map((b) => b.disabled)).toEqual([true, true]);
});

test("翻译方向与动作：方向切换回调/选中态；翻译本页进行中文案；全文/停止整篇互斥；悬停即译开关", () => {
  const onSwitchLang = vi.fn();
  const onTranslatePage = vi.fn();
  const onTranslateAll = vi.fn();
  const onStop = vi.fn();
  const onToggleAutoHover = vi.fn();
  const { rerender } = render(<Harness extra={{
    transLang: "en", onSwitchLang, onTranslatePage, onTranslateAll, onStopTranslateAll: onStop,
    onToggleAutoHover, translating: { done: 1, total: 4 }, autoHover: true,
  }} />);
  expect(screen.getByTestId("trans-lang-zh").getAttribute("aria-pressed")).toBe("false");
  expect(screen.getByTestId("trans-lang-en").getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByTestId("trans-lang-en").classList.contains("on")).toBe(true);
  fireEvent.click(screen.getByTestId("trans-lang-zh"));
  expect(onSwitchLang).toHaveBeenCalledWith("zh");

  const pageBtn = screen.getByRole("button", { name: /翻译中 1\/4/ });
  expect(pageBtn.textContent).toContain("翻译中 1/4…");
  fireEvent.click(pageBtn);
  expect(onTranslatePage).toHaveBeenCalledTimes(1);

  const hoverBtn = screen.getByRole("button", { name: /悬停即译/ });
  expect(hoverBtn.textContent).toBe("悬停即译·开");
  expect(hoverBtn.classList.contains("rd-mini-on")).toBe(true);
  fireEvent.click(hoverBtn);
  expect(onToggleAutoHover).toHaveBeenCalledTimes(1);

  expect(screen.queryByRole("button", { name: "翻译全文" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /停止整篇/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "翻译全文" }));
  expect(onTranslateAll).toHaveBeenCalledTimes(1);

  // translatingAll：隐藏「翻译全文」，出现 danger 停止按钮
  rerender(<Harness extra={{
    translatingAll: true, translating: { done: 2, total: 5 }, onStopTranslateAll: onStop,
  }} />);
  expect(screen.queryByRole("button", { name: "翻译全文" })).toBeNull();
  const stop = screen.getByRole("button", { name: /停止整篇/ });
  expect(stop.className).toBe("mini-btn danger");
  expect(stop.textContent).toContain("停止整篇（2/5）");
  fireEvent.click(stop);
  expect(onStop).toHaveBeenCalledTimes(1);

  // translating 为 null 且 translatingAll：显示 0/0
  rerender(<Harness extra={{ translatingAll: true, translating: null }} />);
  expect(screen.getByRole("button", { name: /停止整篇/ }).textContent).toContain("停止整篇（0/0）");
});

test("view=pdf：隐藏翻译本页/翻译全文/悬停即译，方向分段仍显示", () => {
  render(<Harness initial={{ view: "pdf" }} />);
  expect(screen.queryByRole("button", { name: /翻译本页/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "翻译全文" })).toBeNull();
  expect(screen.queryByRole("button", { name: /悬停即译/ })).toBeNull();
  expect(screen.getByTestId("trans-lang-zh")).toBeTruthy();
  expect(screen.getByTestId("view-pdf").getAttribute("aria-pressed")).toBe("true");
});

test("搜索：页内/全文按钮文案与高亮类、输入框 aria-label/placeholder/受控输入", () => {
  const onToggle = vi.fn();
  const { rerender, container } = render(<Harness extra={{ onToggleSearchMode: onToggle }} />);
  const btn = [...container.querySelectorAll("button")].find((b) => b.textContent!.trim() === "页内")!;
  expect(btn.classList.contains("rd-mini-on")).toBe(false);
  fireEvent.click(btn);
  expect(onToggle).toHaveBeenCalledTimes(1);
  const input = screen.getByLabelText("页内搜索") as HTMLInputElement;
  expect(input.placeholder).toBe("页内搜索…");
  expect(input.value).toBe("");
  fireEvent.change(input, { target: { value: "注意力" } });
  expect(input.value).toBe("注意力");

  rerender(<Harness extra={{ searchMode: "full", onToggleSearchMode: onToggle }} />);
  const fullBtn = [...container.querySelectorAll("button")].find((b) => b.textContent!.trim() === "全文")!;
  expect(fullBtn.classList.contains("rd-mini-on")).toBe(true);
  const fullInput = screen.getByLabelText("全文搜索") as HTMLInputElement;
  expect(fullInput.placeholder).toBe("全文搜索…（≥2 字符，FTS）");
  expect(container.querySelector("input.rd-search")).toBe(fullInput);
});

test("沉浸按钮：文案随 immersive 切换并回调 setImmersive", () => {
  const setImmersive = vi.fn();
  const { rerender } = render(<Harness extra={{ immersive: false, setImmersive }} />);
  const btn = screen.getByTestId("reader-immersive");
  expect(btn.textContent).toContain("沉浸阅读");
  fireEvent.click(btn);
  expect(setImmersive).toHaveBeenLastCalledWith(true);
  rerender(<Harness extra={{ immersive: true, setImmersive }} />);
  expect(screen.getByTestId("reader-immersive").textContent).toContain("退出沉浸");
  fireEvent.click(screen.getByTestId("reader-immersive"));
  expect(setImmersive).toHaveBeenLastCalledWith(false);
});

describe("⋯ 更多菜单", () => {
  const menuProps = () => ({
    onExportDoc: vi.fn(), onExportServerPdf: vi.fn(), onToggleMeta: vi.fn(), onToggleReport: vi.fn(),
  });

  test("打开/关闭与菜单项：导出 MD/HTML/服务端 PDF 原位·双语、文献信息、解析报告（带引擎名）；点击后收起菜单", () => {
    const on = menuProps();
    const { container } = render(<Harness extra={{ ...on, isPaperDoc: true, parseEngine: "mineru" }} />);
    const more = screen.getByTestId("reader-more");
    expect(more.getAttribute("aria-haspopup")).toBe("menu");
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    const pop = screen.getByTestId("reader-more-pop");
    expect(pop.getAttribute("role")).toBe("menu");
    const items = [...pop.querySelectorAll("[role='menuitem']")] as HTMLButtonElement[];
    expect(items.map((b) => b.textContent)).toEqual([
      "导出 MD", "导出 HTML", "导出 PDF（原位）", "导出 PDF（双语）",
      "文献信息", "解析报告 mineru",
    ]);

    fireEvent.click(items[0]);
    expect(on.onExportDoc).toHaveBeenLastCalledWith("md");
    expect(screen.queryByTestId("reader-more-pop")).toBeNull();   // 点击后收起

    fireEvent.click(more);
    fireEvent.click(within(screen.getByTestId("reader-more-pop")).getByRole("menuitem", { name: "导出 HTML" }));
    expect(on.onExportDoc).toHaveBeenLastCalledWith("html");

    fireEvent.click(more);
    fireEvent.click(screen.getByRole("menuitem", { name: "导出 PDF（原位）" }));
    expect(on.onExportServerPdf).toHaveBeenLastCalledWith("overlay");

    fireEvent.click(more);
    fireEvent.click(screen.getByRole("menuitem", { name: "导出 PDF（双语）" }));
    expect(on.onExportServerPdf).toHaveBeenLastCalledWith("bilingual");

    fireEvent.click(more);
    fireEvent.click(screen.getByRole("menuitem", { name: "文献信息" }));
    expect(on.onToggleMeta).toHaveBeenCalledTimes(1);

    fireEvent.click(more);
    fireEvent.click(screen.getByRole("menuitem", { name: /解析报告/ }));
    expect(on.onToggleReport).toHaveBeenCalledTimes(1);
    expect(container.querySelector(".rd-toolbar")).toBeTruthy();
  });

  test("isPaperDoc=false 显示「文档信息」；无 parseEngine 时解析报告无后缀", () => {
    render(<Harness extra={{ isPaperDoc: false, parseEngine: undefined }} initial={{ moreOpen: true }} />);
    const items = [...screen.getByTestId("reader-more-pop").querySelectorAll("[role='menuitem']")];
    expect(items[4].textContent).toBe("文档信息");
    expect(items[5].textContent!.trim()).toBe("解析报告");
  });

  test("exporting 中：导出类菜单项禁用且首项显示「导出中…」，信息/报告项仍可用", () => {
    const on = menuProps();
    render(<Harness extra={{ ...on, exporting: true }} initial={{ moreOpen: true }} />);
    const items = [...screen.getByTestId("reader-more-pop").querySelectorAll("[role='menuitem']")] as HTMLButtonElement[];
    expect(items.slice(0, 4).map((b) => b.disabled)).toEqual([true, true, true, true]);
    expect(items[0].textContent).toBe("导出中…");
    expect(items.slice(4).map((b) => b.disabled)).toEqual([false, false]);
    fireEvent.click(items[4]);
    expect(on.onToggleMeta).toHaveBeenCalledTimes(1);
  });

  test("关闭：Esc、点击菜单外部、点击菜单内部不关、再点触发器切换；关闭时不挂监听", () => {
    render(<Harness />);
    const more = screen.getByTestId("reader-more");
    fireEvent.click(more);
    const pop = screen.getByTestId("reader-more-pop");
    fireEvent.mouseDown(pop);
    expect(screen.getByTestId("reader-more-pop")).toBeTruthy();
    fireEvent.keyDown(document, { key: "a" });
    expect(screen.getByTestId("reader-more-pop")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("reader-more-pop")).toBeNull();

    fireEvent.click(more);
    fireEvent.mouseDown(document.body);
    expect(screen.queryByTestId("reader-more-pop")).toBeNull();

    fireEvent.click(more);
    expect(screen.getByTestId("reader-more-pop")).toBeTruthy();
    fireEvent.click(more);
    expect(screen.queryByTestId("reader-more-pop")).toBeNull();
  });
});
