"use client";

/** G6 平面画布（R14 自 app/graph/page.tsx 逐字迁出）：
 *  动态加载 G6 → Louvain 社区凸包 → d3-force 建图 → 事件绑定 →
 *  构造/渲染两级降级（去插件重建）→ ResizeObserver 尺寸自适应。
 *  选择回调经 props（selection 状态在 useGraphData——fetch 时随图重置）。 */
import { useEffect, useRef } from "react";
import type { Graph as G6Graph } from "@antv/g6";
import type { HullOptions } from "@antv/g6/lib/plugins/hull/index";
import { loadG6 } from "@/lib/g6-loader";
import { canvasTheme } from "@/lib/canvas-palette";
import type { Theme } from "@/lib/theme";
import { FullGraph, GraphNode } from "@/lib/api";
import { nodeLabel } from "./labels";

export function useGraphCanvas(
  graph2d: FullGraph | null,
  setSelected: (n: GraphNode | null) => void,
  setSelectedEdges: (e: FullGraph["edges"]) => void,
  setErr: (s: string) => void,
  theme: Theme,
) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const graphRef = useRef<G6Graph | null>(null);
  // 沉浸切换的画布适配：原实现用 epoch +400ms 强制重建实例——但 G6 v5 的
  // destroy() 是异步的，同步重建会导致旧实例渲染层残留（画布叠两幅图）。
  // 改由 ResizeObserver 跟随容器尺寸变化 resize+fitView（见下方 G6 useEffect），不再重建。

  useEffect(() => {
    if (!graph2d || !containerRef.current) return;
    let disposed = false;
    let cleanup: () => void = () => {};
    // G6 动态加载（性能修复：约 500kB 的库不进首包），就绪后再建画布
    loadG6().then(({ Graph }) => {
      if (disposed || !containerRef.current) return;
    const pal = canvasTheme(theme);           // 月面色板：亮 / 暗两套，主题变化时整幅重建
    // G6 v5 约定：业务字段放 data 挂载点，style 回调从 d.data 读取
    // §5.3 社区凸包：按 Louvain community 分组的 Hull 插件（fill=社区色 8% 透明度）。
    // 失败风险兜底：Hull options 类型不符会在 render 时报错并被下方 catch 捕获，
    // 届时移除 plugins 重建一次（降级：社区色仅靠节点填充区分，如实记录于 checklist）。
    const hullPlugins = (() => {
      try {
        const byComm = new Map<number, string[]>();
        for (const n of graph2d.nodes) {
          const arr = byComm.get(n.community) ?? [];
          arr.push(n.paper_id);
          byComm.set(n.community, arr);
        }
        return [...byComm.entries()].map(([cid, members], i) => ({
          key: `hull-${cid}`,
          type: "hull",
          members,
          fill: `${pal.community[i % pal.community.length]}14`,   // 8% 透明度
          stroke: "transparent",
          corner: "rounded",
          padding: 18,
        } as HullOptions & { key: string; type: string }));
      } catch { return []; }
    })();
    let g6: G6Graph;
    // 节点/画布点击事件（抽公共函数：主实例与降级重建实例都必须绑定——
    // 此前降级实例未绑事件，重建后点节点无反应）
    const bindEvents = (inst: G6Graph) => {
      // G6 v5 IEvent 目标节点 id 在 evt.target.id（类型宽松处，见 G6 5.x 文档事件示例）
      inst.on("node:click", (evt: any) => {
        const id = evt?.target?.id as string | undefined;
        if (!id) return;
        const n = graph2d.nodes.find((x) => x.paper_id === id);
        setSelected(n ?? null);
        setSelectedEdges(graph2d.edges.filter((e) => e.source === id || e.target === id));
      });
      inst.on("canvas:click", () => setSelected(null));
    };
    try {
      g6 = new Graph({
        container: containerRef.current,
        autoFit: "view",
        padding: 20,
        plugins: hullPlugins,
      data: {
        nodes: graph2d.nodes.map((n) => ({ id: n.paper_id, data: { ...n } })),
        edges: graph2d.edges.map((e, i) => ({
          id: `e${i}`, source: e.source, target: e.target,
          data: { weight: e.weight, examples: e.examples },
        })),
      },
      node: {
        style: {
          size: (d) => {
            const n = (d as { data?: GraphNode }).data;
            return 14 + Math.min(34, (n?.pagerank ?? 0) * 220);
          },
          fill: (d) => pal.community[((d as { data?: GraphNode }).data?.community ?? 0) % pal.community.length],
          labelText: (d) => nodeLabel(String((d as { data?: GraphNode }).data?.title ?? "")),
          labelPlacement: "bottom",
          labelFontSize: 11,
          // 白底墨字细描边的标签药丸：浅色画布上比深底白字更安静，与记忆因果图同一套
          labelFill: pal.text,
          labelBackground: true,
          labelBackgroundFill: pal.surface,
          labelBackgroundStroke: pal.axisLine, labelBackgroundLineWidth: 1,
          labelPadding: [1, 5],
          labelBackgroundRadius: 4,
          badges: (d): any => {
            const role = (d as { data?: GraphNode }).data?.role;
            return role === "cornerstone"
              ? [{ text: "基", placement: "right-top", background: pal.cornerBadge,
                   color: pal.nodeStroke, fontSize: 8, padding: [1, 3] }]
              : [];
          },
          stroke: (d) => {
            const role = (d as { data?: GraphNode }).data?.role;
            return role === "cornerstone" ? pal.cornerStroke
              : role === "peripheral" ? pal.peripheralStroke : pal.nodeStroke;
          },
          lineWidth: (d) => ((d as { data?: GraphNode }).data?.role ? 2.5 : 1),
        },
      },
      edge: {
        style: {
          stroke: (d) => {
            const w = (d as { data?: { weight?: number } }).data?.weight ?? 0;
            return w >= 1.0 ? pal.edgeStrong : w > 0 ? pal.edgeMid : pal.edgeWeak;
          },
          lineWidth: (d) => {
            const w = (d as { data?: { weight?: number } }).data?.weight ?? 0;
            return 1 + Math.min(5, w * 2);
          },
          endArrow: true,
        },
      },
      layout: { type: "d3-force", linkDistance: 130, nodeStrength: -400, animation: false },
      behaviors: ["drag-canvas", "zoom-canvas", "drag-element"],
      });
    } catch (e) {
      // 插件选项异常等构造期失败 → 降级为无插件重建(§5.3 降级路径的同步分支)
      setErr(`G6 初始化失败，已降级重试：${e}`);
      const g6b = new Graph({
        container: containerRef.current, autoFit: "view", padding: 20,
        data: {
          nodes: graph2d.nodes.map((n) => ({ id: n.paper_id, data: { ...n } })),
          edges: graph2d.edges.map((e, i) => ({
            id: `e${i}`, source: e.source, target: e.target,
            data: { weight: e.weight, examples: e.examples },
          })),
        },
        node: {
          style: {
            size: (d) => {
              const n = (d as { data?: GraphNode }).data;
              return 14 + Math.min(34, (n?.pagerank ?? 0) * 220);
            },
            fill: (d) => pal.community[((d as { data?: GraphNode }).data?.community ?? 0) % pal.community.length],
            labelText: (d) => nodeLabel(String((d as { data?: GraphNode }).data?.title ?? "")),
            labelPlacement: "bottom", labelFontSize: 11,
          },
        },
        layout: { type: "d3-force", linkDistance: 130, nodeStrength: -400, animation: false },
        behaviors: ["drag-canvas", "zoom-canvas", "drag-element"],
      });
      graphRef.current = g6b;
      g6b.render().then(() => bindEvents(g6b)).catch(() => {});
      cleanup = () => { try { g6b?.destroy(); } catch { /* 忽略 */ } graphRef.current = null; };
      return;
    }
    graphRef.current = g6;
    const render = g6.render().then(() => {
      // 修复「图缩成小团」：autoFit 只作用于首帧，力导向把连通分量拉向质心
      // 收敛后视口不跟随——布局完成时主动 fitView 一次。
      try { g6.fitView(); } catch { /* 忽略 */ }
      return bindEvents(g6);
    });
    // Hull 插件降级路径(§5.3)：render 失败且本次启用了 hull → 去插件重建一次。
    // 修复「画布叠两幅图」：重建前必须销毁渲染失败的旧实例——否则其半成品
    // canvas 残留在容器里，与重建实例同时显示。
    render.catch((e0) => {
      if (!hullPlugins.length) throw e0;
      if (!containerRef.current) throw e0;
      try { g6.destroy(); } catch { /* 实例已失效则忽略 */ }
      // destroy 对「render 中途失败」的实例可能清不干净（canvas 残留 →
      // 重建后画布叠两幅相同的图）——无条件移除容器内全部残留画布。
      try {
        containerRef.current.querySelectorAll("canvas").forEach((c) => c.remove());
      } catch { /* 忽略 */ }
      const g6b = new Graph({
        container: containerRef.current, autoFit: "view", padding: 20,
        data: {
          nodes: graph2d.nodes.map((n) => ({ id: n.paper_id, data: { ...n } })),
          edges: graph2d.edges.map((e, i) => ({
            id: `e${i}`, source: e.source, target: e.target,
            data: { weight: e.weight, examples: e.examples },
          })),
        },
        node: {
          style: {
            size: (d) => {
              const n = (d as { data?: GraphNode }).data;
              return 14 + Math.min(34, (n?.pagerank ?? 0) * 220);
            },
            fill: (d) => pal.community[((d as { data?: GraphNode }).data?.community ?? 0) % pal.community.length],
            labelText: (d) => nodeLabel(String((d as { data?: GraphNode }).data?.title ?? "")),
            labelPlacement: "bottom", labelFontSize: 11,
          },
        },
        layout: { type: "d3-force", linkDistance: 130, nodeStrength: -400, animation: false },
        behaviors: ["drag-canvas", "zoom-canvas", "drag-element"],
      });
      graphRef.current = g6b;
      return g6b.render().then(() => { try { g6b.fitView(); } catch { /* 忽略 */ } return bindEvents(g6b); });
    }).catch((e) => setErr(`G6 渲染失败：${e}`));
    cleanup = () => {
      // 销毁「当前生效实例」而非闭包里的 g6：走降级重建路径后生效的是 g6b，
      // 只杀 g6 会泄漏正在显示的实例（画布残留旧图）。
      const doomed = graphRef.current;
      let dp: any = null;
      try { dp = doomed?.destroy(); } catch { /* 容器已随 HMR/卸载销毁等场景,忽略 */ }
      // 根因修复「画布叠两幅图」：G6 v5 的 destroy() 是异步的（返回 Promise），
      // 同步阶段不移除 canvas——旧实例的渲染层与新实例叠加显示，且旧实例的
      // 事件监听残留导致面板触发两次。同步清一次 + destroy 完成后再兜底清一次。
      if (containerRef.current) {
        try { containerRef.current.querySelectorAll("canvas").forEach((c) => c.remove()); } catch { /* 忽略 */ }
      }
      if (dp && typeof dp.then === "function") {
        dp.then(() => {
          try { containerRef.current?.querySelectorAll("canvas").forEach((c) => c.remove()); } catch { /* 忽略 */ }
        }).catch(() => { /* 忽略 */ });
      }
      graphRef.current = null;
      if (roT != null) window.clearTimeout(roT);   // 防抖计时器一并取消：销毁后不得再 resize 已死实例
      try { ro?.disconnect(); } catch { /* 忽略 */ }
    };
    // 容器尺寸自适应（修复：节点详情面板开合会改变画布宽度，autoFit 只在
    // 首次 render 生效——不跟随时图会缩成一小团挤在旧区域）。ResizeObserver
    // 防抖 200ms 后 resize + fitView。
    let roT: number | null = null;   // 防抖计时器（局部变量；原先挂在 (ro as any)._t 上且清理时漏取消）
    const ro = new ResizeObserver((entries) => {
      const inst = graphRef.current;
      const box = containerRef.current;
      if (!inst || !box) return;
      const { width, height } = entries[0].contentRect;
      if (width < 50 || height < 50) return;   // 面板动画中间态忽略
      if (roT != null) window.clearTimeout(roT);
      roT = window.setTimeout(() => {
        try {
          inst.resize(Math.round(width), Math.round(height));
          inst.fitView();
        } catch { /* 实例已销毁则忽略 */ }
      }, 200);
    });
    ro.observe(containerRef.current);
    });
    return () => { disposed = true; cleanup(); };
  }, [graph2d, theme]);

  /** 导出 PNG（G6 toDataURL；版本差异失败 → 提示走 JSON 导出）。 */
  const exportPng = async (notifyError: () => void) => {
    const g6 = graphRef.current;
    if (!g6) return;
    try {
      const url = await (g6 as unknown as { toDataURL: (t?: string) => Promise<string> })
        .toDataURL("image/png");
      const a = document.createElement("a");
      a.href = url;
      a.download = "citation-graph.png";
      a.click();
    } catch {
      notifyError();
    }
  };

  return { containerRef, graphRef, exportPng };
}
