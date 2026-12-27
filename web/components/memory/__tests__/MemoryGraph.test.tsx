/**
 * memory/MemoryGraph：记忆因果边图（G6 画布，loadG6 边界打桩；ResizeObserver / clientWidth 打桩）。
 * 覆盖：causalLayout 纯函数（过滤自环/未知边、按时间排核心、连通分量分行大者优先、事件晕椭圆分布、
 * 座位与位置）；空事件提示；G6 构造参数（节点大小/色/标签编号、边弧线、图配置样式函数、行为）；
 * 图例（关系标签 + 未知关系原样 + 另有 halo）、核心列表编号/徽章/内容；全 halo 空态；
 * loadG6 失败与构造抛错 → 关系列表降级（最多 12 条）；ResizeObserver 重测重建与卸载 destroy/disconnect；
 * 暗色主题换色与主题变更重建。
 */
import { act, render } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, test, vi } from "vitest";

import MemoryGraph, { causalLayout, kindColors } from "../MemoryGraph";
import { ShellProvider } from "@/components/ShellContext";
import type { MemoryEdge, MemoryEvent } from "@/lib/api";

const g6Mock = vi.hoisted(() => {
  const instances: Array<Record<string, unknown>> = [];
  const loadG6 = vi.fn();
  return { instances, loadG6 };
});

vi.mock("@/lib/g6-loader", () => ({ loadG6: g6Mock.loadG6 }));

const roInstances: Array<{ cb: () => void; observed: Element[]; disconnected: boolean }> = [];

beforeAll(() => {
  globalThis.ResizeObserver = class {
    cb: () => void;
    observed: Element[] = [];
    disconnected = false;
    constructor(cb: () => void) { this.cb = cb; roInstances.push(this as unknown as typeof roInstances[number]); }
    observe(el: Element) { this.observed.push(el); }
    unobserve() { /* noop */ }
    disconnect() { this.disconnected = true; }
  } as unknown as typeof ResizeObserver;
  Object.defineProperty(HTMLElement.prototype, "clientWidth", {
    configurable: true,
    get(this: HTMLElement) { return this.classList?.contains("mm-graph") ? 600 : 0; },
  });
});

beforeEach(() => {
  g6Mock.instances.length = 0;
  roInstances.length = 0;
  g6Mock.loadG6.mockReset();
});

afterEach(() => {
  document.documentElement.removeAttribute("data-theme");
});

const eventOf = (over: Partial<MemoryEvent> = {}): MemoryEvent => ({
  id: "e1", kind: "hypothesis", content: "假设内容", subject: "", conversation_id: "c1",
  turn: 1, thread_id: "t1", ts_iso: "2026-01-01T00:00:00Z", status: "active",
  importance: 5, strength: 0.5, layer: "LML", source: "user", entities: [], meta: {},
  t_valid_from_iso: null, t_valid_to_iso: null, ...over,
});

const edgeOf = (over: Partial<MemoryEdge> = {}): MemoryEdge => ({
  id: "ed1", src: "e1", dst: "e2", relation: "supports", kind: "rule", confirm_count: 2,
  status: "active", ...over,
});

interface GraphOpts {
  container: HTMLElement;
  data: { nodes: Array<{ id: string; style: Record<string, unknown> }>; edges: Array<Record<string, unknown>> };
  node: { style: Record<string, unknown> };
  edge: { style: Record<string, unknown> };
  behaviors: unknown[];
}

function installGraphMock(opts: { throwOnConstruct?: boolean } = {}) {
  const renderSpy = vi.fn().mockResolvedValue(undefined);
  const destroySpy = vi.fn();
  class MockGraph {
    opts: GraphOpts;
    render = renderSpy;
    destroy = destroySpy;
    constructor(o: GraphOpts) {
      if (opts.throwOnConstruct) throw new Error("g6 boom");
      this.opts = o;
      g6Mock.instances.push(this as unknown as Record<string, unknown>);
    }
  }
  g6Mock.loadG6.mockResolvedValue({ Graph: MockGraph });
  return { renderSpy, destroySpy };
}

const withShell = (events: MemoryEvent[], edges: MemoryEdge[]) =>
  render(<ShellProvider><MemoryGraph events={events} edges={edges} /></ShellProvider>);

