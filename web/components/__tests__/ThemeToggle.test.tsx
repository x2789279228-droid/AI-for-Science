/**
 * components/ThemeToggle：月相切换钮。
 * 覆盖：可访问名称/标题/图标遮罩唯一 id；点击把按钮中心交给 toggleTheme 并完成亮/暗切换与持久化。
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import ThemeToggle from "../ThemeToggle";
import { ShellProvider } from "../ShellContext";
import { THEME_KEY } from "@/lib/theme";

beforeEach(() => {
  window.localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});

afterEach(() => {
  document.documentElement.removeAttribute("data-theme");
  vi.restoreAllMocks();
});

test("按钮语义与图标：aria-label/title 固定文案，svg 带唯一 mask id，点击切换主题并持久化", () => {
  const { container } = render(<ShellProvider><ThemeToggle /></ShellProvider>);
  const btn = screen.getByTestId("theme-toggle");
  expect(btn.tagName).toBe("BUTTON");
  expect(btn.getAttribute("aria-label")).toBe("切换主题（月之亮面 / 月之暗面）");
  expect(btn.getAttribute("title")).toBe("月之暗面 / 月之亮面");
  const svg = btn.querySelector("svg.moon")!;
  expect(svg.getAttribute("aria-hidden")).toBe("true");
  const mask = svg.querySelector("mask")!;
  expect(mask.id).toMatch(/^moon-[a-zA-Z0-9]+$/);
  const masked = [...svg.querySelectorAll("circle")].find((c) => c.hasAttribute("mask"))!;
  expect(masked.getAttribute("mask")).toBe(`url(#${mask.id})`);
  expect(container.querySelectorAll(".moon-sh").length).toBe(1);

  vi.spyOn(btn, "getBoundingClientRect").mockReturnValue({
    left: 10, top: 20, width: 30, height: 40, right: 40, bottom: 60, x: 10, y: 20,
    toJSON: () => ({}),
  });
  fireEvent.click(btn);
  expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  expect(window.localStorage.getItem(THEME_KEY)).toBe("dark");
  fireEvent.click(btn);
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  expect(window.localStorage.getItem(THEME_KEY)).toBe("light");
});
