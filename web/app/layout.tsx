import type { Metadata } from "next";
import AppShell from "@/components/AppShell";
import { THEME_INIT } from "@/lib/theme";
import "./globals.css";

export const metadata: Metadata = {
  title: "Meridian · 科研助手 Agent",
  description: "PDF 深度解析 · 抗幻觉溯源问答 · DocIR 数据底座",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // data-theme 由 lib/theme.ts 的内联脚本在首屏前按存储偏好 / 系统设置改写；suppressHydrationWarning 容忍这一处差异
    <html lang="zh-CN" data-theme="light" suppressHydrationWarning>
      <head>
        <meta name="color-scheme" content="light dark" />
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT }} />
      </head>
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
