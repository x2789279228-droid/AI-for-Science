"use client";

/** P2-2：PDF 连续滚动容器（仅 pdf / pdf-bilingual 左栏使用；compare 与引用弹窗保持单页）。
 *
 *  - 所有页占位撑出滚动高度（按首页宽高比估算），只为当前页 ±1 挂载 PdfAnchored；
 *  - IntersectionObserver（root=容器，rootMargin 中线带）+ scroll 节流双保险判定跨中线页，
 *    经 onPageChange 回传 1 基页码（由父层 setPage 驱动 pageData 按页拉取）；
 *  - 外部跳页（工具条/目录/引用/左右栏翻页）经 imperative scrollToPage(n, bbox?) 滚动，
 *    onPageChange 不会在程序滚动时重复触发（reportedRef 去重）；
 *  - 只给当前页传 blocks 热点 / bbox 锚框（相邻页仅渲染 PDF 画布，避免旧页热点串响）。 */
import {
  forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState,
  type CSSProperties,
} from "react";
import PdfAnchored from "@/components/PdfAnchored";
import type { Annotation } from "@/lib/annotations";
import { midlinePage, pageScrollTop, pageWindow, type PageRect } from "@/features/reader/pdf-scroller";
import { useFitWidth } from "@/features/reader/useFitWidth";

export interface PdfScrollerHandle {
  scrollToPage: (page: number, opts?: { bbox?: number[] | null; smooth?: boolean }) => void;
  getElement: () => HTMLDivElement | null;
}

interface Props {
  paperId: string;
  page: number;              // 1 基当前页（受控）
  totalPages: number;
  onPageChange: (page: number) => void;
  width?: number;            // 页宽 CSS px；不传则按容器内容宽自适应
  annotations?: Annotation[];
  bbox?: number[];
  bboxPage?: number;
  onMouseUp?: () => void;
  blocks?: { id: string; bbox: number[] }[];
  onBlockClick?: (bid: string) => void;
  className?: string;
  style?: CSSProperties;
}

const DEFAULT_ASPECT = 1.414;   // A4 高/宽估算；首页渲染后按实际尺寸校正

