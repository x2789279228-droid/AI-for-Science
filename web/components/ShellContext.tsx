"use client";

/**
 * 全局壳状态(AppShell 提供,页面消费):
 * - immersive 沉浸模式:隐藏侧边栏(大屏畅想),Esc 退出,右下浮动退出胶囊由 AppShell 渲染
 * - collapsed 侧边栏折叠(localStorage 持久化)
 * - docMode 双模式:"scholar"(专业模式,学术文献)|"general"(普通模式,任意 PDF 文档),
 *   localStorage 持久化;决定导航项、文献列表/选文数据源与上传归属(见 AppShell)
 *
 * v3：四皮肤体系（theme/THEMES/introDone）随装饰层下线，单一浅色主题。
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

/** 双模式：scholar ↔ 后端 doc_type=paper；general ↔ doc_type=general */
export type DocMode = "scholar" | "general";

export const isDocMode = (v: string | null | undefined): v is DocMode =>
  v === "scholar" || v === "general";

interface ShellCtx {
  immersive: boolean;
  setImmersive: (v: boolean) => void;
  collapsed: boolean;
  toggleCollapsed: () => void;
  docMode: DocMode;
  setDocMode: (m: DocMode) => void;
}

const Ctx = createContext<ShellCtx | null>(null);

export function ShellProvider({ children }: { children: React.ReactNode }) {
  const [immersive, setImmersiveState] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [docMode, setDocModeState] = useState<DocMode>("scholar");

  // 持久化状态挂载后读取,避免 SSR 水合不一致。
  useEffect(() => {
    try { setCollapsed(localStorage.getItem("meridian:nav-collapsed") === "1"); } catch { /* 忽略 */ }
    try {
      const savedMode = localStorage.getItem("meridian:doc-mode");
      if (isDocMode(savedMode)) setDocModeState(savedMode);
    } catch { /* 隐私模式忽略 */ }
  }, []);

  const setImmersive = useCallback((v: boolean) => setImmersiveState(v), []);

  const toggleCollapsed = useCallback(() => {
    setCollapsed((v) => {
      const nv = !v;
      try { localStorage.setItem("meridian:nav-collapsed", nv ? "1" : "0"); } catch { /* 忽略 */ }
      return nv;
    });
  }, []);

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
    immersive, setImmersive, collapsed, toggleCollapsed, docMode, setDocMode,
  }), [immersive, setImmersive, collapsed, toggleCollapsed, docMode, setDocMode]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useShell(): ShellCtx {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useShell 必须在 ShellProvider 内使用");
  return ctx;
}
