"use client";

/** 续读恢复与阅读位置持久化（R12 自 reader 页逐字迁出，模块三 C）：
 *  outline 首达一次性判定（?page= 深链优先），恢复后才开始写档防首帧覆盖。 */
import { useEffect, useRef } from "react";
import type { OutlinePayload, ViewMode } from "./docir-types";

export function useReadingPos(
  id: string, outline: OutlinePayload | null, urlPage: number,
  page: number, view: ViewMode,
  setPage: (p: number) => void, setView: (v: ViewMode) => void,
  showToast: (msg: string) => void,
) {
  const restoredRef = useRef(false);                                      // C：续读一次性判定

  /** C：续读恢复（outline 首达时一次性判定；?page= 深链优先——意图明确）。 */
  useEffect(() => {
    if (!outline || restoredRef.current) return;
    restoredRef.current = true;
    if (urlPage > 0) return;
    try {
      const saved = JSON.parse(localStorage.getItem(`rdpos:${id}`) || "null");
      const maxPage = (outline.pages?.at(-1) ?? 0) + 1;
      if (saved?.page > 1 && saved.page <= maxPage) {
        setPage(saved.page);
        if (saved.view) setView(saved.view);
        showToast(`已恢复上次阅读位置：第 ${saved.page} 页`);
      }
    } catch { /* 损坏数据忽略 */ }
  }, [outline, id, urlPage, showToast]);

  /** C：阅读位置持久化（恢复判定完成后才写，防首帧覆盖存档）。 */
  useEffect(() => {
    if (!outline || !restoredRef.current) return;
    try {
      localStorage.setItem(`rdpos:${id}`, JSON.stringify({ page, view, ts: Date.now() }));
    } catch { /* 隐私模式等写入失败忽略 */ }
  }, [outline, id, page, view]);
}
