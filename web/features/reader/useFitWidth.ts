/**
 * 容器内宽测量 Hook（ResizeObserver + rAF 节流）。
 * self=true 测 target 自身内容宽；self=false 测 target 父元素内容宽（适合自身宽度由外层决定的子元素）。
 * 纯宽度计算函数导出以便 Vitest 单测。
 */
import { useLayoutEffect, useState, type RefObject } from "react";

export function innerContentWidth(clientWidth: number, paddingX: number): number {
  if (!Number.isFinite(clientWidth) || clientWidth <= 0) return 0;
  return Math.max(0, Math.floor(clientWidth - Math.max(0, paddingX)));
}

/** 首次（prev=null）或差值达到 minDelta 才更新，避免拖动窗口逐像素重渲 PDF。 */
export function shouldUpdateFitWidth(prev: number | null, next: number, minDelta = 2): boolean {
  if (next <= 0) return false;
  if (prev == null) return true;
  return Math.abs(prev - next) >= minDelta;
}

function measureElementContentWidth(el: HTMLElement): number {
  const cs = window.getComputedStyle(el);
  const padX = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
  return innerContentWidth(el.clientWidth, padX);
}

export function useFitWidth(
  targetRef: RefObject<HTMLElement | null>, enabled: boolean, self = false,
): number | null {
  const [width, setWidth] = useState<number | null>(null);

  useLayoutEffect(() => {
    if (!enabled) return undefined;
    let raf = 0;
    const host = (): HTMLElement | null => {
      const el = targetRef.current;
      if (!el) return null;
      return self ? el : el.parentElement;
    };
    const measureNow = () => {
      raf = 0;
      const el = host();
      if (!el) return;
      const next = measureElementContentWidth(el);
      if (next > 0) setWidth((prev) => shouldUpdateFitWidth(prev, next) ? next : prev);
    };
    const schedule = () => {
      if (raf) window.cancelAnimationFrame(raf);
      raf = window.requestAnimationFrame(measureNow);
    };
    measureNow();
    const el = host();
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined" && el) {
      ro = new ResizeObserver(schedule);
      ro.observe(el);
    }
    window.addEventListener("resize", schedule);
    return () => {
      if (raf) window.cancelAnimationFrame(raf);
      ro?.disconnect();
      window.removeEventListener("resize", schedule);
    };
  }, [targetRef, enabled, self]);

  return width;
}
