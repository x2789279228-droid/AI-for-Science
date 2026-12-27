/**
 * graph/TimeMachine：星图时间机（双滑块年份窗 + 播放/暂停 + 累计/区间模式 + 重置 + 统计行）。
 * 覆盖：边界缺失/倒挂不渲染；默认与已选区间的滑块值、标签、统计文案与 aria；
 * 拖滑块夹取与停播；重置；模式切换停播；累计模式从默认状态逐帧推进到 maxYear 自停；
 * 区间模式默认三分窗与保持窗宽平移；到顶即停；卸载清理定时器。
 */
import { act, fireEvent, render } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";

import TimeMachine from "../TimeMachine";
import type { TmWindowStats } from "../TimeMachine";

const STATS: TmWindowStats = { visible: 5, total: 10, papersVisible: 3, refsVisible: 2 };

afterEach(() => {
  vi.useRealTimers();
});

function renderTM(over: Partial<{
  minYear: number | null; maxYear: number | null;
  range: [number | null, number | null]; stats: TmWindowStats | null;
}> = {}) {
  const onRange = vi.fn();
  const props = {
    minYear: 2018, maxYear: 2022, range: [null, null] as [number | null, number | null],
    stats: STATS, onRange, ...over,
  };
  const view = render(<TimeMachine {...props} />);
  return { ...view, onRange };
}

/** 带状态父组件：把 onRange 回填进 range（模拟页面真实行为），并记录每次回调。 */
function renderHarness(initial: [number | null, number | null]) {
  const calls: [number | null, number | null][] = [];
  function Stateful() {
    const [range, setRange] = useState<[number | null, number | null]>(initial);
    return (
      <TimeMachine
        minYear={2018} maxYear={2022} range={range} stats={STATS}
        onRange={(r) => { calls.push(r); setRange(r); }} />
    );
  }
  const view = render(<Stateful />);
  return { ...view, calls };
}

test("边界缺失或倒挂：minYear/maxYear 为 null 或 minYear > maxYear 时不渲染", () => {
  const { container, rerender } = renderTM({ minYear: null });
  expect(container.firstChild).toBeNull();
  rerender(<TimeMachine minYear={2018} maxYear={null} range={[null, null]} stats={STATS} onRange={vi.fn()} />);
  expect(container.firstChild).toBeNull();
  rerender(<TimeMachine minYear={2022} maxYear={2018} range={[null, null]} stats={STATS} onRange={vi.fn()} />);
  expect(container.firstChild).toBeNull();
});

test("默认全区间：标签/滑块/aria/统计；累计模式按钮为按下态", () => {
  const { container, getByTestId, getByRole } = renderTM();
  expect(container.querySelector("[data-testid='time-machine']")).toBeTruthy();
  const play = getByTestId("tm-play");
  expect(play.getAttribute("aria-pressed")).toBe("false");
  expect(play.getAttribute("aria-label")).toBe("播放时间机");
  expect(play.getAttribute("title")).toBe("播放：约 420ms/年");
  const mode = getByTestId("tm-mode");
  expect(mode.textContent).toBe("累计");
  expect(mode.getAttribute("aria-pressed")).toBe("true");
  expect(mode.getAttribute("aria-label")).toBe("切换到区间模式");
  expect(mode.getAttribute("title")).toBe("累计模式：点亮后保持可见");
  expect(mode.classList.contains("mini-btn")).toBe(true);
  expect(mode.classList.contains("on")).toBe(true);

  const min = getByTestId("tm-min") as HTMLInputElement;
  const max = getByTestId("tm-max") as HTMLInputElement;
  expect(min.value).toBe("2018");
  expect(max.value).toBe("2022");
  expect(min.getAttribute("min")).toBe("2018");
  expect(min.getAttribute("max")).toBe("2022");
  expect(min.getAttribute("aria-label")).toBe("起始年份");
  expect(min.getAttribute("aria-valuetext")).toBe("2018 年");
  expect(max.getAttribute("aria-label")).toBe("结束年份");
  expect(max.getAttribute("aria-valuetext")).toBe("2022 年");
  expect(getByTestId("tm-min-label").textContent).toBe("2018");
  expect(getByTestId("tm-max-label").textContent).toBe("2022");
  expect(getByTestId("tm-stats").textContent).toBe("全部年份 · 5/10 星");
  expect(getByTestId("tm-stats").getAttribute("aria-live")).toBe("polite");
  expect(getByRole("button", { name: "重置为默认视图" })).toBeTruthy();
});

