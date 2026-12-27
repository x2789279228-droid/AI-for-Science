/**
 * useFitWidth Hook 本体单测（use-fit-width.test.ts 只覆盖了两个纯函数，这里补 21–65 行）：
 * 首次挂载同步测量（getComputedStyle 左右 padding 扣除、向下取整）、self=false 测父元素 /
 * self=true 测自身、ref 为 null 不抛返回 null、ResizeObserver 回调经 rAF 节流合并、
 * 差值 <2px 不更新、enabled=false 不测量不订阅、window.resize 事件路径、
 * 卸载清理（disconnect / 移除 resize 监听 / 取消在飞 rAF）、无 ResizeObserver 环境降级。
 * jsdom 无布局：clientWidth 与 getComputedStyle 打桩，ResizeObserver / rAF 全部替身。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useFitWidth } from "../useFitWidth";

// ---- 布局桩：元素 clientWidth 与 getComputedStyle 的 padding ----
const paddingMap = new WeakMap<Element, { left: string; right: string }>();
let gcsSpy: ReturnType<typeof vi.spyOn>;

function setClientWidth(el: HTMLElement, width: number): void {
  Object.defineProperty(el, "clientWidth", { configurable: true, value: width });
}

function mkEl(width: number, padL = "0px", padR = "0px"): HTMLDivElement {
  const el = document.createElement("div");
  setClientWidth(el, width);
  paddingMap.set(el, { left: padL, right: padR });
  return el;
}

/** 建一对父子元素：self=false 时测父元素，self=true 时测子元素自身。 */
function mkPair(parentWidth: number, childWidth: number, padL = "0px", padR = "0px") {
  const parent = mkEl(parentWidth, padL, padR);
  const child = mkEl(childWidth);
  parent.appendChild(child);
  return { parent, child };
}

// ---- ResizeObserver 替身 ----
class ROStub {
  static instances: ROStub[] = [];
  observed: Element[] = [];
  disconnected = false;
  constructor(public cb: ResizeObserverCallback) {
    ROStub.instances.push(this);
  }
  observe(el: Element): void { this.observed.push(el); }
  unobserve(_el: Element): void { /* 无操作 */ }
  disconnect(): void { this.disconnected = true; }
  fire(): void {
    this.cb([], this as unknown as ResizeObserver);
  }
}

// ---- rAF 替身（手动逐帧驱动） ----
let rafQueue: Array<{ id: number; cb: FrameRequestCallback }> = [];
let rafSeq = 0;
let rafSpy: ReturnType<typeof vi.fn>;
let cancelSpy: ReturnType<typeof vi.fn>;

function installRaf(): void {
  rafQueue = [];
  rafSeq = 0;
  rafSpy = vi.fn((cb: FrameRequestCallback) => {
    const id = ++rafSeq;
    rafQueue.push({ id, cb });
    return id;
  });
  cancelSpy = vi.fn((id: number) => {
    rafQueue = rafQueue.filter((f) => f.id !== id);
  });
  vi.stubGlobal("requestAnimationFrame", rafSpy);
  vi.stubGlobal("cancelAnimationFrame", cancelSpy);
}

function flushRaf(): void {
  act(() => {
    const q = rafQueue;
    rafQueue = [];
    for (const f of q) f.cb(16);
  });
}

function fireResize(): void {
  act(() => { window.dispatchEvent(new Event("resize")); });
}

