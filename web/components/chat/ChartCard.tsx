"use client";

/**
 * v3：问答图表（chart_spec 声明式下发 → 纯 SVG 渲染）。
 * - 原 ECharts（约 1MB 动态包）随装饰层下线；bar/line/pie 三型用确定性 SVG 实现，
 *   单色 --accent + 灰阶，零依赖、零首包成本
 * - 语义保持：标题/轴标签/provenance 文案与原版本一致
 */
import type { ChartSpec } from "@/lib/api";

const W = 680, H = 240, PAD_L = 44, PAD_B = 34, PAD_T = 12, PAD_R = 8;

function fmt(v: number): string {
  if (Math.abs(v) >= 1000) return `${Math.round(v / 100) / 10}k`;
  return `${Math.round(v * 100) / 100}`;
}

/** bar / line：直角坐标系。 */
function Cartesian({ spec }: { spec: ChartSpec }) {
  const data = spec.data.slice(0, 12);           // 超 12 类降采样展示，provenance 说明全量
  const max = Math.max(...data.map((d) => d.value), 0.0001);
  const iw = W - PAD_L - PAD_R, ih = H - PAD_T - PAD_B;
  const step = iw / data.length;
  const y = (v: number) => PAD_T + ih * (1 - v / max);
  const ticks = [0, 0.5, 1].map((f) => ({ f, v: max * f }));
  const rot = data.some((d) => String(d.label).length > 6) && data.length > 5;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }} role="img"
      aria-label={spec.title || "数据图表"}>
      {ticks.map(({ f, v }, i) => (
        <g key={i}>
          <line x1={PAD_L} x2={W - PAD_R} y1={y(v)} y2={y(v)}
            stroke="var(--line)" strokeWidth={1} />
          <text x={PAD_L - 6} y={y(v) + 3} textAnchor="end" fontSize={10}
            fill="var(--ink-3)">{fmt(v)}</text>
          {f === 0 && <line x1={PAD_L} x2={W - PAD_R} y1={y(v)} y2={y(v)}
            stroke="var(--line-strong)" strokeWidth={1} />}
        </g>
      ))}
      {spec.type === "bar" && data.map((d, i) => {
        const bw = Math.min(step * 0.62, 42);
        const x = PAD_L + step * i + (step - bw) / 2;
        const top = y(d.value);
        return (
          <g key={i}>
            <rect x={x} y={top} width={bw} height={PAD_T + ih - top} rx={3}
              fill="var(--accent)" opacity={0.88} />
            <title>{`${d.label}：${d.value}`}</title>
          </g>
        );
      })}
      {spec.type === "line" && (
        <g>
          <polyline fill="none" stroke="var(--accent)" strokeWidth={2.4}
            points={data.map((d, i) =>
              `${PAD_L + step * i + step / 2},${y(d.value)}`).join(" ")} />
          {data.map((d, i) => (
            <g key={i}>
              <circle cx={PAD_L + step * i + step / 2} cy={y(d.value)} r={3.5}
                fill="var(--accent)" />
              <title>{`${d.label}：${d.value}`}</title>
            </g>
          ))}
        </g>
      )}
      {data.map((d, i) => (
        <text key={i}
          x={spec.type === "bar"
            ? PAD_L + step * i + step / 2
            : PAD_L + step * i + step / 2}
          y={H - PAD_B + 14}
          textAnchor={rot ? "end" : "middle"}
          fontSize={10} fill="var(--ink-3)"
          transform={rot
            ? `rotate(-24 ${PAD_L + step * i + step / 2} ${H - PAD_B + 14})`
            : undefined}>
          {String(d.label).slice(0, 10)}
        </text>
      ))}
    </svg>
  );
}

/** pie：环形图（stroke-dasharray 扇区，灰阶辅助色）。 */
function Donut({ spec }: { spec: ChartSpec }) {
  const data = spec.data.slice(0, 8);
  const total = Math.max(data.reduce((s, d) => s + Math.abs(d.value), 0), 0.0001);
  const R = 80, C = 2 * Math.PI * R;
  const shades = ["var(--accent)", "var(--ink-2)", "var(--ink-3)", "var(--line-strong)",
    "var(--line)", "color-mix(in srgb, var(--accent) 55%, var(--surface-2))",
    "color-mix(in srgb, var(--accent) 35%, var(--surface-2))",
    "color-mix(in srgb, var(--accent) 20%, var(--surface-2))"];
  let acc = 0;
  return (
    <svg viewBox="0 0 240 190" style={{ width: "100%", maxWidth: 340, height: "auto",
      display: "block", margin: "0 auto" }} role="img" aria-label={spec.title || "数据图表"}>
      {data.map((d, i) => {
        const frac = Math.abs(d.value) / total;
        const dash = `${frac * C} ${C - frac * C}`;
        const off = -acc * C;
        acc += frac;
        return (
          <g key={i}>
            <circle cx={120} cy={95} r={R} fill="none" stroke={shades[i % shades.length]}
              strokeWidth={34} strokeDasharray={dash} strokeDashoffset={off}
              transform="rotate(-90 120 95)" />
            <title>{`${d.label}：${d.value}（${Math.round(frac * 100)}%）`}</title>
          </g>
        );
      })}
      <text x={120} y={99} textAnchor="middle" fontSize={13} fontWeight={600}
        fill="var(--ink)">{fmt(total)}</text>
    </svg>
  );
}

export default function ChartCard({ spec }: { spec: ChartSpec }) {
  const prov = spec.provenance;
  return (
    <div style={{ marginTop: "var(--space-3)", border: "1px dashed var(--line)",
      borderRadius: "var(--radius-md)", padding: "var(--space-3)" }}>
      <p className="kv" style={{ margin: "0 0 var(--space-2)" }}>
        <b>{spec.title || "数据图表"}</b>（{spec.type} · chart_spec 声明式下发）
      </p>
      {spec.type === "pie" ? <Donut spec={spec} /> : <Cartesian spec={spec} />}
      <p className="kv" style={{ margin: "var(--space-2) 0 0" }}>
        横轴「{spec.x_label}」 · 纵轴「{spec.y_label}」
        {prov && ` · 来源 p${prov.page ?? 1} 表${prov.table_id ?? ""}`
          + (prov.skipped_rows ? ` · 非数值行已剔除 ${prov.skipped_rows}` : "")}
      </p>
    </div>
  );
}
