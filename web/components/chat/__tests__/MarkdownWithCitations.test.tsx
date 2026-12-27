/**
 * chat/MarkdownWithCitations：Markdown 正文 + [E#]/[M#] 引用芯片融合。
 * 覆盖：GFM 渲染与外链属性；引用芯片的等待态（aria-disabled）/可点态（role=button、Tab 可达、
 * 点击与 Enter/Space 激活、IME 组合忽略）/查无此号态（data-clickable=0 不可点）；
 * 时效标记 data-fresh（超窗 / 有新版 / 被更晚引用）；记忆芯片 M# 走 onMemory；
 * code/pre 内引用不出芯片；代码块语言标签与复制钮（剪贴板边界打桩）；流式光标；KaTeX 真渲染不崩。
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import MarkdownWithCitations from "../MarkdownWithCitations";
import type { Anchor, MemoryAnchor } from "@/lib/api";

const anchorOf = (over: Partial<Anchor> = {}): Anchor => ({
  page: 3, section_path: "2 Method", paper_id: "p1", paper_label: "Paper One",
  bbox: [0, 0, 1, 1], chunk_id: "c1", block_ids: ["b1"], ...over,
});

const memOf = (over: Partial<MemoryAnchor> = {}): MemoryAnchor => ({
  memory_id: "mem1", kind: "hypothesis", conversation_id: "c1", turn: 2,
  thread_id: "t1", content: "当时的假设", ts: 1700000000, ...over,
});

afterEach(() => {
  vi.useRealTimers();
});

test("基础 Markdown：标题、粗体、列表、GFM 表格与有序列表真实渲染", () => {
  const md = "# 总览\n\n这是 **重点** 与 `行内代码`。\n\n- 项一\n- 项二\n\n| 指标 | 值 |\n|---|---|\n| A | 1 |\n";
  const { container } = render(<MarkdownWithCitations text={md} />);
  expect(container.querySelector(".md-body")!.classList.contains("ready")).toBe(false);
  expect(container.querySelector("h1")!.textContent).toBe("总览");
  expect(container.querySelector("strong")!.textContent).toBe("重点");
  expect(container.querySelector("code")!.textContent).toBe("行内代码");
  expect([...container.querySelectorAll("li")].map((li) => li.textContent)).toEqual(["项一", "项二"]);
  expect(container.querySelector("table")).toBeTruthy();
  expect(container.querySelector("thead th")!.textContent).toBe("指标");
  expect(container.querySelector("tbody td")!.textContent).toBe("A");
});

test("外链：自动补 target=_blank 与 rel=noreferrer，不把 node 等内部属性透传进 DOM", () => {
  const { container } = render(<MarkdownWithCitations text="见 [示例](https://example.com/a)" />);
  const a = container.querySelector("a")!;
  expect(a.getAttribute("href")).toBe("https://example.com/a");
  expect(a.getAttribute("target")).toBe("_blank");
  expect(a.getAttribute("rel")).toBe("noreferrer");
  expect(a.hasAttribute("node")).toBe(false);
});

test("锚点未到（流式中）：[E1] 渲染为等待态芯片——aria-disabled、无 role/tabIndex，点击不回调", () => {
  const onEvidence = vi.fn();
  const { container } = render(<MarkdownWithCitations text="结论 [E1]。" onEvidence={onEvidence} />);
  const chip = container.querySelector("[data-eid='[E1]']")!;
  expect(chip).toBeTruthy();
  expect(chip.className).toContain("anchor-chip");
  expect(chip.className).toContain("md-cite");
  expect(chip.className).not.toContain("m-cite");
  expect(chip.getAttribute("aria-disabled")).toBe("true");
  expect(chip.getAttribute("role")).toBeNull();
  expect(chip.getAttribute("tabIndex")).toBeNull();
  expect(chip.getAttribute("data-clickable")).toBeNull();
  fireEvent.click(chip);
  expect(onEvidence).not.toHaveBeenCalled();
});

test("锚点到达：正文带 ready 类；芯片 role=button 且 aria-label 指明用途；点击 / Enter / Space 回调 onEvidence，IME 组合 Enter 忽略", () => {
  const onEvidence = vi.fn();
  const anchors = { E1: anchorOf(), E2: anchorOf({ page: 5 }) };
  const { container } = render(
    <MarkdownWithCitations text="结论 [E1] 与 [E2]" anchors={anchors} onEvidence={onEvidence} />,
  );
  expect(container.querySelector(".md-body")!.classList.contains("ready")).toBe(true);
  const chip = container.querySelector("[data-eid='[E1]']")!;
  expect(chip.getAttribute("role")).toBe("button");
  expect(chip.getAttribute("tabIndex")).toBe("0");
  expect(chip.getAttribute("aria-label")).toBe("引用 E1：查看原文出处");

  fireEvent.click(chip);
  expect(onEvidence).toHaveBeenLastCalledWith("E1", anchors.E1);

  fireEvent.keyDown(chip, { key: "Enter" });
  expect(onEvidence).toHaveBeenLastCalledWith("E1", anchors.E1);
  expect(onEvidence).toHaveBeenCalledTimes(2);

  const space = fireEvent.keyDown(chip, { key: " " });
  expect(space).toBe(false);   // preventDefault 阻止页面滚动
  expect(onEvidence).toHaveBeenCalledTimes(3);

  fireEvent.keyDown(chip, { key: "a" });
  fireEvent.keyDown(chip, { key: "Enter", isComposing: true });
  expect(onEvidence).toHaveBeenCalledTimes(3);

  fireEvent.click(screen.getByText(/结论/));
  expect(onEvidence).toHaveBeenCalledTimes(3);
});

test("查无此号：定稿锚点表已到但缺 E9 → data-clickable=0、aria-disabled、悬停说明不可用，点击与按键都不回调", () => {
  const onEvidence = vi.fn();
  const { container } = render(
    <MarkdownWithCitations text="引用 [E9]" anchors={{ E1: anchorOf() }} onEvidence={onEvidence} />,
  );
  const chip = container.querySelector("[data-eid='[E9]']")!;
  expect(chip.getAttribute("data-clickable")).toBe("0");
  expect(chip.getAttribute("aria-disabled")).toBe("true");
  expect(chip.getAttribute("role")).toBeNull();
  expect(chip.getAttribute("title")).toBe("引用不可用：定稿里没有这一条的锚点记录");
  fireEvent.click(chip);
  fireEvent.keyDown(chip, { key: "Enter" });
  expect(onEvidence).not.toHaveBeenCalled();
});

test("时效标记：超窗 / 有新版 / 被库内更晚论文引用三种 data-fresh 与 title 文案，仍可点击溯源", () => {
  const onEvidence = vi.fn();
  const anchors = {
    E1: anchorOf({ in_window: false }),
    E2: anchorOf({ superseded_by: "p9" }),
    E3: anchorOf({ cited_by_newer: 4 }),
  };
  const { container } = render(
    <MarkdownWithCitations text="[E1] [E2] [E3]" anchors={anchors} onEvidence={onEvidence} />,
  );
  const c1 = container.querySelector("[data-eid='[E1]']")!;
  const c2 = container.querySelector("[data-eid='[E2]']")!;
  const c3 = container.querySelector("[data-eid='[E3]']")!;
  expect(c1.getAttribute("data-fresh")).toBe("发表年份超出所问时间窗");
  expect(c2.getAttribute("data-fresh")).toBe("该论文有新版本");
  expect(c3.getAttribute("data-fresh")).toBe("库内 4 篇更晚论文引用了它");
  for (const c of [c1, c2, c3]) {
    expect(c.getAttribute("role")).toBe("button");
    expect(c.getAttribute("title")).toBe(c.getAttribute("data-fresh"));
  }
  fireEvent.click(c3);
  expect(onEvidence).toHaveBeenCalledWith("E3", anchors.E3);
});

test("记忆引用 [M1]：m-cite 样式与专属 aria-label；点击 / 键盘走 onMemory 而非 onEvidence；缺锚点或未传回调时不响应", () => {
  const onMemory = vi.fn();
  const onEvidence = vi.fn();
  const memoryAnchors = { M1: memOf() };
  const { container, rerender } = render(
    <MarkdownWithCitations text="[M1]" memoryAnchors={memoryAnchors}
      onMemory={onMemory} onEvidence={onEvidence} />,
  );
  expect(container.querySelector(".md-body")!.classList.contains("ready")).toBe(true);
  const chip = container.querySelector("[data-eid='[M1]']")!;
  expect(chip.className).toContain("m-cite");
  expect(chip.getAttribute("aria-label")).toBe("记忆引用 M1：查看当时的会话");
  expect(chip.getAttribute("role")).toBe("button");
  fireEvent.click(chip);
  expect(onMemory).toHaveBeenCalledWith("M1");
  fireEvent.keyDown(chip, { key: " " });
  expect(onMemory).toHaveBeenCalledTimes(2);
  expect(onEvidence).not.toHaveBeenCalled();

  rerender(<MarkdownWithCitations text="[M1] [M9]" memoryAnchors={memoryAnchors} />);
  const m9 = container.querySelector("[data-eid='[M9]']")!;
  expect(m9.getAttribute("data-clickable")).toBe("0");
  expect(m9.getAttribute("data-fresh")).toBeNull();
  fireEvent.click(container.querySelector("[data-eid='[M1]']")!);
});

test("code / pre 内的 [E1] 保持原样，不切分芯片", () => {
  const { container } = render(
    <MarkdownWithCitations text={"行内 `[E1]`\n\n```text\n[E2] 在代码块里\n```\n"} />,
  );
  expect(container.querySelector("[data-eid]")).toBeNull();
  expect(container.querySelector("code")!.textContent).toBe("[E1]");
  expect(container.querySelector("pre")!.textContent).toContain("[E2] 在代码块里");
});

test("代码块：语言标签取 code.className，缺省回落「代码」；复制钮把代码纯文本写入剪贴板并短暂切到已复制图标", async () => {
  vi.useFakeTimers();
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  const { container } = render(
    <MarkdownWithCitations text={"```python\nprint(\"hi\")\nprint(\"ok\")\n```"} />,
  );
  expect(container.querySelector(".code-lang")!.textContent).toBe("python");
  const btn = screen.getByRole("button", { name: "复制代码" });
  expect(btn.getAttribute("title")).toBe("复制代码");
  const before = btn.innerHTML;
  fireEvent.click(btn);
  await act(async () => { await Promise.resolve(); });
  expect(writeText).toHaveBeenCalledTimes(1);
  expect(writeText.mock.calls[0][0]).toContain('print("hi")');
  expect(btn.innerHTML).not.toBe(before);
  act(() => { vi.advanceTimersByTime(1600); });
  expect(btn.innerHTML).toBe(before);

  const plain = render(<MarkdownWithCitations text={"```\nplain\n```"} />);
  expect(plain.container.querySelector(".code-lang")!.textContent).toBe("代码");
});

test("流式光标：streaming 时尾部出现 type-cursor，关闭时没有", () => {
  const { container, rerender } = render(<MarkdownWithCitations text="生成中" streaming />);
  expect(container.querySelector(".type-cursor")).toBeTruthy();
  expect(container.querySelector(".type-cursor")!.getAttribute("aria-hidden")).toBe("true");
  rerender(<MarkdownWithCitations text="生成中" />);
  expect(container.querySelector(".type-cursor")).toBeNull();
});

test("公式：$E=mc^2$ 与块级公式经 rehype-katex 真渲染出 .katex 节点，且不误标 data-eid", async () => {
  const { container } = render(
    <MarkdownWithCitations text={"质能方程 $E=mc^2$。\n\n$$\\int_0^1 x^2 dx$$"} />,
  );
  await waitFor(() => expect(container.querySelectorAll(".katex").length).toBeGreaterThanOrEqual(2));
  expect(container.querySelector("[data-eid]")).toBeNull();
});
