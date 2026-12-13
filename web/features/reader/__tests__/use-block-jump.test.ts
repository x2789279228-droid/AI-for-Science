/**
 * useBlockJump 单测：钉住两个跳转意图消费 effect 的契约——
 * A（TOC 块级跳转）：意图双门槛（page=目标页 且 loadedPage=目标页数据就绪）才消费；
 *   旧页数据不消费意图（等目标页落数据，防跨页 TOC 失效），用户翻走（page≠目标页）才放弃；
 *   定位优先 section_id、标题前缀兜底（heading 块）、再兜底页首第一块（不静默丢弃）；
 *   pdf 视图走 setFocusBbox（bbox 非 4 元素→undefined），文本视图 60ms 后 scrollIntoView
 *   （flash 同步打点）。
 * D（跨页 pendingBid）：目标块随 pageData 就绪后 60ms scrollIntoView+flash 并清意图；
 *   块未就绪前意图挂起不清空。
 */
import { act, renderHook } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PagePayload, TocEntry } from "../docir-types";
import { useBlockJump } from "../useBlockJump";

const elProto = Element.prototype as unknown as Record<string, unknown>;
const scrollIntoViewMock = vi.fn();
const flashMock = vi.fn();
const setFocusBboxMock = vi.fn();

const origPane: { current: HTMLDivElement | null } = { current: null };
const textPane: { current: HTMLDivElement | null } = { current: null };

const paneWithBids = (bids: string[]): HTMLDivElement => {
  const pane = document.createElement("div");
  for (const bid of bids) {
    const el = document.createElement("span");
    el.dataset.bid = bid;
    pane.appendChild(el);
  }
  return pane;
};

const blocks = (defs: { id: string; type?: string; text?: string; section_id?: string; bbox?: number[] }[]): PagePayload => ({
  blocks: defs.map((d) => ({
    id: d.id, type: d.type ?? "paragraph", text: d.text ?? d.id, page: 0,
    bbox: d.bbox ?? [0, 0, 1, 1], section_path: "", section_id: d.section_id,
  })),
  tables: [], figures: [],
});

interface FixtureProps { view: string; loadedPage: number; pageData: PagePayload | null }

/** 页面侧 page 由组件 state 承载（gotoSection 经 opts.setPage 换页），fixture 用真实 useState 复刻。 */
function Fixture(props: FixtureProps) {
  const [page, setPage] = useState(1);
  return {
    ...useBlockJump({
      view: props.view, page, loadedPage: props.loadedPage, pageData: props.pageData,
      origPaneRef: origPane, textPaneRef: textPane,
      setFocusBbox: setFocusBboxMock, flash: flashMock, setPage,
    }),
    flipPage: setPage,
  };
}

const renderFixture = (initial: FixtureProps) =>
  renderHook((p: FixtureProps) => Fixture(p), { initialProps: initial });

