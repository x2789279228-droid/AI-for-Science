/**
 * components/reader/blocks.tsx：阅读器块级原语（行内公式 / 引用 chip / 公式块 / 手风琴卡 / 搜索片段高亮）。
 * 覆盖：InlineMathText 纯文本/单公式/相邻公式/$$/ \scriptstyle 规范化/非法 TeX 走 KaTeX 错误兜底；
 * CitationChips 单号与分组逐号 chip、公式与引用混合、无 onCite 纯文本、highlightRef 高亮、键盘激活；
 * FormulaBlock 渲染、复制成功切换「已复制」、复制失败经岛发错误 toast、onLocate 可选；
 * AccCard 开合；markSnippet 高亮、大小写、去重、正则特殊字符转义与空查询。
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import {
  AccCard, CitationChips, FormulaBlock, InlineMathText, markSnippet,
} from "../blocks";
import { IslandProvider } from "@/lib/island";
import Toast from "@/components/ui/Toast";

afterEach(() => {
  vi.useRealTimers();
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
});

const stubClipboard = (writeText: ReturnType<typeof vi.fn>) => {
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
};

describe("InlineMathText", () => {
  test("无公式：逐字渲染纯文本，不产生公式节点", () => {
    const { container } = render(<InlineMathText text="普通文本 a+b，没有公式" />);
    expect(container.querySelector(".rd-inline-math")).toBeNull();
    expect(container.textContent).toBe("普通文本 a+b，没有公式");
  });

  test("$x$：一个 .rd-inline-math（内含 KaTeX 输出），前后文本逐字保留", () => {
    const { container } = render(<InlineMathText text={"前 $x^2$ 后"} />);
    const nodes = [...container.childNodes];
    expect(nodes.length).toBe(3);
    expect(nodes[0].textContent).toBe("前 ");
    expect(nodes[2].textContent).toBe(" 后");
    const math = container.querySelector(".rd-inline-math")!;
    expect(math.querySelector(".katex")).toBeTruthy();
    expect(math.textContent).toContain("x");
    expect([...container.childNodes].filter((n) => n.nodeType === Node.TEXT_NODE).map((n) => n.textContent))
      .toEqual(["前 ", " 后"]);
  });

  test("相邻两个公式：各渲染一个 .rd-inline-math，间隔文本保留", () => {
    const { container } = render(<InlineMathText text={"前 $a$ $b$ 后"} />);
    const maths = [...container.querySelectorAll(".rd-inline-math")];
    expect(maths.length).toBe(2);
    expect(maths[0].querySelector(".katex")).toBeTruthy();
    expect(maths[1].querySelector(".katex")).toBeTruthy();
    expect([...container.childNodes].filter((n) => n.nodeType === Node.TEXT_NODE).map((n) => n.textContent))
      .toEqual(["前 ", " ", " 后"]);
  });

  test("$$…$$ 单行双美元：渲染为公式且不残留 $ 定界符", () => {
    const { container } = render(<InlineMathText text={"前 $$x+y$$ 后"} />);
    const math = container.querySelector(".rd-inline-math")!;
    expect(math.querySelector(".katex")).toBeTruthy();
    expect(container.textContent).not.toContain("$");
    expect([...container.childNodes].filter((n) => n.nodeType === Node.TEXT_NODE).map((n) => n.textContent))
      .toEqual(["前 ", " 后"]);
  });

  test("\\scriptstyle 前缀被规范化：不把行内公式缩成小号样式", () => {
    const { container } = render(<InlineMathText text={"a $\\scriptstyle x$ b"} />);
    const math = container.querySelector(".rd-inline-math")!;
    expect(math.innerHTML).not.toContain("scriptstyle");
    expect(math.querySelector(".katex")).toBeTruthy();
  });

  test("非法 TeX：不抛错，走 KaTeX throwOnError=false 的 .katex-error 兜底，其余文本仍渲染", () => {
    const { container } = render(<InlineMathText text={"前 $\\frac{$ 后"} />);
    const math = container.querySelector(".rd-inline-math")!;
    expect(math).toBeTruthy();
    expect(math.querySelector(".katex-error")).toBeTruthy();
    expect(container.textContent).toContain("前 ");
    expect(container.textContent).toContain(" 后");
  });
});

describe("CitationChips", () => {
  test("单个 [3]：带 role/tabIndex/title 的可点 chip，点击与 Enter/Space 回调 onCite(3)，其它键不响应", () => {
    const onCite = vi.fn();
    const { container } = render(<CitationChips text="见文献 [3]。" onCite={onCite} />);
    expect(container.textContent).toBe("见文献 [3]。");
    const chip = container.querySelector(".anchor-chip")!;
    expect(chip.textContent).toBe("[3]");
    expect(chip.className).toBe("chip anchor-chip clickable");
    expect(chip.getAttribute("role")).toBe("button");
    expect(chip.getAttribute("tabIndex")).toBe("0");
    expect(chip.getAttribute("title")).toBe("跳转到参考文献 [3]");

    fireEvent.click(chip);
    expect(onCite).toHaveBeenLastCalledWith(3);
    const enter = fireEvent.keyDown(chip, { key: "Enter" });
    expect(enter).toBe(false);   // preventDefault
    expect(onCite).toHaveBeenLastCalledWith(3);
    fireEvent.keyDown(chip, { key: " " });
    expect(onCite).toHaveBeenLastCalledWith(3);
    fireEvent.keyDown(chip, { key: "a" });
    fireEvent.keyDown(chip, { key: "Enter", isComposing: true });
    expect(onCite).toHaveBeenCalledTimes(4);
  });

  test("分组引用 [13, 14] 与中文逗号 [13，14]：逐号拆成独立 chip，中间保留逗号分隔", () => {
    const onCite = vi.fn();
    const { container, rerender } = render(
      <CitationChips text="见 [13, 14] 与 [15，16]" onCite={onCite} />,
    );
    const chips = [...container.querySelectorAll(".anchor-chip")];
    expect(chips.map((c) => c.textContent)).toEqual(["[13]", "[14]", "[15]", "[16]"]);
    expect(chips.map((c) => c.getAttribute("title"))).toEqual([
      "跳转到参考文献 [13]", "跳转到参考文献 [14]",
      "跳转到参考文献 [15]", "跳转到参考文献 [16]",
    ]);
    expect(container.textContent).toBe("见 [13], [14] 与 [15], [16]");
    fireEvent.click(chips[0]);
    fireEvent.click(chips[1]);
    fireEvent.click(chips[3]);
    expect(onCite.mock.calls.map((c) => c[0])).toEqual([13, 14, 16]);

    // 无 onCite 时退回纯文本
    rerender(<CitationChips text="见 [13, 14]" />);
    expect(container.querySelector(".anchor-chip")).toBeNull();
    expect(container.textContent).toBe("见 [13, 14]");
  });

  test("公式与引用混合：as in $x^2$ [3] 同时渲染公式节点与引用 chip；公式内部的 [3] 不误判引用", () => {
    const onCite = vi.fn();
    const { container, rerender } = render(
      <CitationChips text="as in $x^2$ [3]" onCite={onCite} />,
    );
    expect(container.querySelectorAll(".rd-inline-math").length).toBe(1);
    expect(container.querySelector(".rd-inline-math .katex")).toBeTruthy();
    const chips = container.querySelectorAll(".anchor-chip");
    expect(chips.length).toBe(1);
    expect(chips[0].textContent).toBe("[3]");
    fireEvent.click(chips[0]);
    expect(onCite).toHaveBeenCalledWith(3);

    rerender(<CitationChips text="$[3]$" onCite={onCite} />);
    expect(container.querySelectorAll(".rd-inline-math").length).toBe(1);
    expect(container.querySelector(".anchor-chip")).toBeNull();
    expect(onCite).toHaveBeenCalledTimes(1);
  });

  test("onCite 缺省：引用标记保持纯文本（含公式），不生成 chip 也不回调", () => {
    const { container } = render(<CitationChips text={"见 [3] 与 $x$"} />);
    expect(container.querySelector(".anchor-chip")).toBeNull();
    expect(container.querySelector(".rd-inline-math .katex")).toBeTruthy();
    expect(container.textContent).toContain("见 [3] 与 x");
  });

  test("highlightRef：匹配编号的 chip 带 on 类，其余不带；null 时全部不带", () => {
    const { container, rerender } = render(
      <CitationChips text="[3] [13, 14]" onCite={vi.fn()} highlightRef={13} />,
    );
    const chips = [...container.querySelectorAll(".anchor-chip")];
    expect(chips.map((c) => c.classList.contains("on"))).toEqual([false, true, false]);
    rerender(<CitationChips text="[3] [13, 14]" onCite={vi.fn()} highlightRef={null} />);
    expect([...container.querySelectorAll(".anchor-chip")].every((c) => !c.classList.contains("on")))
      .toBe(true);
  });

  test("非引用方括号（[1234] / []）保持纯文本，不误生成 chip", () => {
    const { container } = render(<CitationChips text="[1234] [] [a]" onCite={vi.fn()} />);
    expect(container.querySelector(".anchor-chip")).toBeNull();
    expect(container.textContent).toBe("[1234] [] [a]");
  });
});

describe("FormulaBlock", () => {
  test("渲染 .formula-block 与 KaTeX；点击复制把 LaTeX 写入剪贴板并短暂切到「已复制」，1.5s 后恢复", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn().mockResolvedValue(undefined);
    stubClipboard(writeText);
    const latex = "E = mc^2";
    const { container, getByRole } = render(<FormulaBlock latex={latex} />);
    expect(container.querySelector(".formula-block")).toBeTruthy();
    expect(container.querySelector(".rd-formula-body .katex")).toBeTruthy();
    expect(container.querySelector(".rd-formula-body")!.textContent).toContain("E=mc2");

    const btn = getByRole("button", { name: "复制 LaTeX" });
    fireEvent.click(btn);
    await act(async () => { await Promise.resolve(); });
    expect(writeText).toHaveBeenCalledWith(latex);
    expect(btn.textContent).toContain("已复制");
    act(() => { vi.advanceTimersByTime(1500); });
    expect(btn.textContent).toBe("复制 LaTeX");
    expect(writeText).toHaveBeenCalledTimes(1);
  });

  test("复制失败（剪贴板拒绝且无 execCommand）：经全局岛发「复制失败 / 剪贴板不可用」错误 toast", async () => {
    const writeText = vi.fn().mockRejectedValue(new Error("denied"));
    stubClipboard(writeText);
    render(
      <IslandProvider>
        <FormulaBlock latex="x^2" />
        <Toast />
      </IslandProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "复制 LaTeX" }));
    await waitFor(() => expect(screen.getByText("复制失败")).toBeTruthy());
    expect(screen.getByText("剪贴板不可用")).toBeTruthy();
    expect(screen.getByRole("button", { name: "复制 LaTeX" }).textContent).not.toContain("已复制");
  });

  test("onLocate 可选：缺省不渲染定位按钮；传入后点击回调", () => {
    const onLocate = vi.fn();
    const { container, rerender, getByRole } = render(<FormulaBlock latex="x" />);
    expect(container.querySelectorAll(".rd-formula-acts button").length).toBe(1);
    expect(screen.queryByRole("button", { name: /在原版 PDF 定位/ })).toBeNull();

    rerender(<FormulaBlock latex="x" onLocate={onLocate} />);
    const loc = getByRole("button", { name: /在原版 PDF 定位/ });
    expect(loc.textContent).toContain("在原版 PDF 定位");
    fireEvent.click(loc);
    expect(onLocate).toHaveBeenCalledTimes(1);
  });

  test("非法 LaTeX：KaTeX 错误态渲染不崩（.katex-error）", () => {
    const { container } = render(<FormulaBlock latex="\frac{" />);
    expect(container.querySelector(".formula-block")).toBeTruthy();
    expect(container.querySelector(".katex-error")).toBeTruthy();
  });
});

describe("AccCard", () => {
  test("默认折叠、点击标题按钮开合，aria-expanded 与 open 类同步；defaultOpen 初始展开", () => {
    const { container, unmount } = render(
      <AccCard title="图表标题"><p>内容</p></AccCard>,
    );
    const btn = container.querySelector(".acc-head-btn") as HTMLButtonElement;
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(container.querySelector(".card.acc")!.classList.contains("open")).toBe(false);
    expect(container.querySelector(".acc-inner p")!.textContent).toBe("内容");
    fireEvent.click(btn);
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    expect(container.querySelector(".card.acc")!.classList.contains("open")).toBe(true);
    fireEvent.click(btn);
    expect(btn.getAttribute("aria-expanded")).toBe("false");

    unmount();
    const view2 = render(<AccCard title="默认开" defaultOpen><p>x</p></AccCard>);
    expect(view2.container.querySelector(".acc-head-btn")!.getAttribute("aria-expanded")).toBe("true");
    expect(view2.container.querySelector(".card.acc")!.classList.contains("open")).toBe(true);
  });
});

describe("markSnippet", () => {
  test("空查询返回原串不包 mark；多词去重、大小写不敏感命中为 mark.rd-hit-mark", () => {
    const { container, rerender } = render(<div>{markSnippet("Hello world", "   ")}</div>);
    expect(container.querySelector("mark")).toBeNull();
    expect(container.textContent).toBe("Hello world");

    rerender(<div>{markSnippet("Hello world hello", "hello HELLO")}</div>);
    const marks = [...container.querySelectorAll("mark.rd-hit-mark")];
    expect(marks.map((m) => m.textContent)).toEqual(["Hello", "hello"]);
    expect(container.textContent).toBe("Hello world hello");
  });

  test("正则特殊字符按字面匹配：a.b 只命中 a.b 不命中 axb；拼接文本与原串一致", () => {
    const { container } = render(<div>{markSnippet("axb a.b (x)", "a.b (x)")}</div>);
    const marks = [...container.querySelectorAll("mark.rd-hit-mark")];
    expect(marks.map((m) => m.textContent)).toEqual(["a.b", "(x)"]);
    expect(container.textContent).toBe("axb a.b (x)");
    expect(container.querySelectorAll("span").length).toBeGreaterThan(0);
  });
});
