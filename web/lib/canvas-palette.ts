/**
 * v3 画布色板：G6 / ECharts / Mermaid 共用的单一常量色板（原 classic 皮肤值）。
 * 取代原 lib/theme-registry.ts 的 CANVAS[theme]（四皮肤体系已随装饰层下线）。
 * 语义契约（与旧版一致）：community=社区色环，edgeStrong/Mid/Weak=边权三档，
 * cornerBadge/cornerStroke=基石徽章/描边，visualMap=3D 散点渐进色，
 * text/textSoft/axisLine/splitLine=图例与轴文字/轴线/分隔线。
 */
export type CanvasTheme = {
  community: string[];
  labelBg: string;
  edgeStrong: string;
  edgeMid: string;
  edgeWeak: string;
  cornerBadge: string;
  cornerStroke: string;
  peripheralStroke: string;
  nodeStroke: string;
  visualMap: string[];
  text: string;
  textSoft: string;
  axisLine: string;
  splitLine: string;
};

export const CANVAS: CanvasTheme = {
  community: ["#5B8FF9", "#61DDAA", "#F6BD16", "#7262fd", "#78D3F8", "#9661BC", "#F6903D", "#008685"],
  labelBg: "rgba(23, 22, 26, 0.78)",
  edgeStrong: "#2563eb", edgeMid: "#94a3b8", edgeWeak: "#d4d4d8",
  cornerBadge: "#ff5f3c", cornerStroke: "#cc0000", peripheralStroke: "#00aa77",
  nodeStroke: "#ffffff",
  visualMap: ["#5B8FF9", "#61DDAA", "#F6BD16", "#E5484D"],
  text: "#344054", textSoft: "#667085",
  axisLine: "#d0d5dd", splitLine: "#e4e7ec",
};

/** 兼容旧签名 canvasTheme(theme)——皮肤参数已无意义，忽略。 */
export const canvasTheme = (_theme?: string): CanvasTheme => CANVAS;

/** Mermaid 主题映射（v3 固定 default，浅色单主题）。 */
export const themeMermaid = { classic: "default" } as const;
