/** Copilot 域 API（R10 自 api.ts 逐字迁出，模块六）：写作 / CSV 数据集与图表 /
 *  拓扑图生成 / 短译。写作流经 sse._consumeSse 分发。 */
import { API } from "./client";
import { _consumeSse } from "./sse";

export interface WritingSection {
  title: string; content: string; cited_refs: number[];
  evidence_count?: number; deterministic?: boolean;
}
export interface WritingOut {
  outline: Record<string, unknown>;
  sections: WritingSection[];
  references: { used: { ref_id: number; title: string; authors: string; year: number;
    venue: string; arxiv_id: string; doi: string }[]; unused_count: number; whitelist_size: number };
  content_md: string; guardrails: string[];
}

export async function streamWriting(
  idea: string, paperIds: string[], on: {
    status?: (d: { stage: string; note: string }) => void;
    final?: (d: WritingOut) => void;
    error?: (d: { message: string }) => void;
  },
): Promise<void> {
  const resp = await fetch(`${API}/api/copilot/writing`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idea, paper_ids: paperIds }),
  });
  if (resp.status === 400) throw new Error((await resp.json()).detail ?? "参数不合法");
  if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
  await _consumeSse(resp.body, (ev, data) => {
    if (ev === "status") on.status?.(data);
    else if (ev === "final") on.final?.(data);
    else if (ev === "error") on.error?.(data);
  });
}

export interface DatasetMeta {
  id: string; name: string; row_count: number;
  columns: { name: string; dtype: string }[]; created_at: number; note?: string;
}

export const datasetApi = {
  upload: async (file: File): Promise<DatasetMeta> => {
    const fd = new FormData();
    fd.append("file", file);
    const r = await fetch(`${API}/api/copilot/datasets`, { method: "POST", body: fd });
    if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
    return r.json();
  },
  list: async (): Promise<DatasetMeta[]> =>
    (await (await fetch(`${API}/api/copilot/datasets`, { cache: "no-store" })).json()).datasets ?? [],
  preview: async (id: string): Promise<{ name: string; columns: { name: string; dtype: string }[]; rows: string[][] }> => {
    const r = await fetch(`${API}/api/copilot/datasets/${id}`, { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  },
};

export interface ChartOut {
  id: string; caption: string;
  spec: { type: string; title: string; x?: { name: string; data: (string | number)[] };
          series?: { name: string; data: (number | null)[] }[]; indicators?: { name: string; max: number }[];
          columns?: string[]; rows?: string[][]; row_count?: number };
}

export async function buildChart(body: { dataset_id: string; chart_type: string;
  x?: string; y?: string[]; title?: string; with_caption?: boolean }): Promise<ChartOut> {
  const r = await fetch(`${API}/api/copilot/chart`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
  return r.json();
}

export interface DiagramOut {
  spec: { nodes: { id: string; label: string }[]; edges: { from: string; to: string; label?: string }[] };
  sources: { mermaid: string; dot: string; tikz: string };
  matplotlib: { ok: boolean; image_url?: string; error?: string };
  validation: Record<string, { ok: boolean | null; checker: string }>;
}

export async function generateDiagram(description: string): Promise<DiagramOut> {
  const r = await fetch(`${API}/api/copilot/diagram`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ description }),
  });
  if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
  return r.json();
}

export async function zh2enTranslate(text: string): Promise<{ translation: string; ok: boolean; reason?: string }> {
  const r = await fetch(`${API}/api/copilot/translate`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
  return r.json();
}
