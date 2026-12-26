import { describe, expect, it } from "vitest";
import { midlinePage, pageScrollTop, pageWindow } from "../pdf-scroller";

describe("P2-2 pdf-scroller 纯函数", () => {
  it("pageWindow: 当前页 ±1 且钳制在 1..total（只渲染邻近页）", () => {
    expect(pageWindow(1, 10)).toEqual([1, 2]);
    expect(pageWindow(5, 10)).toEqual([4, 5, 6]);
    expect(pageWindow(10, 10)).toEqual([9, 10]);
    expect(pageWindow(1, 1)).toEqual([1]);
    expect(pageWindow(999, 10)).toEqual([9, 10]);
    expect(pageWindow(0, 3)).toEqual([1, 2]);
    expect(pageWindow(4, 10, 0)).toEqual([4]);
  });

  it("midlinePage: 中线落在页内取该页；落间隙取中心最近页；空/零高返回 null", () => {
    const rects = [
      { page: 2, top: -100, bottom: 100 },
      { page: 3, top: 120, bottom: 320 },
      { page: 4, top: 332, bottom: 532 },
    ];
    expect(midlinePage(rects, 0)).toBe(2);
    expect(midlinePage(rects, 109)).toBe(2);     // 间隙 100..120：109 离页 2 中心更近
    expect(midlinePage(rects, 111)).toBe(3);     // 111 离页 3 中心更近
    expect(midlinePage(rects, 400)).toBe(4);     // 中线在 4 页内
    expect(midlinePage([], 0)).toBeNull();
    expect(midlinePage([{ page: 1, top: 0, bottom: 0 }], 0)).toBeNull();
  });

  it("pageScrollTop: 页顶留 8px 余量；给 bbox 时把块顶部滚到视口中部", () => {
    expect(pageScrollTop(1000, 800, 600)).toBe(992);
    expect(pageScrollTop(0, 800, 600)).toBe(0);
    // bbox y0=0.5 → 1000+400 - 300 = 1100
    expect(pageScrollTop(1000, 800, 600, [0.1, 0.5, 0.9, 0.6])).toBe(1100);
    // bbox 越界钳制到页内
    expect(pageScrollTop(1000, 800, 600, [0, -1, 1, 0])).toBe(700);
    expect(pageScrollTop(1000, 800, 600, [0, 2, 1, 2])).toBe(1500);
  });
});