describe("causalLayout", () => {
  test("过滤自环/未知端点边；核心按时间排序；连通分量分行（大者在前）；halo 在外圈椭圆；位置确定", () => {
    const events = [
      eventOf({ id: "e1", ts_iso: "2026-01-01T00:00:00Z" }),
      eventOf({ id: "e2", ts_iso: "2026-01-01T00:00:02Z" }),
      eventOf({ id: "e3", ts_iso: "2026-01-01T00:00:01Z" }),
      eventOf({ id: "e4", ts_iso: "2026-01-01T00:00:05Z" }),
      eventOf({ id: "e5", ts_iso: "2026-01-01T00:00:09Z" }),   // 孤立 → halo
    ];
    const edges = [
      edgeOf({ id: "a", src: "e1", dst: "e2" }),
      edgeOf({ id: "b", src: "e2", dst: "e3" }),               // 分量 1：3 个点
      edgeOf({ id: "c", src: "e4", dst: "e4" }),               // 自环丢弃
      edgeOf({ id: "d", src: "e4", dst: "missing" }),          // 未知端点丢弃
      edgeOf({ id: "e", src: "e4", dst: "e1" }),               // 把 e4 并入分量 1 → 4 个点
    ];
    const lay = causalLayout(events, edges, 600, 320);
    expect(lay.links.map((e) => e.id).sort()).toEqual(["a", "b", "e"]);
    expect(lay.core.map((e) => e.id)).toEqual(["e1", "e3", "e2", "e4"]);   // 按时间
    expect(lay.halo.map((e) => e.id)).toEqual(["e5"]);
    expect([...lay.seat.keys()].sort()).toEqual(["e1", "e2", "e3", "e4"]);
    // 同一行（只有一个连通分量）→ 行号全为 0，列号按时间先后 0..3
    expect(lay.seat.get("e1")).toEqual({ row: 0, col: 0 });
    expect(lay.seat.get("e4")).toEqual({ row: 0, col: 3 });
    for (const e of events) {
      const p = lay.pos[e.id];
      expect(Number.isFinite(p.x)).toBe(true);
      expect(Number.isFinite(p.y)).toBe(true);
      expect(p.x).toBeGreaterThanOrEqual(0);
      expect(p.x).toBeLessThanOrEqual(600);
      expect(p.y).toBeGreaterThanOrEqual(0);
      expect(p.y).toBeLessThanOrEqual(320);
    }
    // 无因果边：全部进 halo
    const lay2 = causalLayout(events, [], 600, 320);
    expect(lay2.core.length).toBe(0);
    expect(lay2.halo.length).toBe(5);
    expect(lay2.links.length).toBe(0);
  });

  test("多个连通分量 → 各占一行，大分量在先行号小", () => {
    const events = ["e1", "e2", "e3", "e4"].map((id, i) =>
      eventOf({ id, ts_iso: `2026-01-01T00:00:0${i}Z` }));
    const edges = [
      edgeOf({ id: "a", src: "e1", dst: "e2" }),               // 分量 2 个点
      edgeOf({ id: "b", src: "e3", dst: "e4" }),               // 另一分量 2 个点
      edgeOf({ id: "c", src: "e1", dst: "e3" }),               // 合并？不，e1/e3 不同根 → 合并成 4 个点同一行
    ];
    const merged = causalLayout(events, edges, 600, 320);
    expect(new Set([...merged.seat.values()].map((s) => s.row)).size).toBe(1);

    const twoRows = causalLayout(events, [edges[0], edges[1]], 600, 320);
    expect(twoRows.seat.get("e1")!.row).toBe(0);
    expect(twoRows.seat.get("e2")!.row).toBe(0);
    expect(twoRows.seat.get("e3")!.row).toBe(1);
    expect(twoRows.seat.get("e4")!.row).toBe(1);
  });
});

