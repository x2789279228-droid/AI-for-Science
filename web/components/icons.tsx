/* Meridian 图标集：inline SVG，零依赖。24 网格 / 圆头圆角；描边 1.8（≤16px 时 2）。size 单位 px，默认 16。
 * 取自方向 B / C 的图标族（55 枚，见 原型/_meridian-v5-src/gen/icons.mjs）；族里没有的沿用 v4 路径并统一描边。 */
import type { CSSProperties } from "react";

interface IconProps {
  size?: number;
  className?: string;
  style?: CSSProperties;
}

function svgProps({ size = 16, className, style }: IconProps) {
  return {
    width: size,
    height: size,
    viewBox: "0 0 24 24",
    fill: "none" as const,
    stroke: "currentColor",
    strokeWidth: size <= 16 ? 2 : 1.8,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    className,
    style,
    "aria-hidden": true,
  };
}


/** 图标族 activity */
export const Activity = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M3.5 12h4l2.5-6 4 12 2.5-6h4" />
    </svg>
);

/** 图标族 alert */
export const Alert = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M12 4.6 20.6 19.2a.7.7 0 0 1-.6 1.1H4a.7.7 0 0 1-.6-1.1z" />
      <path d="M12 10v4.5" />
      <circle cx="12" cy="17.2" r="0.95" fill="currentColor" stroke="none" />
    </svg>
);

/** 图标族 alert */
export const AlertCircle = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M12 4.6 20.6 19.2a.7.7 0 0 1-.6 1.1H4a.7.7 0 0 1-.6-1.1z" />
      <path d="M12 10v4.5" />
      <circle cx="12" cy="17.2" r="0.95" fill="currentColor" stroke="none" />
    </svg>
);

/** 图标族 chevron-down */
export const ArrowDown = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M6.5 9.5 12 15l5.5-5.5" />
    </svg>
);

/** 图标族 chevron-left */
export const ArrowLeft = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M14.5 6.5 9 12l5.5 5.5" />
    </svg>
);

/** 图标族 arrow-right */
export const ArrowRight = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M4.5 12h15" />
      <path d="M13.5 6l6 6-6 6" />
    </svg>
);

/** 图标族 chat */
export const Chat = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M5 4.5h14A2.5 2.5 0 0 1 21.5 7v8a2.5 2.5 0 0 1-2.5 2.5h-8.2l-4.2 3.1a.6.6 0 0 1-.96-.48v-2.62H5A2.5 2.5 0 0 1 2.5 15V7A2.5 2.5 0 0 1 5 4.5z" />
    </svg>
);

/** 图标族 check */
export const Check = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M5 12.5 10 17.5 19 7" />
    </svg>
);

/** v4 路径（图标族内无对应） */
export const CheckCircle = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <circle cx="12" cy="12" r="9" /> <path d="m8.5 12.5 2.5 2.5 4.5-5" />
    </svg>
);

/** 图标族 chevron-down */
export const ChevronDown = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M6.5 9.5 12 15l5.5-5.5" />
    </svg>
);

/** 图标族 chevron-right */
export const ChevronRight = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M9.5 6.5 15 12l-5.5 5.5" />
    </svg>
);

/** 图标族 clock */
export const Clock = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </svg>
);

/** 图标族 columns */
export const Columns = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M6 5h12a2.5 2.5 0 0 1 2.5 2.5v9a2.5 2.5 0 0 1 -2.5 2.5h-12a2.5 2.5 0 0 1 -2.5 -2.5v-9a2.5 2.5 0 0 1 2.5 -2.5z" />
      <path d="M12 5v14" />
    </svg>
);

/** 图标族 compass */
export const Compass = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M15.7 8.3l-2 5.3-5.4 2.1 2-5.3z" />
    </svg>
);

/** 图标族 copy */
export const Copy = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M10.5 9h8a1.5 1.5 0 0 1 1.5 1.5v8a1.5 1.5 0 0 1 -1.5 1.5h-8a1.5 1.5 0 0 1 -1.5 -1.5v-8a1.5 1.5 0 0 1 1.5 -1.5z" />
      <path d="M6 15h-.5A1.5 1.5 0 0 1 4 13.5v-8A1.5 1.5 0 0 1 5.5 4h8A1.5 1.5 0 0 1 15 5.5V6" />
    </svg>
);

