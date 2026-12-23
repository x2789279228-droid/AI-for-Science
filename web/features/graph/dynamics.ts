/**
 * 图谱动态化的视图小工具（纯函数，无 React 依赖）：演化线称呼 / 事件文案 / 经过某节点的主线 /
 * 影响力趋势与爆发等级标签。口径与后端 insights.dynamics 的提示词数据块一致。
 */
import type { EvoEvent, EvoTrend, GraphDynamics, LineagePath } from "@/lib/api";

/** 演化线称呼：活到最后的是「社区 N」（N = 最终社区号，与画布一致），中途解散的叫「分支 N」。 */
export function threadName(dyn: GraphDynamics | null | undefined, tid: number): string {
  const thread = dyn?.evolution?.threads?.find((t) => t.id === tid);
  return thread && thread.final_community != null ? `社区 ${thread.final_community}` : `分支 ${tid}`;
}

/** 至少有一块可展示的子结果（旧后端 / 旧缓存 / 三块全失败 → 入口按钮与卡片都不渲染）。 */
export const hasDynamics = (dyn: GraphDynamics | null | undefined): dyn is GraphDynamics =>
  !!dyn && (!!dyn.evolution || !!dyn.lineage || !!dyn.bursts);

/** 一条演化事件 → 一句中文（与提示词数据块同款措辞）。 */
export function eventText(dyn: GraphDynamics | null | undefined, e: EvoEvent): string {
  const label = threadName(dyn, e.thread);
  const others = (e.threads ?? e.children ?? []).map((t) => threadName(dyn, t)).join("、");
  switch (e.type) {
    case "split": return `${label} 分裂出${others}`;
    case "merge": return `${others} 并入${label}`;
    case "death": return `${label} 解散（成员散入${others}）`;
    case "join": return `${e.papers.length} 篇论文加入${label}`;
    default: return `${label} 诞生（${e.papers.length} 篇）`;
  }
}

/** 经过某节点的主线（按权重降序）：节点抽屉的「主线谱系」。 */
export function pathsThrough(dyn: GraphDynamics | null | undefined, paperId: string): LineagePath[] {
  return (dyn?.lineage?.paths ?? [])
    .filter((p) => p.papers.includes(paperId))
    .sort((a, b) => b.weight - a.weight);
}

/** 库内相对名次的变化 → 「↑ 上升」等；只有一个快照 / 无数据时不显示。 */
export function trendText(t?: EvoTrend | null): string {
  if (!t || !t.trend) return "";
  if (t.trend === "rising") return "↑ 影响力上升";
  if (t.trend === "declining") return "↓ 影响力下降";
  return "→ 影响力稳定";
}

/** 爆发等级（Kleinberg 突发态阶数）：1 突起 / 2 升温 / 3 爆发。 */
export const BURST_LEVEL: Record<number, string> = { 1: "突起", 2: "升温", 3: "爆发" };

/** 社区色号 → CSS 变量（--viz-1…6 与画布社区色环同一组令牌）。 */
export const vizVar = (colorIndex: number): string => `var(--viz-${(colorIndex % 6) + 1})`;

/** 爆发强度条宽度（%）：相对最强的一条；极弱保底 6%，封顶 100%，最大值 ≤0（异常数据）按满宽。 */
export const burstWidth = (weight: number, maxWeight: number): number =>
  maxWeight <= 0 ? 100 : Math.min(100, Math.max(6, Math.round((weight / maxWeight) * 100)));
