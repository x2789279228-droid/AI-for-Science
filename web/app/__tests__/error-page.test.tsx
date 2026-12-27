/**
 * app/error.tsx 路由级错误边界冒烟测试。
 * 覆盖：兜底标题与说明文案；digest 展示但不泄露原始错误信息；重试按钮调用 reset；
 * 回到问答 Link 指向 /；console.error 记录原始 error。
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import RouteError from "../error";

afterEach(() => {
  vi.restoreAllMocks();
});

// 有 digest 的错误：显示兜底文案与错误编号，原始错误消息不直接暴露给用户，完整错误进控制台。
test("error 页：显示兜底文案与 digest，原始错误信息不渲染到 DOM", () => {
  const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  const err = Object.assign(new Error("内部堆栈 /secret/path"), { digest: "d-42" });
  render(<RouteError error={err} reset={vi.fn()} />);

  const box = screen.getByTestId("route-error");
  expect(box.getAttribute("role")).toBe("alert");
  expect(screen.getByText("这一页出了点问题")).toBeTruthy();
  expect(screen.getByText("错误编号：d-42")).toBeTruthy();
  expect(box.textContent).toContain("页面渲染时发生错误，可重试");
  expect(box.textContent).not.toContain("内部堆栈");
  expect(errSpy).toHaveBeenCalledWith(err);
});

// 没有 digest 的错误：不渲染「错误编号」行；点击「重试」调用 reset。
test("error 页：无 digest 不显示编号，点击重试调用 reset", () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const reset = vi.fn();
  render(<RouteError error={new Error("boom")} reset={reset} />);

  expect(screen.queryByText(/错误编号/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  expect(reset).toHaveBeenCalledTimes(1);
});

// 兜底出路：首页链接文案与 href，图标 aria-hidden 不干扰可访问名称。
test("error 页：回到问答链接指向 /", () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  render(<RouteError error={new Error("x")} reset={vi.fn()} />);
  const link = screen.getByRole("link", { name: /回到问答/ });
  expect(link.getAttribute("href")).toBe("/");
});
