/**
 * memory/StarTrail：记忆星轨纪年（横向时间线泳道 SVG）。
 * 覆盖：空事件不渲染；aria-label 与 viewBox 高度；泳道按事件数降序、最多 6 道；
 * x 按时间线性映射（首尾 60/980、中点 520）；非假设点 r=4.5、假设点 r=7 加警示描边；
 * 悬停 title（类型标签 + 本地时间 + 内容截 60）；未知 kind 标签/颜色回落与落回第 0 道；
 * 主题色随 ShellProvider 的 theme 切换。
 */
import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import StarTrail from "../StarTrail";
import { ShellProvider } from "@/components/ShellContext";
import type { MemoryEvent } from "@/lib/api";

afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute("data-theme");
});

const eventOf = (over: Partial<MemoryEvent> = {}): MemoryEvent => ({
  id: "e1", kind: "hypothesis", content: "假设内容", subject: "", conversation_id: "c1",
  turn: 1, thread_id: "t1", ts_iso: "2026-01-01T00:00:00Z", status: "active",
  importance: 0.5, strength: 0.5, layer: "LML", source: "user", entities: [], meta: {},
  t_valid_from_iso: null, t_valid_to_iso: null, ...over,
});

const withShell = (events: MemoryEvent[]) =>
  render(<ShellProvider><StarTrail events={events} /></ShellProvider>);

test("无事件：不渲染任何节点", () => {
  const { container } = withShell([]);
  expect(container.firstChild).toBeNull();
});

test("单条假设事件：role=img 与 aria-label、单泳道高度、标题、假设点大圆 + 警示描边 + 语义色", () => {
  const ts = "2026-01-02T03:04:05Z";
  const content = "长".repeat(80);
  const { container } = withShell([eventOf({ kind: "hypothesis", ts_iso: ts, content })]);
  const svg = container.querySelector("svg.mm-trail")!;
  expect(svg.getAttribute("role")).toBe("img");
  expect(svg.getAttribute("aria-label")).toBe("星轨纪年：1 条记忆事件按时间排布");
  expect(svg.getAttribute("viewBox")).toBe("0 0 1000 76");   // 18 + 1*34 + 24

  const lanes = [...svg.querySelectorAll(".mm-trail-lane")];
  expect(lanes.map((l) => l.textContent)).toEqual(["假设"]);
  expect(lanes[0].getAttribute("y")).toBe("23");

  const circle = svg.querySelector("circle")!;
  expect(circle.getAttribute("cx")).toBe("60");
  expect(circle.getAttribute("cy")).toBe("18");
  expect(circle.getAttribute("r")).toBe("7");
  expect(circle.getAttribute("stroke-width")).toBe("2");
  expect(circle.getAttribute("style")).toContain("fill: rgb(255, 149, 0)");     // 亮面 cornerBadge
  expect(circle.getAttribute("style")).toContain("stroke: var(--warn-dot)");
  expect(circle.querySelector("title")!.textContent)
    .toBe(`假设 · ${new Date(ts).toLocaleString()} · ${content.slice(0, 60)}`);
});

test("多条事件：x 按时间线性映射（60→520→980），非假设点 r=4.5 无描边，结论/决定使用社区色", () => {
  const t0 = "2026-01-01T00:00:00Z";
  const t1 = "2026-01-01T00:00:05Z";
  const t2 = "2026-01-01T00:00:10Z";
  const { container } = withShell([
    eventOf({ id: "e1", kind: "finding", ts_iso: t0, content: "结论一" }),
    eventOf({ id: "e2", kind: "decision", ts_iso: t1, content: "决定一" }),
    eventOf({ id: "e3", kind: "finding", ts_iso: t2, content: "结论二" }),
  ]);
  const svg = container.querySelector("svg")!;
  expect(svg.getAttribute("viewBox")).toBe("0 0 1000 110");   // 2 道泳道
  const circles = [...svg.querySelectorAll("circle")];
  expect(circles.map((c) => c.getAttribute("cx"))).toEqual(["60", "520", "980"]);
  // 泳道顺序：结论(2 条) 在前、决定(1 条) 在后 → finding y=18，decision y=18+34=52
  expect(circles.map((c) => c.getAttribute("cy"))).toEqual(["18", "52", "18"]);
  expect(circles.map((c) => c.getAttribute("r"))).toEqual(["4.5", "4.5", "4.5"]);
  expect(circles[0].getAttribute("style")).toContain("fill: rgb(23, 131, 255)");    // finding = community[0]
  expect(circles[0].getAttribute("style")).toContain("stroke: none");
  expect(circles[1].getAttribute("style")).toContain("fill: rgb(152, 95, 251)");    // decision = community[1]
  expect([...svg.querySelectorAll(".mm-trail-lane")].map((l) => l.textContent))
    .toEqual(["结论", "决定"]);
  expect(circles[2].querySelector("title")!.textContent)
    .toBe(`结论 · ${new Date(t2).toLocaleString()} · 结论二`);
});

