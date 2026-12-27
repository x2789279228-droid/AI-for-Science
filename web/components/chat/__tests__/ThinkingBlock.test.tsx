/**
 * chat/ThinkingBlock：深度思考折叠块。
 * 覆盖：空 text 不渲染；思考中/已完成（有 ms / 无 ms）标题文案与样式；
 * 自动展开-收起（active 切换）与用户手动开合后的防拉扯；思考流自动贴底。
 */
import { fireEvent, render } from "@testing-library/react";
import { expect, test } from "vitest";

import ThinkingBlock from "../ThinkingBlock";

test("text 为空：整块不渲染（思考关 / 拒答 / 抽取式降级轮次）", () => {
  const { container } = render(<ThinkingBlock text="" active ms={1200} />);
  expect(container.firstChild).toBeNull();
});

test("思考中：默认展开、标题「深度思考中…」带 running 流光类，aria-expanded=true", () => {
  const { container, getByTestId } = render(<ThinkingBlock text="先看摘要再看方法" active />);
  const root = container.querySelector(".think.acc")!;
  expect(root.classList.contains("open")).toBe(true);
  const head = getByTestId("think-toggle");
  expect(head.getAttribute("aria-expanded")).toBe("true");
  expect(head.querySelector(".think-title")!.textContent).toBe("深度思考中…");
  expect(head.querySelector(".think-title")!.classList.contains("running")).toBe(true);
  expect(container.querySelector(".think-body")!.textContent).toBe("先看摘要再看方法");
});

test("已完成：有 ms 时按秒四舍五入（不足 1 秒按 1 秒）并带字数，自动收起且去掉 running", () => {
  const { container, rerender, getByTestId } = render(
    <ThinkingBlock text="abcdef" active={false} ms={1300} />,
  );
  let head = getByTestId("think-toggle");
  expect(head.getAttribute("aria-expanded")).toBe("false");
  expect(container.querySelector(".think.acc")!.classList.contains("open")).toBe(false);
  expect(head.querySelector(".think-title")!.textContent).toBe("已深度思考（用时 1 秒 · 6 字）");
  expect(head.querySelector(".think-title")!.classList.contains("running")).toBe(false);

  rerender(<ThinkingBlock text="abcdef" active={false} ms={200} />);
  head = getByTestId("think-toggle");
  expect(head.querySelector(".think-title")!.textContent).toBe("已深度思考（用时 1 秒 · 6 字）");

  rerender(<ThinkingBlock text="abcdef" active={false} ms={2600} />);
  expect(getByTestId("think-toggle").querySelector(".think-title")!.textContent)
    .toBe("已深度思考（用时 3 秒 · 6 字）");
});

test("已完成：无 ms 时标题只带字数", () => {
  const { getByTestId } = render(<ThinkingBlock text="思考内容" active={false} />);
  expect(getByTestId("think-toggle").querySelector(".think-title")!.textContent)
    .toBe("已深度思考（4 字）");
});

test("点击标题行切换开合，并更新 aria-expanded 与 open 类", () => {
  const { container, getByTestId } = render(<ThinkingBlock text="内容" active={false} />);
  const head = getByTestId("think-toggle");
  expect(head.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(head);
  expect(head.getAttribute("aria-expanded")).toBe("true");
  expect(container.querySelector(".think.acc")!.classList.contains("open")).toBe(true);
  fireEvent.click(head);
  expect(head.getAttribute("aria-expanded")).toBe("false");
});

test("自动收展：未经手动操作时 active 变化驱动开合", () => {
  const { getByTestId, rerender } = render(<ThinkingBlock text="x" active />);
  expect(getByTestId("think-toggle").getAttribute("aria-expanded")).toBe("true");
  rerender(<ThinkingBlock text="x" active={false} />);
  expect(getByTestId("think-toggle").getAttribute("aria-expanded")).toBe("false");
  rerender(<ThinkingBlock text="x" active />);
  expect(getByTestId("think-toggle").getAttribute("aria-expanded")).toBe("true");
});

test("用户手动开合后不再被 active 变化拉扯（防拉扯）", () => {
  const { getByTestId, rerender } = render(<ThinkingBlock text="x" active />);
  fireEvent.click(getByTestId("think-toggle"));   // 手动收起
  expect(getByTestId("think-toggle").getAttribute("aria-expanded")).toBe("false");
  rerender(<ThinkingBlock text="x" active={false} />);
  rerender(<ThinkingBlock text="x" active />);    // 未手动时这里本应重新展开
  expect(getByTestId("think-toggle").getAttribute("aria-expanded")).toBe("false");
});

test("思考流贴底：展开且思考中时把滚动条推到底部", () => {
  const proto = HTMLElement.prototype as unknown as Record<string, unknown>;
  const desc = Object.getOwnPropertyDescriptor(proto, "scrollHeight");
  Object.defineProperty(proto, "scrollHeight", { configurable: true, get: () => 480 });
  try {
    const { container } = render(<ThinkingBlock text="一二三四五" active />);
    expect(container.querySelector(".think-body")!.scrollTop).toBe(480);
  } finally {
    if (desc) Object.defineProperty(proto, "scrollHeight", desc);
    else delete proto.scrollHeight;
  }
});