/** v4 路径（图标族内无对应） */
export const Eye = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" /> <circle cx="12" cy="12" r="3" />
    </svg>
);

/** 图标族 file */
export const FileText = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M7.5 3.5h6.3l5.2 5.2v10.8a1.5 1.5 0 0 1-1.5 1.5H7.5A1.5 1.5 0 0 1 6 19.5V5a1.5 1.5 0 0 1 1.5-1.5z" />
      <path d="M13.5 3.8v5h5" />
      <path d="M9 13h6" />
      <path d="M9 16.5h4" />
    </svg>
);

/** 代码仓（复现仓库） */
export const GitBranch = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M6 3v12M18 9a9 9 0 0 1-9 9" /> <circle cx="18" cy="6" r="3" /> <circle cx="6" cy="18" r="3" />
    </svg>
);

/** 图标族 graph */
export const Graph = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M7.7 15.5 14.6 9.3" />
      <path d="M8.4 17.2l7 .3" />
      <circle cx="16.6" cy="7.6" r="2.6" />
      <circle cx="6" cy="17.2" r="2.4" />
      <circle cx="17.8" cy="17.7" r="2.4" />
      <circle cx="16.6" cy="7.6" r="1.1" fill="currentColor" stroke="none" />
    </svg>
);

/** 图标族 info */
export const Info = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 11v5.5" />
      <circle cx="12" cy="8" r="0.95" fill="currentColor" stroke="none" />
    </svg>
);

/** 图标族 shield */
export const Judge = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M12 3.5 19.5 6.3v5.4c0 4.3-2.9 7.5-7.5 8.8-4.6-1.3-7.5-4.5-7.5-8.8V6.3z" />
      <path d="M9 12l2.2 2.2L15.5 10" />
    </svg>
);

/** 图标族 globe */
export const Languages = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M3.5 12h17" />
      <path d="M12 3.5c2.4 2.3 3.7 5.2 3.7 8.5s-1.3 6.2-3.7 8.5c-2.4-2.3-3.7-5.2-3.7-8.5s1.3-6.2 3.7-8.5z" />
    </svg>
);

/** 图标族 layers */
export const Layers = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M12 4 20.5 8.5 12 13 3.5 8.5z" />
      <path d="M4.3 12.4 12 16.5l7.7-4.1" />
      <path d="M4.3 16.4 12 20.5l7.7-4.1" />
    </svg>
);

/** 图标族 library */
export const Library = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M4 4v16" />
      <path d="M8 8.5V20" />
      <path d="M12 6v14" />
      <path d="M16.7 6.4 19.3 19.6" />
    </svg>
);

/** 图标族 bars */
export const List = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M4.5 7h15" />
      <path d="M4.5 12h15" />
      <path d="M4.5 17h15" />
    </svg>
);

/** 图标族 maximize */
export const Maximize = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M9.5 4.5H6A1.5 1.5 0 0 0 4.5 6v3.5" />
      <path d="M14.5 4.5H18A1.5 1.5 0 0 1 19.5 6v3.5" />
      <path d="M9.5 19.5H6A1.5 1.5 0 0 1 4.5 18v-3.5" />
      <path d="M14.5 19.5H18a1.5 1.5 0 0 0 1.5-1.5v-3.5" />
    </svg>
);

/** 图标族 more */
export const More = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <circle cx="5.5" cy="12" r="1.4" fill="currentColor" stroke="none" />
      <circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none" />
      <circle cx="18.5" cy="12" r="1.4" fill="currentColor" stroke="none" />
    </svg>
);

/** 图标族 panel */
export const PanelLeft = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M6 5h12a2.5 2.5 0 0 1 2.5 2.5v9a2.5 2.5 0 0 1 -2.5 2.5h-12a2.5 2.5 0 0 1 -2.5 -2.5v-9a2.5 2.5 0 0 1 2.5 -2.5z" />
      <path d="M14.5 5v14" />
    </svg>
);

/** 图标族 columns */
export const PanelRight = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M6 5h12a2.5 2.5 0 0 1 2.5 2.5v9a2.5 2.5 0 0 1 -2.5 2.5h-12a2.5 2.5 0 0 1 -2.5 -2.5v-9a2.5 2.5 0 0 1 2.5 -2.5z" />
      <path d="M12 5v14" />
    </svg>
);

