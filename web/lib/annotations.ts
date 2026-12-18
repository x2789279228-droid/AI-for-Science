"use client";

/**
 * 读书台注释层（子午星图 P5）：
 * - lib/api 增补：createAnnotation / listAnnotations / deleteAnnotation
 * - 划线锚 = DocIR block（block_id + page + bbox），双视图同位：
 *   文本/双语视图按 block 高亮、PDF 视图按 bbox 画矩形
 * - X-User-Id 与后端分桶口径一致（lib/api 的 userId()）
 */
import { API, userId } from "@/lib/api";

export interface Annotation {
  id: string;
  block_id: string;
  page: number;              // 1 基
  quote: string;
  note: string;
  bbox: number[];            // [x0,y0,x1,y1] 归一化
  created_at: number;
}

export async function listAnnotations(paperId: string): Promise<Annotation[]> {
  const r = await fetch(`${API}/api/annotations?paper_id=${encodeURIComponent(paperId)}`,
    { headers: { "X-User-Id": userId() } });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const j = await r.json();
  return j.items ?? [];
}

export async function createAnnotation(body: {
  paper_id: string; block_id?: string; page?: number;
  quote?: string; note?: string; bbox?: number[];
}): Promise<Annotation> {
  const r = await fetch(`${API}/api/annotations`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-User-Id": userId() },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return await r.json();
}

export async function deleteAnnotation(aid: string): Promise<void> {
  const r = await fetch(`${API}/api/annotations/${encodeURIComponent(aid)}`, {
    method: "DELETE", headers: { "X-User-Id": userId() },
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
}
