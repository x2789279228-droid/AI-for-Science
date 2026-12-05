"use client";

/**
 * 月相切换钮：亮面显示满月，暗面显示残月（暗影圆滑进来，盖住大半个月面）。
 * 图形随 <html data-theme> 换面（样式在 base.css），这里只负责触发并把按钮中心交给圆形揭示。
 */
import { useId } from "react";
import { useShell } from "@/components/ShellContext";

export default function ThemeToggle() {
  const { toggleTheme } = useShell();
  const maskId = `moon-${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  // 可访问名称不随主题变化：服务端渲染时不知道当前是哪一面，随主题变会在水合时报属性不一致
  return (
    <button type="button" className="theme-btn" data-testid="theme-toggle"
      aria-label="切换主题（月之亮面 / 月之暗面）"
      title="月之暗面 / 月之亮面"
      onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        toggleTheme({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
      }}>
      <svg className="moon" width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <mask id={maskId} maskUnits="userSpaceOnUse" x="0" y="0" width="24" height="24">
          <rect width="24" height="24" fill="#ffffff" />
          <circle className="moon-sh" cx="12" cy="12" r="8.6" fill="#000000" />
        </mask>
        <circle cx="12" cy="12" r="7.8" fill="currentColor" mask={`url(#${maskId})`} />
        <circle cx="12" cy="12" r="7.8" fill="none" stroke="currentColor" strokeWidth="1.6" />
      </svg>
    </button>
  );
}
