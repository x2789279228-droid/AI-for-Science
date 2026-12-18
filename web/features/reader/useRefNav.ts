"use client";

/** References 双向跳转（R12 自 reader 页逐字迁出，4.7 [n]）：
 *  正向（chip → References 定位展开）与反向（条目 → 正文首个引用块，跨页懒加载
 *  全量索引 + pendingBid 复用）+ 库内 arXiv id 集合（「库内」标记）。 */
import { useEffect, useRef, useState } from "react";
import { API, listPapers } from "@/lib/api";
import { buildGlobalRefsIndex } from "./refs-index";
import type { ViewMode } from "./docir-types";

export interface RefNavOpts {
  id: string;
  view: string;
  page: number;
  fullRefsIndex: Map<number, string[]>;   // 页面 memo（[n]→本页块 id 列表）
  origPaneRef: React.RefObject<HTMLDivElement | null>;
  textPaneRef: React.RefObject<HTMLDivElement | null>;
  setPage: (p: number) => void;
  setPendingBid: (bid: string | null) => void;
  setView: (v: ViewMode) => void;
  showToast: (msg: string) => void;
  flash: (bid: string) => void;
}

export function useRefNav(opts: RefNavOpts) {
  const { id } = opts;   // 库内集合 effect 的重跑键（原 [id] 口径）
  const optsRef = useRef(opts);
  optsRef.current = opts;
  // [n]→首个引用块（跨页反向跳转，懒加载缓存）
  const globalRefsRef = useRef<Map<number, { bid: string; page: number }> | null>(null);
  const refsPanelRef = useRef<HTMLDivElement | null>(null);
  const [highlightRef, setHighlightRef] = useState<number | null>(null);
  const [refsOpen, setRefsOpen] = useState(false);                        // References 手风琴
  const [libraryArxivIds, setLibraryArxivIds] = useState<Set<string>>(new Set());

  // 库内 arXiv id 集合（References「库内」标记）：走缓存版 listPapers，不再裸拉
  // （原实现与 getPaper 同 effect、deps [id]——拆分后保持 [id] 逐字口径）
  useEffect(() => {
    listPapers().then((ps) => {
      const ids = new Set<string>();
      for (const p of ps) {
        const a = (p.arxiv_id ?? "").replace(/v\d+$/, "");
        if (a) ids.add(a);
      }
      setLibraryArxivIds(ids);
    }).catch(() => {});
  }, [id]);

  const gotoRef = (n: number) => {
    setHighlightRef(n);
    setRefsOpen(true);   // 手风琴联动:跳转前自动展开(滚动定位依赖可见高度)
    if (optsRef.current.view === "pdf") optsRef.current.setView("text");
    window.setTimeout(() => {
      refsPanelRef.current?.querySelector(`[data-refidx="${n}"]`)
        ?.scrollIntoView({ block: "center", behavior: "smooth" });
    }, 60);
  };

  const jumpFromRef = (n: number) => {
    const o = optsRef.current;
    setHighlightRef(n);
    setRefsOpen(true);
    const local = o.fullRefsIndex.get(n)?.[0];
    if (local) {
      const pane = o.view === "bilingual" ? o.origPaneRef.current
        : o.view === "compare" ? o.textPaneRef.current : o.textPaneRef.current;
      pane?.querySelector(`[data-bid="${local}"]`)
        ?.scrollIntoView({ block: "center", behavior: "smooth" });
      return;
    }
    // 跨页反向跳转：当前页未引用 [n] → 懒加载全量 docir 建全局引用索引（一次缓存），
    // 定位首个引用块 → 换页 + pendingBid 块级定位（复用全文搜索的跨页跳转机制 D）
    void (async () => {
      try {
        if (!globalRefsRef.current) {
          const r = await fetch(`${API}/api/papers/${o.id}/docir`);
          if (!r.ok) {
            o.showToast(`引用 [${n}] 跨页定位暂不可用（docir HTTP ${r.status}），已保持当前页`);
            return;
          }
          const docir = await r.json();
          globalRefsRef.current = buildGlobalRefsIndex(docir.blocks);
        }
        const hit = globalRefsRef.current!.get(n);
        if (!hit) {
          // 非阻塞提示：不静默失败（编号可能仅出现在参考文献列表/字母键形式，正文无 [n] 引用块）
          o.showToast(`未在正文中定位到引用 [${n}]（可能仅为参考文献独有条目）`);
          return;
        }
        if (hit.page + 1 !== o.page) { o.setPage(hit.page + 1); o.setPendingBid(hit.bid); }
        else {
          const pane = o.view === "bilingual" ? o.origPaneRef.current : o.textPaneRef.current;
          pane?.querySelector(`[data-bid="${hit.bid}"]`)
            ?.scrollIntoView({ block: "center", behavior: "smooth" });
          o.flash(hit.bid);
        }
      } catch {
        // 全量拉取失败 → 保持当前页（诚实降级，不阻塞本地跳转），但仍给非阻塞提示
        o.showToast(`引用 [${n}] 跨页定位失败，已保持当前页`);
      }
    })();
  };

  return {
    highlightRef, setHighlightRef, refsOpen, setRefsOpen,
    refsPanelRef, gotoRef, jumpFromRef, libraryArxivIds,
  };
}
