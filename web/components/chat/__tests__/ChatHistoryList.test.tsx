/**
 * chat/ChatHistoryList：侧栏「最近对话」列表。
 * 覆盖：空态/无匹配文案；今天/昨天/7 天内/更早分组；搜索标题与上轮问题；
 * 点击与 Enter/Space 打开（当前项不重复打开、子元素按键不劫持）；activ/aria 语义；
 * 「更多」菜单开合（遮罩 / Esc / 再次点击）；重命名（Enter / Escape / blur / IME / 空白）；
 * 删除确认（取消不删、确认回调、目标消失时无描述）。
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import ChatHistoryList, { type ConversationItem } from "../ChatHistoryList";

const now = new Date();
/** 相对今天 n 天前的本地时间戳（秒），取当天 00:00 避免跨日界抖动。 */
const at = (daysAgo: number) =>
  Math.floor(new Date(now.getFullYear(), now.getMonth(), now.getDate() - daysAgo).getTime() / 1000);

const ITEMS: ConversationItem[] = [
  { id: "t1", title: "Transformer 综述", turns: 12, last_question: "注意力机制", updated_at: at(0) },
  { id: "y1", title: "图神经网络", turns: 3, updated_at: at(1) },
  { id: "w1", title: "检索增强 RAG", turns: 5, last_question: "Rerank", updated_at: at(3) },
  { id: "o1", title: "旧会话", turns: 1, updated_at: at(10) },
];

const baseProps = () => ({
  items: ITEMS, activeId: "t1",
  onOpen: vi.fn(), onRename: vi.fn(), onDelete: vi.fn(),
});

const groupLabels = (container: HTMLElement) =>
  [...container.querySelectorAll(".conv-group-label")].map((e) => e.textContent);

test("空列表：显示「暂无历史会话」；搜索框带 aria-label", () => {
  const { container } = render(
    <ChatHistoryList items={[]} activeId="" onOpen={vi.fn()} onRename={vi.fn()} onDelete={vi.fn()} />,
  );
  expect(container.querySelector(".conv-empty")!.textContent).toBe("暂无历史会话");
  expect(screen.getByLabelText("搜索会话")).toBeTruthy();
});

test("按日界分组：今天 / 昨天 / 7 天内 / 更早，组与组内条目顺序保持", () => {
  const { container } = render(<ChatHistoryList {...baseProps()} />);
  expect(groupLabels(container)).toEqual(["今天", "昨天", "7 天内", "更早"]);
  const titles = [...container.querySelectorAll(".conv-group")].map((g) => [
    g.querySelector(".conv-group-label")!.textContent,
    [...g.querySelectorAll(".conv-item-title")].map((t) => t.textContent),
  ]);
  expect(titles).toEqual([
    ["今天", ["Transformer 综述"]],
    ["昨天", ["图神经网络"]],
    ["7 天内", ["检索增强 RAG"]],
    ["更早", ["旧会话"]],
  ]);
});

test("active 项带 active 类、aria-current 与轮数；非 active 项不标 aria-current", () => {
  const { container } = render(<ChatHistoryList {...baseProps()} activeId="y1" />);
  const rows = [...container.querySelectorAll("[data-testid='conv-item']")];
  const active = rows.find((r) => r.textContent!.includes("图神经网络"))!;
  expect(active.classList.contains("active")).toBe(true);
  expect(active.getAttribute("aria-current")).toBe("true");
  expect(active.querySelector(".conv-turns")!.textContent).toBe("3轮");
  const other = rows.find((r) => r.textContent!.includes("Transformer 综述"))!;
  expect(other.classList.contains("active")).toBe(false);
  expect(other.getAttribute("aria-current")).toBeNull();
  // 可聚焦 + 按钮语义
  expect(other.getAttribute("role")).toBe("button");
  expect(other.getAttribute("tabIndex")).toBe("0");
  expect(other.querySelector(".conv-item-title")!.getAttribute("title")).toBe("Transformer 综述");
});

test("点击非当前会话调用 onOpen；点击当前会话不调用；点击「更多」不触发 onOpen", () => {
  const props = baseProps();
  const { container } = render(<ChatHistoryList {...props} />);
  const rows = [...container.querySelectorAll("[data-testid='conv-item']")];
  const active = rows.find((r) => r.textContent!.includes("Transformer 综述"))!;
  const other = rows.find((r) => r.textContent!.includes("图神经网络"))!;
  fireEvent.click(active);
  expect(props.onOpen).not.toHaveBeenCalled();
  fireEvent.click(other);
  expect(props.onOpen).toHaveBeenCalledWith("y1");
  fireEvent.click(other.querySelector(".conv-op")!);
  expect(props.onOpen).toHaveBeenCalledTimes(1);
});

