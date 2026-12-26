/** PDF 连续滚动纯函数（P2-2）：
 *  - pageWindow：当前页 ±radius 的渲染窗口（只渲染邻近页，其余页用占位撑高度）；
 *  - midlinePage：给定各页相对视口的 top/bottom，判定跨过容器中线的页（无页命中中线时取
 *    中心距离最近的页）。组件 PdfScroller 与单测共用，保持无 DOM 依赖。 */

export function pageWindow(page: number, total: number, radius = 1): number[] {
  const t = Math.max(1, Math.floor(total));
  const p = Math.min(t, Math.max(1, Math.floor(page)));
  const lo = Math.max(1, p - Math.max(0, radius));
  const hi = Math.min(t, p + Math.max(0, radius));
  const out: number[] = [];
  for (let i = lo; i <= hi; i += 1) out.push(i);
  return out;
}

export interface PageRect {
  page: number;
  top: number;
  bottom: number;
}

export function midlinePage(rects: PageRect[], mid: number): number | null {
  if (!rects.length) return null;
  let best: number | null = null;
  let bestDist = Number.POSITIVE_INFINITY;
  for (const r of rects) {
    const height = Math.max(0, r.bottom - r.top);
    if (height <= 0) continue;
    if (mid >= r.top && mid <= r.bottom) return r.page;   // 中线落在页内
    const dist = Math.abs((r.top + r.bottom) / 2 - mid);
    if (dist < bestDist) {
      bestDist = dist;
      best = r.page;
    }
  }
  return best;
}

/** 目标页在容器内的滚动 top（页顶留 8px 余量）；bbox（归一化，[x0,y0,x1,y1]）给出时
 *  把 bbox 顶部大致滚到视口中部。纯函数便于单测，DOM 调用方提供 offsetTop/height。 */
export function pageScrollTop(
  pageTop: number, pageHeight: number, viewportHeight: number,
  bbox?: number[] | null,
): number {
  const base = Math.max(0, pageTop - 8);
  if (Array.isArray(bbox) && bbox.length === 4 && Number.isFinite(bbox[1]) && pageHeight > 0) {
    const y = pageTop + Math.max(0, Math.min(1, bbox[1])) * pageHeight;
    return Math.max(0, Math.round(y - viewportHeight / 2));
  }
  return Math.round(base);
}
