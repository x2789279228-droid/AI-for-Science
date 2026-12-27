/**
 * chat/ChatScreen：对话页编排层（流式状态机 useChatStream 以可控桩替代；HTTP 边界的 lib/api 函数打桩）。
 * 重点覆盖界面层防重入：busy 期间切换/新建会话经 pendingNavRef 挂起、流结束自动补做；
 * 历史加载中重新生成被 pendingAskRef 拦下、加载结束自动发出；切走会话时作废排队提问。
 * 另覆盖：空态首页与建议问法（按选中文献/模式变化）、选文范围与 8 篇上限、输入 Enter 发送口径、
 * 会话历史加载/水合渲染（管线、检索明细、思考块、Markdown 引用、Compare/Outline/Graph/Chart、
 * Claims、未能回答折叠、msg-meta）、引用溯源浮层与记忆回放浮层、Trace 抽屉开合与状态、
 * 复制回答成功/失败 toast、重新生成、断点续跑、在途轮次停止、流式尾段、滚动回底按钮、
 * 会话事件（conv-new/conv-open/conv-deleted/conv-refresh）、普通模式 Agent 子集、深链切模式。
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, test, vi } from "vitest";

import ChatScreen from "../ChatScreen";
import Toast from "@/components/ui/Toast";
import { IslandProvider } from "@/lib/island";
import { ShellProvider, useShell } from "@/components/ShellContext";
import { convKeyFor } from "@/lib/api";
import type {
  Anchor, FinalEvent, Hit, MemoryAnchor, Paper, QaTrace, TurnRecord,
} from "@/lib/api";
import type { Turn } from "@/features/chat/stream-acc";


const stream = vi.hoisted(() => {
  const state: { turns: unknown[]; busy: boolean } = { turns: [], busy: false };
  const listeners = new Set<() => void>();
  const set = (patch: { turns?: unknown[]; busy?: boolean }) => {
    if (patch.turns !== undefined) state.turns = patch.turns;
    if (patch.busy !== undefined) state.busy = patch.busy;
    for (const l of listeners) l();
  };
  return {
    state, listeners, set,
    ask: vi.fn(), resumeTurn: vi.fn(), stopGeneration: vi.fn(),
    reset() {
      state.turns = [];
      state.busy = false;
      this.ask.mockReset();
      this.resumeTurn.mockReset();
      this.stopGeneration.mockReset();
      listeners.clear();
    },
  };
});

const apiMocks = vi.hoisted(() => ({
  listConversations: vi.fn(),
  listPapers: vi.fn(),
  getPaper: vi.fn(),
  getConversationTurns: vi.fn(),
  fetchQaTraceOrNull: vi.fn(),
  postMemoryBrief: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, ...apiMocks };
});

vi.mock("@/features/chat/useChatStream", async () => {
  const React = await import("react");
  return {
    useChatStream: () => {
      const [, force] = React.useState(0);
      React.useEffect(() => {
        const l = () => force((x: number) => x + 1);
        stream.listeners.add(l);
        return () => { stream.listeners.delete(l); };
      }, []);
      return {
        turns: stream.state.turns,
        setTurns: (updater: unknown) => {
          const prev = stream.state.turns;
          const next = typeof updater === "function"
            ? (updater as (t: unknown[]) => unknown[])(prev)
            : updater;
          stream.set({ turns: next as unknown[] });
        },
        busy: stream.state.busy,
        ask: stream.ask,
        resumeTurn: stream.resumeTurn,
        stopGeneration: stream.stopGeneration,
        pendingChars: () => 0,
      };
    },
  };
});

vi.mock("@/components/PdfAnchored", async () => {
  const React = await import("react");
  return {
    default: (props: Record<string, unknown>) => React.createElement("div", {
      "data-testid": "pdf-anchored", "data-paper": String(props.paperId), "data-page": String(props.page),
    }),
  };
});

const scrollToSpy = vi.fn();
beforeAll(() => {
  Element.prototype.scrollTo = scrollToSpy as unknown as typeof Element.prototype.scrollTo;
});

beforeEach(() => {
  stream.reset();
  window.localStorage.clear();
  scrollToSpy.mockClear();
  history.replaceState({}, "", "/chat");
  apiMocks.listConversations.mockReset().mockResolvedValue([]);
  apiMocks.listPapers.mockReset().mockResolvedValue([]);
  apiMocks.getPaper.mockReset().mockResolvedValue(null);
  apiMocks.getConversationTurns.mockReset().mockResolvedValue([]);
  apiMocks.fetchQaTraceOrNull.mockReset().mockResolvedValue(null);
  apiMocks.postMemoryBrief.mockReset().mockResolvedValue({ empty: true });
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
});

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "Attention Is All You Need", arxiv_id: "", page_count: 10, supersedes: "",
  parsed: true, docir_path: "", created_at: 0, ...over,
});

const anchorOf = (over: Partial<Anchor> = {}): Anchor => ({
  page: 3, section_path: "2 Method", paper_id: "p1", paper_label: "Paper One",
  bbox: [0, 0, 1, 1], chunk_id: "c1", block_ids: ["b1"], ...over,
});

const hitOf = (over: Partial<Hit> = {}): Hit => ({
  chunk_id: "c1", paper_id: "p1", page: 2, section_path: "1", score: 1, text: "命中片段", ...over,
});

const finalOf = (over: Partial<FinalEvent> = {}): FinalEvent => ({
  answer: "回答", claims: [], mode: "generative", guardrails: [], ...over,
});

const turnOf = (over: Partial<Turn> = {}): Turn => ({
  question: "旧问题", answer: "旧回答", thinking: "", thinkingActive: false,
  trace: [], retrieval: null, final: null, threadId: "t1", tl: [], ...over,
});

const recordOf = (over: Partial<TurnRecord> = {}): TurnRecord => ({
  thread_id: "t1", turn: 1, question: "Q1", answer: "A1", status: "done", created_at: 0, ...over,
});

const renderChat = () => render(
  <IslandProvider>
    <ShellProvider>
      <ChatScreen />
      <Toast />
    </ShellProvider>
  </IslandProvider>,
);

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

describe("空态首页与输入", () => {
  test("挂载：拉会话与文献、订阅简报；选中默认文献后建议问法切到 Attention 专属三题；点建议卡发问并清空输入", async () => {
    apiMocks.listPapers.mockResolvedValue([paperOf()]);
    renderChat();
    expect(screen.getByTestId("chat-empty")).toBeTruthy();
    expect(screen.getByText("读文献，建图谱，每个结论都有出处。")).toBeTruthy();
    expect(screen.queryByTestId("trace-drawer")).toBeNull();
    await waitFor(() => expect(screen.getByTestId("demo-q-0").textContent).toContain("模型用了多少块 GPU？"));
    expect([0, 1, 2].map((i) => screen.getByTestId(`demo-q-${i}`).textContent)).toEqual([
      "模型用了多少块 GPU？", "BLEU 分数是多少？", "对比这篇论文的预训练目标",
    ]);
    expect(apiMocks.listPapers).toHaveBeenCalledWith(false, "paper");
    expect(apiMocks.listConversations).toHaveBeenCalledWith(50, true, "paper");
    expect(apiMocks.postMemoryBrief).toHaveBeenCalledWith("");
    expect(screen.queryByTestId("memory-brief-card")).toBeNull();

    fireEvent.click(screen.getByTestId("demo-q-0"));
    expect(stream.ask).toHaveBeenCalledWith("模型用了多少块 GPU？", undefined);
    const ta = screen.getByLabelText("提问输入框") as HTMLTextAreaElement;
    expect(ta.value).toBe("");
    expect(ta.disabled).toBe(false);
  });

  test("输入框 Enter 发送（canSend 需有已解析文献）；Shift+Enter 与 IME 组合 Enter 不发送", async () => {
    apiMocks.listPapers.mockResolvedValue([paperOf()]);
    renderChat();
    await waitFor(() => expect(screen.getByTestId("demo-q-0").textContent).toContain("GPU"));
    const ta = screen.getByLabelText("提问输入框") as HTMLTextAreaElement;
    fireEvent.change(ta, { target: { value: "我的问题" } });
    expect(ta.value).toBe("我的问题");
    fireEvent.keyDown(ta, { key: "Enter", shiftKey: true });
    fireEvent.keyDown(ta, { key: "Enter", isComposing: true });
    expect(stream.ask).not.toHaveBeenCalled();
    fireEvent.keyDown(ta, { key: "Enter" });
    expect(stream.ask).toHaveBeenCalledWith("我的问题", undefined);
    expect(ta.value).toBe("");
  });

  test("无已解析文献：发送按钮禁用、范围胶囊显示暂无文献、建议问法为通用三题、范围弹层显示空态文案", async () => {
    renderChat();
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalled());
    expect(screen.getByTestId("demo-q-0").textContent).toContain("这篇论文的核心方法是什么？");
    const send = screen.getByRole("button", { name: "发送" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    const toggle = screen.getByTestId("scope-toggle");
    expect(toggle.textContent).toContain("暂无文献");
    expect(toggle.getAttribute("title")).toBe("检索范围：文献库为空");
    fireEvent.click(toggle);
    await waitFor(() => expect(document.querySelector(".scope-empty")!.textContent)
      .toBe("文献库为空，先去上传 PDF。"));
  });

  test("选文范围：勾选/取消更新胶囊与多篇对比建议问法；超过 8 篇触发上限提示并拒绝继续勾选，取消后提示消失", async () => {
    const papers = Array.from({ length: 10 }, (_, i) => paperOf({ id: `p${i + 1}`, title: `论文${i + 1}` }));
    apiMocks.listPapers.mockResolvedValue(papers);
    const { container } = renderChat();
    await waitFor(() => expect(screen.getByTestId("scope-toggle").textContent).toContain("已选 1 篇"));
    fireEvent.click(screen.getByTestId("scope-toggle"));
    const boxes = () => [...container.querySelectorAll(".scope-pop input[type='checkbox']")] as HTMLInputElement[];
    expect(boxes().length).toBe(10);
    expect(boxes()[0].checked).toBe(true);

    for (let i = 1; i <= 7; i++) fireEvent.click(boxes()[i]);   // p2..p8 → 共 8 篇
    expect(screen.getByTestId("scope-toggle").textContent).toContain("已选 8 篇");
    expect(screen.getByTestId("scope-toggle").getAttribute("title")).toContain("8 篇论文");
    expect(screen.getByTestId("demo-q-0").textContent).toContain("对比这几篇论文的核心差异");

    fireEvent.click(boxes()[8]);   // p9 → 超过上限
    expect(container.querySelector(".chat-cap-hint")!.textContent)
      .toBe("选文上限 8 篇，已停止勾选（超出部分不参与检索）");
    expect(boxes()[8].checked).toBe(false);
    expect(screen.getByTestId("scope-toggle").textContent).toContain("已选 8 篇");

    fireEvent.click(boxes()[1]);   // 取消 p2 → 7 篇，提示消失
    expect(screen.getByTestId("scope-toggle").textContent).toContain("已选 7 篇");
    expect(container.querySelector(".chat-cap-hint")).toBeNull();
    expect(screen.getByTestId("demo-q-0").textContent).toContain("对比这几篇论文的核心差异");
  });
});

describe("界面层防重入：pendingNavRef / pendingAskRef", () => {
  test("busy 期间切换会话被挂起：不发请求、不改本地指针、界面保持在当前会话", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.listConversations.mockResolvedValue([
      { id: "c1", title: "会话一", turns: 1, updated_at: 0 },
      { id: "c2", title: "会话二", turns: 1, updated_at: 0 },
    ]);
    apiMocks.getConversationTurns.mockImplementation(async (id: string) =>
      id === "c1"
        ? [recordOf({ thread_id: "t1", question: "Q1", answer: "A1" })]
        : [recordOf({ thread_id: "t2", question: "Q2", answer: "A2" })]);
    const { container } = renderChat();
    await waitFor(() => expect(screen.getByText("Q1")).toBeTruthy());
    expect(screen.getByText("A1")).toBeTruthy();
    expect(container.querySelector(".topbar-title")!.textContent).toBe("会话一");
    expect(container.querySelector(".trace-drawer-head .chip")!.textContent).toBe("待命");

    act(() => { stream.set({ busy: true }); });
    expect(container.querySelector(".trace-drawer-head .chip")!.textContent).toBe("执行中");
    expect(screen.getByLabelText("提问输入框").getAttribute("placeholder")).toBe("Agent 执行中…");
    expect(screen.getByTestId("stop-btn")).toBeTruthy();

    act(() => {
      window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id: "c2" } }));
    });
    expect(apiMocks.getConversationTurns).not.toHaveBeenCalledWith("c2");
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c1");
    expect(container.querySelector(".topbar-title")!.textContent).toBe("会话一");
    expect(screen.getByText("Q1")).toBeTruthy();
  });

  test("busy 结束后 pendingNavRef 补做会话切换：切到目标会话并加载其历史", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.listConversations.mockResolvedValue([
      { id: "c1", title: "会话一", turns: 1, updated_at: 0 },
      { id: "c2", title: "会话二", turns: 1, updated_at: 0 },
    ]);
    apiMocks.getConversationTurns.mockImplementation(async (id: string) =>
      id === "c1"
        ? [recordOf({ thread_id: "t1", question: "Q1", answer: "A1" })]
        : [recordOf({ thread_id: "t2", question: "Q2", answer: "A2" })]);
    const { container } = renderChat();
    await waitFor(() => expect(screen.getByText("Q1")).toBeTruthy());
    act(() => { stream.set({ busy: true }); });
    act(() => {
      window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id: "c2" } }));
    });
    expect(apiMocks.getConversationTurns).not.toHaveBeenCalledWith("c2");   // busy 中仍挂起
    await act(async () => { stream.set({ busy: false }); });
    await waitFor(() => expect(apiMocks.getConversationTurns).toHaveBeenCalledWith("c2"));
    await waitFor(() => expect(screen.getByText("Q2")).toBeTruthy());
    expect(screen.getByText("A2")).toBeTruthy();
    expect(container.querySelector(".topbar-title")!.textContent).toBe("会话二");
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c2");
    expect(container.querySelector(".trace-drawer-head .chip")!.textContent).toBe("待命");
  });

  test("busy 期间新建会话挂起：本地指针与轮次保持不变", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.getConversationTurns.mockResolvedValue([recordOf()]);
    const { container } = renderChat();
    await waitFor(() => expect(container.querySelector(".msg-bubble")!.textContent).toBe("Q1"));

    act(() => { stream.set({ busy: true }); });
    act(() => { window.dispatchEvent(new CustomEvent("meridian:conv-new")); });
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c1");
    expect(container.querySelector(".msg-bubble")!.textContent).toBe("Q1");
  });

  test("busy 结束后 pendingNavRef 补做新建会话：移除本地指针、清空轮次并回到空态首页", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.getConversationTurns.mockResolvedValue([recordOf()]);
    const { container } = renderChat();
    await waitFor(() => expect(container.querySelector(".msg-bubble")!.textContent).toBe("Q1"));
    act(() => { stream.set({ busy: true }); });
    act(() => { window.dispatchEvent(new CustomEvent("meridian:conv-new")); });
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c1");   // busy 中仍挂起
    await act(async () => { stream.set({ busy: false }); });
    await waitFor(() => expect(screen.getByTestId("chat-empty")).toBeTruthy());
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBeNull();
    expect(container.querySelector(".msg-bubble")).toBeNull();
    expect(container.querySelector(".topbar-title")).toBeNull();
    expect(apiMocks.getConversationTurns).toHaveBeenCalledTimes(1);   // 只加载过初始 c1，未误发请求
  });

  test("busy 期间连续点两个不同会话：只补做最后一次（前一次意图被覆盖）", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.listConversations.mockResolvedValue([
      { id: "c1", title: "会话一", turns: 1, updated_at: 0 },
      { id: "c2", title: "会话二", turns: 1, updated_at: 0 },
      { id: "c3", title: "会话三", turns: 1, updated_at: 0 },
    ]);
    apiMocks.getConversationTurns.mockImplementation(async (id: string) => {
      const n = id.slice(1);
      return [recordOf({ thread_id: `t${n}`, question: `Q${n}`, answer: `A${n}` })];
    });
    const { container } = renderChat();
    await waitFor(() => expect(screen.getByText("Q1")).toBeTruthy());
    act(() => { stream.set({ busy: true }); });
    act(() => {
      window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id: "c2" } }));
      window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id: "c3" } }));
    });
    expect(apiMocks.getConversationTurns).not.toHaveBeenCalledWith("c2");
    expect(apiMocks.getConversationTurns).not.toHaveBeenCalledWith("c3");
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c1");

    await act(async () => { stream.set({ busy: false }); });
    await waitFor(() => expect(apiMocks.getConversationTurns).toHaveBeenCalledWith("c3"));
    expect(apiMocks.getConversationTurns).not.toHaveBeenCalledWith("c2");   // 被覆盖的前一次不执行
    await waitFor(() => expect(screen.getByText("Q3")).toBeTruthy());
    expect(screen.getByText("A3")).toBeTruthy();
    expect(container.querySelector(".topbar-title")!.textContent).toBe("会话三");
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c3");
  });

  test("busy 期间先点别的会话再点回当前会话：以最后一次意图为准（留在当前会话，不切换）", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.listConversations.mockResolvedValue([
      { id: "c1", title: "会话一", turns: 1, updated_at: 0 },
      { id: "c2", title: "会话二", turns: 1, updated_at: 0 },
    ]);
    apiMocks.getConversationTurns.mockImplementation(async (id: string) =>
      id === "c1"
        ? [recordOf({ thread_id: "t1", question: "Q1", answer: "A1" })]
        : [recordOf({ thread_id: "t2", question: "Q2", answer: "A2" })]);
    const { container } = renderChat();
    await waitFor(() => expect(screen.getByText("Q1")).toBeTruthy());
    act(() => { stream.set({ busy: true }); });
    act(() => {
      window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id: "c2" } }));
      window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id: "c1" } }));
    });
    await act(async () => { stream.set({ busy: false }); });
    // 队列里最后是「回到当前会话」→ 执行时早退，留在 c1，不误切 c2
    expect(container.querySelector(".topbar-title")!.textContent).toBe("会话一");
    expect(screen.getByText("Q1")).toBeTruthy();
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c1");
    expect(apiMocks.getConversationTurns).toHaveBeenCalledTimes(1);
    expect(apiMocks.getConversationTurns).not.toHaveBeenCalledWith("c2");
    expect(container.querySelector(".trace-drawer-head .chip")!.textContent).toBe("待命");
  });

  test("busy 期间切换模式：applyMode 被挂起，流结束后补做并拉取新模式会话列表（pendingNav 机制本身有效）", async () => {
    function ModeSwitch() {
      const { setDocMode } = useShell();
      return <button type="button" onClick={() => setDocMode("general")}>切模式</button>;
    }
    apiMocks.listPapers.mockResolvedValue([]);
    render(
      <IslandProvider>
        <ShellProvider>
          <ChatScreen />
          <ModeSwitch />
        </ShellProvider>
      </IslandProvider>,
    );
    await waitFor(() => expect(apiMocks.listConversations).toHaveBeenCalledWith(50, true, "paper"));
    act(() => { stream.set({ busy: true }); });
    const before = apiMocks.listConversations.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "切模式" }));
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalledWith(false, "general"));
    expect(apiMocks.listConversations.mock.calls.length).toBe(before);   // busy 中不补做

    await act(async () => { stream.set({ busy: false }); });
    await waitFor(() => expect(apiMocks.listConversations)
      .toHaveBeenCalledWith(50, true, "general"));
  });

  test("历史加载中重新生成不丢提问：pendingAskRef 拦下，加载结束自动以原问题 + replaceIndex 发出 ask", async () => {
    stream.set({
      turns: [turnOf({
        question: "待重问", answer: "旧答", final: finalOf({ answer: "旧答" }), threadId: "t1",
      })],
    });
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    const load = deferred<TurnRecord[]>();
    apiMocks.getConversationTurns.mockReturnValueOnce(load.promise);
    const { container } = renderChat();
    await waitFor(() => expect(apiMocks.getConversationTurns).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(screen.getByLabelText("提问输入框").getAttribute("placeholder"))
      .toBe("正在加载会话历史…"));
    expect((screen.getByLabelText("提问输入框") as HTMLTextAreaElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "重新生成" }));
    expect(stream.ask).not.toHaveBeenCalled();   // 被拦下，等加载结束

    await act(async () => { load.resolve([]); await load.promise; });
    await waitFor(() => expect(stream.ask).toHaveBeenCalledWith("待重问", 0));
    expect(stream.ask).toHaveBeenCalledTimes(1);
    // 加载完成且轮次被清空 → 回到首页空态
    await waitFor(() => expect(container.querySelector("[data-testid='chat-empty']")).toBeTruthy());
  });

  test("排队的提问在用户主动切换会话时作废（cancelLoad/openConversation 清 pendingAskRef）", async () => {
    stream.set({
      turns: [turnOf({
        question: "会被取消的提问", answer: "旧答", final: finalOf({ answer: "旧答" }), threadId: "t1",
      })],
    });
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    const loadC1 = deferred<TurnRecord[]>();
    apiMocks.getConversationTurns.mockImplementation((id: string) => {
      if (id === "c1") return loadC1.promise;
      return Promise.resolve([]);
    });
    renderChat();
    await waitFor(() => expect(apiMocks.getConversationTurns).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(screen.getByLabelText("提问输入框").getAttribute("placeholder"))
      .toBe("正在加载会话历史…"));
    fireEvent.click(screen.getByRole("button", { name: "重新生成" }));   // 排队

    act(() => {
      window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id: "c2" } }));
    });
    await waitFor(() => expect(apiMocks.getConversationTurns).toHaveBeenCalledWith("c2"));
    await act(async () => { loadC1.resolve([]); await loadC1.promise; });
    await waitFor(() => expect(screen.getByTestId("chat-empty")).toBeTruthy());
    expect(stream.ask).not.toHaveBeenCalled();
  });
});

describe("会话渲染与交互", () => {
  const traceOf = (): QaTrace => ({
    trace_id: "t1", question: "Q1", status: "done",
    events: [
      { kind: "trace", data: { node: "router", title: "意图识别", summary: "单篇问答", payload: {} } },
      {
        kind: "retrieval",
        data: {
          channels: ["dense"],
          hits: [
            hitOf({ chunk_id: "c1", page: 2, text: "命中片段一" }),
            hitOf({ chunk_id: "c2", page: 3, text: "命中片段二", rerank: 0.5 }),
          ],
        },
      },
      { kind: "reasoning_delta", data: { text: "思考过程" } },
      {
        kind: "final",
        data: finalOf({
          answer: "主回答 [E1]\n\n**未能回答的部分**\n- 某点未明确说明",
          claims: [{
            text: "论断一", status: "supported",
            support: [{ eid: "E1", page: 1, section_path: "1", chunk_id: "c1", quote: "q" }],
          }],
          anchors: { E1: anchorOf() },
          outline: { title: "大纲", sections: ["引言", "方法"] },
          graph_data: {
            nodes: [{ id: "p1", title: "论文一", arxiv_id: "" }], edges: [],
            metrics: {
              backend: "networkx", edge_count: 2,
              nodes: [{
                paper_id: "p1", title: "论文一", pagerank: 0.5, in_degree: 1, out_degree: 1,
                betweenness: 0, year: 2020, community: 0, role: "core",
              }],
            },
          },
          chart_spec: {
            type: "bar", title: "指标", x_label: "x", y_label: "y",
            data: [{ label: "A", value: 1 }],
          },
          compare_table: {
            papers: ["p1"], titles: { p1: "论文一" },
            rows: [{ dimension: "维度", cells: [{ paper_id: "p1", found: false }] }],
          },
          agent: "reader",
        }) as unknown as Record<string, unknown>,
      },
    ],
  });

  test("加载历史：TurnRecord + 回放水合出管线/检索明细/思考块/Markdown 引用/Compare/Outline/Graph/Chart/Claims/未能回答折叠/msg-meta", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.listConversations.mockResolvedValue([
      { id: "c1", title: "会话一", turns: 1, updated_at: 0 },
    ]);
    apiMocks.getConversationTurns.mockResolvedValue([recordOf()]);
    apiMocks.fetchQaTraceOrNull.mockResolvedValue(traceOf());
    apiMocks.listPapers.mockResolvedValue([paperOf()]);
    const { container } = renderChat();
    await waitFor(() => expect(screen.getByText("论断一")).toBeTruthy());

    expect(apiMocks.fetchQaTraceOrNull).toHaveBeenCalledWith("t1");
    expect(container.querySelector(".topbar-title")!.textContent).toBe("会话一");
    // 管线（router 卡）+ 检索明细折叠
    expect(container.querySelector(".pipeline")!.textContent).toContain("意图识别");
    const foldTitle = [...container.querySelectorAll("details.fold summary")].map((s) => s.textContent);
    expect(foldTitle).toContain("检索明细 · 2 块");
    expect(foldTitle).toContain("未能回答的部分（1 条未明确说明）");
    expect(container.querySelector(".hit-row")!.textContent).toContain("p2 §1");
    expect(container.textContent).toContain("命中片段一");
    // 思考块（已完成态）
    expect(container.querySelector(".think-head .think-title")!.textContent).toBe("已深度思考（4 字）");
    // 写作大纲 / 引用图谱 / 图表 / 对比表
    expect(container.textContent).toContain("写作大纲");
    expect(container.textContent).toContain("引用图谱");
    expect(container.querySelector(".chart-svg")).toBeTruthy();
    expect(container.textContent).toContain("指标");
    expect(container.querySelector(".compare-table")).toBeTruthy();
    expect(container.textContent).toContain("未找到");
    // Claims 块
    expect(screen.getByTestId("claims-toggle").textContent).toContain("逐论断溯源 · 1 条");
    // 消息元信息：承接 Agent + 引用条数
    const meta = container.querySelector(".msg-meta")!;
    expect(meta.textContent).toContain("Reader · 单篇精读");
    expect(meta.textContent).toContain("引用 1 条");
    // 末轮操作行
    expect(screen.getByRole("button", { name: "复制回答" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "重新生成" })).toBeTruthy();
  });

  test("引用 chip 点击打开原文溯源浮层；Trace 抽屉开合与 localStorage 持久化；复制回答成功/失败 toast", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.getConversationTurns.mockResolvedValue([recordOf()]);
    apiMocks.fetchQaTraceOrNull.mockResolvedValue(traceOf());
    const { container } = renderChat();
    await waitFor(() => expect(screen.getByText("论断一")).toBeTruthy());

    // 引用溯源浮层：点正文 [E1] chip
    const chip = container.querySelector(".md-body [data-eid='[E1]']")!;
    fireEvent.click(chip);
    const dialog = await screen.findByRole("dialog");
    expect(dialog.getAttribute("aria-label")).toBe("E1 原文溯源");
    expect(screen.getByTestId("pdf-anchored").getAttribute("data-paper")).toBe("p1");
    fireEvent.click(within(dialog).getByRole("button", { name: "关闭" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    // Trace 抽屉
    const toggle = screen.getByTestId("trace-toggle");
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(container.querySelector(".trace-drawer")!.classList.contains("open")).toBe(false);
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(container.querySelector(".trace-drawer")!.classList.contains("open")).toBe(true);
    expect(window.localStorage.getItem("meridian:trace-open")).toBe("1");
    fireEvent.click(within(container.querySelector(".trace-drawer-head")!).getByRole("button", { name: "收起" }));
    expect(container.querySelector(".trace-drawer")!.classList.contains("open")).toBe(false);
    expect(window.localStorage.getItem("meridian:trace-open")).toBe("0");

    // 复制回答：成功 → 岛 success；失败 → 岛 error
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    fireEvent.click(screen.getByRole("button", { name: "复制回答" }));
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent)
      .toBe("已复制到剪贴板"));
    expect(writeText).toHaveBeenCalledWith("主回答 [E1]\n\n**未能回答的部分**\n- 某点未明确说明");

    writeText.mockRejectedValueOnce(new Error("denied"));
    fireEvent.click(screen.getByRole("button", { name: "复制回答" }));
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent).toBe("复制失败"));
    expect(container.querySelector(".toast-detail")!.textContent).toBe("剪贴板不可用");
  });

  test("重新生成：以原问题 + 当前下标调用 ask；记忆引用 [M1] 打开会话回放浮层并可跳转对应会话", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    const memAnchor: MemoryAnchor = {
      memory_id: "m1", kind: "finding", conversation_id: "cx", turn: 2, thread_id: "th1",
      content: "当时的记录", ts: 1700000000,
    };
    apiMocks.getConversationTurns.mockResolvedValue([recordOf()]);
    apiMocks.fetchQaTraceOrNull.mockResolvedValue({
      trace_id: "t1", question: "Q1", status: "done",
      events: [{
        kind: "final",
        data: finalOf({
          answer: "记忆回答 [M1]",
          memory_anchors: { M1: memAnchor },
          anchors: {},
        }),
      }],
    });
    const { container } = renderChat();
    await waitFor(() => expect(screen.getByText("记忆回答")).toBeTruthy());

    fireEvent.click(screen.getByRole("button", { name: "重新生成" }));
    expect(stream.ask).toHaveBeenLastCalledWith("Q1", 0);

    fireEvent.click(container.querySelector(".md-body [data-eid='[M1]']")!);
    const dialog = await screen.findByRole("dialog");
    expect(dialog.getAttribute("aria-label")).toBe("M1 会话轮次回放");
    fireEvent.click(screen.getByTestId("memory-open-conv"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(apiMocks.getConversationTurns).toHaveBeenCalledWith("cx"));
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("cx");
  });

  test("在途轮次（running）：显示「生成中…」、停止钮回调 stopGeneration、Trace 状态「执行中」", async () => {
    const { container } = renderChat();
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalled());
    act(() => {
      stream.set({ turns: [turnOf({ question: "运行中的问题", running: true, answer: "", final: null })] });
    });
    expect(container.querySelector(".chat-running")!.textContent).toBe("生成中…");
    expect(container.querySelector(".topbar-title")!.textContent).toBe("运行中的问题");
    const stop = screen.getByTestId("stop-btn");
    fireEvent.click(stop);
    expect(stream.stopGeneration).toHaveBeenCalledTimes(1);
    expect(container.querySelector(".trace-drawer-head .chip")!.textContent).toBe("执行中");
    expect(container.querySelector(".trace-drawer-head .chip")!.classList.contains("accent")).toBe(true);
    expect(container.querySelector(".answer-card .chat-running")!.textContent).toBe("生成中…");
    expect(screen.getByLabelText("提问输入框").getAttribute("placeholder")).toBe("Agent 执行中…");
  });

  test("断点续跑：failed + resumable 的轮次显示续跑条，点击回调 resumeTurn(index)；执行中禁用", async () => {
    const { container } = renderChat();
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalled());
    act(() => {
      stream.set({
        turns: [turnOf({
          question: "中断的问题", answer: "部分回答", failed: true,
          final: finalOf({ answer: "部分回答", resumable: true }), threadId: "t1",
        })],
      });
    });
    expect(container.querySelector(".resume-bar")!.textContent)
      .toContain("图执行中断 · 断点已保存");
    const resume = screen.getByRole("button", { name: /继续执行/ }) as HTMLButtonElement;
    expect(resume.disabled).toBe(false);
    fireEvent.click(resume);
    expect(stream.resumeTurn).toHaveBeenCalledWith(0);

    // busy 中（inFlight=true）→ 续跑按钮禁用
    act(() => { stream.set({ busy: true }); });
    expect((screen.getByRole("button", { name: /继续执行/ }) as HTMLButtonElement).disabled).toBe(true);
    act(() => { stream.set({ busy: false }); });
    expect((screen.getByRole("button", { name: /继续执行/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  test("流式尾段与缓存徽标：无 final 时「未能回答的部分」走流式渲染（type-cursor）不折叠，cacheNote 显示缓存标记", async () => {
    const { container } = renderChat();
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalled());
    act(() => {
      stream.set({
        turns: [turnOf({
          question: "流式中",
          answer: ["流式回答", "", "未能回答的部分", "- 尚未明确说明"].join(String.fromCharCode(10)),
          final: null, cacheNote: "缓存答案 · 数据版本 12 · 5 小时前",
        })],
      });
    });
    expect(container.querySelector("[data-testid='cache-note']")!.textContent)
      .toBe("⚡ 缓存答案 · 数据版本 12 · 5 小时前");
    expect(container.querySelector(".type-cursor")).toBeTruthy();
    expect([...container.querySelectorAll("details.fold summary")].some((s) => s.textContent!.includes("未能回答")))
      .toBe(false);
    // 无 final → 无操作行与 Trace 状态「待命」
    expect(screen.queryByRole("button", { name: "复制回答" })).toBeNull();
    expect(container.querySelector(".trace-drawer-head .chip")!.textContent).toBe("待命");
  });
});

describe("滚动、事件与模式", () => {
  test("会话历史加载失败：静默回落空态首页", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.getConversationTurns.mockRejectedValue(new Error("404"));
    renderChat();
    await waitFor(() => expect(apiMocks.getConversationTurns).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(screen.getByTestId("chat-empty")).toBeTruthy());
  });

  test("智能跟随：上翻后出现「回到底部」，点击滚回底部并隐藏按钮；消息增长时强制滚底", async () => {
    const { container } = renderChat();
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalled());
    const msgs = container.querySelector(".msgs") as HTMLElement;
    Object.defineProperty(msgs, "scrollHeight", { configurable: true, value: 1000 });
    Object.defineProperty(msgs, "clientHeight", { configurable: true, value: 300 });
    Object.defineProperty(msgs, "scrollTop", { configurable: true, writable: true, value: 100 });
    act(() => { stream.set({ turns: [turnOf({ question: "问", answer: "答", final: finalOf({ answer: "答" }) })] }); });
    expect(scrollToSpy).toHaveBeenCalledWith({ top: 1000 });   // 消息增长强制滚底
    scrollToSpy.mockClear();
    expect(container.querySelector(".msg-jump")).toBeNull();
    fireEvent.scroll(msgs);
    const jump = container.querySelector(".msg-jump")!;
    expect(jump.getAttribute("aria-label")).toBe("回到底部");
    fireEvent.click(jump);
    expect(scrollToSpy).toHaveBeenCalledWith({ top: 1000, behavior: "smooth" });
    expect(container.querySelector(".msg-jump")).toBeNull();
  });

  test("全局事件：conv-refresh 重拉会话列表；conv-deleted 仅当删的是活跃会话时新建；非活跃删除无动作", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    apiMocks.listConversations.mockResolvedValue([
      { id: "c1", title: "会话一", turns: 1, updated_at: 0 },
      { id: "c2", title: "会话二", turns: 0, updated_at: 0 },
    ]);
    apiMocks.getConversationTurns.mockResolvedValue([recordOf()]);
    renderChat();
    await waitFor(() => expect(screen.getByText("Q1")).toBeTruthy());
    const convCalls = apiMocks.listConversations.mock.calls.length;

    await act(async () => {
      window.dispatchEvent(new CustomEvent("meridian:conv-refresh"));
    });
    await waitFor(() => expect(apiMocks.listConversations.mock.calls.length).toBeGreaterThan(convCalls));

    act(() => {
      window.dispatchEvent(new CustomEvent("meridian:conv-deleted", { detail: { id: "c2" } }));
    });
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c1");
    expect(screen.getByText("Q1")).toBeTruthy();

    await act(async () => {
      window.dispatchEvent(new CustomEvent("meridian:conv-deleted", { detail: { id: "c1" } }));
    });
    await waitFor(() => expect(window.localStorage.getItem(convKeyFor("paper"))).toBeNull());
    await waitFor(() => expect(screen.getByTestId("chat-empty")).toBeTruthy());
  });

  test("普通模式：Agent 子集（无 Graph/Writer）、普通模式建议问法与占位/范围文案", async () => {
    window.localStorage.setItem("meridian:doc-mode", "general");
    apiMocks.listPapers.mockResolvedValue([paperOf({ title: "普通文档" })]);
    renderChat();
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalledWith(false, "general"));
    await waitFor(() => expect(screen.getByTestId("demo-q-0").textContent)
      .toBe("这份文档的核心内容是什么？"));
    expect(screen.getByText("对任意 PDF 文档提问，每句回答可溯源到原文")).toBeTruthy();
    expect(screen.getByLabelText("提问输入框").getAttribute("placeholder"))
      .toBe("对选中的文档提问，每句回答可溯源到原文…");

    fireEvent.click(screen.getByTestId("scope-toggle"));
    expect(document.querySelector(".menu-label")!.textContent).toBe("选择参与检索的文档");

    const agentBtn = screen.getByRole("button", { name: /自动路由/ });
    fireEvent.click(agentBtn);
    const items = [...document.querySelectorAll("[role='menuitem']")].map((b) => b.textContent);
    expect(items).toEqual(["自动路由按问题类型分派", "Reader单篇精读", "Compare跨文对比", "Viz数据出图"]);
    fireEvent.click([...document.querySelectorAll("[role='menuitem']")][2]);
    expect(screen.getByRole("button", { name: /Compare/ })).toBeTruthy();
  });

  test("深链 ?paper=：不在当前列表时回源 getPaper，文档类型与当前模式不符则切模式", async () => {
    history.replaceState({}, "", "/chat?paper=p9");
    apiMocks.listPapers.mockResolvedValue([paperOf()]);
    apiMocks.getPaper.mockResolvedValue(paperOf({ id: "p9", title: "普通文档", doc_type: "general" }));
    renderChat();
    await waitFor(() => expect(apiMocks.getPaper).toHaveBeenCalledWith("p9"));
    await waitFor(() => expect(window.localStorage.getItem("meridian:doc-mode")).toBe("general"));
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalledWith(false, "general"));
  });
});
