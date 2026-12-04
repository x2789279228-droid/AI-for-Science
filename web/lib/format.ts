/** 共享格式化助手（R15 自 app/health/page.tsx 逐字迁出）：
 *  百分数 / 分数文字色 / 分数分段条色 / 单卡大数色。健康中心当前唯一消费方，
 *  抽出以便其余页面复用同一阈值口径（不再各页内联）。 */
import type { HealthScore } from "@/lib/api";

/** 百分数展示：null/undefined → 「暂无数据」（不假装 0%）。 */
export function pct(v: number | null | undefined, digits = 1): string {
  return v == null ? "暂无数据" : `${(v * 100).toFixed(digits)}%`;
}

/** 分数文字色（不用蓝）：≥0.9 达标绿 / ≥0.75 中性墨 / ≥0.6 琥珀 / 更低红。 */
export function scoreValClass(v: number): string {
  return v >= 0.9 ? "hl-text-ok" : v >= 0.75 ? "hl-text-ink"
    : v >= 0.6 ? "hl-text-warn" : "hl-text-danger";
}

/** 总分分段条色（白名单 ok/accent/warn/danger/line）：阈值与原逻辑一致。 */
export function scoreSegClass(s?: HealthScore): string {
  if (!s) return "hl-bg-line";
  return s.value >= 0.9 ? "hl-bg-ok" : s.value >= 0.75 ? "hl-bg-accent"
    : s.value >= 0.6 ? "hl-bg-warn" : "hl-bg-danger";
}

/** 单卡大数色：缺失维度弱化为三级墨灰。 */
export function valClass(v: number | null): string {
  return v == null ? "hl-text-muted" : scoreValClass(v);
}
