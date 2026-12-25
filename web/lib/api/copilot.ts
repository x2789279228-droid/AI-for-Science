/** Copilot 域 API（R10 自 api.ts 逐字迁出，模块六）：写作 / CSV 数据集与图表 /
 *  拓扑图生成 / 短译。写作流经 sse._consumeSse 分发。 */
import { API, httpError } from "./client";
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
  if (!resp.ok || !resp.body) throw await httpError(resp);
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
    if (!r.ok) throw await httpError(r);
    return r.json();
  },
  list: async (): Promise<DatasetMeta[]> => {
    const r = await fetch(`${API}/api/copilot/datasets`, { cache: "no-store" });
    if (!r.ok) throw await httpError(r);   // HTML 错误页此前被解析成空数据集假成功
    return (await r.json()).datasets ?? [];
  },
  preview: async (id: string): Promise<{ name: string; columns: { name: string; dtype: string }[]; rows: string[][] }> => {
    const r = await fetch(`${API}/api/copilot/datasets/${encodeURIComponent(id)}`, { cache: "no-store" });
    if (!r.ok) throw await httpError(r);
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
  if (!r.ok) throw await httpError(r);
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
  if (!r.ok) throw await httpError(r);
  return r.json();
}

export async function zh2enTranslate(text: string): Promise<{ translation: string; ok: boolean; reason?: string }> {
  const r = await fetch(`${API}/api/copilot/translate`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  if (!r.ok) throw await httpError(r);
  return r.json();
}

// ---------- V6（纵向拓展方针）· 可验证写作：提纲 → 确认 → 起草/续跑 ----------

export interface WritingPlanSection {
  title: string; questions: string[]; evidence: unknown[]; evidence_count?: number;
}
export interface WritingPlanOut {
  draft_id: string; status: string; idea: string;
  sections: WritingPlanSection[]; perspectives: string[]; guardrails: string[];
}
export interface WritingCoverage {
  claims_n: number; supported_n: number; unsupported_n: number; needs_check_n: number;
}
export interface WritingDraftSection extends WritingSection {
  status?: string; claims?: unknown[]; coverage?: WritingCoverage;
}
export interface WritingDraftOut {
  outline: Record<string, unknown>; sections: WritingDraftSection[];
  references: WritingOut["references"]; guardrails: string[];
  content_md: string; claims_by_section?: Record<string, unknown[]>;
  coverage?: Record<string, WritingCoverage>;
  cross_section?: { marks: unknown[] };
  prompt_version?: string;
}

export async function planWriting(idea: string, paperIds: string[]): Promise<WritingPlanOut> {
  const r = await fetch(`${API}/api/copilot/writing/plan`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idea, paper_ids: paperIds }),
  });
  if (!r.ok) throw await httpError(r);
  return r.json();
}

/** 确认提纲后起草 / 断点续跑（SSE：status 分节进度 → final 整文）。resume=true 只补未完成节。 */
export async function streamWritingDraft(
  draftId: string, opts: { resume?: boolean } = {},
  on: {
    status?: (d: { stage: string; note: string }) => void;
    final?: (d: WritingDraftOut) => void;
    error?: (d: { message: string }) => void;
  },
): Promise<void> {
  const action = opts.resume ? "resume" : "draft";
  const resp = await fetch(`${API}/api/copilot/writing/${encodeURIComponent(draftId)}/${action}`, {
    method: "POST",
  });
  if (!resp.ok || !resp.body) throw await httpError(resp);
  await _consumeSse(resp.body, (ev, data) => {
    if (ev === "status") on.status?.(data);
    else if (ev === "final") on.final?.(data);
    else if (ev === "error") on.error?.(data);
  });
}

export async function getWritingDraft(draftId: string): Promise<Record<string, unknown>> {
  const r = await fetch(`${API}/api/copilot/writing/${encodeURIComponent(draftId)}`, { cache: "no-store" });
  if (!r.ok) throw await httpError(r);
  return r.json();
}
