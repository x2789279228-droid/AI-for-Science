/**
 * chat/Composer：输入框 + 思考档位 + 发送/停止 + 检索范围胶囊（向上弹文献多选）+ Agent 选择。
 * 覆盖：输入/高度自适应、Enter 发送（Shift+Enter / IME / 空输入 / canSend / busy / disabled 拦截）；
 * busy 停止钮与 placeholder；思考档位 aria 与回调；范围弹层论文过滤/勾选/空态、
 * Esc 与点击外部关闭、点内部/触发器不关闭；Agent 下拉选中/降级 note/选中类/回调/Esc/遮罩。
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import Composer, { type ComposerProps, type ThinkEffort } from "../Composer";
import type { Paper } from "@/lib/api";

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "论文一", arxiv_id: "", page_count: 10, supersedes: "", parsed: true,
  docir_path: "", created_at: 0, ...over,
});

const propsOf = (over: Partial<ComposerProps> = {}): ComposerProps => ({
  question: "", onQuestion: vi.fn(), placeholder: "对选中的论文提问…",
  busy: false, disabled: false, canSend: true, textareaRef: { current: null },
  thinkEffort: "auto", onThinkEffort: vi.fn(),
  scopeTitle: "1 篇论文", scopeLabel: "已选 1 篇", scopeOpen: false, onScopeOpen: vi.fn(),
  scopeEmptyText: "文献库为空，先去上传 PDF。", scopePickText: "选择参与检索的论文",
  papers: [paperOf()], selected: new Set(["p1"]), onToggleSelected: vi.fn(),
  agent: "auto", onAgent: vi.fn(),
  agentOptions: [
    { value: "auto", label: "自动路由", ready: true, note: "按问题类型分派" },
    { value: "reader", label: "Reader", ready: true, note: "单篇精读" },
    { value: "graph", label: "Graph", ready: false },
  ],
  onSend: vi.fn(), onStop: vi.fn(),
  ...over,
});

describe("输入与发送", () => {
  test("受控输入与 placeholder；onChange 回调并自适应高度（上限 220px）", () => {
    const props = propsOf({ question: "已有内容" });
    const { container } = render(<Composer {...props} />);
    const ta = container.querySelector("textarea.dock-input") as HTMLTextAreaElement;
    expect(ta.value).toBe("已有内容");
    expect(ta.placeholder).toBe("对选中的论文提问…");
    expect(ta.getAttribute("aria-label")).toBe("提问输入框");
    // jsdom scrollHeight=0 → 先 auto 再 "0px"；自定义大值验证封顶 220px
    Object.defineProperty(ta, "scrollHeight", { configurable: true, value: 500 });
    fireEvent.change(ta, { target: { value: "新问题" } });
    expect(props.onQuestion).toHaveBeenCalledWith("新问题");
    expect(ta.style.height).toBe("220px");
    Object.defineProperty(ta, "scrollHeight", { configurable: true, value: 48 });
    fireEvent.change(ta, { target: { value: "短" } });
    expect(ta.style.height).toBe("48px");
  });

  test("Enter 发送：可发送时回调 onSend 并阻止默认换行；Shift+Enter / IME 组合 / 空输入 / canSend=false 不发送", () => {
    const props = propsOf({ question: "问题", canSend: true });
    const { container } = render(<Composer {...props} />);
    const ta = container.querySelector("textarea")!;
    const enter = fireEvent.keyDown(ta, { key: "Enter" });
    expect(enter).toBe(false);   // preventDefault
    expect(props.onSend).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(ta, { key: "Enter", shiftKey: true });
    fireEvent.keyDown(ta, { key: "Enter", isComposing: true });
    fireEvent.keyDown(ta, { key: "a" });
    expect(props.onSend).toHaveBeenCalledTimes(1);

    // 空输入：Enter 仍阻止换行但不发送
    const empty = propsOf({ question: "   " });
    const v2 = render(<Composer {...empty} />);
    expect(fireEvent.keyDown(v2.container.querySelector("textarea")!, { key: "Enter" })).toBe(false);
    expect(empty.onSend).not.toHaveBeenCalled();

    // canSend=false：不发送（按钮也禁用）
    const noSend = propsOf({ question: "问题", canSend: false });
    const v3 = render(<Composer {...noSend} />);
    fireEvent.keyDown(v3.container.querySelector("textarea")!, { key: "Enter" });
    expect(noSend.onSend).not.toHaveBeenCalled();
    expect((screen.getAllByRole("button", { name: "发送" }).at(-1) as HTMLButtonElement).disabled)
      .toBe(true);
  });

  test("发送按钮：可发送时点击回调 onSend，不可发送时禁用", () => {
    const props = propsOf({ question: "问", canSend: true });
    render(<Composer {...props} />);
    const btn = screen.getByRole("button", { name: "发送" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    expect(btn.getAttribute("title")).toBe("发送（Enter）");
    fireEvent.click(btn);
    expect(props.onSend).toHaveBeenCalledTimes(1);
  });

  test("busy：显示停止钮并回调 onStop，输入框禁用、placeholder「Agent 执行中…」；disabled：加载历史占位且禁用但不出停止钮", () => {
    const busyProps = propsOf({ busy: true, question: "问" });
    const { container, rerender } = render(<Composer {...busyProps} />);
    const ta = container.querySelector("textarea") as HTMLTextAreaElement;
    expect(ta.disabled).toBe(true);
    expect(ta.placeholder).toBe("Agent 执行中…");
    expect(screen.queryByRole("button", { name: "发送" })).toBeNull();
    const stop = screen.getByRole("button", { name: "停止生成" });
    expect(stop.getAttribute("data-testid")).toBe("stop-btn");
    fireEvent.click(stop);
    expect(busyProps.onStop).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(ta, { key: "Enter" });
    expect(busyProps.onSend).not.toHaveBeenCalled();

    rerender(<Composer {...propsOf({ disabled: true, question: "问" })} />);
    const ta2 = container.querySelector("textarea") as HTMLTextAreaElement;
    expect(ta2.disabled).toBe(true);
    expect(ta2.placeholder).toBe("正在加载会话历史…");
    expect(screen.queryByRole("button", { name: "停止生成" })).toBeNull();
    const send = screen.getByRole("button", { name: "发送" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
  });
});

describe("思考档位", () => {
  test("三档分段按钮：选中档带 on 类与 aria-pressed，点击回调 onThinkEffort", () => {
    const props = propsOf({ thinkEffort: "deep" });
    render(<Composer {...props} />);
    const group = screen.getByRole("group", { name: "思考档位" });
    expect(group.getAttribute("data-testid")).toBe("think-switch");
    const btns = [...group.querySelectorAll("button")] as HTMLButtonElement[];
    expect(btns.map((b) => b.textContent)).toEqual(["自动", "关闭", "深度"]);
    expect(btns.map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "false", "true"]);
    expect(btns.map((b) => b.classList.contains("on"))).toEqual([false, false, true]);
    expect(btns[0].getAttribute("title")).toBe("自适应思考：简单题直答，复杂题轻量思考（推荐）");
    fireEvent.click(btns[1]);
    expect(props.onThinkEffort).toHaveBeenCalledWith<[ThinkEffort]>("off");
    fireEvent.click(btns[0]);
    expect(props.onThinkEffort).toHaveBeenLastCalledWith("auto");
  });
});

describe("检索范围弹层", () => {
  test("触发器 aria/title/回调；打开后只列已解析论文、勾选态与回调；空列表显示空态文案", () => {
    const props = propsOf({
      papers: [
        paperOf({ id: "p1", title: "已解析一", parsed: true }),
        paperOf({ id: "p2", title: "未解析", parsed: false }),
        paperOf({ id: "p3", title: "已解析二", parsed: true }),
      ],
      selected: new Set(["p1"]),
    });
    const { container, rerender } = render(<Composer {...props} />);
    const toggle = screen.getByTestId("scope-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.getAttribute("aria-haspopup")).toBe("true");
    expect(toggle.getAttribute("title")).toBe("检索范围：1 篇论文");
    expect(toggle.textContent).toContain("已选 1 篇");
    fireEvent.click(toggle);
    expect(props.onScopeOpen).toHaveBeenCalledWith(true);

    rerender(<Composer {...props} scopeOpen />);
    expect(screen.getByTestId("scope-toggle").getAttribute("aria-expanded")).toBe("true");
    const pop = screen.getByRole("group", { name: "检索范围" });
    expect(pop.className).toContain("scope-pop");
    expect(pop.querySelector(".menu-label")!.textContent).toBe("选择参与检索的论文");
    const labels = [...pop.querySelectorAll("label.scope-item")];
    expect(labels.length).toBe(2);   // 未解析的 p2 不出现
    expect(labels.map((l) => l.querySelector("span")!.textContent)).toEqual(["已解析一", "已解析二"]);
    expect(labels.map((l) => l.querySelector("span")!.getAttribute("title")))
      .toEqual(["已解析一", "已解析二"]);
    const boxes = labels.map((l) => l.querySelector("input") as HTMLInputElement);
    expect(boxes.map((b) => b.checked)).toEqual([true, false]);
    expect(container.querySelector(".scope-empty")).toBeNull();
    fireEvent.click(boxes[1]);
    expect(props.onToggleSelected).toHaveBeenCalledWith("p3", true);
    fireEvent.click(boxes[0]);
    expect(props.onToggleSelected).toHaveBeenLastCalledWith("p1", false);

    rerender(<Composer {...props} scopeOpen papers={[paperOf({ parsed: false })]} />);
    expect(container.querySelector(".scope-empty")!.textContent).toBe("文献库为空，先去上传 PDF。");
  });

  test("关闭：Esc 与点击外部关闭；点击弹层内部 / 触发器自身不关闭", () => {
    const props = propsOf({ scopeOpen: true });
    const { container } = render(<Composer {...props} />);
    const pop = container.querySelector(".scope-pop")!;
    fireEvent.mouseDown(pop);
    expect(props.onScopeOpen).not.toHaveBeenCalled();
    fireEvent.mouseDown(screen.getByTestId("scope-toggle"));
    expect(props.onScopeOpen).not.toHaveBeenCalled();

    fireEvent.mouseDown(document.body);
    expect(props.onScopeOpen).toHaveBeenLastCalledWith(false);
    fireEvent.keyDown(document, { key: "a" });
    expect(props.onScopeOpen).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(props.onScopeOpen).toHaveBeenLastCalledWith(false);
    expect(props.onScopeOpen).toHaveBeenCalledTimes(2);
  });

  test("关闭时不挂 document 监听：Esc / mousedown 不触发 onScopeOpen", () => {
    const props = propsOf({ scopeOpen: false });
    render(<Composer {...props} />);
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.mouseDown(document.body);
    expect(props.onScopeOpen).not.toHaveBeenCalled();
  });
});

describe("AgentDrop", () => {
  test("按钮显示当前 Agent 标签（未知值回落首项）；展开菜单列出全部选项、降级 note、选中类；点击项回调并关闭", () => {
    const onAgent = vi.fn();
    const { rerender } = render(<Composer {...propsOf({ agent: "auto", onAgent })} />);
    const btn = screen.getByRole("button", { name: /自动路由/ });
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(btn.getAttribute("aria-haspopup")).toBe("menu");
    expect(btn.getAttribute("title")).toBe("选择承接本次提问的 Agent");
    fireEvent.click(btn);
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    const menu = screen.getByRole("menu");
    const items = [...menu.querySelectorAll("[role='menuitem']")] as HTMLButtonElement[];
    expect(items.map((b) => b.textContent)).toEqual([
      "自动路由按问题类型分派", "Reader单篇精读", "Graph降级执行",
    ]);
    expect(items.map((b) => b.classList.contains("sel"))).toEqual([true, false, false]);
    expect(items[1].querySelector(".menu-note")!.textContent).toBe("单篇精读");
    expect(items[2].querySelector(".menu-note")!.textContent).toBe("降级执行");
    fireEvent.click(items[1]);
    expect(onAgent).toHaveBeenCalledWith("reader");
    expect(screen.queryByRole("menu")).toBeNull();

    // 未知值：按钮文案回落首项（自动路由）；合法值 reader 显示 Reader
    rerender(<Composer {...propsOf({ agent: "unknown", onAgent })} />);
    expect(screen.getByRole("button", { name: /自动路由/ })).toBeTruthy();
    rerender(<Composer {...propsOf({ agent: "reader", onAgent })} />);
    expect(screen.getByRole("button", { name: /Reader/ })).toBeTruthy();
  });

  test("菜单关闭：Esc 与遮罩点击；再次点击触发器切换", () => {
    render(<Composer {...propsOf()} />);
    const btn = screen.getByRole("button", { name: /自动路由/ });
    fireEvent.click(btn);
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.keyDown(document, { key: "a" });
    expect(screen.queryByRole("menu")).toBeNull();

    fireEvent.click(btn);
    const mask = document.querySelector(".menu-mask")!;
    expect(mask.getAttribute("aria-hidden")).toBe("true");
    fireEvent.click(mask);
    expect(screen.queryByRole("menu")).toBeNull();

    fireEvent.click(btn);
    fireEvent.click(btn);
    expect(screen.queryByRole("menu")).toBeNull();
  });
});
