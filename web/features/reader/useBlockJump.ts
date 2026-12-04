"use client";

/** 块级跳转意图（R12 自 reader 页逐字迁出，模块三 A/D）：
 *  TOC 块级跳转（目标页数据就绪后定位章节首块）与全文搜索/批注/跨页引用共用的
 *  pendingBid 跨页定位——两个消费 effect 的依赖数组与原文一致。 */
import { useEffect, useState } from "react";
import type { PagePayload, TocEntry } from "./docir-types";

export interface BlockJumpOpts {
  view: string;
  page: number;
  loadedPage: number;
  pageData: PagePayload | null;
  origPaneRef: React.RefObject<HTMLDivElement | null>;
  textPaneRef: React.RefObject<HTMLDivElement | null>;
  setFocusBbox: (bbox: number[] | undefined) => void;
  flash: (bid: string) => void;
  setPage: (p: number) => void;
}

export function useBlockJump(opts: BlockJumpOpts) {
  const { view, page, loadedPage, pageData, origPaneRef, textPaneRef, setFocusBbox, flash, setPage } = opts;
  const [pendingSection, setPendingSection] = useState<TocEntry | null>(null); // A：TOC 块级跳转
  const [pendingBid, setPendingBid] = useState<string | null>(null);      // D：全文搜索跨页块跳转

  /** A：TOC 块级跳转——**目标页**数据就绪后定位章节首块（section_id 优先，标题前缀兜底）。
   *  跨页 bug 修复：旧实现只看 pageData 是否非空——setPage 后 effect 立即拿旧页数据跑一次，
   *  找不到目标就清空 pendingSection，新页数据到达时跳转意图已丢（跨页 TOC 必失效）。
   *  现以 page + loadedPage（pageData 实际对应页码）双门槛：旧页数据不消费意图，等目标页
   *  落数据再定位；目标块找不到时回退页首第一块（不静默丢弃）；同页跳转照常立即生效。 */
  useEffect(() => {
    if (!pendingSection || !pageData) return;
    const targetPage = pendingSection.page + 1;
    if (page !== targetPage) { setPendingSection(null); return; }  // 用户已翻走 → 放弃该跳转意图
    if (loadedPage !== targetPage) return;                         // 目标页数据未就绪 → 等（不清空意图）
    const norm = (s: string) => s.toLowerCase().replace(/\s+/g, " ").trim();
    const key = norm(pendingSection.title).slice(0, 30);
    const hit =
      pageData.blocks.find((b) => b.section_id && b.section_id === pendingSection.id)
      ?? (key ? pageData.blocks.find(
          (b) => b.type === "heading" && norm(b.text).startsWith(key)) : undefined);
    const target = hit ?? pageData.blocks[0];   // 兜底：目标块缺失 → 页首第一块，不静默丢弃跳转
    if (target) {
      if (view === "pdf") {
        setFocusBbox(target.bbox?.length === 4 ? target.bbox : undefined);
      } else {
        const pane = view === "bilingual" ? origPaneRef.current : textPaneRef.current;
        window.setTimeout(() => {
          pane?.querySelector(`[data-bid="${target.id}"]`)
            ?.scrollIntoView({ block: "center", behavior: "smooth" });
        }, 60);
        flash(target.id);
      }
    }
    setPendingSection(null);
  }, [pageData, pendingSection, view, flash, page, loadedPage]);

  /** D：全文搜索跨页跳转——目标块所在页数据就绪后 scrollIntoView + flash。 */
  useEffect(() => {
    if (!pendingBid || !pageData) return;
    if (!pageData.blocks.some((b) => b.id === pendingBid)) return;
    const bid = pendingBid;
    window.setTimeout(() => {
      const pane = view === "bilingual" ? origPaneRef.current : textPaneRef.current;
      pane?.querySelector(`[data-bid="${bid}"]`)
        ?.scrollIntoView({ block: "center", behavior: "smooth" });
      flash(bid);
      setPendingBid(null);
    }, 60);
  }, [pageData, pendingBid, view, flash]);

  /** 模块三 A：TOC 块级跳转入口（pendingSection 由 effect 在 pageData 就绪后定位）。 */
  const gotoSection = (t: TocEntry) => {
    if (t.page + 1 !== page) setPage(t.page + 1);
    setPendingSection(t);
  };

  return { pendingSection, setPendingSection, pendingBid, setPendingBid, gotoSection };
}
