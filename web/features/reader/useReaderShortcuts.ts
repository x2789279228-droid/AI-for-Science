"use client";

/** 阅读器键盘快捷键（R12 自 reader 页逐字迁出，模块三 F）：
 *  ←/→ 翻页、j/k 前后块、t 翻译本页、/ 聚焦搜索、Esc 关弹窗。
 *  输入控件聚焦时不拦截（Esc 仅失焦）；effect 无依赖数组——每次渲染重挂以引用
 *  最新闭包状态（与原实现一致）。 */
import { useEffect } from "react";
import type { OutlinePayload } from "./docir-types";

export interface ShortcutOpts {
  outline: OutlinePayload | null;
  view: string;
  stepBlock: (dir: 1 | -1) => void;
  translatePage: () => void;
  searchInputRef: React.RefObject<HTMLInputElement | null>;
  setSel: (v: null) => void;
  setHoverTrans: (v: null) => void;
  setShowMeta: (v: boolean) => void;
  setShowReport: (v: boolean) => void;
  setPage: React.Dispatch<React.SetStateAction<number>>;
}

export function useReaderShortcuts(opts: ShortcutOpts) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      const inInput = !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA"
        || t.tagName === "SELECT" || t.isContentEditable);
      if (e.key === "Escape") {
        if (inInput) (t as HTMLInputElement).blur();
        else { opts.setSel(null); opts.setHoverTrans(null); opts.setShowMeta(false); opts.setShowReport(false); }
        return;
      }
      if (inInput) return;
      if (e.key === "ArrowLeft") { e.preventDefault(); opts.setPage((p) => Math.max(1, p - 1)); }
      else if (e.key === "ArrowRight") {
        e.preventDefault();
        opts.setPage((p) => Math.min((opts.outline?.pages.at(-1) ?? 0) + 1, p + 1));
      } else if (e.key === "j" || e.key === "k") opts.stepBlock(e.key === "j" ? 1 : -1);
      else if (e.key === "t") { if (opts.view !== "pdf") opts.translatePage(); }
      else if (e.key === "/") { e.preventDefault(); opts.searchInputRef.current?.focus(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
}
