/** DiffLens 域 API（R10 自 api.ts 逐字迁出）：版本差异任务启动与结果拉取。 */
import { API } from "./client";

export interface DiffPara {
  op: "added" | "removed" | "replaced" | "refs_changed";
  base: string;
  target: string;
  hl?: { a: [number, number]; b: [number, number]; tag: string }[];
  numbers?: { direction: string; value: string; section: string }[];
}

export interface DiffSection {
  status: "aligned" | "added" | "removed";
  title: string;
  base_title: string;
  base_page?: number | null;
  target_page?: number | null;
  changed?: number;
  is_references?: boolean;
  detail_omitted?: boolean;
  paras?: DiffPara[];
  numbers?: { direction: string; value: string; section: string }[];
}

export interface DiffPayload {
  sections: DiffSection[];
  numbers: { direction: string; value: string; section: string }[];
  summary: { bullets: { type: string; text: string }[]; engine: "llm" | "extractive" };
  stats: {
    sections_added: number; sections_removed: number; sections_changed: number;
    paras_changed: number; numbers_changed: number;
  };
}

/** 启动 DiffLens 任务（已有缓存时直接返回 cached=true）。 */
export async function startVersionDiff(
  targetId: string, baseId: string
): Promise<{ cached: boolean; job_id: string | null; stats?: DiffPayload["stats"] }> {
  const r = await fetch(`${API}/api/papers/${encodeURIComponent(targetId)}/version-diff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ base_id: baseId }),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export async function fetchVersionDiff(
  targetId: string, baseId: string
): Promise<{ diff_id: string; stats: DiffPayload["stats"]; payload: DiffPayload }> {
  const r = await fetch(
    `${API}/api/papers/${encodeURIComponent(targetId)}/version-diff?base_id=${encodeURIComponent(baseId)}`,
    { cache: "no-store" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
