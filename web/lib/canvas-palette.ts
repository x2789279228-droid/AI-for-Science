/**
 * 画布色板（v5 月面设计系统）：G6 / ECharts / Mermaid 共用，亮面 / 暗面各一套常量。
 * 画布里拿不到 CSS 变量的继承链，这里是令牌的唯一例外（docs/design-tokens.md 规则 7）：
 * 每个取值都对应 app/tokens.css 的一个令牌（透明色先压在该主题的面上），
 * 对应关系见 CANVAS_TOKENS，由 lib/__tests__/canvas-palette.test.ts 逐项守住同步。
 * 语义契约（与旧版一致）：community=社区色环，edgeStrong/Mid/Weak=边权三档，
 * cornerBadge/cornerStroke=基石徽章/描边，peripheralStroke=边缘特征，visualMap=渐进色，
 * text/textSoft/axisLine/splitLine=图例与轴文字/轴线/分隔线；surface/ink=节点底与其上的主文字。
 * fill2 / surface3 / noteBkg 供 Mermaid 的 base 主题取节点面与注释底。
 */
import type { Theme } from "@/lib/theme";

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
  /** 节点底 / 白底节点（浅色画布内的小图，如记忆因果图）与其上的主文字 */
  surface: string;
  surface3: string;
  fill2: string;
  noteBkg: string;
  ink: string;
  visualMap: string[];
  text: string;
  textSoft: string;
  axisLine: string;
  splitLine: string;
};

const LIGHT: CanvasTheme = {
  community: ["#1783ff", "#985ffb", "#16c456", "#ff9500", "#ffd230", "#8a8a8a"],
  visualMap: ["#e8f3ff", "#1783ff", "#ff9500", "#ff3849"],
  labelBg: "#ffffff", surface: "#ffffff", surface3: "#ffffff", nodeStroke: "#ffffff",
  fill2: "#f2f2f2", noteBkg: "#fff4e6",
  ink: "#1a1a1a", text: "#575757", textSoft: "#707070",
  edgeStrong: "#1a1a1a", edgeMid: "#8c8c8c", edgeWeak: "#dedede",
  axisLine: "#8c8c8c", splitLine: "#dedede",
  cornerBadge: "#ff9500", cornerStroke: "#ff3849", peripheralStroke: "#16c456",
};

const DARK: CanvasTheme = {
  community: ["#1a88ff", "#a16bff", "#16c456", "#ff9f0a", "#ffd230", "#9a9a9a"],
  visualMap: ["#132436", "#1a88ff", "#ff9f0a", "#ff4756"],
  labelBg: "#121212", surface: "#121212", surface3: "#292929", nodeStroke: "#121212",
  fill2: "#2a2a2a", noteBkg: "#2e2311",
  ink: "#d9d9d9", text: "#a5a5a5", textSoft: "#898989",
  edgeStrong: "#d9d9d9", edgeMid: "#7d7d7d", edgeWeak: "#2e2e2e",
  axisLine: "#7d7d7d", splitLine: "#2e2e2e",
  cornerBadge: "#ff9f0a", cornerStroke: "#ff4756", peripheralStroke: "#16c456",
};

/** 色板字段 → 令牌名（两套主题同一张表；数组字段按位对应）。 */
export const CANVAS_TOKENS: Record<keyof CanvasTheme, string | string[]> = {
  community: ["--viz-1", "--viz-2", "--viz-3", "--viz-4", "--viz-5", "--viz-6"],
  visualMap: ["--accent-soft", "--accent", "--warn-dot", "--danger-dot"],
  labelBg: "--surface", surface: "--surface", surface3: "--surface-3", nodeStroke: "--surface",
  fill2: "--fill-2", noteBkg: "--warn-soft",
  ink: "--ink", text: "--ink-2", textSoft: "--ink-3",
  edgeStrong: "--ink", edgeMid: "--line-strong", edgeWeak: "--line",
  axisLine: "--line-strong", splitLine: "--line",
  cornerBadge: "--warn-dot", cornerStroke: "--danger-dot", peripheralStroke: "--ok-dot",
};

/** Mermaid 用到的字体栈：与 tokens.css 的 --font 同值（画布内读不到变量）。 */
export const CANVAS_FONT =
  '-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, Roboto, "Noto Sans", Ubuntu, Cantarell, '
  + '"Fira Sans", "Droid Sans", "Helvetica Neue", Arial, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", '
  + '"微软雅黑", "Noto Sans SC", sans-serif';

/** 按主题取色板；取色方把 useShell().theme 传进来，并在主题变化时重建画布。 */
export function canvasTheme(theme?: Theme | null): CanvasTheme {
  return theme === "dark" ? DARK : LIGHT;
}

/** Mermaid 初始化配置：base 主题 + 月面色板（单色，随主题换面）。 */
export function mermaidConfig(theme: Theme): {
  startOnLoad: false;
  theme: "base";
  themeVariables: Record<string, string>;
} {
  const pal = canvasTheme(theme);
  return {
    startOnLoad: false,
    theme: "base",
    themeVariables: {
      background: pal.surface,
      fontFamily: CANVAS_FONT,
      fontSize: "14px",
      primaryColor: pal.fill2, primaryTextColor: pal.ink, primaryBorderColor: pal.edgeMid,
      secondaryColor: pal.fill2, secondaryTextColor: pal.ink,
      tertiaryColor: pal.surface3, tertiaryTextColor: pal.ink,
      lineColor: pal.text,
      noteBkgColor: pal.noteBkg, noteTextColor: pal.ink, noteBorderColor: pal.edgeMid,
      actorBkgColor: pal.fill2, actorTextColor: pal.ink, actorLineColor: pal.edgeMid,
      signalColor: pal.text, signalTextColor: pal.ink,
      labelBoxBkgColor: pal.fill2, labelBoxBorderColor: pal.edgeMid, labelTextColor: pal.ink,
      loopTextColor: pal.ink,
    },
  };
}
