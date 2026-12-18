"use client";

/** 划词浮窗与批注层（R12 自 reader 页逐字迁出，4.7 划词 + 子午星图 P5）：
 *  选区捕获（onTextMouseUp）+ 划线 CRUD（lib/annotations 持久化，重复块幂等）。 */
import { useEffect, useState } from "react";
import { Annotation, createAnnotation, deleteAnnotation, listAnnotations } from "@/lib/annotations";
import { useIsland } from "@/lib/island";
import type { PagePayload } from "./docir-types";

export function useSelectionAnnotate(id: string, page: number, pageData: PagePayload | null) {
  const island = useIsland();
  // ---- 4.7 划词翻译 ----
  const [sel, setSel] = useState<{ x: number; y: number; text: string; context: string;
    blockId?: string; bbox?: number[] } | null>(null);
  // ---- 子午星图 P5：注释层（划线持久化，lib/annotations.ts） ----
  const [annos, setAnnos] = useState<Annotation[]>([]);
  const [annoBusy, setAnnoBusy] = useState(false);
  useEffect(() => {
    listAnnotations(id as string).then(setAnnos).catch(() => { /* 注释层非关键，静默 */ });
  }, [id]);

  const onTextMouseUp = () => {
    const s = window.getSelection();
    const text = s?.toString().trim() ?? "";
    if (!s || text.length < 3 || text.length > 2000) return;
    const rect = s.getRangeAt(0).getBoundingClientRect();
    const focused = s.focusNode?.parentElement?.closest("[data-bid]") as HTMLElement | null;
    const blockId = focused?.dataset?.bid ?? "";
    const ctx = blockId
      ? (pageData?.blocks ?? []).find((b) => b.id === blockId)?.text ?? "" : "";
    const blk = blockId ? (pageData?.blocks ?? []).find((b) => b.id === blockId) : undefined;
    setSel({ x: rect.left, y: rect.bottom, text, context: ctx,
      blockId: blockId || undefined,
      bbox: blk?.bbox?.length === 4 ? blk.bbox : undefined });
  };

  /** P5：划线入库（DocIR 块锚点）→ 本地列表即时更新；重复块幂等跳过。 */
  const addHighlight = async () => {
    if (!sel?.blockId || annoBusy) return;
    if (annos.some((a) => a.block_id === sel.blockId)) {
      island.emit({ key: "anno", kind: "info", title: "该块已划线", detail: "点击块上划线可删除" });
      return;
    }
    setAnnoBusy(true);
    try {
      const a = await createAnnotation({
        paper_id: id as string, block_id: sel.blockId, page,
        quote: sel.text.slice(0, 400),
        bbox: sel.bbox ?? [],
      });
      setAnnos((prev) => [...prev, a]);
      island.emit({ key: "anno", kind: "success", title: "已划线", detail: `第 ${page} 页 · ${sel.text.slice(0, 24)}…` });
    } catch (e) {
      island.emit({ key: "anno", kind: "error", title: "划线失败", detail: String(e) });
    } finally { setAnnoBusy(false); }
  };

  /** P5：删除划线（文本视图点击块上划线 badge）。 */
  const removeHighlight = async (aid: string) => {
    try {
      await deleteAnnotation(aid);
      setAnnos((prev) => prev.filter((a) => a.id !== aid));
      island.emit({ key: "anno", kind: "success", title: "已删除划线" });
    } catch (e) {
      island.emit({ key: "anno", kind: "error", title: "删除失败", detail: String(e) });
    }
  };

  return { sel, setSel, onTextMouseUp, annos, annoBusy, addHighlight, removeHighlight };
}
