"use client";

/**
 * 阅读器路由入口（R13 起为薄壳）：
 * 编排与视图在 components/reader/ReaderView（逻辑层 features/reader/*），
 * 本文件仅承担 Suspense 边界——useSearchParams 需要在客户端 Suspense 内渲染。
 */
import { Suspense } from "react";
import ReaderView, { ReaderPageFallback } from "@/components/reader/ReaderView";

export default function ReaderPage() {
  return (
    <Suspense fallback={<ReaderPageFallback />}>
      <ReaderView />
    </Suspense>
  );
}
