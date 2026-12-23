/** 健康分趋势的展示层纯函数（2026-12-22，健康中心口径修订）。
 *
 *  评分、环比、归因全部由后端算好随 /api/health-report 下发（history / change）；
 *  这里只做两件事：快照序列 → sparkline 取点；环比结果 → 一行文案。
 *  不含任何评分逻辑，避免前后端口径漂移。 */

/** sparkline 的输入：只取展示需要的字段（后端快照是它的超集）。 */
export interface SparkInput {
  date: string;
  total: number | null;
  insufficient?: boolean;
  greyed?: boolean;
}

export interface SparkPoint extends SparkInput {
  x: number;
  /** total 为空的快照没有纵坐标（画空心点）。 */
  y: number | null;
}

export interface SparkShape {
  points: SparkPoint[];
  /** 折线段（每段是 "x,y" 列表）；被无总分的快照断开，不跨缺口连线。 */
  segments: string[][];
  /** 纵轴实际量程——必须随图以文字披露，自动缩放的折线 otherwise 会夸大波动。 */
  lo: number;
  hi: number;
  width: number;
  height: number;
}

const MIN_SPAN = 0.1;   // 量程窄于 10 分时以中点撑开，避免一条线贴边
const MARGIN = 0.02;

/** 快照序列（按时间升序）→ sparkline 几何。x 按序等距（日快照可能有缺口，不做时间比例）。 */
export function sparkPoints(history: SparkInput[], width = 240, height = 44, pad = 4): SparkShape {
  const vals = history.filter((h) => h.total != null).map((h) => h.total as number);
  let lo = 0;
  let hi = 1;
  if (vals.length) {
    lo = Math.min(...vals);
    hi = Math.max(...vals);
    if (hi - lo < MIN_SPAN) {
      const mid = (lo + hi) / 2;
      lo = mid - MIN_SPAN / 2;
      hi = mid + MIN_SPAN / 2;
    }
    lo = Math.max(0, lo - MARGIN);
    hi = Math.min(1, hi + MARGIN);
  }
  const n = history.length;
  const innerW = width - pad * 2;
  const innerH = height - pad * 2;
  const xAt = (i: number) => (n <= 1 ? width / 2 : pad + (innerW * i) / (n - 1));
  const yAt = (v: number) => (hi > lo ? pad + innerH * (1 - (v - lo) / (hi - lo)) : height / 2);
  const points: SparkPoint[] = history.map((h, i) => ({
    ...h,
    x: Math.round(xAt(i) * 10) / 10,
    y: h.total == null ? null : Math.round(yAt(h.total) * 10) / 10,
  }));
  const segments: string[][] = [];
  let cur: string[] = [];
  for (const p of points) {
    if (p.y == null) {
      if (cur.length) segments.push(cur);
      cur = [];
      continue;
    }
    cur.push(`${p.x},${p.y}`);
  }
  if (cur.length) segments.push(cur);
  return { points, segments, lo, hi, width, height };
}

export interface ChangeInput {
  delta: number | null;
  regression: boolean;
  drivers?: { key: string; delta_value: number; impact: number }[];
  reason?: string;
  ref_date?: string;
}

/** 环比一行文案；没有可比基准时如实说明原因（后端给 reason），不显示 0。 */
export function changeLabel(change: ChangeInput | null | undefined,
                            titles: Readonly<Record<string, string>>): string | null {
  if (!change) return null;
  if (change.delta == null) return change.reason ?? "暂无环比";
  const sign = change.delta > 0 ? "+" : change.delta < 0 ? "−" : "±";
  let text = `较 ${change.ref_date ?? "7 天前"} ${sign}${(Math.abs(change.delta) * 100).toFixed(1)}`;
  const drivers = (change.drivers ?? []).filter((d) => Math.abs(d.impact) >= 0.005);
  if (drivers.length) {
    text += `（主要来自 ${drivers.map((d) => titles[d.key] ?? d.key).join("、")}）`;
  }
  return text;
}

/** 趋势图旁的一行说明：样本天数 + 量程（自动缩放必须披露）+ 环比。 */
export function trendNote(shape: SparkShape, change: ChangeInput | null | undefined,
                          titles: Readonly<Record<string, string>>): string {
  const scored = shape.points.filter((p) => p.total != null).length;
  if (!shape.points.length) return "暂无历史快照（生成报告时按日累积，满 7 天后可比）";
  if (!scored) return `近 ${shape.points.length} 天快照均无总分（样本不足或置灰）`;
  let text = `近 ${scored} 天有总分 · 纵轴 ${(shape.lo * 100).toFixed(0)}–${(shape.hi * 100).toFixed(0)}`;
  const label = changeLabel(change, titles);
  if (label) text += ` · ${label}`;
  return text;
}
