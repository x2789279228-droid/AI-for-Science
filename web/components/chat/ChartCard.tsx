"use client";

/**
 * 子午星图 P3：问答图表真渲染（chart_spec 声明式下发 → ECharts）。
 * - echarts 约 1MB：动态 import（同 copilot 模式），不进 /chat 首包
 * - 主题：社区色环/轴文字/分隔线取 CANVAS[theme]（design-tokens 使用规则 6），
 *   随皮肤换装（玄墨=墨彩系，classic=经典系）
 * - 兜底：echarts 加载/初始化失败 → 回落原 CSS 条（不阻塞回答）
 * - 语义保持：标题/轴标签/provenance 文案与原 CSS 条版本一致
 */
import { useEffect, useRef, useState } from "react";
import type { ChartSpec } from "@/lib/api";
import { canvasTheme } from "@/lib/theme-registry";
import { useShell } from "@/components/ShellContext";

/** 原声明式 CSS 条（echarts 不可用时的如实降级，样式不变）。 */
function LegacyBars({ spec }: { spec: ChartSpec }) {
  const max = Math.max(...spec.data.map((d) => Math.abs(d.value)), 0.0001);
  return (
    <>
      {spec.data.map((d, i) => (
        <div key={i} style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
          <span className="kv" style={{ width: 120, overflow: "hidden",
            textOverflow: "ellipsis", whiteSpace: "nowrap", textAlign: "right" }}>{d.label}</span>
          <div style={{ flex: 1, height: 14, background: "var(--surface-2)", borderRadius: 3 }}>
            <div style={{ width: `${Math.round((Math.abs(d.value) / max) * 100)}%`,
              height: "100%", background: "var(--accent)", borderRadius: 3 }} />
          </div>
          <span className="kv" style={{ minWidth: 48 }}>{d.value}</span>
        </div>
      ))}
    </>
  );
}

export default function ChartCard({ spec }: { spec: ChartSpec }) {
  const { theme } = useShell();
  const boxRef = useRef<HTMLDivElement | null>(null);
  const [mode, setMode] = useState<"loading" | "ok" | "fail">("loading");

  useEffect(() => {
    let dead = false;
    let chart: { dispose(): void; resize(): void } | null = null;
    let onResize: (() => void) | null = null;
    setMode("loading");
    (async () => {
      try {
        const box = boxRef.current;
        if (!box) return;
        const mod = await import("echarts");
        const echarts = mod.default ?? mod;
        if (dead || !boxRef.current) return;
        const pal = canvasTheme(theme);
        const labels = spec.data.map((d) => String(d.label));
        const values = spec.data.map((d) => d.value);
        const catAxis = {
          type: "category" as const,
          data: labels,
          axisLabel: { color: pal.text, fontSize: 11,
            rotate: labels.some((l) => l.length > 6) && labels.length > 5 ? 24 : 0,
            interval: 0, width: 90, overflow: "truncate" as const },
          axisLine: { lineStyle: { color: pal.axisLine } },
          axisTick: { show: false },
        };
        const valAxis = {
          type: "value" as const,
          name: spec.y_label || undefined,
          nameTextStyle: { color: pal.textSoft, fontSize: 11 },
          axisLabel: { color: pal.textSoft, fontSize: 11 },
          axisLine: { show: false },
          splitLine: { lineStyle: { color: pal.splitLine } },
        };
        const option = spec.type === "pie"
          ? {
              backgroundColor: "transparent",
              tooltip: { trigger: "item" },
              series: [{
                type: "pie", radius: ["34%", "66%"],
                data: spec.data.map((d) => ({ name: String(d.label), value: d.value })),
                color: pal.community,
                label: { color: pal.text, fontSize: 11 },
                labelLine: { lineStyle: { color: pal.axisLine } },
              }],
            }
          : {
              backgroundColor: "transparent",
              tooltip: { trigger: "axis" },
              grid: { left: 8, right: 14, top: 30, bottom: 8, containLabel: true },
              xAxis: spec.type === "line" ? catAxis : { ...catAxis },
              yAxis: valAxis,
              series: [{
                type: spec.type === "line" ? "line" : "bar",
                data: values,
                smooth: spec.type === "line",
                itemStyle: {
                  color: pal.community[spec.type === "line" ? 1 : 0],
                  borderRadius: spec.type === "bar" ? [3, 3, 0, 0] : 0,
                },
                lineStyle: { width: 2.4 },
                symbolSize: 7,
                barMaxWidth: 42,
              }],
            };
        const inst = echarts.init(box);
        inst.setOption(option);
        chart = inst;
        onResize = () => inst.resize();
        window.addEventListener("resize", onResize);
        setMode("ok");
      } catch {
        if (!dead) setMode("fail");
      }
    })();
    return () => {
      dead = true;
      if (onResize) window.removeEventListener("resize", onResize);
      try { chart?.dispose(); } catch { /* 忽略 */ }
    };
  }, [spec, theme]);

  const prov = spec.provenance;
  return (
    <div style={{ marginTop: "var(--space-3)", border: "1px dashed var(--line)",
      borderRadius: "var(--radius-md)", padding: "var(--space-3)" }}>
      <p className="kv" style={{ margin: "0 0 var(--space-2)" }}>
        <b>{spec.title || "数据图表"}</b>（{spec.type} · chart_spec 声明式下发）
      </p>
      {mode !== "ok" && <LegacyBars spec={spec} />}
      <div ref={boxRef} style={{ width: "100%", height: 260,
        display: mode === "ok" ? "block" : "none" }} />
      <p className="kv" style={{ margin: "var(--space-2) 0 0" }}>
        横轴「{spec.x_label}」 · 纵轴「{spec.y_label}」
        {prov && ` · 来源 p${prov.page ?? 1} 表${prov.table_id ?? ""}`
          + (prov.skipped_rows ? ` · 非数值行已剔除 ${prov.skipped_rows}` : "")}
      </p>
    </div>
  );
}