test("键盘：非当前项 Enter / Space 调用 onOpen；其它键与来自内层元素的按键不触发", () => {
  const props = baseProps();
  const { container } = render(<ChatHistoryList {...props} />);
  const other = [...container.querySelectorAll("[data-testid='conv-item']")]
    .find((r) => r.textContent!.includes("图神经网络"))!;
  fireEvent.keyDown(other, { key: "a" });
  expect(props.onOpen).not.toHaveBeenCalled();
  // 事件目标是内层 span（非 currentTarget）时不劫持
  fireEvent.keyDown(other.querySelector(".conv-item-title")!, { key: "Enter" });
  expect(props.onOpen).not.toHaveBeenCalled();
  const enter = fireEvent.keyDown(other, { key: "Enter" });
  expect(enter).toBe(false);   // preventDefault 已调用
  expect(props.onOpen).toHaveBeenCalledWith("y1");
  fireEvent.keyDown(other, { key: " " });
  expect(props.onOpen).toHaveBeenCalledTimes(2);
  // 当前项按键不重复打开
  const active = [...container.querySelectorAll("[data-testid='conv-item']")]
    .find((r) => r.textContent!.includes("Transformer 综述"))!;
  fireEvent.keyDown(active, { key: "Enter" });
  expect(props.onOpen).toHaveBeenCalledTimes(2);
});

test("搜索：按标题与上轮问题过滤（忽略大小写与首尾空格）；无匹配显示「无匹配会话」；清空恢复", () => {
  const { container } = render(<ChatHistoryList {...baseProps()} />);
  const input = screen.getByLabelText("搜索会话");
  fireEvent.change(input, { target: { value: "  rag " } });
  expect([...container.querySelectorAll(".conv-item-title")].map((t) => t.textContent))
    .toEqual(["检索增强 RAG"]);
  expect(groupLabels(container)).toEqual(["7 天内"]);

  fireEvent.change(input, { target: { value: "注意力机制" } });
  expect([...container.querySelectorAll(".conv-item-title")].map((t) => t.textContent))
    .toEqual(["Transformer 综述"]);

  fireEvent.change(input, { target: { value: "zzz" } });
  expect(container.querySelectorAll(".conv-item").length).toBe(0);
  expect(container.querySelector(".conv-empty")!.textContent).toBe("无匹配会话");

  fireEvent.change(input, { target: { value: "" } });
  expect(container.querySelectorAll(".conv-item").length).toBe(4);
  expect(groupLabels(container)).toEqual(["今天", "昨天", "7 天内", "更早"]);
});

test("「更多」菜单：点击开合，aria-expanded 同步；遮罩点击与 Esc 都能关闭", () => {
  const { container } = render(<ChatHistoryList {...baseProps()} />);
  const more = container.querySelector(".conv-op")!;
  expect(more.getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByRole("menu")).toBeNull();

  fireEvent.click(more);
  expect(more.getAttribute("aria-expanded")).toBe("true");
  expect(screen.getByRole("menu")).toBeTruthy();
  expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["重命名", "删除"]);

  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("menu")).toBeNull();
  expect(more.getAttribute("aria-expanded")).toBe("false");

  fireEvent.click(more);
  expect(screen.getByRole("menu")).toBeTruthy();
  fireEvent.click(container.querySelector(".menu-mask")!);
  expect(screen.queryByRole("menu")).toBeNull();

  fireEvent.click(more);
  fireEvent.click(more);
  expect(screen.queryByRole("menu")).toBeNull();
});

