/** 阅读顺序三级还原（R12 自 reader 页 useMemo 逐字迁出，模块三 E）：
 *  off 时按 demo 素材 → 解析记录（真实置换）→ x0 启发（模拟）还原原始阅读序，
 *  并给每块标注 rawIdx/orderMode 供「模拟序/原始序」如实展示。纯函数。 */
import type { Block, DemoRawOrder, DisplayBlock } from "./docir-types";

export type OrderOffMode = "demo" | "recorded" | "simulated" | null;

/** E：text/compare 视图常驻开关；off 时三级还原——demo 素材 → 解析记录（真实）→ x0 模拟。 */
export function computeOrderOffMode(
  orderOn: boolean, showOrderToggle: boolean,
  rawOrder: DemoRawOrder | undefined, rawOrders: Record<string, number[]> | undefined,
  page: number,
): OrderOffMode {
  if (orderOn || !showOrderToggle) return null;
  if (rawOrder && page === rawOrder.page && rawOrder.x0_order?.length) return "demo";
  if (rawOrders?.[String(page - 1)]?.length) return "recorded";
  return "simulated";
}

/** 按还原模式重排展示块（无模式时原样返回）。 */
export function computeDisplayBlocks(
  bs: Block[], orderOffMode: OrderOffMode,
  rawOrder: DemoRawOrder | undefined, rawOrders: Record<string, number[]> | undefined,
  page: number,
): DisplayBlock[] {
  if (!orderOffMode) return bs;
  if (orderOffMode === "demo" && rawOrder?.x0_order?.length) {
    const xs = rawOrder.x0_order;
    const idx = (x: number) => {
      const f = xs.findIndex((v) => Math.abs(v - x) < 0.01);
      return f >= 0 ? f : xs.length;
    };
    return [...bs].sort((a, b) => idx(a.bbox?.[0] ?? 0) - idx(b.bbox?.[0] ?? 0))
      .map((b) => ({ ...b, rawIdx: idx(b.bbox?.[0] ?? 0), orderMode: "demo" as const }));
  }
  if (orderOffMode === "recorded") {
    // 真实置换：perm[k] = 原始序第 k 块在重排后数组中的索引 → 按原始序还原展示
    const perm = rawOrders?.[String(page - 1)] ?? [];
    return perm
      .filter((i) => Number.isInteger(i) && i >= 0 && i < bs.length)
      .map((i, k) => ({ ...bs[i], rawIdx: k, orderMode: "recorded" as const }));
  }
  // 模拟：x0 升序启发（左栏先于右栏的近似），黄色「模拟序」如实标注
  const xs = [...new Set(bs.map((b) => b.bbox?.[0] ?? 0))].sort((a, b) => a - b);
  const idx = (x: number) => {
    const f = xs.findIndex((v) => Math.abs(v - x) < 0.01);
    return f >= 0 ? f : xs.length;
  };
  return [...bs].sort((a, b) => idx(a.bbox?.[0] ?? 0) - idx(b.bbox?.[0] ?? 0))
    .map((b) => ({ ...b, rawIdx: idx(b.bbox?.[0] ?? 0), orderMode: "simulated" as const }));
}