test("泳道截断：超过 6 种 kind 只保留事件数最多的 6 道并排序，第 7 种 kind 落回第 0 道、标签/颜色回落", () => {
  const mk = (id: string, kind: string, minute: number) =>
    eventOf({ id, kind, ts_iso: `2026-01-01T00:${String(minute).padStart(2, "0")}:00Z` });
  const events: MemoryEvent[] = [
    mk("h1", "hypothesis", 0), mk("h2", "hypothesis", 1), mk("h3", "hypothesis", 2),
    mk("f1", "finding", 3), mk("f2", "finding", 4),
    mk("d1", "decision", 5), mk("d2", "decision", 6),
    mk("x1", "experiment_result", 7), mk("p1", "preference", 8), mk("t1", "topic", 9),
    mk("c1", "custom_kind", 10),
  ];
  const { container } = withShell(events);
  const svg = container.querySelector("svg")!;
  expect(svg.getAttribute("viewBox")).toBe("0 0 1000 246");   // 18 + 6*34 + 24
  const lanes = [...svg.querySelectorAll(".mm-trail-lane")].map((l) => l.textContent);
  expect(lanes).toEqual(["假设", "结论", "决定", "实验", "偏好", "话题"]);

  const circles = [...svg.querySelectorAll("circle")];
  expect(circles.length).toBe(11);
  // 自定义 kind 不在 6 道内 → laneOf 返回 max(0, -1) = 0 → y=18，颜色回落 --line-strong
  const last = circles[10];
  expect(last.getAttribute("cy")).toBe("18");
  expect(last.getAttribute("style")).toContain("fill: var(--line-strong)");
  expect(last.querySelector("title")!.textContent).toContain("custom_kind · ");
  // 最后一条时间最晚 → x=980
  expect(last.getAttribute("cx")).toBe("980");
});

test("未知 kind 作为泳道：泳道标签与悬停标题都回落原始 kind，颜色回落 --line-strong", () => {
  const ts = "2026-01-02T03:04:05Z";
  const { container } = withShell([eventOf({ kind: "custom_kind", ts_iso: ts, content: "内容" })]);
  expect(container.querySelector(".mm-trail-lane")!.textContent).toBe("custom_kind");
  expect(container.querySelector("circle")!.querySelector("title")!.textContent)
    .toBe(`custom_kind · ${new Date(ts).toLocaleString()} · 内容`);
  expect(container.querySelector("circle")!.getAttribute("style")).toContain("fill: var(--line-strong)");
});

test("回归：非法 ts_iso 不渲染圆点、DOM 不出现 NaN、控制台无 React 警告；全非法时只画空时间轴", () => {
  const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
  try {
    const { container, unmount } = withShell([
      eventOf({ id: "e1", kind: "finding", ts_iso: "2026-01-01T00:00:00Z", content: "正常事件" }),
      eventOf({ id: "e2", kind: "finding", ts_iso: "not-a-date", content: "坏时间事件" }),
    ]);
    expect(container.querySelectorAll("circle").length).toBe(1);
    expect(container.querySelector("title")!.textContent).toContain("正常事件");
    expect(container.innerHTML).not.toContain("NaN");
    expect(container.innerHTML).not.toContain("坏时间事件");
    unmount();

    const v2 = withShell([eventOf({ id: "e3", kind: "hypothesis", ts_iso: "bad", content: "全坏" })]);
    expect(v2.container.querySelectorAll("circle").length).toBe(0);
    expect(v2.container.querySelectorAll(".mm-trail-lane").length).toBe(0);
    expect(v2.container.innerHTML).not.toContain("NaN");
    expect(v2.container.querySelector("svg")!.getAttribute("aria-label"))
      .toBe("星轨纪年：1 条记忆事件按时间排布");
    // React 对 cx="NaN" 会走 console.error；修复后不应有任何错误或警告
    expect(errorSpy).not.toHaveBeenCalled();
    expect(warnSpy).not.toHaveBeenCalled();
  } finally {
    errorSpy.mockRestore();
    warnSpy.mockRestore();
  }
});

test("主题切换：data-theme=dark 时按暗面色板取色（finding → rgb(26, 136, 255)）", () => {
  document.documentElement.setAttribute("data-theme", "dark");
  const { container } = withShell([eventOf({ kind: "finding" })]);
  expect(container.querySelector("circle")!.getAttribute("style")).toContain("fill: rgb(26, 136, 255)");
});
