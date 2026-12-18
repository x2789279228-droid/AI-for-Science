"use client";

/**
 * 全局壳状态(AppShell 提供,页面消费):
 * - immersive 沉浸模式:隐藏侧边栏(大屏畅想),Esc 退出,右下浮动退出胶囊由 AppShell 渲染
 * - collapsed 侧边栏折叠(localStorage 持久化)
 * - docMode 双模式:"scholar"(专业模式,学术文献)|"general"(普通模式,任意 PDF 文档),
 *   localStorage 持久化;决定导航项、文献列表/选文数据源与上传归属(见 AppShell)
 * - theme 月之亮面 / 月之暗面:v5 起回到双主题,经 <html data-theme> 切换(取值与圆形揭示见 lib/theme.ts)
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { flushSync } from "react-dom";
import { THEME_KEY, currentTheme, readStoredTheme, revealTheme } from "@/lib/theme";
import type { Theme } from "@/lib/theme";

/** 双模式：scholar ↔ 后端 doc_type=paper；general ↔ doc_type=general */
export type DocMode = "scholar" | "general";

export const isDocMode = (v: string | null | undefined): v is DocMode =>
  v === "scholar" || v === "general";

interface ShellCtx {
  immersive: boolean;
  setImmersive: (v: boolean) => void;
  collapsed: boolean;
  toggleCollapsed: () => void;
  /** 窄屏自动折叠专用：只改内存态，不持久化（不覆盖用户手动偏好，见 AppShell） */
  collapseAuto: () => void;
  docMode: DocMode;
  setDocMode: (m: DocMode) => void;
  /** docMode 是否已从 localStorage 恢复。子组件的挂载 effect 先于 Provider 的 effect 执行——
   *  恢复前 docMode 恒为初值 scholar；按模式取数的页面要等它为 true 再发请求，否则普通模式
   *  用户每次打开都会先按专业模式加载一遍（会话 / 文献各发两次，谁后返回谁生效） */
  modeReady: boolean;
  /** 当前主题；画布类组件（G6 / ECharts / Mermaid）据此重新取色 */
  theme: Theme;
  /** 切换主题并记住选择；origin 为触发控件的视口坐标，圆形揭示以它为圆心 */
  toggleTheme: (origin?: { x: number; y: number }) => void;
}

const Ctx = createContext<ShellCtx | null>(null);

export function ShellProvider({ children }: { children: React.ReactNode }) {
  const [immersive, setImmersiveState] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [docMode, setDocModeState] = useState<DocMode>("scholar");
  const [modeReady, setModeReady] = useState(false);
  // 初值直接读 <html data-theme>(lib/theme.ts 的内联脚本已在首屏前写好),服务端与客户端的标记都不随主题变化
  const [theme, setThemeState] = useState<Theme>(() => currentTheme());

  // 持久化状态挂载后读取,避免 SSR 水合不一致。
  useEffect(() => {
    try { setCollapsed(localStorage.getItem("meridian:nav-collapsed") === "1"); } catch { /* 忽略 */ }
    try {
      const savedMode = localStorage.getItem("meridian:doc-mode");
      if (isDocMode(savedMode)) setDocModeState(savedMode);
    } catch { /* 隐私模式忽略 */ }
    setModeReady(true);
  }, []);

  // 主题的统一出口:属性、React 状态、存储在同一次更新里完成(转场回调内同步执行,新画面才抓得到)
  const applyTheme = useCallback((t: Theme, origin?: { x: number; y: number }, persist = true) => {
    if (currentTheme() === t) {
      flushSync(() => setThemeState(t));
      return;
    }
    revealTheme(() => {
      document.documentElement.setAttribute("data-theme", t);
      flushSync(() => setThemeState(t));
      if (persist) { try { localStorage.setItem(THEME_KEY, t); } catch { /* 忽略 */ } }
    }, origin?.x, origin?.y);
  }, []);

  const toggleTheme = useCallback((origin?: { x: number; y: number }) => {
    applyTheme(theme === "dark" ? "light" : "dark", origin);
  }, [applyTheme, theme]);

  // 没有存储偏好时跟随系统切换
  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onSystem = (e: MediaQueryListEvent) => {
      if (!readStoredTheme()) applyTheme(e.matches ? "dark" : "light", undefined, false);
    };
    mq.addEventListener("change", onSystem);
    return () => mq.removeEventListener("change", onSystem);
  }, [applyTheme]);

  const setImmersive = useCallback((v: boolean) => setImmersiveState(v), []);

  const toggleCollapsed = useCallback(() => {
    setCollapsed((v) => {
      const nv = !v;
      try { localStorage.setItem("meridian:nav-collapsed", nv ? "1" : "0"); } catch { /* 忽略 */ }
      return nv;
    });
  }, []);

  // 窄屏自动折叠：不落盘——只有用户手动开合（toggleCollapsed）才值得记住
  const collapseAuto = useCallback(() => setCollapsed(true), []);

  const setDocMode = useCallback((m: DocMode) => {
    setDocModeState(m);
    try { localStorage.setItem("meridian:doc-mode", m); } catch { /* 忽略 */ }
  }, []);

  // Esc 退出沉浸(与 reader 页内 Esc 处理器共存:它只负责关浮窗,互不干扰)
  useEffect(() => {
    if (!immersive) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setImmersiveState(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [immersive]);

  const value = useMemo(() => ({
    immersive, setImmersive, collapsed, toggleCollapsed, collapseAuto,
    docMode, setDocMode, modeReady, theme, toggleTheme,
  }), [immersive, setImmersive, collapsed, toggleCollapsed, collapseAuto, docMode, setDocMode,
    modeReady, theme, toggleTheme]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useShell(): ShellCtx {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useShell 必须在 ShellProvider 内使用");
  return ctx;
}
