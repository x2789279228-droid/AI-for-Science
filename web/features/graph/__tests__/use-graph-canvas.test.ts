/**
 * useGraphCanvas G6 画布域单测：@antv/g6（约 500kB 重库）经 @/lib/g6-loader 打桩，
 * labels.tsx 为 tsx 依赖一并 mock；ResizeObserver / 锚点 click 由测试桩提供（jsdom 无此 API）。
 * 钉住 hook 头注释的行为契约——
 * 1) graph2d 为 null 不触碰 G6；图到位后动态加载并建实例：业务字段进 data 挂载点
 *    （id=paper_id）、社区分组生成 Hull 插件、render 成功后主动 fitView 并绑事件；
 * 2) node:click 按 id 选中节点并回传其两端边；canvas:click 清空选择；无 target 守卫忽略；
 * 3) 构造失败 → setErr 记录并去插件重建，重建实例事件照常绑定；
 * 4) Hull 渲染失败 → 销毁半成品实例、去插件重建一次，且不误报「G6 渲染失败」；
 * 5) 容器尺寸经 ResizeObserver 防抖 200ms resize+fitView；<50px 面板动画中间态忽略；
 * 6) graph2d 变化整幅重建（旧实例销毁）；卸载销毁当前生效实例；
 * 7) exportPng 走 toDataURL 触发 PNG 下载，失败回调 notifyError 提示走 JSON 导出；
 * 8) 图谱动态化高亮：highlight(ids) 经 setElementState 套 focus/dim（集合内节点 focus、
 *    两端都在集合内的边 focus、其余 dim；null 清除）；graph2d 重建后新实例自动重新套用；
 *    实例无 setElementState（版本差异）时静默，不报错。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { FullGraph, GraphNode } from "@/lib/api";
import type { Theme } from "@/lib/theme";

type G6Event = { target?: { id?: string } };

const g6Instances: G6Mock[] = [];
const g6Cfg: { constructError: Error | null; renderError: Error | null } = {
  constructError: null, renderError: null,
};

class G6Mock {
  opts: Record<string, unknown>;
  handlers: Record<string, (evt?: G6Event) => void> = {};
  renderCalls = 0;
  fitViewCalls = 0;
  resizeCalls: Array<[number, number]> = [];
  destroyed = false;
  failDataUrl = false;
  dataUrl = "data:image/png;base64,AA";
  constructor(opts: Record<string, unknown>) {
    if (g6Cfg.constructError) {
      const e = g6Cfg.constructError;
      g6Cfg.constructError = null;   // 一次性：仅首个实例构造失败
      throw e;
    }
    this.opts = opts;
    g6Instances.push(this);
  }
  on(ev: string, h: (evt?: G6Event) => void): void { this.handlers[ev] = h; }
  render(): Promise<void> {
    this.renderCalls++;
    if (g6Cfg.renderError) {
      const e = g6Cfg.renderError;
      g6Cfg.renderError = null;   // 一次性：仅首次 render 失败
      return Promise.reject(e);
    }
    return Promise.resolve();
  }
  fitView(): void { this.fitViewCalls++; }
  resize(w: number, h: number): void { this.resizeCalls.push([w, h]); }
  destroy(): Promise<void> { this.destroyed = true; return Promise.resolve(); }
  /** 图谱动态化：记录每次 setElementState 的入参（id → 状态；[] = 清除）。 */
  stateCalls: Array<Record<string, string | string[]>> = [];
  setElementState(states: Record<string, string | string[]>): Promise<void> {
    this.stateCalls.push(states);
    return Promise.resolve();
  }
  toDataURL(): Promise<string> {
    return this.failDataUrl ? Promise.reject(new Error("toDataURL 失败")) : Promise.resolve(this.dataUrl);
  }
}

const loadG6Mock = vi.fn(() => Promise.resolve({ Graph: G6Mock }));

vi.mock("@/lib/g6-loader", () => ({ loadG6: () => loadG6Mock() }));
// labels.tsx 是 tsx 依赖（vitest 管线转换不了），画布只取 nodeLabel 纯函数——打桩掉
vi.mock("../labels", () => ({ nodeLabel: (s: unknown) => String(s) }));

import { useGraphCanvas } from "../useGraphCanvas";

type ROCallback = (entries: Array<{ contentRect: { width: number; height: number } }>) => void;

/** jsdom 无 ResizeObserver：桩记录实例与回调，供测试手动触发尺寸变化。 */
class ROStub {
  static all: ROStub[] = [];
  cb: ROCallback;
  constructor(cb: ROCallback) { this.cb = cb; ROStub.all.push(this); }
  observe(_el: Element): void { /* 记录即可 */ }
  unobserve(_el: Element): void { /* 无操作 */ }
  disconnect(): void { /* 无操作 */ }
}

