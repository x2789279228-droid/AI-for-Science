/**
 * useReaderShortcuts 单测：钉住阅读器键盘快捷键契约——
 * ① ←/→ 翻页走 setState updater 且带边界 clamp（[1, outline.pages 末元素+1]）并
 *    preventDefault；② j/k 前后块步进（j=+1，k=-1）；③ t 仅非 pdf 视图触发本页翻译；
 * ④ / preventDefault 并聚焦搜索框；⑤ Esc：输入态仅失焦，非输入态清
 *    sel/hoverTrans/showMeta/showReport；⑥ 输入控件聚焦时不拦截其余快捷键；
 * ⑦ effect 无依赖数组——每次渲染重挂，按键走最新闭包（旧回调不再触发）。
 */
import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { OutlinePayload } from "../docir-types";
import type { ShortcutOpts } from "../useReaderShortcuts";
import { useReaderShortcuts } from "../useReaderShortcuts";

const outlinePayload: OutlinePayload = {
  meta: { title: "t", arxiv_id: "", page_count: 3 },
  toc: [], references: [], figures: [], pages: [0, 1, 2],   // 末元素 2 → 人读总页数 3
  block_count: 0, tables_count: 0,
};

const makeOpts = (over: Partial<ShortcutOpts> = {}): ShortcutOpts => ({
  outline: outlinePayload,
  view: "text",
  stepBlock: vi.fn(),
  translatePage: vi.fn(),
  searchInputRef: { current: null },
  setSel: vi.fn(), setHoverTrans: vi.fn(), setShowMeta: vi.fn(), setShowReport: vi.fn(),
  setPage: vi.fn(),
  ...over,
});

const press = (key: string, target?: EventTarget) => {
  const ev = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
  (target ?? window).dispatchEvent(ev);
  return ev;
};

const pageUpdater = (mock: ReturnType<typeof vi.fn>): ((p: number) => number) =>
  mock.mock.lastCall?.[0] as (p: number) => number;

describe("useReaderShortcuts 阅读器键盘快捷键", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("←/→：翻页 updater 带 clamp（首页不下探、尾页不越界）并 preventDefault", () => {
    const setPage = vi.fn();
    const { rerender } = renderHook((p: ShortcutOpts) => useReaderShortcuts(p), { initialProps: makeOpts({ setPage }) });
    const left = press("ArrowLeft");
    expect(left.defaultPrevented).toBe(true);
    expect(pageUpdater(setPage)(3)).toBe(2);
    expect(pageUpdater(setPage)(1)).toBe(1);        // 第 1 页不再前翻
    const right = press("ArrowRight");
    expect(right.defaultPrevented).toBe(true);
    expect(pageUpdater(setPage)(2)).toBe(3);
    expect(pageUpdater(setPage)(5)).toBe(3);        // 总 3 页，不再后翻
    rerender(makeOpts({ setPage }));
  });

  it("j/k：前后块步进（j=+1，k=-1）", () => {
    const stepBlock = vi.fn();
    renderHook((p: ShortcutOpts) => useReaderShortcuts(p), { initialProps: makeOpts({ stepBlock }) });
    press("j");
    press("k");
    expect(stepBlock).toHaveBeenCalledTimes(2);
    expect(stepBlock).toHaveBeenNthCalledWith(1, 1);
    expect(stepBlock).toHaveBeenNthCalledWith(2, -1);
  });

  it("t：非 pdf 视图触发本页翻译；pdf 视图不触发", () => {
    const translatePage = vi.fn();
    const { rerender } = renderHook((p: ShortcutOpts) => useReaderShortcuts(p), {
      initialProps: makeOpts({ view: "text", translatePage }),
    });
    press("t");
    expect(translatePage).toHaveBeenCalledTimes(1);
    rerender(makeOpts({ view: "pdf", translatePage }));
    press("t");
    expect(translatePage).toHaveBeenCalledTimes(1);   // pdf 视图下不再增加
  });

  it("/: preventDefault 并聚焦搜索框", () => {
    const input = document.createElement("input");
    const focusSpy = vi.spyOn(input, "focus").mockImplementation(() => {});
    renderHook((p: ShortcutOpts) => useReaderShortcuts(p), {
      initialProps: makeOpts({ searchInputRef: { current: input } }),
    });
    const ev = press("/");
    expect(ev.defaultPrevented).toBe(true);
    expect(focusSpy).toHaveBeenCalledTimes(1);
  });

  it("Esc：非输入态清 sel/hoverTrans/showMeta/showReport；输入态仅失焦", () => {
    const o = makeOpts({});
    renderHook((p: ShortcutOpts) => useReaderShortcuts(p), { initialProps: o });
    press("Escape");
    expect(o.setSel).toHaveBeenCalledWith(null);
    expect(o.setHoverTrans).toHaveBeenCalledWith(null);
    expect(o.setShowMeta).toHaveBeenCalledWith(false);
    expect(o.setShowReport).toHaveBeenCalledWith(false);

    const input = document.createElement("input");
    document.body.appendChild(input);
    const blurSpy = vi.spyOn(input, "blur").mockImplementation(() => {});
    press("Escape", input);
    expect(blurSpy).toHaveBeenCalledTimes(1);
    expect(o.setSel).toHaveBeenCalledTimes(1);   // 输入态不重复清全局态
  });

  it("输入控件聚焦时其余快捷键不拦截（不 preventDefault、不触发动作）", () => {
    const o = makeOpts({});
    renderHook((p: ShortcutOpts) => useReaderShortcuts(p), { initialProps: o });
    const input = document.createElement("input");
    document.body.appendChild(input);
    const searchInput = document.createElement("input");
    const focusSpy = vi.spyOn(searchInput, "focus").mockImplementation(() => {});
    o.searchInputRef = { current: searchInput };
    const ev = press("j", input);
    expect(ev.defaultPrevented).toBe(false);
    expect(o.stepBlock).not.toHaveBeenCalled();
    press("ArrowLeft", input);
    expect(o.setPage).not.toHaveBeenCalled();
    press("t", input);
    expect(o.translatePage).not.toHaveBeenCalled();
    press("/", input);
    expect(focusSpy).not.toHaveBeenCalled();   // / 也被输入态短路，不聚焦搜索框
  });

  it("effect 无依赖数组：每次渲染重挂，按键走最新闭包（旧回调不再触发）", () => {
    const stepA = vi.fn();
    const stepB = vi.fn();
    const { rerender } = renderHook((p: ShortcutOpts) => useReaderShortcuts(p), {
      initialProps: makeOpts({ stepBlock: stepA }),
    });
    rerender(makeOpts({ stepBlock: stepB }));
    press("j");
    expect(stepB).toHaveBeenCalledTimes(1);
    expect(stepA).not.toHaveBeenCalled();
  });
});