/** v4 路径（图标族内无对应） */
export const Pause = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M9 5v14M15 5v14" />
    </svg>
);

/** 图标族 edit */
export const Pen = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M4.5 19.5h15" />
      <path d="M14.8 5.2l4 4L9.4 18.6l-5 .9.9-5z" />
    </svg>
);

/** 图标族 pin */
export const Pin = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M9 4.5h6l-.7 5.6 2.7 2.4v1H7v-1l2.7-2.4z" />
      <path d="M12 13.5V20" />
    </svg>
);

/** v4 路径（图标族内无对应） */
export const Play = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M8 5.5v13l10-6.5Z" />
    </svg>
);

/** 图标族 plus */
export const Plus = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M12 5v14" />
      <path d="M5 12h14" />
    </svg>
);

/** 图标族 book */
export const Reader = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M12 6.8C10.4 5.4 8.3 4.8 5.6 4.8H4.5v12.7h1.6c2.5 0 4.5.6 5.9 2 1.4-1.4 3.4-2 5.9-2h1.6V4.8h-1.1c-2.7 0-4.8.6-6.4 2z" />
      <path d="M12 6.8v12.7" />
    </svg>
);

/** 图标族 refresh */
export const Refresh = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3" />
      <path d="M19.5 4.8v4h-4" />
    </svg>
);

/** 重置 / 撤销（逆时针箭头） */
export const RotateCcw = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M3 12a9 9 0 1 0 3-6.7" /> <path d="M3 4v5h5" />
    </svg>
);

/** 图标族 search */
export const Search = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <circle cx="11" cy="11" r="6.5" />
      <path d="M15.7 15.7 20 20" />
    </svg>
);

/** 图标族 arrow-up */
export const Send = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M12 19V5" />
      <path d="M6 11l6-6 6 6" />
    </svg>
);

/** 图标族 trace */
export const Spark = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <circle cx="6" cy="6.5" r="2.2" />
      <circle cx="18" cy="17.5" r="2.2" />
      <path d="M8.2 6.5h4.3a3 3 0 0 1 3 3v5.8" />
      <circle cx="12.5" cy="6.5" r="1.2" fill="currentColor" stroke="none" />
    </svg>
);

/** 图标族 stop */
export const Stop = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M9.5 7.5h5a2 2 0 0 1 2 2v5a2 2 0 0 1 -2 2h-5a2 2 0 0 1 -2 -2v-5a2 2 0 0 1 2 -2z" />
    </svg>
);

/** 图标族 thumbs-down */
export const ThumbsDown = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <g transform="rotate(180 12 12)">
      <path d="M7 10.5V20" />
      <path d="M7 11.2l3.5-6.6a1.5 1.5 0 0 1 2.8.7l-.6 3.5h4.7a1.7 1.7 0 0 1 1.7 2l-1.1 6.1a1.7 1.7 0 0 1-1.7 1.4H7z" />
      </g>
    </svg>
);

/** 图标族 thumbs-up */
export const ThumbsUp = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M7 10.5V20" />
      <path d="M7 11.2l3.5-6.6a1.5 1.5 0 0 1 2.8.7l-.6 3.5h4.7a1.7 1.7 0 0 1 1.7 2l-1.1 6.1a1.7 1.7 0 0 1-1.7 1.4H7z" />
    </svg>
);

/** 图标族 trash */
export const Trash = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M4.5 7h15" />
      <path d="M9.5 7V5.2A1.2 1.2 0 0 1 10.7 4h2.6a1.2 1.2 0 0 1 1.2 1.2V7" />
      <path d="M6.5 7l.8 12.1a1 1 0 0 0 1 .9h7.4a1 1 0 0 0 1-.9L17.5 7" />
      <path d="M10 11v5" />
      <path d="M14 11v5" />
    </svg>
);

/** 图标族 upload */
export const Upload = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M12 15.5V4.5" />
      <path d="M7 9.5l5-5 5 5" />
      <path d="M4.5 15.5v3A1.5 1.5 0 0 0 6 20h12a1.5 1.5 0 0 0 1.5-1.5v-3" />
    </svg>
);

/** 图标族 x */
export const X = (p: IconProps) => (
  <svg {...svgProps(p)}>
      <path d="M6.5 6.5l11 11" />
      <path d="M17.5 6.5l-11 11" />
    </svg>
);

export const Pencil = Pen;
