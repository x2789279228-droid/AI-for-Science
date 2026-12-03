/* Meridian 图标集：inline SVG，stroke 1.5，零依赖。size 单位 px，默认 16。 */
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
    strokeWidth: 1.5,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    className,
    style,
    "aria-hidden": true,
  };
}

/** Meridian 品牌：外圆 + 中央子午经线 + 赤道横线 */
export function LogoMark({ size = 22, className, style }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" className={className} style={style} aria-hidden>
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.8" />
      <ellipse cx="12" cy="12" rx="4" ry="9" stroke="currentColor" strokeWidth="1.5" />
      <path d="M3 12h18" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  );
}

export const Plus = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M12 5v14M5 12h14" /></svg>
);

export const Library = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M4 19.5V5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2Zm0 0a2 2 0 0 0 2 2h13v-2" />
    <path d="M9 7h6" />
  </svg>
);

export const Chat = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M21 12a8 8 0 0 1-8 8H4l2.5-2.5A8 8 0 1 1 21 12Z" />
    <path d="M9 11h6M9 14h4" />
  </svg>
);

export const Reader = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z" />
    <path d="M14 3v5h5M9 13h6M9 17h6" />
  </svg>
);

export const Graph = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="6" cy="6" r="2.5" /><circle cx="18" cy="8" r="2.5" />
    <circle cx="12" cy="18" r="2.5" /><circle cx="5" cy="17" r="2" />
    <path d="M8.2 7.2 15.6 8M7 8.2l3.8 7.6M16.4 10l-3 5.7M7 16.5l2.6.7" />
  </svg>
);

export const Compass = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="12" cy="12" r="9" />
    <path d="m15.5 8.5-2 5-5 2 2-5Z" />
  </svg>
);

export const Pen = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M12 20h9" />
    <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
  </svg>
);

export const Judge = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M12 3 4.5 6v5c0 4.5 3 8.5 7.5 10 4.5-1.5 7.5-5.5 7.5-10V6Z" />
    <path d="m9 11.5 2 2 4-4" />
  </svg>
);

export const Eye = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" />
    <circle cx="12" cy="12" r="3" />
  </svg>
);

export const Search = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="11" cy="11" r="6.5" />
    <path d="m20 20-3.8-3.8" />
  </svg>
);

export const Upload = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M12 16V4m0 0 4 4m-4-4L8 8" />
    <path d="M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
  </svg>
);

export const ChevronRight = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="m9 6 6 6-6 6" /></svg>
);

export const Alert = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M12 3 2.5 20h19Z" />
    <path d="M12 10v4M12 17.2v.1" />
  </svg>
);

export const Spark = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1" />
    <circle cx="12" cy="12" r="3" />
  </svg>
);

export const PanelLeft = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <rect x="3" y="4" width="18" height="16" rx="2" />
    <path d="M9 4v16" />
  </svg>
);

export const Maximize = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M8 3H5a2 2 0 0 0-2 2v3M16 3h3a2 2 0 0 1 2 2v3M8 21H5a2 2 0 0 1-2-2v-3M16 21h3a2 2 0 0 0 2-2v-3" />
  </svg>
);

export const List = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01" />
  </svg>
);

export const Activity = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M3 12h4l2.5-7 4 14 2.5-7H21" />
  </svg>
);

export const Palette = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M12 21a9 9 0 1 1 9-9c0 2.2-1.8 3.5-3.5 3.5H15a2 2 0 0 0-1.5 3.3c.4.5.5 1.2.1 1.7-.4.3-.9.5-1.6.5Z" />
    <circle cx="7.8" cy="10.5" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="12" cy="7.6" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="16.2" cy="10.5" r="1.1" fill="currentColor" stroke="none" />
  </svg>
);

/* ---- v4 清言式设计系统补齐：对话页 / 侧栏 / 反馈层所需图标 ---- */

/** 发送（纸飞机，输入框右端） */
export const Send = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M21 3 10.5 13.5" />
    <path d="M21 3 14.2 21l-3.7-7.5L3 9.8Z" />
  </svg>
);

/** 停止生成（实心方块） */
export const Stop = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <rect x="7" y="7" width="10" height="10" rx="1.5" fill="currentColor" stroke="none" />
  </svg>
);

export const Copy = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <rect x="9" y="9" width="11" height="11" rx="2" />
    <path d="M5 15V6a2 2 0 0 1 2-2h9" />
  </svg>
);

export const Check = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
);

/** 重新生成（双向回转箭头） */
export const Refresh = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M20 11a8 8 0 0 0-14.6-4.4L4 8.5" />
    <path d="M4 4v4.5h4.5" />
    <path d="M4 13a8 8 0 0 0 14.6 4.4L20 15.5" />
    <path d="M20 20v-4.5h-4.5" />
  </svg>
);

export const ChevronDown = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="m6 9 6 6 6-6" /></svg>
);

/** 更多（横向三点） */
export const More = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="5.5" cy="12" r="1.4" fill="currentColor" stroke="none" />
    <circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none" />
    <circle cx="18.5" cy="12" r="1.4" fill="currentColor" stroke="none" />
  </svg>
);

export const Trash = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M4 7h16" />
    <path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" />
    <path d="m6 7 1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12" />
    <path d="M10 11v6M14 11v6" />
  </svg>
);

/** 重命名（铅笔；与 Pen 同形，语义别名） */
export const Pencil = Pen;
/** 文档（与 Reader 同形，语义别名） */
export const FileText = Reader;

