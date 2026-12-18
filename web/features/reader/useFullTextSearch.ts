"use client";

/** 全文搜索（R12 自 reader 页逐字迁出，模块三 D）：FTS 防抖检索（300ms，<2 字符
 *  清空结果）。页内过滤/命中跳转由页面承载（query 状态与输入框留在页面）。 */
import { useEffect, useRef, useState } from "react";
import { SearchHit, searchPaper } from "@/lib/api";

export function useFullTextSearch(id: string, searchMode: "page" | "full", query: string) {
  const [searchHits, setSearchHits] = useState<SearchHit[] | null>(null); // D：null=未查询
  const [searching, setSearching] = useState(false);                      // D
  const seqRef = useRef(0);   // 序号守卫：防抖重叠时旧查询晚到不得覆盖新查询的结果

  /** D：全文搜索防抖（300ms；<2 字符清空结果）。 */
  useEffect(() => {
    if (searchMode !== "full") { setSearchHits(null); return; }
    const q = query.trim();
    if (q.length < 2) { setSearchHits(null); return; }
    const seq = ++seqRef.current;
    const t = window.setTimeout(() => {
      setSearching(true);
      searchPaper(id as string, q, 12)
        .then((r) => { if (seq === seqRef.current) setSearchHits(r.results); })
        .catch(() => { if (seq === seqRef.current) setSearchHits([]); })
        .finally(() => { if (seq === seqRef.current) setSearching(false); });
    }, 300);
    return () => window.clearTimeout(t);
  }, [searchMode, query, id]);

  return { searchHits, searching, clearHits: () => setSearchHits(null) };
}