describe("useBlockJump 块级跳转意图", () => {
  beforeEach(() => {
    scrollIntoViewMock.mockReset();
    flashMock.mockReset();
    setFocusBboxMock.mockReset();
    origPane.current = paneWithBids([]);
    textPane.current = paneWithBids([]);
    elProto.scrollIntoView = scrollIntoViewMock;
    vi.useFakeTimers();
  });
  afterEach(() => {
    elProto.scrollIntoView = undefined;
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("A 同页跳转：section_id 命中即 flash + 60ms 后 scrollIntoView，并清空意图", () => {
    textPane.current = paneWithBids(["b1", "b2"]);
    const page1 = blocks([{ id: "b1" }, { id: "b2", section_id: "s2" }]);
    const { result } = renderFixture({ view: "text", loadedPage: 1, pageData: page1 });
    const sec: TocEntry = { level: 1, title: "方法", page: 0, id: "s2" };   // 0 基 → 人读第 1 页=当前页
    act(() => { result.current.gotoSection(sec); });
    expect(flashMock).toHaveBeenCalledWith("b2");           // flash 同步打点
    expect(result.current.pendingSection).toBeNull();       // 意图已被消费（60ms 只延迟滚动）
    act(() => { vi.advanceTimersByTime(60); });
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(scrollIntoViewMock).toHaveBeenCalledWith({ block: "center", behavior: "smooth" });
    expect(result.current.pendingSection).toBeNull();
  });

  it("A 跨页跳转双门槛：目标页数据未就绪不消费意图；落数据后定位（跨页 TOC 修复口径）", () => {
    textPane.current = paneWithBids(["b2"]);
    const page1 = blocks([{ id: "b1" }]);
    const page2 = blocks([{ id: "b2", section_id: "s9" }]);
    const { result, rerender } = renderFixture({ view: "text", loadedPage: 1, pageData: page1 });
    act(() => { result.current.gotoSection({ level: 1, title: "结论", page: 1, id: "s9" }); });   // → 人读第 2 页
    act(() => { vi.advanceTimersByTime(300); });
    expect(result.current.pendingSection).not.toBeNull();   // page 已=2 但 loadedPage 仍=1 → 意图挂起
    expect(flashMock).not.toHaveBeenCalled();
    rerender({ view: "text", loadedPage: 2, pageData: page2 });   // 目标页落数据
    act(() => { vi.advanceTimersByTime(60); });
    expect(flashMock).toHaveBeenCalledWith("b2");
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(result.current.pendingSection).toBeNull();
  });

  it("A section_id 未命中 → 标题前缀兜底命中 heading 块", () => {
    textPane.current = paneWithBids(["h1"]);
    const pageData = blocks([
      { id: "h1", type: "heading", text: "实验设置与细节" },
      { id: "p1", text: "正文" },
    ]);
    const { result } = renderFixture({ view: "text", loadedPage: 1, pageData });
    act(() => { result.current.gotoSection({ level: 2, title: "实验设置", page: 0, id: "s_missing" }); });
    expect(flashMock).toHaveBeenCalledWith("h1");
    act(() => { vi.advanceTimersByTime(60); });
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(result.current.pendingSection).toBeNull();
  });

  it("A section_id 与标题前缀均未命中 → 兜底页首第一块，不静默丢弃", () => {
    textPane.current = paneWithBids(["first"]);
    const pageData = blocks([{ id: "first" }, { id: "h", type: "heading", text: "无关标题" }]);
    const { result } = renderFixture({ view: "text", loadedPage: 1, pageData });
    act(() => { result.current.gotoSection({ level: 1, title: "不存在", page: 0, id: "sx" }); });
    expect(flashMock).toHaveBeenCalledWith("first");
    act(() => { vi.advanceTimersByTime(60); });
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(result.current.pendingSection).toBeNull();
  });

  it("A 用户已翻走（page≠目标页）→ 放弃跳转意图，不定位不 flash", () => {
    const page1 = blocks([{ id: "b1" }]);
    const { result } = renderFixture({ view: "text", loadedPage: 1, pageData: page1 });
    act(() => { result.current.gotoSection({ level: 1, title: "结论", page: 1, id: "s9" }); });   // 目标第 2 页
    act(() => { result.current.flipPage(3); });               // 用户翻到第 3 页
    act(() => { vi.advanceTimersByTime(300); });
    expect(result.current.pendingSection).toBeNull();
    expect(flashMock).not.toHaveBeenCalled();
    expect(scrollIntoViewMock).not.toHaveBeenCalled();
  });

  it("A pdf 视图：定位走 setFocusBbox（bbox 非 4 元素 → undefined），不滚动不 flash", () => {
    const pageData = blocks([
      { id: "b1", section_id: "s1", bbox: [0, 0, 1, 1] },
      { id: "b2", section_id: "s2", bbox: [1, 2, 3] },
    ]);
    const { result } = renderFixture({ view: "pdf", loadedPage: 1, pageData });
    act(() => { result.current.gotoSection({ level: 1, title: "甲", page: 0, id: "s1" }); });
    expect(setFocusBboxMock).toHaveBeenCalledWith([0, 0, 1, 1]);
    expect(result.current.pendingSection).toBeNull();
    act(() => { result.current.gotoSection({ level: 1, title: "乙", page: 0, id: "s2" }); });
    expect(setFocusBboxMock).toHaveBeenLastCalledWith(undefined);
    expect(flashMock).not.toHaveBeenCalled();
    expect(scrollIntoViewMock).not.toHaveBeenCalled();
  });

  it("D pendingBid：目标块未就绪意图挂起；随 pageData 就绪后 60ms 定位+flash 并清意图", () => {
    textPane.current = paneWithBids(["bx"]);
    const page1 = blocks([{ id: "b1" }]);
    const page2 = blocks([{ id: "bx" }]);
    const { result, rerender } = renderFixture({ view: "text", loadedPage: 1, pageData: page1 });
    act(() => { result.current.setPendingBid("bx"); });
    act(() => { vi.advanceTimersByTime(300); });
    expect(flashMock).not.toHaveBeenCalled();               // 块未就绪 → 挂起
    expect(result.current.pendingBid).toBe("bx");
    rerender({ view: "text", loadedPage: 2, pageData: page2 });
    act(() => { vi.advanceTimersByTime(60); });
    expect(flashMock).toHaveBeenCalledWith("bx");
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(scrollIntoViewMock).toHaveBeenCalledWith({ block: "center", behavior: "smooth" });
    expect(result.current.pendingBid).toBeNull();
  });
});
