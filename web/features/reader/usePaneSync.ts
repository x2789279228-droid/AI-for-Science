"use client";

/** 双栏联动（R12 自 reader 页逐字迁出）：
 *  - bilingual：原文/译文双侧 IntersectionObserver 滚动同步（防回环 + 顶偏保持映射）
 *  - pdf-bilingual：译文右栏滚动 → 左侧 PDF bbox 红框跟随（不写对侧 scrollTop）
 *  - text/compare 滚动 → 当前章节推导（150ms 节流）
 *  pane refs 由本 hook 持有并返回（页面 JSX 挂载）。 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { PagePayload } from "./docir-types";

export function usePaneSync(
  view: string, page: number, pageData: PagePayload | null,
  setFocusBbox: (bbox: number[] | undefined) => void,
) {
  // ---- 4.7 双滚动同步 ----
  const origPaneRef = useRef<HTMLDivElement | null>(null);
  const zhPaneRef = useRef<HTMLDivElement | null>(null);
  const pdfBiPaneRef = useRef<HTMLDivElement | null>(null);   // P0-3：PDF↔译文右栏
  const syncingRef = useRef(false);
  const syncTimer = useRef<number | null>(null);
  const textPaneRef = useRef<HTMLDivElement | null>(null);
  const [activeSectionId, setActiveSectionId] = useState<string | null>(null); // A：当前章节（滚动推导）

  const markSync = useCallback(() => {
    syncingRef.current = true;
    if (syncTimer.current) window.clearTimeout(syncTimer.current);
    syncTimer.current = window.setTimeout(() => { syncingRef.current = false; }, 120);
  }, []);
  const sectionTrackTimer = useRef<number | null>(null);

  /** A：text/bilingual 视图滚动 → 当前章节（首个可见块的 section_id，150ms 节流）。 */
  const trackSection = useCallback(() => {
    if (sectionTrackTimer.current) return;
    sectionTrackTimer.current = window.setTimeout(() => {
      sectionTrackTimer.current = null;
      const pane = view === "bilingual" ? origPaneRef.current : textPaneRef.current;
      if (!pane) return;
      const paneTop = pane.getBoundingClientRect().top;
      for (const el of pane.querySelectorAll<HTMLElement>("[data-bid]")) {
        if (el.getBoundingClientRect().bottom > paneTop + 40) {
          const blk = (pageData?.blocks ?? []).find((b) => b.id === el.dataset.bid);
          if (blk?.section_id) setActiveSectionId(blk.section_id);
          break;
        }
      }
    }, 150);
  }, [view, pageData]);

  /** 单侧滚动 → 对侧同步（IntersectionObserver：跨视口中线的块视为当前块）。
   *  F：① deps 移除 trans——observer 绑定的是 DOM 元素，流式译文更新只变内容不变结构，
   *     无需反复断开重建；② 比例对齐——按目标块中心在源视口的相对位置映射到对侧
   *     scrollTop（两侧块高不等时的视觉累积偏差校正，替代纯 center 对齐）。 */
  useEffect(() => {
    if (view !== "bilingual") return;
    const makeObserver = (srcPane: HTMLElement, dstPane: HTMLElement | null) => {
      if (!dstPane) return null;
      return new IntersectionObserver((entries) => {
        if (syncingRef.current) return;
        for (const e of entries) {
          if (!e.isIntersecting) continue;
          const src = e.target as HTMLElement;
          const bid = src.dataset.bid;
          if (!bid) continue;
          markSync();
          const dst = dstPane.querySelector(`[data-bid="${bid}"]`) as HTMLElement | null;
          window.requestAnimationFrame(() => {
            if (!dst) return;
            // Round4 量化修复：顶偏保持映射——目标块顶在目标视口中的偏移 =
            // 源块顶在源视口中的偏移：dst.scrollTop = dst.offsetTop - (src.scrollTop
            // - src.offsetTop)。等高两栏时退化为 scrollTop 直传（首版实现误写为
            // dst.offsetTop + rel，双计 offsetTop，实测 right=1264/left=600 过冲）
            const rel = src.offsetTop - srcPane.scrollTop;
            dstPane.scrollTop = Math.max(0, dst.offsetTop - rel);
          });
          break;
        }
      }, { root: srcPane, rootMargin: "-45% 0px -45% 0px", threshold: 0 });
    };
    const o1 = makeObserver(origPaneRef.current!, zhPaneRef.current);
    const o2 = makeObserver(zhPaneRef.current!, origPaneRef.current);
    const bind = (pane: HTMLElement | null, obs: IntersectionObserver | null) => {
      if (!pane || !obs) return;
      pane.querySelectorAll("[data-bid]").forEach((el) => obs.observe(el));
    };
    bind(origPaneRef.current, o1);
    bind(zhPaneRef.current, o2);
    return () => { o1?.disconnect(); o2?.disconnect(); };
    // Round8：deps 加 pageData——observer 绑定的是 DOM 元素，异步 fetchPage 落块
    // 后旧绑定对象已移除（UDL 新 docir 后 54 块密集页稳定复现 observer 零触发）
  }, [view, page, pageData, markSync]);

  /** P0-3 PDF↔译文联动：右栏滚动 → 跨中线块驱动左侧 PDF bbox 锚定（同页内定位，
   *  PDF 侧无滚动条，联动=bbox 红框跟随；不写对侧 scrollTop → 无回环，无需 syncingRef）。 */
  useEffect(() => {
    if (view !== "pdf-bilingual") return;
    const pane = pdfBiPaneRef.current;
    if (!pane) return;
    const obs = new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        const bid = (e.target as HTMLElement).dataset.bid;
        const blk = (pageData?.blocks ?? []).find((b) => b.id === bid);
        if (blk?.bbox?.length === 4) setFocusBbox(blk.bbox);
        break;
      }
    }, { root: pane, rootMargin: "-45% 0px -45% 0px", threshold: 0 });
    pane.querySelectorAll("[data-bid]").forEach((el) => obs.observe(el));
    return () => obs.disconnect();
  }, [view, page, pageData]);

  return {
    origPaneRef, zhPaneRef, pdfBiPaneRef, textPaneRef,
    markSync, trackSection, activeSectionId,
  };
}