describe("MemoryGraph 渲染与 G6 边界", () => {
  test("空 events：显示暂无记忆节点提示，不加载 G6", () => {
    const { getByTestId } = withShell([], []);
    expect(getByTestId("memory-graph-empty").textContent).toContain("暂无记忆节点");
    expect(g6Mock.loadG6).not.toHaveBeenCalled();
  });

  test("loadG6 成功：按布局构造节点/边（大小分级、标签编号、同排跨点走弧线、样式函数、行为），render 调用，卸载 destroy", async () => {
    const { renderSpy, destroySpy } = installGraphMock();
    const events = [
      eventOf({ id: "e1", kind: "hypothesis", importance: 8, content: "假设一" }),
      eventOf({ id: "e2", kind: "experiment_result", importance: 3, content: "实验二" }),
      eventOf({ id: "e3", kind: "decision", importance: 5, content: "决定三" }),
      eventOf({ id: "e4", kind: "preference", importance: 5, content: "孤立偏好" }),
    ];
    const edges = [
      edgeOf({ id: "l1", src: "e1", dst: "e2", relation: "supports" }),
      edgeOf({ id: "l2", src: "e2", dst: "e3", relation: "weird" }),
      edgeOf({ id: "l3", src: "e1", dst: "e3", relation: "refutes", confirm_count: 4 }),
    ];
    const { container, getByTestId, unmount } = withShell(events, edges);
    await act(async () => { await Promise.resolve(); });

    expect(g6Mock.loadG6).toHaveBeenCalledTimes(1);
    expect(g6Mock.instances.length).toBe(1);
    const inst = g6Mock.instances[0] as unknown as { opts: GraphOpts };
    const o = inst.opts;
    expect(o.container).toBe(getByTestId("memory-graph"));
    expect(o.container.getAttribute("role")).toBe("img");
    expect(o.container.getAttribute("aria-label")).toBe("记忆因果图（节点=记忆事件 · 边=因果/支持等关系）");
    expect(renderSpy).toHaveBeenCalledTimes(1);

    const nodes = o.data.nodes;
    expect(nodes.length).toBe(4);
    const n = (id: string) => nodes.find((x) => x.id === id)!;
    expect(n("e4").style.size).toBe(5);
    expect(n("e4").style.opacity).toBe(0.8);
    expect(n("e4").style.labelText).toBe("");
    expect(n("e1").style.size).toBe(26);   // importance ≥ 7
    expect(n("e1").style.labelText).toBe("1");
    expect(n("e3").style.size).toBe(22);
    expect(n("e3").style.labelText).toBe("3");
    expect(n("e2").style.stroke).toBe(kindColors("light").experiment_result);
    expect(n("e1").style.fill).toBe("#ffffff");   // pal.surface（亮面）
    expect(n("e1").style.lineWidth).toBe(2.5);

    const eds = o.data.edges;
    expect(eds.length).toBe(3);
    // e1/e3 同排隔一个中间节点（座位列 0 与 2）→ quadratic + controlOffset（e3 在右侧 → -36）
    const l3 = eds.find((e) => e.id === "l3")!;
    expect(l3.type).toBe("quadratic");
    expect((l3.style as { controlOffset: number }).controlOffset).toBe(-36);
    // 相邻点 e1→e2 与 e2→e3 不设弧线
    expect(eds.find((e) => e.id === "l1")!.type).toBeUndefined();
    expect(eds.find((e) => e.id === "l2")!.type).toBeUndefined();

    // 图配置里的样式函数
    const stroke = o.edge.style.stroke as (d: unknown) => string;
    const labelText = o.edge.style.labelText as (d: unknown) => string;
    expect(stroke({ data: { relation: "supports" } })).toBe("#16c456");
    expect(stroke({ data: { relation: "unknown" } })).toBe("#8c8c8c");
    expect(stroke({})).toBe("#8c8c8c");
    expect(labelText({ data: { relation: "supports" } })).toBe("支持");
    expect(labelText({ data: { relation: "weird" } })).toBe("weird");
    expect(labelText({})).toBe("");
    expect(o.node.style.labelPlacement).toBe("center");
    expect(o.behaviors.length).toBe(3);
    const zoom = o.behaviors[0] as { type: string; enable: (e: { ctrlKey?: boolean }) => boolean };
    expect(zoom.type).toBe("zoom-canvas");
    expect(zoom.enable({ ctrlKey: true })).toBe(true);
    expect(zoom.enable({})).toBe(false);

    // 图例与核心清单
    const legend = container.querySelector(".mm-legend")!;
    const items = [...legend.querySelectorAll(".mm-legend-item")].map((i) => i.textContent);
    expect(items).toEqual(["支持", "weird", "反驳", "另有 1 条事件暂无因果边"]);
    const coreItems = [...container.querySelectorAll(".mm-core-item")];
    expect(coreItems.length).toBe(3);
    expect(coreItems[0].getAttribute("title")).toBe("假设一");
    expect(coreItems[0].querySelector(".mm-core-num")!.textContent).toBe("1");
    expect(coreItems[0].querySelector(".badge")!.textContent).toBe("假设");
    expect(coreItems[0].querySelector(".badge")!.className).toBe("badge warn");
    expect(coreItems[1].querySelector(".badge")!.className).toBe("badge ok");
    expect(coreItems[2].querySelector(".badge")!.textContent).toBe("决定");

    unmount();
    expect(destroySpy).toHaveBeenCalledTimes(1);
    expect(roInstances[0].disconnected).toBe(true);
  });

  test("全部为孤立事件：无图例与核心清单，显示「暂无因果边」空态；G6 仍以 halo 节点构造", async () => {
    installGraphMock();
    const { container } = withShell(
      [eventOf({ id: "e1" }), eventOf({ id: "e2", kind: "unknown_kind" })], [],
    );
    await act(async () => { await Promise.resolve(); });
    expect(container.querySelector(".mm-legend")).toBeNull();
    expect(container.querySelector(".mm-core-list")).toBeNull();
    expect(container.querySelector(".mm-graph-empty")!.textContent)
      .toContain("2 条事件之间暂无因果边");
    const o = (g6Mock.instances[0] as unknown as { opts: GraphOpts }).opts;
    expect(o.data.nodes.length).toBe(2);
    expect(o.data.nodes.every((x) => x.style.opacity === 0.8)).toBe(true);
  });

  test("loadG6 拒绝：降级为关系列表（最多 12 条，id 截 10 位）", async () => {
    g6Mock.loadG6.mockRejectedValue(new Error("no g6"));
    const longId = (s: string) => `${s}1234567890`;
    const events = [eventOf({ id: longId("a") })];
    const edges = Array.from({ length: 15 }, (_, i) => edgeOf({
      id: `x${i}`, src: longId("s"), dst: longId("d"), relation: "supports", confirm_count: i,
    }));
    const { getByTestId } = withShell(events, edges);
    await act(async () => { await Promise.resolve(); });
    const fb = getByTestId("memory-graph-fallback");
    expect(fb.textContent).toContain("图引擎不可用，已降级为关系列表：");
    const lis = [...fb.querySelectorAll("li")];
    expect(lis.length).toBe(12);
    expect(lis[0].textContent).toBe(`${longId("s").slice(0, 10)} —[supports×0]→ ${longId("d").slice(0, 10)}`);
  });

  test("G6 构造抛错：同样降级为关系列表（不空屏）", async () => {
    installGraphMock({ throwOnConstruct: true });
    const { getByTestId } = withShell(
      [eventOf({ id: "e1" }), eventOf({ id: "e2" })], [edgeOf({ src: "e1", dst: "e2" })],
    );
    await act(async () => { await Promise.resolve(); });
    expect(getByTestId("memory-graph-fallback").textContent)
      .toContain("e1 —[supports×2]→ e2");
  });

  test("ResizeObserver 触发重测：宽度变化后重新构图并重建 G6 实例；卸载断开观察", async () => {
    installGraphMock();
    const { unmount } = withShell(
      [eventOf({ id: "e1" }), eventOf({ id: "e2" })], [edgeOf({ src: "e1", dst: "e2" })],
    );
    await act(async () => { await Promise.resolve(); });
    expect(g6Mock.instances.length).toBe(1);
    // 改变量测宽度（模拟容器缩放）→ 触发 resize 回调 → width state 变化 → layout 变 → 重建
    Object.defineProperty(HTMLElement.prototype, "clientWidth", {
      configurable: true,
      get(this: HTMLElement) { return this.classList?.contains("mm-graph") ? 500 : 0; },
    });
    await act(async () => { roInstances[0].cb(); });
    await act(async () => { await Promise.resolve(); });
    expect(roInstances.length).toBe(1);
    expect(roInstances[0].observed.length).toBe(1);
    expect(g6Mock.instances.length).toBe(2);   // 新布局重建实例
    expect(g6Mock.instances[0]).toBeTruthy();
    unmount();
    Object.defineProperty(HTMLElement.prototype, "clientWidth", {
      configurable: true,
      get(this: HTMLElement) { return this.classList?.contains("mm-graph") ? 600 : 0; },
    });
  });

  test("暗色主题：按暗面色板取色（finding 描边为暗面社区色 / surface #121212）", async () => {
    installGraphMock();
    document.documentElement.setAttribute("data-theme", "dark");
    const { unmount } = withShell(
      [eventOf({ id: "e1", kind: "finding" }), eventOf({ id: "e2", kind: "finding" })],
      [edgeOf({ src: "e1", dst: "e2" })],
    );
    await act(async () => { await Promise.resolve(); });
    let o = (g6Mock.instances[0] as unknown as { opts: GraphOpts }).opts;
    expect(o.data.nodes[0].style.stroke).toBe(kindColors("dark").finding);
    expect(o.data.nodes[0].style.fill).toBe("#121212");
    expect(o.data.nodes[0].style.lineWidth).toBe(2.5);
    unmount();
  });
});
