/**
 * useConfirmDialog 单测：钉住 window.confirm 的 Promise 化契约——
 * askConfirm(opts) 挂起并置 confirmState（title/desc/confirmLabel/danger 原样透传）；
 * settleConfirm(ok) 以点击结果结算最近一次询问并收起面板（与原同步返回值语义一致）；
 * 无挂起询问时 settleConfirm 是安全空操作；重复 ask 覆盖 resolver——旧询问不再被
 * settle（现状契约，防误加队列/合并逻辑）。
 */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useConfirmDialog } from "../useConfirmDialog";

describe("useConfirmDialog 受控确认对话框", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("askConfirm 置 confirmState 并挂起；settleConfirm(true) 以 true 结算并收起", async () => {
    const { result } = renderHook(() => useConfirmDialog());
    expect(result.current.confirmState).toBeNull();
    let p!: Promise<boolean>;
    act(() => { p = result.current.askConfirm({ title: "删除批注？", desc: "不可撤销", confirmLabel: "删除", danger: true }); });
    expect(result.current.confirmState).toEqual({ title: "删除批注？", desc: "不可撤销", confirmLabel: "删除", danger: true });
    let settled: boolean | undefined;
    void p.then((v) => { settled = v; });
    await act(async () => {});
    expect(settled).toBeUndefined();          // 点击前保持挂起
    let out!: boolean;
    act(() => { result.current.settleConfirm(true); });
    await act(async () => { out = await p; });
    expect(out).toBe(true);
    expect(result.current.confirmState).toBeNull();
  });

  it("settleConfirm(false) 以 false 结算——与原 confirm 的取消语义一致", async () => {
    const { result } = renderHook(() => useConfirmDialog());
    let p!: Promise<boolean>;
    act(() => { p = result.current.askConfirm({ title: "清空缓存？", desc: "" }); });
    expect(result.current.confirmState).toEqual({ title: "清空缓存？", desc: "" });
    let out!: boolean;
    act(() => { result.current.settleConfirm(false); });
    await act(async () => { out = await p; });
    expect(out).toBe(false);
    expect(result.current.confirmState).toBeNull();
  });

  it("无挂起询问时 settleConfirm 是安全空操作（不抛错、不动状态）", () => {
    const { result } = renderHook(() => useConfirmDialog());
    act(() => { expect(() => result.current.settleConfirm(false)).not.toThrow(); });
    expect(result.current.confirmState).toBeNull();
  });

  it("重复 ask 覆盖 resolver：settle 只结算最近一次，旧询问不再结算（现状契约）", async () => {
    const { result } = renderHook(() => useConfirmDialog());
    let p1!: Promise<boolean>;
    let p2!: Promise<boolean>;
    act(() => { p1 = result.current.askConfirm({ title: "第一问", desc: "" }); });
    act(() => { p2 = result.current.askConfirm({ title: "第二问", desc: "" }); });
    expect(result.current.confirmState?.title).toBe("第二问");   // 面板切到最新询问
    let settled1 = false;
    void p1.then(() => { settled1 = true; });
    let out2!: boolean;
    act(() => { result.current.settleConfirm(true); });
    await act(async () => { out2 = await p2; });
    expect(out2).toBe(true);
    await act(async () => {});
    expect(settled1).toBe(false);             // 旧 resolver 已被覆盖 → 旧询问不被结算
  });
});