const cNode = (paper_id: string, over: Partial<GraphNode> = {}): GraphNode => ({
  paper_id, title: `标题 ${paper_id}`, pagerank: 0.01, in_degree: 1, out_degree: 1,
  betweenness: 0, year: 2020, community: 0, role: "core", ...over,
});

const cGraph = (): FullGraph => ({
  backend: "test", edge_count: 2, external_count: 0,
  nodes: [
    cNode("p_a", { pagerank: 0.2, role: "cornerstone", title: "Attention" }),
    cNode("p_b", { pagerank: 0.02, community: 1 }),
  ],
  edges: [
    { source: "p_a", target: "p_b", weight: 1.2 },
    { source: "p_b", target: "p_a", weight: 0.5 },
  ],
  communities: [
    { id: 0, size: 1, top_paper: "p_a" },
    { id: 1, size: 1, top_paper: null },
  ],
  modularity: 0.4, insights: { cornerstone: [], peripheral: [] },
});

const setSelected = vi.fn();
const setSelectedEdges = vi.fn();
const setErr = vi.fn();

function mountCanvas(graph2d: FullGraph | null, theme: Theme = "light") {
  return renderHook(
    ({ g, t }: { g: FullGraph | null; t: Theme }) =>
      useGraphCanvas(g, setSelected, setSelectedEdges, setErr, t),
    { initialProps: { g: graph2d, t: theme } },
  );
}

/** 挂到 document 的宿主容器：hook 的 effect 以 containerRef.current 非空为前置守卫。 */
function attachHost(ref: { current: HTMLDivElement | null }): HTMLDivElement {
  const host = document.createElement("div");
  document.body.appendChild(host);
  ref.current = host;
  return host;
}

/** 泄干微任务队列：loadG6 的动态加载与 render 事件链在 act 内落地。 */
async function flush(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 12; i++) await Promise.resolve();
  });
}

/** 挂一个带宿主容器的图：mount(null) → 附容器 → rerender 触发建画布。 */
async function mountGraph(graph: FullGraph, theme: Theme = "light") {
  const h = mountCanvas(null, theme);
  attachHost(h.result.current.containerRef);
  act(() => { h.rerender({ g: graph, t: theme }); });
  await flush();
  return h;
}

