/**
 * v4 画布色板：G6 / ECharts / Mermaid 共用的单一常量色板（与 tokens.css v3.0 对齐）。
 * 取代原 lib/theme-registry.ts 的 CANVAS[theme]（四皮肤体系已随装饰层下线）。
 * 语义契约（与旧版一致）：community=社区色环，edgeStrong/Mid/Weak=边权三档，
 * cornerBadge/cornerStroke=基石徽章/描边，visualMap=渐进色，
 * text/textSoft/axisLine/splitLine=图例与轴文字/轴线/分隔线；surface/ink=白底节点与其上的主文字。
 * 取值：文字/轴线与界面同源（--ink-2 / --ink-3 / --gray-500 / --gray-300）；
 * 强边与首个社区色用品牌蓝 #2456e6；基石=危险红描边 + 琥珀徽章；边缘特征=成功绿。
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
  /** 白底节点 / 白底上的主文字（浅色画布内的小图，如记忆因果图）。 */
  surface: string;
  ink: string;
  visualMap: string[];
  text: string;
  textSoft: string;
  axisLine: string;
  splitLine: string;
};

export const CANVAS: CanvasTheme = {
  community: ["#2456e6", "#12b76a", "#f79009", "#7a5af8", "#06aed4", "#c026d3", "#ef6820", "#0e9384"],
  labelBg: "rgba(26, 32, 41, 0.86)",
  edgeStrong: "#2456e6", edgeMid: "#b0b7c0", edgeWeak: "#e5e5e5",
  cornerBadge: "#f58323", cornerStroke: "#d92d20", peripheralStroke: "#3ac45a",
  nodeStroke: "#ffffff",
  surface: "#ffffff", ink: "#1a2029",
  visualMap: ["#9ab5fc", "#2456e6", "#f79009", "#d92d20"],
  text: "#4f5866", textSoft: "#656f7e",
  axisLine: "#d3d7dd", splitLine: "#eeeeee",
};

/** 兼容旧签名 canvasTheme(theme)——皮肤参数已无意义，忽略。 */
export const canvasTheme = (_theme?: string): CanvasTheme => CANVAS;

/** Mermaid 主题映射（v3 固定 default，浅色单主题）。 */
export const themeMermaid = { classic: "default" } as const;
