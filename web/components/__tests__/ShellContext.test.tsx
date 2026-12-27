/**
 * components/ShellContext（ShellProvider / useShell / isDocMode）。
 * 覆盖：默认状态与 modeReady；localStorage 恢复折叠/模式并持久化切换；collapseAuto 不落盘；
 * 主题切换写 data-theme 与 localStorage；沉浸模式 Esc 退出；storage 抛异常时静默；
 * 系统配色偏好监听（无存储偏好时才跟随、有偏好忽略）；useShell 在 Provider 外抛错。
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { ShellProvider, isDocMode, useShell } from "../ShellContext";
import { THEME_KEY } from "@/lib/theme";

function Probe() {
  const s = useShell();
  return (
    <div>
      <span data-testid="state">{JSON.stringify({
        i: s.immersive, c: s.collapsed, d: s.docMode, r: s.modeReady, t: s.theme,
      })}</span>
      <button onClick={() => s.toggleCollapsed()}>toggle-collapsed</button>
      <button onClick={() => s.collapseAuto()}>collapse-auto</button>
      <button onClick={() => s.setDocMode("general")}>general</button>
      <button onClick={() => s.setDocMode("scholar")}>scholar</button>
      <button onClick={() => s.toggleTheme()}>toggle-theme</button>
      <button onClick={() => s.setImmersive(true)}>immersive-on</button>
      <button onClick={() => s.setImmersive(false)}>immersive-off</button>
    </div>
  );
}

const state = () => JSON.parse(screen.getByTestId("state").textContent!) as {
  i: boolean; c: boolean; d: string; r: boolean; t: string;
};

beforeEach(() => {
  window.localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});

afterEach(() => {
  vi.restoreAllMocks();
  document.documentElement.removeAttribute("data-theme");
});

test("默认状态：modeReady 经挂载 effect 置真，专业模式 / 亮面 / 未折叠 / 非沉浸", () => {
  render(<ShellProvider><Probe /></ShellProvider>);
  expect(state()).toEqual({ i: false, c: false, d: "scholar", r: true, t: "light" });
});

test("从 localStorage 恢复折叠偏好与文档模式；modeReady 就绪", () => {
  window.localStorage.setItem("meridian:nav-collapsed", "1");
  window.localStorage.setItem("meridian:doc-mode", "general");
  render(<ShellProvider><Probe /></ShellProvider>);
  expect(state()).toMatchObject({ c: true, d: "general", r: true });
});

test("toggleCollapsed 持久化 1/0；collapseAuto 只折叠不写存储", () => {
  render(<ShellProvider><Probe /></ShellProvider>);
  fireEvent.click(screen.getByText("toggle-collapsed"));
  expect(state().c).toBe(true);
  expect(window.localStorage.getItem("meridian:nav-collapsed")).toBe("1");
  fireEvent.click(screen.getByText("toggle-collapsed"));
  expect(state().c).toBe(false);
  expect(window.localStorage.getItem("meridian:nav-collapsed")).toBe("0");

  window.localStorage.removeItem("meridian:nav-collapsed");
  fireEvent.click(screen.getByText("collapse-auto"));
  expect(state().c).toBe(true);
  expect(window.localStorage.getItem("meridian:nav-collapsed")).toBeNull();
});

test("setDocMode 切换并持久化（general ↔ scholar）", () => {
  render(<ShellProvider><Probe /></ShellProvider>);
  fireEvent.click(screen.getByText("general"));
  expect(state().d).toBe("general");
  expect(window.localStorage.getItem("meridian:doc-mode")).toBe("general");
  fireEvent.click(screen.getByText("scholar"));
  expect(state().d).toBe("scholar");
  expect(window.localStorage.getItem("meridian:doc-mode")).toBe("scholar");
});

test("toggleTheme：无 ViewTransition 时直接切 data-theme 与 state，并持久化到 THEME_KEY", () => {
  render(<ShellProvider><Probe /></ShellProvider>);
  fireEvent.click(screen.getByText("toggle-theme"));
  expect(state().t).toBe("dark");
  expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  expect(window.localStorage.getItem(THEME_KEY)).toBe("dark");
  fireEvent.click(screen.getByText("toggle-theme"));
  expect(state().t).toBe("light");
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  expect(window.localStorage.getItem(THEME_KEY)).toBe("light");
});

test("沉浸模式：setImmersive 开关；Esc 退出沉浸，其它键不影响", () => {
  render(<ShellProvider><Probe /></ShellProvider>);
  fireEvent.click(screen.getByText("immersive-on"));
  expect(state().i).toBe(true);
  fireEvent.keyDown(window, { key: "a" });
  expect(state().i).toBe(true);
  fireEvent.keyDown(window, { key: "Escape" });
  expect(state().i).toBe(false);

  fireEvent.click(screen.getByText("immersive-on"));
  fireEvent.click(screen.getByText("immersive-off"));
  expect(state().i).toBe(false);
});

test("localStorage 读写抛异常（隐私模式）：静默降级为默认值，不崩", () => {
  const getSpy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("SecurityError");
  });
  const setSpy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("SecurityError");
  });
  render(<ShellProvider><Probe /></ShellProvider>);
  expect(state()).toMatchObject({ c: false, d: "scholar", r: true });
  fireEvent.click(screen.getByText("toggle-collapsed"));
  fireEvent.click(screen.getByText("general"));
  expect(state()).toMatchObject({ c: true, d: "general" });
  getSpy.mockRestore();
  setSpy.mockRestore();
});

describe("系统配色偏好", () => {
  const installMatchMedia = (matches: boolean) => {
    const listeners: Array<(e: { matches: boolean }) => void> = [];
    const remove = vi.fn();
    const mq = {
      matches,
      addEventListener: (_: string, fn: (e: { matches: boolean }) => void) => { listeners.push(fn); },
      removeEventListener: remove,
    };
    window.matchMedia = vi.fn().mockReturnValue(mq) as unknown as typeof window.matchMedia;
    return { listeners, remove };
  };

  test("无存储偏好时跟随系统变化（change → dark / light）", () => {
    const { listeners } = installMatchMedia(false);
    const { unmount } = render(<ShellProvider><Probe /></ShellProvider>);
    expect(window.matchMedia).toHaveBeenCalledWith("(prefers-color-scheme: dark)");
    act(() => { listeners[0]({ matches: true }); });
    expect(state().t).toBe("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(window.localStorage.getItem(THEME_KEY)).toBeNull();   // 跟随系统不落盘
    act(() => { listeners[0]({ matches: false }); });
    expect(state().t).toBe("light");
    unmount();
  });

  test("已有存储偏好时忽略系统变化", () => {
    window.localStorage.setItem(THEME_KEY, "light");
    const { listeners } = installMatchMedia(false);
    render(<ShellProvider><Probe /></ShellProvider>);
    act(() => { listeners[0]({ matches: true }); });
    expect(state().t).toBe("light");
  });
});

test("isDocMode 仅接受 scholar / general", () => {
  expect(isDocMode("scholar")).toBe(true);
  expect(isDocMode("general")).toBe(true);
  expect(isDocMode("paper")).toBe(false);
  expect(isDocMode(null)).toBe(false);
  expect(isDocMode(undefined)).toBe(false);
});

test("useShell 在 Provider 外调用抛错（明确提示）", () => {
  const err = vi.spyOn(console, "error").mockImplementation(() => {});
  expect(() => render(<Probe />)).toThrow("useShell 必须在 ShellProvider 内使用");
  err.mockRestore();
});