beforeEach(() => {
  ROStub.instances = [];
  installRaf();
  vi.stubGlobal("ResizeObserver", ROStub as unknown as typeof ResizeObserver);
  gcsSpy = vi.spyOn(window, "getComputedStyle").mockImplementation((el: Element) => {
    const p = paddingMap.get(el);
    return {
      paddingLeft: p?.left ?? "0px", paddingRight: p?.right ?? "0px",
    } as unknown as CSSStyleDeclaration;
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("useFitWidth Hook", () => {
  it("首次挂载同步测量：self=false 测父元素，扣左右 padding 并向下取整", () => {
    const { parent, child } = mkPair(534.8, 999, "6.4px", "1.6px");
    const ref = { current: child as HTMLElement | null };
    const { result } = renderHook(() => useFitWidth(ref, true));

    expect(result.current).toBe(526);                      // floor(534.8 - (6.4 + 1.6))
    expect(gcsSpy).toHaveBeenCalledWith(parent);
    expect(ROStub.instances).toHaveLength(1);
    expect(ROStub.instances[0].observed).toEqual([parent]);
  });

  it("self=true 测自身内容宽；padding 非数字 / 负数按 0 兜底；padding 超过宽度 / 0 宽保持 null", () => {
    const { parent, child } = mkPair(999, 300.7);
    paddingMap.set(child, { left: "2px", right: "3px" });
    const refSelf = { current: child as HTMLElement | null };
    const self = renderHook(() => useFitWidth(refSelf, true, true));
    expect(self.result.current).toBe(295);                 // floor(300.7 - 5)
    expect(gcsSpy).toHaveBeenLastCalledWith(child);
    expect(ROStub.instances[0].observed).toEqual([child]); // self=true observe 自身

    // paddingLeft 非数字 → 0；paddingRight 负数 → innerContentWidth 内 max(0, padX) 保底 0
    const odd = mkEl(200.9, "auto", "-5px");
    const rOdd = renderHook(() => useFitWidth({ current: odd }, true, true));
    expect(rOdd.result.current).toBe(200);                 // floor(200.9 - max(0, 0-5))

    // padding 超过 clientWidth → 内容宽 0 → 不写入（保持 null）
    const tiny = mkEl(10, "30px", "5px");
    const rTiny = renderHook(() => useFitWidth({ current: tiny }, true, true));
    expect(rTiny.result.current).toBeNull();

    // clientWidth=0 同样不写入
    const zero = mkEl(0);
    const rZero = renderHook(() => useFitWidth({ current: zero }, true, true));
    expect(rZero.result.current).toBeNull();

    void parent;
  });

  it("ref 为 null / self=false 但无父元素：不抛、返回 null、不测量不建 observer", () => {
    expect(() => renderHook(() => useFitWidth({ current: null }, true))).not.toThrow();
    const rNull = renderHook(() => useFitWidth({ current: null }, true));
    expect(rNull.result.current).toBeNull();
    expect(gcsSpy).not.toHaveBeenCalled();
    expect(ROStub.instances).toHaveLength(0);

    // 未挂到任何父节点的游离元素：parentElement=null
    const orphan = mkEl(400);
    const rOrphan = renderHook(() => useFitWidth({ current: orphan }, true));
    expect(rOrphan.result.current).toBeNull();
    expect(gcsSpy).not.toHaveBeenCalled();
    expect(ROStub.instances).toHaveLength(0);
  });

  it("ResizeObserver 回调经 rAF 节流合并：连续多次触发只测量一次，rAF 后才落值", () => {
    const { parent, child } = mkPair(500, 100);
    const ref = { current: child as HTMLElement | null };
    const { result } = renderHook(() => useFitWidth(ref, true));
    expect(result.current).toBe(500);
    const ro = ROStub.instances[0];
    const gcsAfterMount = gcsSpy.mock.calls.length;

    setClientWidth(parent, 600);
    act(() => { ro.fire(); ro.fire(); ro.fire(); });      // 三次触发：前后两次被 cancel
    expect(rafSpy).toHaveBeenCalledTimes(3);
    expect(cancelSpy).toHaveBeenCalledTimes(2);
    expect(rafQueue).toHaveLength(1);
    expect(result.current).toBe(500);                     // rAF 未跑：尚未测量/更新

    flushRaf();
    expect(result.current).toBe(600);
    expect(gcsSpy.mock.calls.length).toBe(gcsAfterMount + 1);   // 合并后只测一次
  });

  it("差值 < 2px 不更新（返回值保持不变）；≥ 2px 才更新", () => {
    const { parent, child } = mkPair(500, 0);
    const ref = { current: child as HTMLElement | null };
    const { result } = renderHook(() => useFitWidth(ref, true));
    const initial = result.current;
    expect(initial).toBe(500);

    const trigger = (w: number) => {
      setClientWidth(parent, w);
      fireResize();
      flushRaf();
    };

    trigger(501);                                         // 差 1px → 不更新
    expect(result.current).toBe(500);
    expect(Object.is(result.current, initial)).toBe(true);

    trigger(499);                                         // 与 500 差 1px → 仍不更新
    expect(result.current).toBe(500);

    trigger(502);                                         // 差 2px → 更新
    expect(result.current).toBe(502);

    trigger(503);                                         // 与 502 差 1px → 保持
    expect(result.current).toBe(502);
    trigger(504);                                         // 差 2px → 更新
    expect(result.current).toBe(504);
  });

  it("enabled=false：不测量、不订阅；切 true 后立即测量，再切 false 清理", () => {
    const { parent, child } = mkPair(480, 0);
    const ref = { current: child as HTMLElement | null };
    const addSpy = vi.spyOn(window, "addEventListener");
    const removeSpy = vi.spyOn(window, "removeEventListener");
    const { result, rerender } = renderHook(
      ({ enabled }: { enabled: boolean }) => useFitWidth(ref, enabled),
      { initialProps: { enabled: false } },
    );

    expect(result.current).toBeNull();
    expect(gcsSpy).not.toHaveBeenCalled();
    expect(ROStub.instances).toHaveLength(0);
    expect(addSpy.mock.calls.filter((c) => c[0] === "resize")).toHaveLength(0);

    rerender({ enabled: true });
    expect(result.current).toBe(480);
    expect(gcsSpy).toHaveBeenCalledTimes(1);
    expect(ROStub.instances).toHaveLength(1);
    const resizeAdd = addSpy.mock.calls.filter((c) => c[0] === "resize");
    expect(resizeAdd).toHaveLength(1);
    const handler = resizeAdd[0][1] as EventListener;

    rerender({ enabled: false });                         // cleanup：断 observer + 移除监听
    expect(ROStub.instances[0].disconnected).toBe(true);
    expect(removeSpy).toHaveBeenCalledWith("resize", handler);
    expect(result.current).toBe(480);                     // 已测宽度保留，不闪回 null
    void parent;
  });

  it("window.resize 事件路径：经 rAF 节流测量（含 padding 变化）；多次触发合并", () => {
    const { parent, child } = mkPair(500, 0);
    const ref = { current: child as HTMLElement | null };
    const { result } = renderHook(() => useFitWidth(ref, true));
    expect(result.current).toBe(500);

    setClientWidth(parent, 640);
    paddingMap.set(parent, { left: "10px", right: "0px" });
    fireResize();
    fireResize();
    expect(rafSpy).toHaveBeenCalledTimes(2);
    expect(cancelSpy).toHaveBeenCalledTimes(1);
    expect(result.current).toBe(500);                     // 尚未到帧

    flushRaf();
    expect(result.current).toBe(630);                     // floor(640 - 10)
  });

  it("卸载：disconnect 被调用、resize 监听被移除、在飞 rAF 被取消；之后事件不再生效", () => {
    const { parent, child } = mkPair(500, 0);
    const ref = { current: child as HTMLElement | null };
    const addSpy = vi.spyOn(window, "addEventListener");
    const removeSpy = vi.spyOn(window, "removeEventListener");
    const { result, unmount } = renderHook(() => useFitWidth(ref, true));
    const handler = addSpy.mock.calls.filter((c) => c[0] === "resize")[0][1] as EventListener;
    const ro = ROStub.instances[0];

    setClientWidth(parent, 700);
    fireResize();                                         // 排一个尚未执行的 rAF（id=1）
    expect(rafQueue).toHaveLength(1);
    const pendingId = rafQueue[0].id;

    act(() => { unmount(); });
    expect(cancelSpy).toHaveBeenCalledWith(pendingId);    // 在飞 rAF 取消
    expect(ro.disconnected).toBe(true);
    expect(removeSpy).toHaveBeenCalledWith("resize", handler);
    expect(rafQueue).toHaveLength(0);

    const callsAfterUnmount = rafSpy.mock.calls.length;
    fireResize();                                         // 监听已移除：不再排帧
    expect(rafSpy.mock.calls.length).toBe(callsAfterUnmount);
    expect(result.current).toBe(500);
  });

  it("卸载时没有在飞 rAF：不调用 cancelAnimationFrame，清理照常完成", () => {
    const { child } = mkPair(500, 0);
    const { unmount } = renderHook(() => useFitWidth({ current: child }, true));
    const ro = ROStub.instances[0];
    unmount();
    expect(cancelSpy).not.toHaveBeenCalled();
    expect(ro.disconnected).toBe(true);
  });

  it("环境无 ResizeObserver：不订阅，但 window.resize 监听仍能触发测量", () => {
    vi.stubGlobal("ResizeObserver", undefined);
    const { parent, child } = mkPair(500, 0);
    const { result } = renderHook(() => useFitWidth({ current: child }, true));
    expect(result.current).toBe(500);
    expect(rafSpy).not.toHaveBeenCalled();

    setClientWidth(parent, 720);
    fireResize();
    flushRaf();
    expect(result.current).toBe(720);
  });

  it("回调到达时 ref 已置空：measureNow 早退不更新（不抛）", () => {
    const { parent, child } = mkPair(500, 0);
    const ref = { current: child as HTMLElement | null };
    const { result } = renderHook(() => useFitWidth(ref, true));
    expect(result.current).toBe(500);
    const ro = ROStub.instances[0];

    ref.current = null;
    setClientWidth(parent, 900);
    act(() => { ro.fire(); });
    flushRaf();
    expect(result.current).toBe(500);                      // host()=null → 不测量
  });
});
