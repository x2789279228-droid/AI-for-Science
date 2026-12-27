/**
 * app/memory/page.tsx 研究时间线页冒烟测试。
 * 覆盖：空事件态 / 有事件 + 假设 FSM 态；加载失败提示；时间表达式筛选 → fetchMemoryTimeline 参数；
 * ?event= 深链（CSS.escape 查询、scrollIntoView、约 2s 高亮清理）；MemoryGraph/StarTrail 以桩替代。
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { HypothesisItem, MemoryEdge, MemoryEvent, TimelineResp } from "@/lib/api";

import MemoryPage from "../memory/page";

const navState = vi.hoisted(() => ({ search: "" }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(navState.search),
}));

const apiMocks = vi.hoisted(() => ({
  fetchMemoryTimeline: vi.fn(),
  fetchMemoryHypotheses: vi.fn(),
}));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    fetchMemoryTimeline: apiMocks.fetchMemoryTimeline,
    fetchMemoryHypotheses: apiMocks.fetchMemoryHypotheses,
  };
});

vi.mock("@/components/memory/MemoryGraph", async () => {
  const React = await import("react");
  return {
    default: (props: { events: unknown[]; edges: unknown[] }) =>
      React.createElement("div", {
        "data-testid": "mg-mock",
        "data-events": props.events.length,
        "data-edges": props.edges.length,
      }),
    KIND_LABEL: {
      hypothesis: "假设", experiment_result: "实验", finding: "结论",
      decision: "决定", preference: "偏好", topic: "话题",
    },
    kindBadge: (k: string) =>
      k === "hypothesis" ? "badge warn" : k === "experiment_result" ? "badge ok" : "badge gray",
  };
});

vi.mock("@/components/memory/StarTrail", async () => {
  const React = await import("react");
  return {
    default: (props: { events: unknown[] }) =>
      React.createElement("div", { "data-testid": "star-trail-mock" }, `${props.events.length}`),
  };
});

const eventOf = (over: Partial<MemoryEvent> = {}): MemoryEvent => ({
  id: "e1", kind: "hypothesis", content: "记忆事件一", subject: "", conversation_id: "c123456789",
  turn: 2, thread_id: "t1", ts_iso: "2026-01-01T00:00:00Z", status: "active",
  importance: 5, strength: 0.5, layer: "LML", source: "user", entities: [], meta: {},
  t_valid_from_iso: null, t_valid_to_iso: null, ...over,
});

const edgeOf = (over: Partial<MemoryEdge> = {}): MemoryEdge => ({
  id: "ed1", src: "e1", dst: "e2", relation: "supports", kind: "rule",
  confirm_count: 2, status: "active", ...over,
});

const hypOf = (over: Partial<HypothesisItem> = {}): HypothesisItem => ({
  ...eventOf({ id: "h1", kind: "hypothesis", content: "假设一" }),
  transitions: [{ from: "proposed", to: "active", at: 1, why: "", verdict_source: "rule" }],
  legal_next: ["supported", "refuted"],
  ...over,
});

const timelineOf = (events: MemoryEvent[], edges: MemoryEdge[] = [], over: Partial<TimelineResp> = {}): TimelineResp => ({
  events, edges,
  meta: { n_events: events.length, n_edges: edges.length },
  ...over,
});

beforeEach(() => {
  navState.search = "";
  apiMocks.fetchMemoryTimeline.mockReset().mockResolvedValue(timelineOf([]));
  apiMocks.fetchMemoryHypotheses.mockReset().mockResolvedValue({ hypotheses: [] });
  vi.stubGlobal("CSS", { escape: (s: string) => s });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// 空事件 + 无假设：加载后显示 0 条时间线、空事件提示、空 FSM 提示；不渲染星轨。
test("memory 页：空事件与空假设态", async () => {
  render(<MemoryPage />);
  expect(await screen.findByText("没有匹配的记忆事件——去 /chat 问几轮，轮末抽取会自动写入。")).toBeTruthy();
  expect(apiMocks.fetchMemoryTimeline).toHaveBeenCalledWith({ expr: undefined, kind: undefined, limit: 200 });
  expect(screen.getByText("记忆事件流 · 0 条（append-only）")).toBeTruthy();
  expect(screen.getByText("假设生命周期 FSM · 0 条活跃")).toBeTruthy();
  expect(screen.getByText("暂无活跃假设——说「我假设…」即可开启一条研究假设。")).toBeTruthy();
  expect(screen.queryByTestId("star-trail-mock")).toBeNull();
  expect(screen.getByTestId("mg-mock").getAttribute("data-events")).toBe("0");
});

// 有事件与假设：事件类型徽章/来源徽章/时间范围/星轨与因果图 props；FSM 状态与合法转移。
test("memory 页：有事件与假设时渲染徽章、星轨、图 props 与 FSM 状态", async () => {
  const e1 = eventOf({ id: "e1", kind: "hypothesis", content: "记忆事件一", source: "user" });
  const e2 = eventOf({
    id: "e2", kind: "experiment_result", content: "记忆事件二", source: "llm", origin: "literature",
    meta: {},
  });
  const e3 = eventOf({ id: "e3", kind: "decision", content: "记忆事件三", source: "rule" });
  const tl = timelineOf([e1, e2, e3], [edgeOf()], {
    meta: {
      n_events: 3, n_edges: 1,
      time_range: { expr: "最近两周", start_iso: "2026-01-01T00:00:00Z", end_iso: "2026-01-14T00:00:00Z" },
    },
  });
  apiMocks.fetchMemoryTimeline.mockResolvedValue(tl);
  apiMocks.fetchMemoryHypotheses.mockResolvedValue({
    hypotheses: [
      hypOf({ id: "h1", content: "假设一", status: "active" }),
      hypOf({ id: "h2", content: "假设二", status: "proposed", transitions: [], legal_next: [] }),
    ],
  });
  const { container } = render(<MemoryPage />);

  expect(await screen.findByText("记忆事件一")).toBeTruthy();
  expect(screen.getByText("记忆事件流 · 3 条（append-only）")).toBeTruthy();
  expect(screen.getByText("因果边图 · 1 条（THEANINE 时间图谱 · 过期标 superseded 不删除）")).toBeTruthy();
  expect(screen.getByTestId("star-trail-mock").textContent).toBe("3");
  expect(screen.getByTestId("mg-mock").getAttribute("data-events")).toBe("3");
  expect(screen.getByTestId("mg-mock").getAttribute("data-edges")).toBe("1");
  expect(screen.getByTestId("memory-time-range").textContent!.replace(/\s+/g, " "))
    .toMatch(/最近两周：2026-01-01\s*~\s*2026-01-14/);

  // 事件内容 / 类型徽章 / 来源徽章
  expect(screen.getByText("记忆事件二")).toBeTruthy();
  expect(screen.getByText("记忆事件三")).toBeTruthy();
  expect(container.querySelectorAll(".mm-row-title .badge").length).toBe(6);   // 3 类型徽章 + 3 来源徽章
  expect(screen.getByText("实验").className).toBe("badge ok");
  expect(screen.getByText("决定").className).toBe("badge gray");
  expect(screen.getAllByText("本人陈述")).toHaveLength(2);
  expect(screen.getAllByText("本人陈述")[0].getAttribute("title")).toBe("来自你在对话里亲口说的话");
  expect(screen.getByText("文献摘录").getAttribute("title")).toBe("来自所引论文的摘录，不是你本人的陈述");

  // FSM：状态徽章、合法转移、转移历史
  expect(screen.getByText("假设生命周期 FSM · 2 条活跃")).toBeTruthy();
  expect(screen.getAllByTestId("memory-hypothesis-item")).toHaveLength(2);
  expect(screen.getAllByTestId("memory-hyp-status").map((x) => x.textContent)).toEqual(["验证中", "提出"]);
  expect(screen.getByText("可转移 → 已支持 / 已推翻")).toBeTruthy();
  expect(screen.getByText("转移 1 次 · 最近：proposed→active")).toBeTruthy();
});

// 时间线拉取失败：显示端点不可用提示（FSM 失败静默、不阻断页面）。
test("memory 页：时间线失败显示端点不可用提示", async () => {
  apiMocks.fetchMemoryTimeline.mockRejectedValue(new Error("down"));
  apiMocks.fetchMemoryHypotheses.mockRejectedValue(new Error("also down"));
  render(<MemoryPage />);
  const err = await screen.findByText(/记忆端点不可用/);
  expect(err.textContent).toContain("记忆端点不可用——请确认 API 已启动后刷新。");
  expect(screen.getByTestId("memory-fsm-board")).toBeTruthy();
  expect(screen.queryByTestId("star-trail-mock")).toBeNull();
});

// ?event= 深链：加载完成后按 data-event-id 定位目标事件、滚动并高亮，卸载清理定时器。
test("memory 页：?event= 深链滚动定位并高亮目标事件", async () => {
  navState.search = "event=e2";
  const scrollSpy = vi.fn();
  (HTMLElement.prototype as unknown as { scrollIntoView: typeof scrollSpy }).scrollIntoView = scrollSpy;
  apiMocks.fetchMemoryTimeline.mockResolvedValue(timelineOf([
    eventOf({ id: "e1", content: "事件甲" }),
    eventOf({ id: "e2", content: "事件乙" }),
  ]));
  const { container, unmount } = render(<MemoryPage />);
  await waitFor(() => expect(scrollSpy).toHaveBeenCalledTimes(1));
  const target = container.querySelector('[data-event-id="e2"]')!;
  const other = container.querySelector('[data-event-id="e1"]')!;
  expect(target.className).toContain("mm-event-flash");
  expect(other.className).not.toContain("mm-event-flash");
  unmount();
  delete (HTMLElement.prototype as unknown as { scrollIntoView?: unknown }).scrollIntoView;
});

// 时间表达式筛选：输入「最近两周」点应用筛选 → fetchMemoryTimeline 收到 expr；重置后恢复空 expr。
test("memory 页：应用时间表达式筛选与重置透传参数", async () => {
  render(<MemoryPage />);
  await waitFor(() => expect(apiMocks.fetchMemoryTimeline).toHaveBeenCalledTimes(1));
  apiMocks.fetchMemoryTimeline.mockClear();

  const input = screen.getByTestId("memory-expr-input") as HTMLInputElement;
  fireEvent.change(input, { target: { value: "最近两周" } });
  fireEvent.click(screen.getByTestId("memory-apply"));
  await waitFor(() => expect(apiMocks.fetchMemoryTimeline).toHaveBeenLastCalledWith({
    expr: "最近两周", kind: undefined, limit: 200,
  }));

  apiMocks.fetchMemoryTimeline.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "重置" }));
  await waitFor(() => expect(apiMocks.fetchMemoryTimeline).toHaveBeenLastCalledWith({
    expr: undefined, kind: undefined, limit: 200,
  }));
  expect(input.value).toBe("");
});
