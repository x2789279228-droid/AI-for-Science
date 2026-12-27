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
import { canvasTheme } from "@/lib/canvas-palette";
import type { FullGraph, GraphNode } from "@/lib/api";
import type { Theme } from "@/lib/theme";

type G6Event = { target?: { id?: string } };

const g6Instances: G6Mock[] = [];
const g6Cfg: { constructError: Error | null; renderError: Error | null; renderErrors: Error[] } = {
  constructError: null, renderError: null, renderErrors: [],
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
    if (g6Cfg.renderErrors.length) return Promise.reject(g6Cfg.renderErrors.shift());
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

import { useGraphCanvas, type CanvasLayoutOpts } from "../useGraphCanvas";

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

type CanvasProps = { g: FullGraph | null; t: Theme; l?: CanvasLayoutOpts };

function mountCanvas(graph2d: FullGraph | null, theme: Theme = "light", layoutOpts?: CanvasLayoutOpts) {
  return renderHook(
    ({ g, t, l }: CanvasProps) =>
      useGraphCanvas(g, setSelected, setSelectedEdges, setErr, t, l),
    { initialProps: { g: graph2d, t: theme, l: layoutOpts } as CanvasProps },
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
async function mountGraph(graph: FullGraph, theme: Theme = "light", layoutOpts?: CanvasLayoutOpts) {
  const h = mountCanvas(null, theme, layoutOpts);
  attachHost(h.result.current.containerRef);
  act(() => { h.rerender({ g: graph, t: theme, l: layoutOpts }); });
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
    g6Cfg.renderErrors = [];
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
    // 引用图不传 layoutOpts：力导向参数保持原值、不带覆盖项
    expect(inst.opts.layout).toEqual({
      type: "d3-force", linkDistance: 130, nodeStrength: -400, animation: false,
    });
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

  it("主题切换整幅重建：旧实例销毁，新实例按暗面色板取色（社区色 / Hull 填充）", async () => {
    const g = cGraph();
    const h = await mountGraph(g, "light");
    const lightInst = g6Instances[0];
    const lightNode = lightInst.opts.node as { style: { fill: (d: unknown) => string } };
    expect(lightNode.style.fill({ data: { community: 0 } })).toBe(canvasTheme("light").community[0]);

    act(() => { h.rerender({ g, t: "dark" }); });   // effect 依赖 theme → 整幅重建
    await flush();
    expect(lightInst.destroyed).toBe(true);
    expect(g6Instances).toHaveLength(2);
    const darkInst = g6Instances[1];
    const darkNode = darkInst.opts.node as { style: { fill: (d: unknown) => string } };
    const darkPal = canvasTheme("dark");
    expect(darkNode.style.fill({ data: { community: 0 } })).toBe(darkPal.community[0]);
    expect(darkNode.style.fill({ data: { community: 0 } }))
      .not.toBe(lightNode.style.fill({ data: { community: 0 } }));
    const plugins = darkInst.opts.plugins as Array<{ fill: string }>;
    expect(plugins[0].fill).toBe(`${darkPal.community[0]}14`);
  });

  it("空图与未划分社区：空图仍建实例；community<0 不参与 Hull 凸包", async () => {
    const empty: FullGraph = { ...cGraph(), nodes: [], edges: [], edge_count: 0, communities: [] };
    await mountGraph(empty);
    expect(g6Instances).toHaveLength(1);
    const data = g6Instances[0].opts.data as { nodes: unknown[]; edges: unknown[] };
    expect(data.nodes).toEqual([]);
    expect(data.edges).toEqual([]);
    expect(g6Instances[0].opts.plugins).toEqual([]);
    expect(setErr).not.toHaveBeenCalled();

    const g2: FullGraph = {
      ...cGraph(),
      nodes: [cNode("p_u", { community: -1 }), cNode("p_v", { community: 2 })],
      edges: [{ source: "p_u", target: "p_v", weight: 1 }],
    };
    await mountGraph(g2);
    const plugins = g6Instances[1].opts.plugins as Array<{ key: string; members: string[] }>;
    expect(plugins).toHaveLength(1);
    expect(plugins[0]).toMatchObject({ key: "hull-2", members: ["p_v"] });
  });

  it("节点 / 边样式回调分支：大小封顶、社区色环（负 / 超界）、label 直出、基石徽章描边、边权三档 + 冲突警示色", async () => {
    const g: FullGraph = {
      ...cGraph(),
      nodes: [
        cNode("p_a", { role: "cornerstone", pagerank: 0.5, community: 0, title: "主节点" }),
        cNode("p_b", { role: "peripheral", pagerank: 0.02, community: 1 }),
        cNode("p_c", { role: "core", pagerank: 0.1, community: 7 }),
        cNode("p_d", { community: -1, label: "实体标签" }),
      ],
      edges: [
        { source: "p_a", target: "p_b", weight: 1.2, conflict: true },
        { source: "p_b", target: "p_c", weight: 1, relation: "contradicts" },
        { source: "p_c", target: "p_d", weight: 0.5 },
        { source: "p_d", target: "p_a", weight: 0 },
      ],
    };
    await mountGraph(g);
    const inst = g6Instances[0];
    const pal = canvasTheme("light");
    const nodeStyle = (inst.opts.node as { style: Record<string, (d: unknown) => unknown> }).style;

    expect(nodeStyle.size({ data: { pagerank: 0.5 } })).toBe(48);       // 14 + min(34, 110)
    expect(nodeStyle.size({ data: { pagerank: 0.02 } })).toBeCloseTo(18.4);
    expect(nodeStyle.size({})).toBe(14);                                 // 缺 pagerank → 0
    expect(nodeStyle.fill({ data: { community: 0 } })).toBe(pal.community[0]);
    expect(nodeStyle.fill({ data: { community: 7 } })).toBe(pal.community[1]);   // 7 % 6
    expect(nodeStyle.fill({ data: { community: -1 } })).toBe(pal.community[5]);  // 负索引环回末位
    expect(nodeStyle.fill({})).toBe(pal.community[0]);
    // 实体图节点带 label 时直出（不走标题缩写）；引用图节点走 nodeLabel
    expect(nodeStyle.labelText({ data: { label: "实体标签", title: "标题" } })).toBe("实体标签");
    expect(nodeStyle.labelText({ data: { title: "标题" } })).toBe("标题");
    expect(nodeStyle.labelText({})).toBe("");

    const badges = nodeStyle.badges as (d: unknown) => Array<Record<string, unknown>>;
    expect(badges({ data: { role: "cornerstone" } })).toEqual([
      { text: "基", placement: "right-top", background: pal.cornerBadge, color: pal.nodeStroke,
        fontSize: 8, padding: [1, 3] },
    ]);
    expect(badges({ data: { role: "core" } })).toEqual([]);
    expect(badges({})).toEqual([]);

    expect(nodeStyle.stroke({ data: { role: "cornerstone" } })).toBe(pal.cornerStroke);
    expect(nodeStyle.stroke({ data: { role: "peripheral" } })).toBe(pal.peripheralStroke);
    expect(nodeStyle.stroke({ data: { role: "core" } })).toBe(pal.nodeStroke);
    expect(nodeStyle.stroke({})).toBe(pal.nodeStroke);
    expect(nodeStyle.lineWidth({ data: { role: "cornerstone" } })).toBe(2.5);
    expect(nodeStyle.lineWidth({})).toBe(1);

    const edgeStyle = (inst.opts.edge as { style: Record<string, (d: unknown) => unknown> }).style;
    expect(edgeStyle.stroke({ data: { conflict: true, weight: 1 } })).toBe(pal.cornerBadge);
    expect(edgeStyle.stroke({ data: { relation: "contradicts", weight: 1 } })).toBe(pal.cornerBadge);
    expect(edgeStyle.stroke({ data: { weight: 1 } })).toBe(pal.edgeStrong);
    expect(edgeStyle.stroke({ data: { weight: 0.5 } })).toBe(pal.edgeMid);
    expect(edgeStyle.stroke({ data: { weight: 0 } })).toBe(pal.edgeWeak);
    expect(edgeStyle.stroke({ data: {} })).toBe(pal.edgeWeak);
    expect(edgeStyle.stroke({})).toBe(pal.edgeWeak);
    expect(edgeStyle.lineWidth({ data: { weight: 1.2 } })).toBeCloseTo(3.4);
    expect(edgeStyle.lineWidth({ data: { weight: 3 } })).toBe(6);         // 1 + min(5, 6)
    expect(edgeStyle.lineWidth({ data: { weight: 0 } })).toBe(1);
    expect(edgeStyle.lineWidth({})).toBe(1);
    expect((inst.opts.edge as { state: unknown }).state).toEqual({
      dim: { strokeOpacity: 0.06 },
      focus: { lineWidth: 3, strokeOpacity: 1 },
    });
    expect(setErr).not.toHaveBeenCalled();
  });

  it("构造失败降级重建实例的节点样式回调可用（无 Hull；标签走标题缩写）", async () => {
    g6Cfg.constructError = new Error("boom");
    await mountGraph(cGraph());
    const rebuilt = g6Instances[0];
    expect(rebuilt.opts.plugins).toBeUndefined();
    const style = (rebuilt.opts.node as { style: Record<string, (d: unknown) => unknown> }).style;
    expect(style.size({ data: { pagerank: 0 } })).toBe(14);
    expect(style.fill({ data: { community: 1 } })).toBe(canvasTheme("light").community[1]);
    expect(style.fill({})).toBe(canvasTheme("light").community[0]);
    expect(style.labelText({ data: { title: "降级标题", label: "忽略" } })).toBe("降级标题");
    expect(style.labelText({})).toBe("");
    expect(rebuilt.opts.layout).toEqual({
      type: "d3-force", linkDistance: 130, nodeStrength: -400, animation: false,
    });
    expect(setErr).toHaveBeenCalledWith(expect.stringContaining("G6 初始化失败，已降级重试"));
  });

  it("Hull 渲染失败降级重建实例的节点样式回调可用；重建实例 render 也失败时报「G6 渲染失败」", async () => {
    g6Cfg.renderError = new Error("hull boom");
    await mountGraph(cGraph());
    const rebuilt = g6Instances[1];
    const style = (rebuilt.opts.node as { style: Record<string, (d: unknown) => unknown> }).style;
    expect(style.fill({ data: { community: 1 } })).toBe(canvasTheme("light").community[1]);
    expect(style.size({ data: { pagerank: 0.1 } })).toBeCloseTo(36);     // 14 + min(34, 22)
    expect(style.labelText({ data: { title: "T" } })).toBe("T");
    expect(style.labelText({})).toBe("");
    expect(setErr).not.toHaveBeenCalled();

    // 第二轮：首次 render 失败 + 降级重建 render 也失败 → 外层 catch 报「G6 渲染失败」
    g6Instances.length = 0;
    g6Cfg.renderErrors = [new Error("r1"), new Error("r2")];
    await mountGraph(cGraph());
    expect(g6Instances).toHaveLength(2);
    expect(g6Instances[0].destroyed).toBe(true);
    expect(setErr).toHaveBeenCalledTimes(1);
    expect(setErr).toHaveBeenCalledWith(expect.stringContaining("G6 渲染失败"));
    expect(setErr).toHaveBeenCalledWith(expect.stringContaining("r2"));
  });

  it("未启用 Hull 时渲染失败不重建：setErr 报「G6 渲染失败」，只建一个实例且不绑事件", async () => {
    const empty: FullGraph = { ...cGraph(), nodes: [], edges: [], edge_count: 0, communities: [] };
    g6Cfg.renderError = new Error("plain render boom");
    await mountGraph(empty);
    expect(g6Instances).toHaveLength(1);
    expect(g6Instances[0].destroyed).toBe(false);   // 无插件可降级 → 不销毁重建
    expect(g6Instances[0].handlers["node:click"]).toBeUndefined();
    expect(setErr).toHaveBeenCalledTimes(1);
    expect(setErr).toHaveBeenCalledWith(expect.stringContaining("G6 渲染失败"));
    expect(setErr).toHaveBeenCalledWith(expect.stringContaining("plain render boom"));
  });

  it("构造失败降级重建实例 render 失败时静默（不误报渲染失败）", async () => {
    g6Cfg.constructError = new Error("init boom");
    g6Cfg.renderError = new Error("degraded render boom");
    await mountGraph(cGraph());
    expect(g6Instances).toHaveLength(1);
    expect(g6Instances[0].handlers["node:click"]).toBeUndefined();
    expect(setErr).toHaveBeenCalledTimes(1);
    expect(setErr).toHaveBeenCalledWith(expect.stringContaining("G6 初始化失败"));
    expect(setErr).not.toHaveBeenCalledWith(expect.stringContaining("G6 渲染失败"));
  });

  it("Hull 插件分组异常时兜底为空插件继续建图（不中断画布）", async () => {
    const base = cGraph();
    const evilNodes = new Proxy(base.nodes, {
      get(target, prop, receiver) {
        if (prop === Symbol.iterator) {
          return () => { throw new Error("iterate boom"); };
        }
        return Reflect.get(target, prop, receiver);
      },
    });
    const g: FullGraph = { ...base, nodes: evilNodes };
    await mountGraph(g);
    expect(g6Instances).toHaveLength(1);
    expect(g6Instances[0].opts.plugins).toEqual([]);
    expect(g6Instances[0].renderCalls).toBe(1);
    expect(setErr).not.toHaveBeenCalled();
  });

  it("layoutOpts 透传：实体图覆盖项覆盖默认力导向参数；只传部分字段时不写其余键", async () => {
    const fullOpts: CanvasLayoutOpts = {
      linkDistance: 30, nodeStrength: -60, nodeSpacing: 14, distanceMax: 160, edgeStrength: 0.4,
    };
    const h = mountCanvas(null, "light", fullOpts);
    attachHost(h.result.current.containerRef);
    act(() => { h.rerender({ g: cGraph(), t: "light", l: fullOpts }); });
    await flush();
    expect(g6Instances[0].opts.layout).toEqual({
      type: "d3-force", linkDistance: 30, nodeStrength: -60, nodeSpacing: 14,
      distanceMax: 160, edgeStrength: 0.4, animation: false,
    });

    g6Instances.length = 0;
    const partial: CanvasLayoutOpts = { linkDistance: 50, nodeStrength: -100 };
    const h2 = mountCanvas(null, "light", partial);
    attachHost(h2.result.current.containerRef);
    act(() => { h2.rerender({ g: cGraph(), t: "light", l: partial }); });
    await flush();
    expect(g6Instances[0].opts.layout).toEqual({
      type: "d3-force", linkDistance: 50, nodeStrength: -100, animation: false,
    });
  });

  it("ResizeObserver 收尾：卸载取消未触发的防抖 resize；实例 / 容器缺失时静默；resize 抛错被吞", async () => {
    const h = await mountGraph(cGraph());
    const inst = g6Instances[0];
    const ro = ROStub.all[0];
    let resizeAttempts = 0;
    inst.resize = () => { resizeAttempts += 1; throw new Error("resize boom"); };

    // 防抖到点后 resize 抛错 → catch 吞掉，不再 fitView
    act(() => { ro.cb([{ contentRect: { width: 800, height: 600 } }]); });
    expect(() => act(() => { vi.advanceTimersByTime(200); })).not.toThrow();
    expect(resizeAttempts).toBe(1);
    expect(inst.fitViewCalls).toBe(1);   // 仅 render 后那一次

    // 防抖计时中卸载 → 计时器取消（不会再 resize）；容器置空 → 清理跳过 canvas 移除
    act(() => { ro.cb([{ contentRect: { width: 700, height: 500 } }]); });
    h.result.current.containerRef.current = null;
    act(() => { ro.cb([{ contentRect: { width: 700, height: 500 } }]); });   // box 缺失 → 早退
    h.unmount();
    act(() => { vi.advanceTimersByTime(500); });
    expect(resizeAttempts).toBe(1);

    // 卸载后手动触发 RO（graphRef 已清空）→ 早退
    act(() => { ro.cb([{ contentRect: { width: 800, height: 600 } }]); });
    act(() => { vi.advanceTimersByTime(500); });
    expect(resizeAttempts).toBe(1);
  });

  it("卸载清理：移除容器残留 canvas、destroy 抛错被吞、异步 destroy 完成后再兜底清理", async () => {
    const h = await mountGraph(cGraph());
    const host = h.result.current.containerRef.current!;
    const inst = g6Instances[0];
    host.appendChild(document.createElement("canvas"));
    // G6 v5 destroy 返回 Promise：同步清理一次，落定后再查一次
    inst.destroy = () => {
      host.appendChild(document.createElement("canvas"));   // 模拟异步销毁期间又冒出的残留
      return Promise.resolve();
    };
    expect(() => act(() => { h.unmount(); })).not.toThrow();
    expect(host.querySelectorAll("canvas")).toHaveLength(0);      // 同步阶段已清
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(host.querySelectorAll("canvas")).toHaveLength(0);
    expect(h.result.current.graphRef.current).toBeNull();

    // destroy 同步抛错：清理流程不抛
    const h2 = await mountGraph(cGraph());
    const inst2 = g6Instances[1];
    inst2.destroy = () => { throw new Error("already dead"); };
    expect(() => act(() => { h2.unmount(); })).not.toThrow();
    expect(h2.result.current.graphRef.current).toBeNull();
  });

  it("exportPng：无实例时早退不下载不回调；支持自定义文件名（实体图模式）", async () => {
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => { /* 不真导航 */ });
    try {
      const notify = vi.fn();
      const idle = mountCanvas(null);
      attachHost(idle.result.current.containerRef);
      await act(async () => { await idle.result.current.exportPng(notify, "entity-graph.png"); });
      expect(clickSpy).not.toHaveBeenCalled();
      expect(notify).not.toHaveBeenCalled();

      const { result } = await mountGraph(cGraph());
      await act(async () => { await result.current.exportPng(vi.fn(), "entity-graph.png"); });
      expect(clickSpy).toHaveBeenCalledTimes(1);
      const a = clickSpy.mock.instances[0] as HTMLAnchorElement;
      expect(a.download).toBe("entity-graph.png");
      expect(a.href).toBe(g6Instances[0].dataUrl);
    } finally {
      clickSpy.mockRestore();
    }
  });

  it("highlight 在建图前调用：意图保留到实例就绪后套用；空数组等同清除", async () => {
    const h = mountCanvas(null);
    const host = attachHost(h.result.current.containerRef);
    act(() => { h.result.current.highlight(["p_a"]); });   // 无实例：只记意图，不报错
    act(() => { h.rerender({ g: cGraph(), t: "light" }); });
    await flush();
    const inst = g6Instances[0];
    expect(inst.stateCalls).toEqual([
      { p_a: "focus", p_b: "dim", e0: "dim", e1: "dim" },
    ]);
    expect(host.getAttribute("data-highlight")).toBe("1");

    act(() => { h.result.current.highlight([]); });        // 空数组 → 等同清除
    expect(inst.stateCalls[1]).toEqual({ p_a: [], p_b: [], e0: [], e1: [] });
    expect(host.getAttribute("data-highlight")).toBe("0");
  });

  it("高亮写入兼容 G6 版本差异：setElementState 同步抛错被吞、返回非 Promise 不调用 then", async () => {
    const h = await mountGraph(cGraph());
    const inst = g6Instances[0];
    inst.setElementState = () => { throw new Error("sync boom"); };
    expect(() => act(() => { h.result.current.highlight(["p_a"]); })).not.toThrow();
    expect(setErr).not.toHaveBeenCalled();

    let called = 0;
    inst.setElementState = () => {
      called += 1;
      return undefined as unknown as Promise<void>;   // 同步实现（非 Promise）
    };
    act(() => { h.result.current.highlight(["p_b"]); });
    expect(called).toBe(1);
    expect(setErr).not.toHaveBeenCalled();
  });
});
