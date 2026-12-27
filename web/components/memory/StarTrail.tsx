"use client";

/**
 * 记忆 · 星轨纪年（子午星图 P4）：横向时间线泳道。
 * - x = 事件时间（窗口内线性映射，确定性）；泳道 = kind（按事件数排序，最多 6 道）
 * - 点色 = kindColors（与事件流/因果图同一套语义色，随主题取两套）；假设类星点带警示描边
 * - 纯展示组件：事件明细仍以左列事件流为准（append-only 清单），本组件负责"一眼看节奏"
 */
import { useMemo } from "react";
import { MemoryEvent } from "@/lib/api";
import { useShell } from "@/components/ShellContext";
import { KIND_LABEL, kindColors } from "@/components/memory/MemoryGraph";

/** ts_iso（UTC ISO 串）→ 本地时间文字：与 chat/memory 事件流同口径（此前 slice UTC 串
 *  会比本地时间早时差）；lib/format 无日期助手且不属本组件写域，就地小工具。 */
const fmtTs = (tsIso: string): string => {
  const d = new Date(tsIso);
  return Number.isNaN(d.getTime()) ? tsIso : d.toLocaleString();
};

export default function StarTrail({ events }: { events: MemoryEvent[] }) {
  const { theme } = useShell();
  const colors = kindColors(theme);
  const view = useMemo(() => {
    if (events.length === 0) return null;
    // 非法 ts_iso（无法解析成时间）不进时间轴：否则 tmin/tmax 为 NaN → 圆点 cx 渲染成 NaN
    const valid = events
      .map((e) => ({ e, t: new Date(e.ts_iso).getTime() }))
      .filter((x) => Number.isFinite(x.t));
    const ts = valid.map((v) => v.t);
    const tmin = ts.length ? Math.min(...ts) : 0;
    const tmax = ts.length ? Math.max(...ts) : 0;
    const span = Math.max(1, tmax - tmin);
    const kinds = [...new Set(valid.map((v) => v.e.kind))]
      .sort((a, b) =>
        valid.filter((v) => v.e.kind === b).length - valid.filter((v) => v.e.kind === a).length)
      .slice(0, 6);
    const laneOf = (k: string) => Math.max(0, kinds.indexOf(k));
    const dots = valid.map(({ e, t }) => {
      const x = 60 + ((t - tmin) / span) * 920;   // viewBox 固定宽 1000，等比缩放保持圆形
      return {
        x, y: 18 + laneOf(e.kind) * 34,
        color: colors[e.kind] ?? "var(--line-strong)",
        kind: e.kind,
        hypo: e.kind === "hypothesis",
        title: `${KIND_LABEL[e.kind] ?? e.kind} · ${fmtTs(e.ts_iso)} · ${e.content.slice(0, 60)}`,
      };
    });
    return { lanes: kinds, dots };
  }, [events, colors]);

  if (!view) return null;
  const height = 18 + view.lanes.length * 34 + 24;
  return (
    <svg className="mm-trail" viewBox={`0 0 1000 ${height}`}
      role="img" aria-label={`星轨纪年：${events.length} 条记忆事件按时间排布`}>
      {/* 时间轴主轨 */}
      <line x1="40" y1={height - 12} x2="980" y2={height - 12}
        style={{ stroke: "var(--line-strong)" }} strokeWidth="1" />
      {view.lanes.map((k, i) => (
        <text key={k} className="mm-trail-lane" x="8" y={23 + i * 34}>
          {KIND_LABEL[k] ?? k}
        </text>
      ))}
      {view.dots.map((d, i) => (
        <g key={i}>
          <circle cx={d.x} cy={d.y} r={d.hypo ? 7 : 4.5}
            strokeWidth={d.hypo ? 2 : 0}
            style={{ fill: d.color, stroke: d.hypo ? "var(--warn-dot)" : "none" }}>
            <title>{d.title}</title>
          </circle>
        </g>
      ))}
    </svg>
  );
}
