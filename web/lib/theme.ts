/**
 * 主题（月之亮面 / 月之暗面）：取值、持久化与圆形揭示。
 *
 * - `<html data-theme="light|dark">` 是唯一开关；app/tokens.css 的两个主题块随之切换。
 * - THEME_INIT 在首屏渲染前运行（见 app/layout.tsx）：有存储偏好用偏好，否则跟随系统，避免闪一下亮面。
 * - 切换时的圆形揭示用 View Transitions API；系统开「减少动态效果」或浏览器不支持时直接切换。
 * - 消费方一律经 ShellContext 的 useShell() 取 theme（画布类组件据此重建取色）。
 */

export type Theme = "light" | "dark";

/** localStorage 键（与 meridian:nav-collapsed 等同一命名段） */
export const THEME_KEY = "meridian:theme";

export const isTheme = (v: unknown): v is Theme => v === "light" || v === "dark";

/** 首屏前定主题的内联脚本：经典脚本，不依赖打包器，必须早于 <body> 执行。 */
export const THEME_INIT = `(function(){try{var r=document.documentElement,k="${THEME_KEY}",s=localStorage.getItem(k),t;` +
  `t=s==="light"||s==="dark"?s:(window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");` +
  `r.setAttribute("data-theme",t);}catch(e){}})();`;

export function readStoredTheme(): Theme | null {
  try {
    const v = typeof localStorage !== "undefined" ? localStorage.getItem(THEME_KEY) : null;
    return isTheme(v) ? v : null;
  } catch {
    return null; // 隐私模式 / 禁用存储
  }
}

export function systemTheme(): Theme {
  return typeof window !== "undefined" && !!window.matchMedia
    && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** 当前生效的主题：以 <html data-theme> 为准（THEME_INIT 已在首屏前写好）。 */
export function currentTheme(): Theme {
  if (typeof document === "undefined") return "light";
  const a = document.documentElement.getAttribute("data-theme");
  return isTheme(a) ? a : "light";
}

export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

// View Transitions API 的最小类型（TS 5.5 的 lib.dom 尚未收录）
interface ViewTransitionLike { ready: Promise<void> }
interface DocumentWithVT extends Document {
  startViewTransition?: (update: () => void) => ViewTransitionLike;
}
interface RevealOptions extends KeyframeAnimationOptions { pseudoElement?: string }

/**
 * 以 (x, y) 为圆心做一次圆形揭示来执行主题切换；没有坐标、浏览器不支持或系统要求减少动态效果时直接执行。
 * 页面在揭示期间（约 620ms）不响应指针，与样式稿一致。
 */
export function revealTheme(apply: () => void, x?: number, y?: number): void {
  const doc = document as DocumentWithVT;
  if (x == null || y == null || typeof doc.startViewTransition !== "function" || prefersReducedMotion()) {
    apply();
    return;
  }
  const r = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));
  const vt = doc.startViewTransition(apply);
  vt.ready.then(() => {
    document.documentElement.animate(
      { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] },
      { duration: 620, easing: "cubic-bezier(.4, 0, .2, 1)", pseudoElement: "::view-transition-new(root)" } satisfies RevealOptions,
    );
  }).catch(() => { /* 转场被跳过（例如切标签页）时主题已经切换，无需处理 */ });
}