test("非默认区间：标签与统计显示区间范围；stats 缺失时统计位显示「—」", () => {
  const { getByTestId, rerender } = renderTM({ range: [2019, 2021] });
  expect(getByTestId("tm-min-label").textContent).toBe("2019");
  expect(getByTestId("tm-max-label").textContent).toBe("2021");
  expect((getByTestId("tm-min") as HTMLInputElement).value).toBe("2019");
  expect((getByTestId("tm-max") as HTMLInputElement).value).toBe("2021");
  expect(getByTestId("tm-stats").textContent).toBe("2019–2021 · 可见 5/10");

  rerender(<TimeMachine minYear={2018} maxYear={2022} range={[null, null]} stats={null} onRange={vi.fn()} />);
  expect(getByTestId("tm-stats").textContent).toBe("全部年份 · —/— 星");
  rerender(<TimeMachine minYear={2018} maxYear={2022} range={[2019, 2020]} stats={null} onRange={vi.fn()} />);
  expect(getByTestId("tm-stats").textContent).toBe("2019–2020 · 可见 —/—");
});

test("拖起始滑块：夹取到不大于结束年并把 [v, hi] 交给 onRange；拖结束滑块：夹取到不小于起始年", () => {
  const { getByTestId, onRange } = renderTM({ range: [2019, 2021] });
  fireEvent.change(getByTestId("tm-min"), { target: { value: "2021" } });
  expect(onRange).toHaveBeenLastCalledWith([2021, 2021]);
  fireEvent.change(getByTestId("tm-min"), { target: { value: "2025" } });
  expect(onRange).toHaveBeenLastCalledWith([2021, 2021]);   // 超过 hi 被夹到 hi
  fireEvent.change(getByTestId("tm-min"), { target: { value: "2018" } });
  expect(onRange).toHaveBeenLastCalledWith([2018, 2021]);

  fireEvent.change(getByTestId("tm-max"), { target: { value: "2020" } });
  expect(onRange).toHaveBeenLastCalledWith([2019, 2020]);
  fireEvent.change(getByTestId("tm-max"), { target: { value: "2010" } });
  expect(onRange).toHaveBeenLastCalledWith([2019, 2019]);   // 低于 lo 被夹到 lo
  fireEvent.change(getByTestId("tm-max"), { target: { value: "2022" } });
  expect(onRange).toHaveBeenLastCalledWith([2019, 2022]);
});

test("重置：回调 [null, null] 并在播放中时停播", () => {
  vi.useFakeTimers();
  const { getByTestId, onRange } = renderTM({ range: [2019, 2020] });
  fireEvent.click(getByTestId("tm-reset"));
  expect(onRange).toHaveBeenLastCalledWith([null, null]);
  expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("false");

  fireEvent.click(getByTestId("tm-play"));
  expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(getByTestId("tm-reset"));
  expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("false");
  const after = onRange.mock.calls.length;
  act(() => { vi.advanceTimersByTime(2000); });
  expect(onRange).toHaveBeenCalledTimes(after);
});

test("模式切换：累计 ↔ 区间 文案/aria 同步，并立即停止播放", () => {
  vi.useFakeTimers();
  const { getByTestId, onRange } = renderTM({ range: [2019, 2020] });
  fireEvent.click(getByTestId("tm-play"));
  expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(getByTestId("tm-mode"));
  const mode = getByTestId("tm-mode");
  expect(mode.textContent).toBe("区间");
  expect(mode.getAttribute("aria-pressed")).toBe("false");
  expect(mode.getAttribute("aria-label")).toBe("切换到累计模式");
  expect(mode.getAttribute("title")).toBe("区间模式：保持窗宽平移");
  expect(mode.classList.contains("on")).toBe(false);
  expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("false");
  act(() => { vi.advanceTimersByTime(2000); });
  expect(onRange).not.toHaveBeenCalled();

  fireEvent.click(mode);
  expect(mode.textContent).toBe("累计");
  expect(mode.getAttribute("aria-pressed")).toBe("true");
});

