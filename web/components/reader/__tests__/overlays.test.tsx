/**
 * components/reader/Overlays.tsx：阅读器浮层组。
 * 覆盖：HoverPop 公式块（有/无 latex）、普通块译文（公式渲染 / 格式回退 / 保真待核对小标）、
 * 未译块点按翻译、translating 态、块不在当前页、点位夹取到视口内、关闭按钮与 mouseLeave；
 * ImmersiveToc 浮动按钮/抽屉开合与遮罩；ConfirmHost 受控确认框确认/取消与缺省文案。
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import { ConfirmHost, HoverPop, ImmersiveToc } from "../Overlays";
import type { Block } from "@/features/reader/docir-types";
import type { TranslationEntry } from "@/lib/api";

const blockOf = (over: Partial<Block> = {}): Block => ({
  id: "b1", type: "text", text: "原文", page: 1, bbox: [0, 0, 1, 1], section_path: "", ...over,
});

const transOf = (over: Partial<TranslationEntry> = {}): TranslationEntry => ({
  text: "译文", format_ok: true, ...over,
});

const hoverProps = (over: Partial<Parameters<typeof HoverPop>[0]> = {}) => ({
  hover: { x: 100, y: 100, bid: "b1" },
  blocks: [blockOf()],
  trans: {},
  translating: null,
  onTranslateOne: vi.fn(),
  onClose: vi.fn(),
  ...over,
});

describe("HoverPop", () => {
  test("公式块有 latex：渲染 FormulaBlock；点位 top = y+14；关闭按钮与 mouseLeave 都回调 onClose", () => {
    const props = hoverProps({
      blocks: [blockOf({ id: "b1", type: "formula", text: "", latex: "E=mc^2" })],
    });
    const { container } = render(<HoverPop {...props} />);
    const pop = container.querySelector(".rd-hover-pop")!;
    expect(pop.getAttribute("style")).toContain("top: 114px");
    expect(pop.querySelector(".rd-pop-head b")!.textContent).toBe("悬停翻译（b1）");
    expect(pop.querySelector(".formula-block .katex")).toBeTruthy();
    expect(container.textContent).not.toContain("公式块不翻译");
    expect(screen.queryByRole("button", { name: "翻译本块" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "关闭悬停翻译" }));
    expect(props.onClose).toHaveBeenCalledTimes(1);
    fireEvent.mouseLeave(pop);
    expect(props.onClose).toHaveBeenCalledTimes(2);
  });

  test("点位夹取：y 过大时 top 不超过 window.innerHeight - 220", () => {
    const props = hoverProps({ hover: { x: 10, y: 1000, bid: "b1" } });
    const { container } = render(<HoverPop {...props} />);
    expect(container.querySelector(".rd-hover-pop")!.getAttribute("style"))
      .toContain(`top: ${window.innerHeight - 220}px`);
  });

  test("公式块无 latex：显示「公式块不翻译」提示，不渲染 FormulaBlock", () => {
    const props = hoverProps({
      blocks: [blockOf({ id: "b1", type: "formula", text: "raw", latex: null })],
    });
    const { container } = render(<HoverPop {...props} />);
    expect(container.textContent).toContain("公式块不翻译（LaTeX 原样保留）。");
    expect(container.querySelector(".formula-block")).toBeNull();
  });

  test("普通块已译：译文经 InlineMathText 渲染公式；格式未过加 kv 与 title；保真未过出「待核对」小标", () => {
    const props = hoverProps({
      trans: {
        b1: transOf({
          text: "译文 $x^2$", format_ok: false, fidelity_ok: false,
          fidelity_warnings: [{ code: "number_lost", detail: "数字 3 丢失", severity: "high" }],
        }),
      },
    });
    const { container } = render(<HoverPop {...props} />);
    const tr = container.querySelector(".rd-hover-tr")!;
    expect(tr.className).toBe("rd-hover-tr kv");
    expect(tr.getAttribute("title")).toBe("占位符校验未过 · 已回退原文");
    expect(tr.querySelector(".rd-inline-math .katex")).toBeTruthy();
    expect(tr.textContent).not.toContain("$");
    const badge = container.querySelector("[data-testid='fidelity-check']")!;
    expect(badge.textContent).toBe("待核对");
    expect(badge.getAttribute("title")).toBe("待核对：数字 3 丢失");
    expect(container.querySelector(".rd-hover-hint")).toBeNull();
  });

  test("普通块已译且格式/保真通过：无 kv 类、无 title、无「待核对」小标", () => {
    const props = hoverProps({
      trans: { b1: transOf({ text: "正常译文", format_ok: true, fidelity_ok: true }) },
    });
    const { container } = render(<HoverPop {...props} />);
    const tr = container.querySelector(".rd-hover-tr")!;
    expect(tr.className).toBe("rd-hover-tr");
    expect(tr.getAttribute("title")).toBeNull();
    expect(container.querySelector("[data-testid='fidelity-check']")).toBeNull();
    expect(tr.textContent).toBe("正常译文");
  });

  test("普通块未译：提示悬停不调 LLM；点「翻译本块」回调 bid；translating 时按钮禁用并显示「翻译中…」", () => {
    const props = hoverProps();
    const { container, rerender } = render(<HoverPop {...props} />);
    expect(container.textContent).toContain("未翻译（悬停不调用 LLM）。");
    const btn = screen.getByRole("button", { name: "翻译本块" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    fireEvent.click(btn);
    expect(props.onTranslateOne).toHaveBeenCalledWith("b1");

    rerender(<HoverPop {...props} translating={{ done: 1, total: 3 }} />);
    const busyBtn = screen.getByRole("button", { name: "翻译中…" }) as HTMLButtonElement;
    expect(busyBtn.disabled).toBe(true);
    fireEvent.click(busyBtn);
    expect(props.onTranslateOne).toHaveBeenCalledTimes(1);
  });

  test("块不在当前页：只显示「块不在当前页。」，不渲染译文/翻译按钮", () => {
    const props = hoverProps({ hover: { x: 100, y: 100, bid: "missing" } });
    const { container } = render(<HoverPop {...props} />);
    expect(container.textContent).toContain("块不在当前页。");
    expect(container.querySelector(".formula-block")).toBeNull();
    expect(container.querySelector(".rd-hover-tr")).toBeNull();
    expect(screen.queryByRole("button", { name: "翻译本块" })).toBeNull();
  });
});

describe("ImmersiveToc", () => {
  test("关闭态：浮动按钮带 aria-expanded=false / aria-controls，抽屉无 open 类且无遮罩", () => {
    const onToggle = vi.fn();
    const { container, getByTestId } = render(
      <ImmersiveToc open={false} onToggle={onToggle}><p>目录树</p></ImmersiveToc>,
    );
    const btn = getByTestId("toc-float");
    expect(btn.getAttribute("aria-label")).toBe("目录（章节树）");
    expect(btn.getAttribute("title")).toBe("目录（章节树）");
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(btn.getAttribute("aria-controls")).toBe("toc-drawer");
    expect(container.querySelector(".toc-drawer-mask")).toBeNull();
    const drawer = getByTestId("toc-drawer");
    expect(drawer.id).toBe("toc-drawer");
    expect(drawer.classList.contains("open")).toBe(false);
    expect(drawer.querySelector("p")!.textContent).toBe("目录树");
    fireEvent.click(btn);
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  test("打开态：抽屉加 open 类、出现遮罩，点遮罩回调 onToggle", () => {
    const onToggle = vi.fn();
    const { container, getByTestId } = render(
      <ImmersiveToc open onToggle={onToggle}><p>目录树</p></ImmersiveToc>,
    );
    expect(getByTestId("toc-float").getAttribute("aria-expanded")).toBe("true");
    expect(getByTestId("toc-drawer").classList.contains("open")).toBe(true);
    const mask = container.querySelector(".toc-drawer-mask")!;
    expect(mask).toBeTruthy();
    fireEvent.click(mask);
    expect(onToggle).toHaveBeenCalledTimes(1);
  });
});

describe("ConfirmHost", () => {
  test("state 为 null：不渲染对话框", () => {
    render(<ConfirmHost state={null} onSettle={vi.fn()} />);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  test("有 state：渲染标题/描述/自定义确认文案与 danger；确认回调 onSettle(true)、取消回调 onSettle(false)", () => {
    const onSettle = vi.fn();
    const { rerender } = render(
      <ConfirmHost
        state={{ title: "删除划线？", desc: "不可恢复", confirmLabel: "删除", danger: true }}
        onSettle={onSettle} />,
    );
    let dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("删除划线？");
    expect(dialog.textContent).toContain("不可恢复");
    const confirm = within(dialog).getByRole("button", { name: "删除" });
    expect(confirm.className).toBe("btn danger");
    fireEvent.click(confirm);
    // Radix Close 同时触发 onOpenChange(false) 与按钮 onClick → onSettle 先收 true 再收 false，
    // 只要 onSettle(true) 确实被调用（确认动作发生）即可
    expect(onSettle.mock.calls).toContainEqual([true]);

    onSettle.mockClear();
    rerender(<ConfirmHost state={{ title: "继续？", desc: "" }} onSettle={onSettle} />);
    dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("继续？");
    const fallback = within(dialog).getByRole("button", { name: "确认" });
    expect(fallback.className).toBe("btn");
    fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
    expect(onSettle).toHaveBeenCalledWith(false);
    expect(onSettle.mock.calls).not.toContainEqual([true]);
  });
});