export const Clock = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 7v5l3 2" />
  </svg>
);

export const X = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M6 6l12 12M18 6 6 18" /></svg>
);

export const ArrowDown = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M12 5v14M6 13l6 6 6-6" /></svg>
);

/** 版本族（叠层） */
export const Layers = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="m12 4 8.5 4.5L12 13 3.5 8.5Z" />
    <path d="m3.5 12.5 8.5 4.5 8.5-4.5" />
    <path d="m3.5 16.5 8.5 4.5 8.5-4.5" />
  </svg>
);

export const Info = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 11v5M12 8v.01" />
  </svg>
);

export const AlertCircle = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 8v5M12 16v.01" />
  </svg>
);

export const CheckCircle = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="12" cy="12" r="9" />
    <path d="m8.5 12.5 2.5 2.5 4.5-5" />
  </svg>
);

/* ---- 内页（阶段二）补齐 ---- */

export const Play = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M8 5.5v13l10-6.5Z" /></svg>
);

export const Pause = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M9 5v14M15 5v14" /></svg>
);

/** 重置 / 撤销（逆时针箭头） */
export const RotateCcw = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M3 12a9 9 0 1 0 3-6.7" />
    <path d="M3 4v5h5" />
  </svg>
);

export const Download = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M12 4v11M7 10l5 5 5-5M4 20h16" /></svg>
);

/** 筛选 / 参数滑杆 */
export const Sliders = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M4 7h9M19 7h1M4 12h3M11 12h9M4 17h9M19 17h1" />
    <circle cx="16" cy="7" r="2" />
    <circle cx="9" cy="12" r="2" />
    <circle cx="16" cy="17" r="2" />
  </svg>
);

export const ExternalLink = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M14 5h5v5M19 5l-8 8" />
    <path d="M10 6H7a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-3" />
  </svg>
);

/** 翻译（译） */
export const Languages = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M3 5h10M8 3v2M11 5c-1 5-4 8-7 10M5 8c1.5 3 4 5 7 6" />
    <path d="M13 21l4-9 4 9M14.5 17.5h5" />
  </svg>
);

export const ArrowRight = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M5 12h14M13 6l6 6-6 6" /></svg>
);

export const ArrowLeft = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M19 12H5M11 6l-6 6 6 6" /></svg>
);

export const ArrowUp = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M12 19V5M6 11l6-6 6 6" /></svg>
);

export const Minus = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M5 12h14" /></svg>
);

export const Code = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="m8 7-5 5 5 5M16 7l5 5-5 5" /></svg>
);

export const Table = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <rect x="4" y="5" width="16" height="14" rx="2" />
    <path d="M4 10h16M10 10v9" />
  </svg>
);

export const Globe = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <circle cx="12" cy="12" r="9" />
    <path d="M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18" />
  </svg>
);

export const Link = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1.2 1.2M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1.2-1.2" /></svg>
);

export const Filter = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="M4 5h16l-6 7v6l-4 2v-8Z" /></svg>
);

export const BookOpen = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M12 6c-2-1.5-4.5-2-8-2v14c3.5 0 6 .5 8 2 2-1.5 4.5-2 8-2V4c-3.5 0-6 .5-8 2Zm0 0v14" />
  </svg>
);

/** 双栏（双语对照） */
export const Columns = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <rect x="4" y="5" width="16" height="14" rx="2" />
    <path d="M12 5v14" />
  </svg>
);

/** 批注 */
export const Note = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M5 4h11l3 3v13H5Zm11 0v3h3M8 11h8M8 15h5" />
  </svg>
);

export const PanelRight = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" />
    <path d="M15 4.5v15" />
  </svg>
);

export const Star = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="m12 4 2.4 5 5.6.7-4.1 3.8 1.1 5.5L12 16.3 7 19l1.1-5.5L4 9.7 9.6 9Z" />
  </svg>
);

/** 双向箭头（对照 / 联动） */
export const ArrowLeftRight = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M4 8h14M14 4l4 4-4 4M20 16H6M10 12l-4 4 4 4" />
  </svg>
);

export const ChevronLeft = (p: IconProps) => (
  <svg {...svgProps(p)}><path d="m15 6-6 6 6 6" /></svg>
);

/** 图钉（订阅 / 追踪） */
export const Pin = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M12 17v5" />
    <path d="M9 10.8a2 2 0 0 1-1.1 1.8l-1.8.9A2 2 0 0 0 5 15.2V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.8a2 2 0 0 0-1.1-1.8l-1.8-.9a2 2 0 0 1-1.1-1.8V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1Z" />
  </svg>
);

export const ThumbsUp = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M7 10v11" />
    <path d="M15 5.9 14 10h5.8a2 2 0 0 1 1.9 2.6l-2.3 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.8a2 2 0 0 0 1.8-1.1L12 2a3.1 3.1 0 0 1 3 3.9Z" />
  </svg>
);

export const ThumbsDown = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M17 14V3" />
    <path d="M9 18.1 10 14H4.2a2 2 0 0 1-1.9-2.6l2.3-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.8a2 2 0 0 0-1.8 1.1L12 22a3.1 3.1 0 0 1-3-3.9Z" />
  </svg>
);

/** 代码仓（复现仓库） */
export const GitBranch = (p: IconProps) => (
  <svg {...svgProps(p)}>
    <path d="M6 3v12M18 9a9 9 0 0 1-9 9" />
    <circle cx="18" cy="6" r="3" />
    <circle cx="6" cy="18" r="3" />
  </svg>
);