const PdfScroller = forwardRef<PdfScrollerHandle, Props>(function PdfScroller({
  paperId, page, totalPages, onPageChange, width, annotations, bbox, bboxPage,
  onMouseUp, blocks, onBlockClick, className, style,
}: Props, ref) {
  const total = Math.max(1, Math.floor(totalPages || 1));
  const rootRef = useRef<HTMLDivElement | null>(null);
  const autoW = useFitWidth(rootRef, width == null, true);
  const effWidth = width ?? autoW ?? 680;
  const pageElsRef = useRef<Map<number, HTMLDivElement>>(new Map());
  const reportedRef = useRef(page);
  const onPageChangeRef = useRef(onPageChange);
  onPageChangeRef.current = onPageChange;
  const rafRef = useRef<number | null>(null);
  const suppressRef = useRef(true);   // 首屏定位完成前不把 scrollTop=0 的中线误报成第 1 页
  const aspectLockedRef = useRef(false);
  const aspectInitRef = useRef(false);
  const aspectTargetRef = useRef<number | null>(null);
  const initialPageRef = useRef(page);
  const [aspect, setAspect] = useState(DEFAULT_ASPECT);

  const rendered = useMemo(() => new Set(pageWindow(page, total, 1)), [page, total]);

  const currentMidlinePage = useCallback((): number | null => {
    const root = rootRef.current;
    if (!root) return null;
    const rr = root.getBoundingClientRect();
    const mid = rr.top + rr.height / 2;
    const rects: PageRect[] = [];
    pageElsRef.current.forEach((el, p) => {
      const r = el.getBoundingClientRect();
      if (r.height > 0) rects.push({ page: p, top: r.top, bottom: r.bottom });
    });
    return midlinePage(rects, mid);
  }, []);

  const computeActive = useCallback(() => {
    if (suppressRef.current) return;
    const p = currentMidlinePage();
    if (p != null && p !== reportedRef.current) {
      reportedRef.current = p;
      onPageChangeRef.current(p);
    }
  }, [currentMidlinePage]);

  // 中线判定：IntersectionObserver（rootMargin 中线带）+ scroll 节流（rAF）。
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const onScroll = () => {
      if (rafRef.current != null) return;
      rafRef.current = window.requestAnimationFrame(() => {
        rafRef.current = null;
        computeActive();
      });
    };
    root.addEventListener("scroll", onScroll, { passive: true });
    let obs: IntersectionObserver | null = null;
    if (typeof IntersectionObserver !== "undefined") {
      obs = new IntersectionObserver(() => computeActive(), {
        root, rootMargin: "-50% 0px -50% 0px", threshold: 0,
      });
      pageElsRef.current.forEach((el) => obs?.observe(el));
    }
    computeActive();
    return () => {
      root.removeEventListener("scroll", onScroll);
      obs?.disconnect();
      if (rafRef.current != null) window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    };
  }, [computeActive, total]);

  const scrollToPage = useCallback((next: number, opts?: { bbox?: number[] | null; smooth?: boolean }) => {
    const root = rootRef.current;
    if (!root) return;
    const target = Math.min(total, Math.max(1, Math.floor(next)));
    const el = pageElsRef.current.get(target);
    if (!el) return;
    const top = pageScrollTop(el.offsetTop, el.offsetHeight, root.clientHeight, opts?.bbox);
    root.scrollTo({ top, behavior: opts?.smooth ? "smooth" : "auto" });
  }, [total]);

  useImperativeHandle(ref, () => ({
    scrollToPage,
    getElement: () => rootRef.current,
  }), [scrollToPage]);

  const scrollToPageRef = useRef(scrollToPage);
  scrollToPageRef.current = scrollToPage;
  const computeActiveRef = useRef(computeActive);
  computeActiveRef.current = computeActive;

  // 首屏定位（含 StrictMode 双调用：cleanup 取消第一次 rAF，第二次正常完成）。
  useEffect(() => {
    const p0 = initialPageRef.current;
    reportedRef.current = p0;
    suppressRef.current = true;   // 首屏定位前忽略中线判定（否则 scrollTop=0 → 误报第 1 页）
    let cancelled = false;
    let id2 = 0;
    const id = window.requestAnimationFrame(() => {
      scrollToPageRef.current(p0);
      id2 = window.requestAnimationFrame(() => {
        if (cancelled) return;
        suppressRef.current = false;
        computeActiveRef.current();
      });
    });
    return () => {
      cancelled = true;
      window.cancelAnimationFrame(id);
      if (id2) window.cancelAnimationFrame(id2);
    };
  }, []);

  // 受控 page 的外部变化才滚动；用户滚动回声（page === reportedRef）不重复滚。
  const prevPageRef = useRef(page);
  useEffect(() => {
    if (prevPageRef.current === page) return;
    prevPageRef.current = page;
    if (page !== reportedRef.current) {
      reportedRef.current = page;
      scrollToPage(page);
    }
  }, [page, scrollToPage]);

  // 自适应宽度变化（进出沉浸 / 切 50/60/70 比例 / 窗口缩放）会整体缩放各页占位高度，
  // 若保留旧像素 scrollTop 落点会漂到别的页并被中线判定误报；同步重对齐到当前受控页并在 2 帧内屏蔽误报。
  const pageRef = useRef(page);
  pageRef.current = page;
  const prevEffWidthRef = useRef(effWidth);
  useLayoutEffect(() => {
    if (prevEffWidthRef.current === effWidth) return;
    prevEffWidthRef.current = effWidth;
    const target = pageRef.current;
    reportedRef.current = target;
    suppressRef.current = true;
    scrollToPageRef.current(target);
    let cancelled = false;
    let id2 = 0;
    const id = window.requestAnimationFrame(() => {
      scrollToPageRef.current(target);
      id2 = window.requestAnimationFrame(() => {
        if (cancelled) return;
        suppressRef.current = false;
        reportedRef.current = target;
      });
    });
    return () => {
      cancelled = true;
      window.cancelAnimationFrame(id);
      if (id2) window.cancelAnimationFrame(id2);
    };
  }, [effWidth, scrollToPage]);

  const onSize = useCallback((w: number, h: number) => {
    if (aspectLockedRef.current || !w || !h) return;
    aspectLockedRef.current = true;
    const a = h / w;
    if (Number.isFinite(a) && a > 0.3 && a < 4) {
      // 先按**当前布局**记下中线页：占位高度即将全部变化，若此刻用户刚滚到别页
      // （scroll 事件还没进 rAF），仍应停留在用户所在页而非旧 reportedRef。
      aspectTargetRef.current = currentMidlinePage() ?? reportedRef.current;
      setAspect(a);
    }
  }, [currentMidlinePage]);

  // 首页实际宽高比到达后占位高度全部变化：重新把当前页对齐到视口（不改变页码）。
  useEffect(() => {
    if (!aspectInitRef.current) { aspectInitRef.current = true; return; }
    const target = aspectTargetRef.current ?? reportedRef.current;
    aspectTargetRef.current = null;
    if (target !== reportedRef.current && !suppressRef.current) {
      reportedRef.current = target;
      onPageChangeRef.current(target);
    }
    scrollToPage(target);
  }, [aspect, scrollToPage]);

  const placeholderH = Math.round(effWidth * aspect);
  const pages = Array.from({ length: total }, (_, i) => i + 1);
  const annos = annotations ?? [];

  return (
    <div ref={rootRef}
      className={`rd-pdf-scroller${className ? ` ${className}` : ""}`}
      data-testid="pdf-scroller" style={style}>
      {pages.map((pg) => {
        const isRendered = rendered.has(pg);
        const current = pg === page;
        const pgBbox = (bboxPage ?? page) === pg ? bbox : undefined;
        const pgBlocks = current ? blocks : undefined;
        return (
          <div key={pg} className="rd-pdf-page" data-pdf-page={pg}
            ref={(el) => {
              if (el) pageElsRef.current.set(pg, el);
              else pageElsRef.current.delete(pg);
            }}
            style={{ minHeight: placeholderH }}>
            {isRendered ? (
              <PdfAnchored paperId={paperId} page={pg} width={effWidth}
                highlights={annos.filter((a) => a.page === pg)}
                bbox={pgBbox}
                blocks={pgBlocks}
                onBlockClick={onBlockClick}
                onMouseUp={onMouseUp}
                onSize={onSize} />
            ) : (
              <div className="rd-pdf-ph" style={{ height: placeholderH }} aria-hidden="true">
                <span className="kv">第 {pg} 页</span>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
});

export default PdfScroller;
