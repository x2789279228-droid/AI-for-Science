/**
 * 品牌资产（方向 C「月面」）：
 * - Seal 圆角方印 + 衬线斜体 M。印面 = 墨、字 = 纸，只用 --ink / --surface 两个令牌，随 <html data-theme> 自动反转。
 * - Wordmark 字标：Newsreader Italic 500 的「无点 ı + 定位圆点」（方向 B 的字面），可读名称恒为 Meridian。
 * - HeroMoon 首页月面：亮面是淡墨圆面 + 环形山 + 左下一道晨昏线；暗面换成淡白受光面 + 深色环形山 + 右上一道受光的边。
 * M 字形已转为路径（1000 × 629.6 的字框，按 32 格居中缩放），圆角随尺寸取：小印更方，大印更圆。
 */
import { useId } from "react";

const M_PATH =
  "M320.4 53.0 128.2 582.4 193.4 607.0 188.1 624.5H0.0L5.4 607.0L82.3 581.9L279.2 47.5L214.8 17.2L219.9 0.0H417.8L464.5 535.8"
  + "L428.9 545.5L805.0 0.0H847.5L844.5 15.3L418.7 629.6H356.2L303.8 62.1ZM812.6 0.0H1000.0L994.9 17.2L919.1 41.6L796.0 585.2"
  + "L857.0 607.3L851.8 624.5H599.9L605.1 607.3L678.6 583.5Z";

export function Seal({ size = 26, className }: { size?: number; className?: string }) {
  const rx = size <= 18 ? 5 : size <= 22 ? 6 : size <= 28 ? 7.5 : 8.5;
  const k = 0.0205;
  const x = (32 - 1000 * k) / 2 - 0.4;
  const y = (32 - 629.6 * k) / 2 + 0.5;
  return (
    <svg className={className ? `seal ${className}` : "seal"} width={size} height={size} viewBox="0 0 32 32"
      aria-hidden="true" focusable="false">
      <rect width="32" height="32" rx={rx} style={{ fill: "var(--ink)" }} />
      <path d={M_PATH} transform={`translate(${x.toFixed(2)} ${y.toFixed(2)}) scale(${k})`} style={{ fill: "var(--surface)" }} />
    </svg>
  );
}

/** 字标。视觉字面是 Merıd·an（点用元素画），读屏与 DOM 文本里是 Meridian。
 *  decorative：只管画、不报读——用在外层已有可读名称「Meridian」的容器（首页 h1）里，
 *  否则标题会被念成「Meridian Meridian」。 */
export function Wordmark({ className, decorative = false }: {
  className?: string; decorative?: boolean;
}) {
  const a11y = decorative ? { "aria-hidden": true } : { role: "img", "aria-label": "Meridian" };
  return (
    <span className={className ? `wm ${className}` : "wm"} {...a11y}>
      <span className="wm-serif" aria-hidden="true">
        Mer<span className="wm-dot" />ıd<span className="wm-dot" />an
      </span>
    </span>
  );
}

export function HeroMoon() {
  const id = `moon-limb-${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  const craters: [number, number, number][] = [
    [118, 96, 34], [176, 84, 24], [214, 118, 30], [196, 166, 22],
    [136, 186, 16], [92, 150, 14], [232, 196, 12], [158, 236, 10],
    [84, 110, 6], [204, 232, 6], [240, 150, 6], [120, 238, 5],
  ];
  return (
    <svg className="hmoon" viewBox="0 0 320 320" width="320" height="320" aria-hidden="true" focusable="false">
      <defs>
        <linearGradient id={id} x1="0" y1="1" x2="1" y2="0">
          <stop offset="0" stopColor="var(--moon-limb)" />
          <stop offset="1" stopColor="var(--moon-limb)" stopOpacity="0" />
        </linearGradient>
      </defs>
      <circle cx="160" cy="160" r="140" style={{ fill: "var(--moon-base)" }} />
      <g style={{ fill: "var(--moon-crater)" }}>
        {craters.map(([cx, cy, r]) => <circle key={`${cx}-${cy}`} cx={cx} cy={cy} r={r} />)}
      </g>
      <circle cx="160" cy="160" r="128" fill="none" stroke={`url(#${id})`} strokeWidth="24" />
    </svg>
  );
}
