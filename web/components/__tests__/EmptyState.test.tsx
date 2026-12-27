/**
 * EmptyState：全局空态规范（icon + 标题 + 描述 + 可选行动按钮）。
 * 覆盖：仅标题的最小形态；icon/desc/action 可选分支的显隐；action 原样渲染。
 */
import { render } from "@testing-library/react";
import { expect, test } from "vitest";

import EmptyState from "../EmptyState";

test("最小形态：只渲染标题，不出现图标容器、描述与行动区", () => {
  const { container } = render(<EmptyState title="暂无文献" />);
  const root = container.querySelector(".empty-state")!;
  expect(root).toBeTruthy();
  expect(root.querySelector("b")!.textContent).toBe("暂无文献");
  expect(root.querySelector(".empty-icon")).toBeNull();
  expect(root.querySelector(".empty-desc")).toBeNull();
  expect(root.children.length).toBe(1);
});

test("完整形态：icon 进 .empty-icon 容器、desc 进 p.empty-desc、action 追加在末尾", () => {
  const { container } = render(
    <EmptyState
      icon={<svg data-testid="empty-icon-svg" />}
      title="还没有对话"
      desc="在下方输入问题开始"
      action={<button type="button">开始提问</button>}
    />,
  );
  const iconWrap = container.querySelector(".empty-icon")!;
  expect(iconWrap.querySelector("[data-testid='empty-icon-svg']")).toBeTruthy();
  const desc = container.querySelector("p.empty-desc")!;
  expect(desc.textContent).toBe("在下方输入问题开始");
  expect(desc.classList.contains("kv")).toBe(true);
  const action = container.querySelector(".empty-state > button")!;
  expect(action.textContent).toBe("开始提问");
});