test("重命名：菜单项进入编辑态（输入框预填原标题、角色与 tabIndex 让位），Enter 提交新标题", () => {
  const props = baseProps();
  const { container } = render(<ChatHistoryList {...props} />);
  const row = [...container.querySelectorAll("[data-testid='conv-item']")]
    .find((r) => r.textContent!.includes("图神经网络"))!;
  fireEvent.click(row.querySelector(".conv-op")!);
  fireEvent.click(screen.getByRole("menuitem", { name: /重命名/ }));
  expect(screen.queryByRole("menu")).toBeNull();

  const input = screen.getByLabelText("会话标题") as HTMLInputElement;
  expect(input.value).toBe("图神经网络");
  expect(input.focus).toBeTruthy();
  // 编辑态行不再是按钮，避免嵌套交互与误触发
  expect(row.getAttribute("role")).toBeNull();
  expect(row.getAttribute("tabIndex")).toBeNull();
  // 点击输入框不冒泡触发 onOpen
  fireEvent.click(input);
  expect(props.onOpen).not.toHaveBeenCalled();

  fireEvent.change(input, { target: { value: "  GNN 新标题  " } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(props.onRename).toHaveBeenCalledWith("y1", "GNN 新标题");
  expect(screen.queryByLabelText("会话标题")).toBeNull();
});

test("重命名：Escape 取消、blur 提交、空白标题不提交、IME 组合中的 Enter 不提交", () => {
  const props = baseProps();
  const { container } = render(<ChatHistoryList {...props} />);
  const openEditor = () => {
    const row = [...container.querySelectorAll("[data-testid='conv-item']")]
      .find((r) => r.textContent!.includes("图神经网络"))!;
    fireEvent.click(row.querySelector(".conv-op")!);
    fireEvent.click(screen.getByRole("menuitem", { name: /重命名/ }));
    return screen.getByLabelText("会话标题") as HTMLInputElement;
  };

  let input = openEditor();
  fireEvent.keyDown(input, { key: "Escape" });
  expect(screen.queryByLabelText("会话标题")).toBeNull();
  expect(props.onRename).not.toHaveBeenCalled();

  input = openEditor();
  fireEvent.change(input, { target: { value: "改个名" } });
  fireEvent.blur(input);
  expect(props.onRename).toHaveBeenCalledWith("y1", "改个名");

  props.onRename.mockClear();
  input = openEditor();
  fireEvent.change(input, { target: { value: "   " } });
  fireEvent.blur(input);
  expect(props.onRename).not.toHaveBeenCalled();

  input = openEditor();
  fireEvent.change(input, { target: { value: "输入法选字中" } });
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  expect(props.onRename).not.toHaveBeenCalled();
  expect(screen.getByLabelText("会话标题")).toBeTruthy();
});

test("删除：菜单项打开受控确认框并带标题描述；取消不删除；确认调用 onDelete(id)", () => {
  const props = baseProps();
  const { container } = render(<ChatHistoryList {...props} />);
  const row = [...container.querySelectorAll("[data-testid='conv-item']")]
    .find((r) => r.textContent!.includes("图神经网络"))!;
  fireEvent.click(row.querySelector(".conv-op")!);
  fireEvent.click(screen.getByRole("menuitem", { name: /删除/ }));
  expect(screen.queryByRole("menu")).toBeNull();
  let dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("删除会话");
  expect(dialog.textContent).toContain("将删除「图神经网络」及其全部问答记录，不可恢复。");

  fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
  expect(props.onDelete).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).toBeNull();

  const row2 = [...container.querySelectorAll("[data-testid='conv-item']")]
    .find((r) => r.textContent!.includes("检索增强 RAG"))!;
  fireEvent.click(row2.querySelector(".conv-op")!);
  fireEvent.click(screen.getByRole("menuitem", { name: /删除/ }));
  dialog = screen.getByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "删除" }));
  expect(props.onDelete).toHaveBeenCalledWith("w1");
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("删除确认：待删项在列表里消失时不渲染描述；菜单项点击不冒泡打开会话", () => {
  const props = baseProps();
  const { container, rerender } = render(<ChatHistoryList {...props} />);
  const row = [...container.querySelectorAll("[data-testid='conv-item']")]
    .find((r) => r.textContent!.includes("图神经网络"))!;
  fireEvent.click(row.querySelector(".conv-op")!);
  fireEvent.click(screen.getByRole("menuitem", { name: /删除/ }));
  expect(props.onOpen).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog").textContent).toContain("图神经网络");

  rerender(<ChatHistoryList {...props} items={ITEMS.filter((i) => i.id !== "y1")} />);
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("删除会话");
  expect(dialog.textContent).not.toContain("不可恢复");
  // 确认仍按 delId 删除（目标已不在列表也照发）
  fireEvent.click(within(dialog).getByRole("button", { name: "删除" }));
  expect(props.onDelete).toHaveBeenCalledWith("y1");
});