describe("useGraphCanvas G6 画布域", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("ResizeObserver", ROStub);   // jsdom 无此 API：画布尺寸自适应依赖它
    g6Instances.length = 0;
    g6Cfg.constructError = null;
    g6Cfg.renderError = null;
    ROStub.all = [];
    loadG6Mock.mockClear();
    setSelected.mockReset();
    setSelectedEdges.mockReset();
    setErr.mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("graph2d 为 null 不触碰 G6；图到位后动态加载建实例：data 映射 id=paper_id、Hull 按社区分组、render 成功后 fitView", async () => {
    const { result, rerender } = mountCanvas(null);
    const host = attachHost(result.current.containerRef);
    await flush();
    expect(loadG6Mock).not.toHaveBeenCalled();   // 空图守卫：不加载、不建实例
    expect(g6Instances).toHaveLength(0);

    const g = cGraph();
    act(() => { rerender({ g, t: "light" }); });
    await flush();
    expect(loadG6Mock).toHaveBeenCalledTimes(1);
    expect(g6Instances).toHaveLength(1);
    const inst = g6Instances[0];
    expect(inst.opts.container).toBe(host);
    expect(inst.opts.autoFit).toBe("view");
    const data = inst.opts.data as {
      nodes: Array<{ id: string; data: { paper_id: string } }>;
      edges: Array<{ id: string; source: string; target: string; data: { weight: number } }>;
    };
    expect(data.nodes[0]).toMatchObject({ id: "p_a", data: { paper_id: "p_a" } });
    expect(data.edges).toEqual([
      { id: "e0", source: "p_a", target: "p_b", data: { weight: 1.2 } },
      { id: "e1", source: "p_b", target: "p_a", data: { weight: 0.5 } },
    ]);
    const plugins = inst.opts.plugins as Array<{ key: string; type: string; members: string[] }>;
    expect(plugins.map((p) => [p.key, p.members])).toEqual([["hull-0", ["p_a"]], ["hull-1", ["p_b"]]]);
    expect(plugins.every((p) => p.type === "hull")).toBe(true);
    expect(inst.renderCalls).toBe(1);
    expect(inst.fitViewCalls).toBe(1);   // 布局收敛后主动 fitView（非仅首帧 autoFit）
    expect(inst.handlers["node:click"]).toBeTypeOf("function");
    expect(inst.handlers["canvas:click"]).toBeTypeOf("function");
  });

  it("node:click 选中节点并回传其两端边；canvas:click 清空选择；无 target 的点击被守卫忽略", async () => {
    const g = cGraph();
    await mountGraph(g);
    const inst = g6Instances[0];
    act(() => { inst.handlers["node:click"]?.({ target: { id: "p_b" } }); });
    expect(setSelected).toHaveBeenCalledTimes(1);
    expect(setSelected).toHaveBeenCalledWith(g.nodes[1]);
    expect(setSelectedEdges).toHaveBeenCalledTimes(1);
    expect(setSelectedEdges).toHaveBeenCalledWith(g.edges);   // 两条边都触及 p_b
    act(() => { inst.handlers["canvas:click"]?.(); });
    expect(setSelected).toHaveBeenLastCalledWith(null);
    act(() => { inst.handlers["node:click"]?.({}); });        // 无 target.id → 早退
    expect(setSelected).toHaveBeenCalledTimes(2);
    expect(setSelectedEdges).toHaveBeenCalledTimes(1);
  });

  it("构造失败降级：setErr 记录并去插件重建一次，重建实例 render/事件照常", async () => {
    g6Cfg.constructError = new Error("Hull 选项炸了");
    await mountGraph(cGraph());
    expect(g6Instances).toHaveLength(1);   // 抛错的首个构造不产生实例
    expect(setErr).toHaveBeenCalledWith(expect.stringContaining("G6 初始化失败，已降级重试"));
    const rebuilt = g6Instances[0];
    expect(rebuilt.opts.plugins).toBeUndefined();   // 降级：无插件
    expect(rebuilt.renderCalls).toBe(1);
    expect(rebuilt.handlers["node:click"]).toBeTypeOf("function");   // 重建实例也必须绑事件
    expect(setErr).toHaveBeenCalledTimes(1);
  });

  it("Hull 渲染失败：销毁半成品实例并去插件重建一次，重建成功不误报「G6 渲染失败」", async () => {
    g6Cfg.renderError = new Error("hull render boom");
    await mountGraph(cGraph());
    expect(g6Instances).toHaveLength(2);
    expect(g6Instances[0].destroyed).toBe(true);   // 旧实例必须销毁（防画布叠两幅图）
    expect(g6Instances[1].opts.plugins).toBeUndefined();   // 去插件重建
    expect(g6Instances[1].renderCalls).toBe(1);
    expect(g6Instances[1].fitViewCalls).toBe(1);
    expect(g6Instances[1].handlers["node:click"]).toBeTypeOf("function");
    expect(setErr).not.toHaveBeenCalled();
  });

  it("ResizeObserver 防抖 200ms：<50px 中间态忽略；连续触发重启计时，落定后按取整尺寸 resize+fitView", async () => {
    await mountGraph(cGraph());
    expect(ROStub.all).toHaveLength(1);
    const ro = ROStub.all[0];
    const inst = g6Instances[0];
    act(() => { ro.cb([{ contentRect: { width: 30, height: 30 } }]); });
    act(() => { vi.advanceTimersByTime(500); });
    expect(inst.resizeCalls).toEqual([]);   // 面板动画中间态忽略
    act(() => { ro.cb([{ contentRect: { width: 801.4, height: 600.6 } }]); });
    act(() => { vi.advanceTimersByTime(100); });
    act(() => { ro.cb([{ contentRect: { width: 802, height: 601 } }]); });   // 重启防抖计时
    act(() => { vi.advanceTimersByTime(199); });
    expect(inst.resizeCalls).toEqual([]);
    act(() => { vi.advanceTimersByTime(1); });
    expect(inst.resizeCalls).toEqual([[802, 601]]);
    expect(inst.fitViewCalls).toBe(2);      // 首次 render 后一次 + resize 后一次
  });

  it("graph2d 变化整幅重建：旧实例销毁、新实例建成；卸载销毁当前生效实例", async () => {
    const h = await mountGraph(cGraph());
    const first = g6Instances[0];
    act(() => { h.rerender({ g: cGraph(), t: "light" }); });
    await flush();
    expect(first.destroyed).toBe(true);
    expect(g6Instances).toHaveLength(2);
    expect(g6Instances[1].destroyed).toBe(false);
    h.unmount();
    expect(g6Instances[1].destroyed).toBe(true);   // 销毁的是当前生效实例
  });

  it("exportPng：toDataURL 成功触发 citation-graph.png 下载；失败回调 notifyError 且不再触发下载", async () => {
    const { result } = await mountGraph(cGraph());
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => { /* 不真导航 */ });
    try {
      await act(async () => { await result.current.exportPng(vi.fn()); });
      const a = clickSpy.mock.instances[0] as HTMLAnchorElement;
      expect(a.download).toBe("citation-graph.png");
      expect(a.href).toBe(g6Instances[0].dataUrl);

      g6Instances[0].failDataUrl = true;
      const notify = vi.fn();
      await act(async () => { await result.current.exportPng(notify); });
      expect(notify).toHaveBeenCalledTimes(1);
      expect(clickSpy).toHaveBeenCalledTimes(1);   // 失败路径不再触发下载
    } finally {
      clickSpy.mockRestore();
    }
  });
  it("图谱动态化高亮：集合内节点 focus、两端都在集合内的边 focus、其余 dim；null 清除；graph2d 重建后新实例自动重新套用", async () => {
    const g: FullGraph = {
      ...cGraph(), edge_count: 2,
      nodes: [cNode("p_a"), cNode("p_b"), cNode("p_c", { community: 1 })],
      edges: [
        { source: "p_a", target: "p_b", weight: 1 },
        { source: "p_b", target: "p_c", weight: 1 },
      ],
    };
    const h = await mountGraph(g);
    const inst = g6Instances[0];
    expect(inst.stateCalls).toEqual([]);                       // 未高亮：不触碰元素状态
    // 状态样式已登记（dim 隐藏标签；focus 加光晕、描边保持角色色）
    const nodeSpec = inst.opts.node as { state: Record<string, Record<string, unknown>> };
    // dim 连标签底色药丸一起隐藏（只隐藏文字会留下空框）
    expect(nodeSpec.state.dim).toMatchObject({ labelFillOpacity: 0, labelBackgroundOpacity: 0 });
    expect(nodeSpec.state.focus).toMatchObject({ halo: true });
    expect(nodeSpec.state.focus).not.toHaveProperty("stroke");
    expect((inst.opts.edge as { state: Record<string, unknown> }).state).toHaveProperty("dim");

    const host = h.result.current.containerRef.current!;
    expect(host.getAttribute("data-highlight")).toBeNull();     // 未高亮：不写属性
    act(() => { h.result.current.highlight(["p_a", "p_b"]); });
    expect(inst.stateCalls).toEqual([
      { p_a: "focus", p_b: "focus", p_c: "dim", e0: "focus", e1: "dim" },   // e1 一端在集合外 → dim
    ]);
    expect(host.getAttribute("data-highlight")).toBe("2");     // e2e 据此核对画布上的高亮节点数
    act(() => { h.result.current.highlight(["p_a", "nope"]); });
    expect(host.getAttribute("data-highlight")).toBe("1");     // 不在画布上的 id 不计数
    // 时间机拖动 → graph2d 换引用整幅重建 → 渲染就绪后自动套用（无需再点一次）
    const g2: FullGraph = { ...g, nodes: g.nodes.map((n) => ({ ...n })) };
    act(() => { h.rerender({ g: g2, t: "light" }); });
    await flush();
    expect(g6Instances).toHaveLength(2);
    // 最新意图（只高亮 p_a）随重建恢复：不在画布上的 "nope" 不进状态表
    expect(g6Instances[1].stateCalls).toEqual([
      { p_a: "focus", p_b: "dim", p_c: "dim", e0: "dim", e1: "dim" },
    ]);
    // 重建后属性随高亮意图恢复
    expect(h.result.current.containerRef.current?.getAttribute("data-highlight")).toBe("1");
    act(() => { h.result.current.highlight(null); });
    expect(g6Instances[1].stateCalls[1]).toEqual({ p_a: [], p_b: [], p_c: [], e0: [], e1: [] });
    expect(h.result.current.containerRef.current?.getAttribute("data-highlight")).toBe("0");
    expect(setErr).not.toHaveBeenCalled();
  });

  it("高亮运行期失败静默：实例没有 setElementState（版本差异）或调用抛错时不报错、不影响事件绑定", async () => {
    const h = await mountGraph(cGraph());
    const inst = g6Instances[0];
    delete (inst as Partial<G6Mock>).setElementState;
    act(() => { h.result.current.highlight(["p_a"]); });
    expect(setErr).not.toHaveBeenCalled();
    inst.setElementState = () => Promise.reject(new Error("状态不可用"));
    act(() => { h.result.current.highlight(["p_b"]); });
    expect(setErr).not.toHaveBeenCalled();
    act(() => { inst.handlers["node:click"]?.({ target: { id: "p_b" } }); });
    expect(setSelected).toHaveBeenCalledWith(expect.objectContaining({ paper_id: "p_b" }));
  });
});