test("拖滑块立即停止播放", () => {
  vi.useFakeTimers();
  const { getByTestId, onRange } = renderTM({ range: [2019, 2020] });
  fireEvent.click(getByTestId("tm-play"));
  expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("true");
  fireEvent.change(getByTestId("tm-min"), { target: { value: "2020" } });
  expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("false");
  expect(onRange).toHaveBeenLastCalledWith([2020, 2020]);
  const count = onRange.mock.calls.length;
  act(() => { vi.advanceTimersByTime(2000); });
  expect(onRange).toHaveBeenCalledTimes(count);
});

describe("播放推进（带状态父组件）", () => {
  test("累计模式从默认状态起播：首帧 [2018,2018]，每 420ms 上界 +1，到 maxYear 后自停", () => {
    vi.useFakeTimers();
    const { getByTestId, calls } = renderHarness([null, null]);
    fireEvent.click(getByTestId("tm-play"));
    expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("true");
    expect(getByTestId("tm-play").getAttribute("aria-label")).toBe("暂停时间机");
    expect(calls).toEqual([[2018, 2018]]);

    act(() => { vi.advanceTimersByTime(420); });
    expect(calls[calls.length - 1]).toEqual([2018, 2019]);
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls[calls.length - 1]).toEqual([2018, 2020]);
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls[calls.length - 1]).toEqual([2018, 2021]);
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls[calls.length - 1]).toEqual([2018, 2022]);
    expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("true");

    // 已到 maxYear：下一次 tick 只停播、不再回调
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls.length).toBe(5);
    expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("false");
    expect(getByTestId("tm-play").getAttribute("aria-label")).toBe("播放时间机");
  });

  test("区间模式从默认状态起播：首帧取宽度 max(3, round(span/3)) 的三分窗，随后保持窗宽平移至 maxYear", () => {
    vi.useFakeTimers();
    const { getByTestId, calls } = renderHarness([null, null]);
    fireEvent.click(getByTestId("tm-mode"));   // 切到区间
    fireEvent.click(getByTestId("tm-play"));
    // span=4 → width=max(3, round(4/3)=1)=3 → [2018, 2021]
    expect(calls).toEqual([[2018, 2021]]);
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls[calls.length - 1]).toEqual([2019, 2022]);   // 窗宽保持 3
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls.length).toBe(2);   // 到顶自停
    expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("false");
  });

  test("区间模式已选窗宽：逐帧整窗平移，到 maxYear 自停", () => {
    vi.useFakeTimers();
    const { getByTestId, calls } = renderHarness([2019, 2020]);
    fireEvent.click(getByTestId("tm-mode"));
    fireEvent.click(getByTestId("tm-play"));
    expect(calls).toEqual([]);   // 非默认区间不重设起点
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls).toEqual([[2020, 2021]]);
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls).toEqual([[2020, 2021], [2021, 2022]]);
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls.length).toBe(2);
    expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("false");
  });

  test("已在 maxYear 的区间按播放：tick 时直接停播，不再回调", () => {
    vi.useFakeTimers();
    const { getByTestId, calls } = renderHarness([2018, 2022]);
    fireEvent.click(getByTestId("tm-play"));
    expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("true");
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls).toEqual([]);
    expect(getByTestId("tm-play").getAttribute("aria-pressed")).toBe("false");
  });

  test("卸载时清理 interval：播放中卸载后定时器不再回调", () => {
    vi.useFakeTimers();
    const { getByTestId, calls, unmount } = renderHarness([2019, 2020]);
    fireEvent.click(getByTestId("tm-play"));
    act(() => { vi.advanceTimersByTime(420); });
    expect(calls.length).toBe(1);
    unmount();
    act(() => { vi.advanceTimersByTime(4200); });
    expect(calls.length).toBe(1);
    expect(vi.getTimerCount()).toBe(0);
  });
});
