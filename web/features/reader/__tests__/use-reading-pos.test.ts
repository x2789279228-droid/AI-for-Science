/**
 * useReadingPos 单测：钉住续读恢复与阅读位置写档契约——
 * ① 恢复是 outline 首达一次性判定：存档页合法（1<page≤总页数=pages 末元素+1）才
 *    setPage/setView/showToast（toast 文案含页码）；存档无 view 只恢复页码；
 * ② ?page= 深链优先：urlPage>0 时无视存档，恢复判定直接放行；
 * ③ 损坏 JSON 静默忽略（不抛错不恢复）；
 * ④ 写档必须在恢复判定完成后才开始（outline 未达不写，防首帧覆盖存档）；
 *    键名 rdpos:{id}，值 {page, view, ts}，随 page/view 变化更新。
 */
import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { OutlinePayload, ViewMode } from "../docir-types";
import { useReadingPos } from "../useReadingPos";

const outline = (pageCount: number): OutlinePayload => ({
  meta: { title: "t", arxiv_id: "", page_count: pageCount },
  toc: [], references: [], figures: [],
  pages: Array.from({ length: pageCount }, (_, i) => i),
  block_count: 0, tables_count: 0,
});

const KEY = "rdpos:p_a";

interface PosProps { id: string; outline: OutlinePayload | null; urlPage: number; page: number; view: ViewMode }

const renderPos = (initial: PosProps) => {
  const setPage = vi.fn();
  const setView = vi.fn();
  const showToast = vi.fn();
  const utils = renderHook(
    (p: PosProps) => useReadingPos(p.id, p.outline, p.urlPage, p.page, p.view, setPage, setView, showToast),
    { initialProps: initial },
  );
  return { ...utils, setPage, setView, showToast };
};

describe("useReadingPos 续读恢复与写档", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("有合法存档 → outline 首达即恢复页码与视图并 toast（文案含页码）", () => {
    localStorage.setItem(KEY, JSON.stringify({ page: 4, view: "bilingual", ts: 1 }));
    const u = renderPos({ id: "p_a", outline: outline(6), urlPage: 0, page: 1, view: "text" });
    expect(u.setPage).toHaveBeenCalledTimes(1);
    expect(u.setPage).toHaveBeenCalledWith(4);
    expect(u.setView).toHaveBeenCalledWith("bilingual");
    expect(u.showToast).toHaveBeenCalledTimes(1);
    expect(u.showToast).toHaveBeenCalledWith("已恢复上次阅读位置：第 4 页");
  });

  it("存档页越界（>总页数）或 ≤1 → 不恢复不提示", () => {
    localStorage.setItem(KEY, JSON.stringify({ page: 7 }));   // 总 6 页
    let u = renderPos({ id: "p_a", outline: outline(6), urlPage: 0, page: 1, view: "text" });
    expect(u.setPage).not.toHaveBeenCalled();
    expect(u.showToast).not.toHaveBeenCalled();

    localStorage.setItem(KEY, JSON.stringify({ page: 1 }));   // 首页无恢复价值
    u = renderPos({ id: "p_a", outline: outline(6), urlPage: 0, page: 1, view: "text" });
    expect(u.setPage).not.toHaveBeenCalled();
    expect(u.setView).not.toHaveBeenCalled();
  });

  it("存档页恰为最后一页 → 恢复；存档无 view → 只恢复页码不动视图", () => {
    localStorage.setItem(KEY, JSON.stringify({ page: 6 }));   // 边界：恰为 maxPage
    let u = renderPos({ id: "p_a", outline: outline(6), urlPage: 0, page: 1, view: "text" });
    expect(u.setPage).toHaveBeenCalledWith(6);
    expect(u.setView).not.toHaveBeenCalled();

    localStorage.setItem(KEY, JSON.stringify({ page: 3 }));
    u = renderPos({ id: "p_a", outline: outline(6), urlPage: 0, page: 1, view: "text" });
    expect(u.setPage).toHaveBeenCalledWith(3);
    expect(u.setView).not.toHaveBeenCalled();
  });

  it("?page= 深链优先：urlPage>0 时有存档也不恢复", () => {
    localStorage.setItem(KEY, JSON.stringify({ page: 4, view: "pdf", ts: 1 }));
    const u = renderPos({ id: "p_a", outline: outline(6), urlPage: 5, page: 1, view: "text" });
    expect(u.setPage).not.toHaveBeenCalled();
    expect(u.setView).not.toHaveBeenCalled();
    expect(u.showToast).not.toHaveBeenCalled();
  });

  it("存档损坏（非法 JSON）→ 静默忽略，不抛错不恢复", () => {
    localStorage.setItem(KEY, "{oops");
    const u = renderPos({ id: "p_a", outline: outline(6), urlPage: 0, page: 1, view: "text" });
    expect(u.setPage).not.toHaveBeenCalled();
    expect(u.showToast).not.toHaveBeenCalled();
  });

  it("恢复判定完成前不写档；判定后按 rdpos:{id} 写 {page, view, ts} 并随翻页更新", () => {
    const { rerender } = renderHook(
      (p: PosProps) => useReadingPos(p.id, p.outline, p.urlPage, p.page, p.view, vi.fn(), vi.fn(), vi.fn()),
      { initialProps: { id: "p_a", outline: null as OutlinePayload | null, urlPage: 0, page: 1, view: "text" as ViewMode } },
    );
    rerender({ id: "p_a", outline: null, urlPage: 0, page: 3, view: "text" });   // outline 未达：翻页也不写
    expect(localStorage.getItem(KEY)).toBeNull();
    rerender({ id: "p_a", outline: outline(6), urlPage: 0, page: 3, view: "text" });   // 判定完成 → 开写
    const first = JSON.parse(localStorage.getItem(KEY) ?? "null") as { page: number; view: string; ts: number } | null;
    expect(first).not.toBeNull();
    expect(first?.page).toBe(3);
    expect(first?.view).toBe("text");
    expect(typeof first?.ts).toBe("number");
    rerender({ id: "p_a", outline: outline(6), urlPage: 0, page: 5, view: "pdf" });
    const second = JSON.parse(localStorage.getItem(KEY) ?? "null") as { page: number; view: string } | null;
    expect(second?.page).toBe(5);
    expect(second?.view).toBe("pdf");
  });
});
