/** Discover 域 API（R10 自 api.ts 逐字迁出，4.4 + 模块四）：arXiv/多源检索 SSE、
 *  下载入库、复现查分、订阅追踪与推荐。注意：tracking 订阅/条目在后端是全局共享
 *  （非用户隔离），仅 recommendApi 携带用户隔离头（来自 client._uidHeaders）。
 *  SSE 帧循环逐字保留内联。 */
import { API, _uidHeaders, httpError } from "./client";

// ---------------- 4.4 Discover 闭环 ----------------

export interface ArxivEntry {
  arxiv_id: string; title: string; authors: string[]; abstract: string;
  pdf_url: string; published: string;
}

export interface ReproRepo {
  repo: string; stars: number; pushed_at: string; license: string;
  url: string; repro_score?: number;
}

export interface DiscoverHandlers {
  status?: (d: { stage: string; note: string; arxiv_id?: string; paper_id?: string;
                  query?: string; source?: string }) => void;
  results?: (d: { query: string; entries: ArxivEntry[] | MultiEntry[]; source: string }) => void;
  final?: (d: Record<string, unknown> & { note?: string }) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
}

/** POST SSE：搜索（auto=true 时自动下载 top1 → 解析 → kb_search 证据）。 */
export async function streamDiscover(
  query: string, on: DiscoverHandlers, auto = false, maxResults = 6
): Promise<void> {
  const resp = await fetch(`${API}/api/discover`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, auto, max_results: maxResults }),
  });
  if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ") && event) {
          const data = JSON.parse(line.slice(6));
          if (event === "status") on.status?.(data);
          else if (event === "discover_results") on.results?.(data);
          else if (event === "final") on.final?.(data);
          else if (event === "error") on.error?.(data);
          else if (event === "done") on.done?.();
        }
      }
      event = "";
    }
  }
}

/** 勾选下载：下载 → 入库 → 等解析（arxiv_id 或开放 pdf_url 二选一）。 */
export async function discoverDownload(arxivId: string): Promise<{
  paper_id: string; job_id: string | null; dedup?: string;
  existing_title?: string; parse?: { status: string; message?: string };
}> {
  const r = await fetch(`${API}/api/discover/download`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ arxiv_id: arxivId }),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

/** 多源候选下载：arXiv id 或开放 PDF 直链。 */
export async function multiDownload(arxivId: string, pdfUrl?: string): Promise<{
  paper_id: string; job_id: string | null; dedup?: string;
  existing_title?: string; parse?: { status: string; message?: string };
}> {
  const r = await fetch(`${API}/api/discover/download`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ arxiv_id: arxivId || "", pdf_url: pdfUrl || "" }),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

/** 复现风险分查分（github_repro 工具，启发式：stars/活跃度/许可证）。 */
export async function fetchRepro(title: string): Promise<{ ok: boolean; repos: ReproRepo[]; source?: string }> {
  const r = await fetch(
    `${API}/api/discover/repro?title=${encodeURIComponent(title)}`, { cache: "no-store" });
  if (!r.ok) return { ok: false, repos: [] };
  return r.json();
}

// ---------------- 模块四：多源检索 / 追踪 / 推荐 ----------------

export interface MultiEntry {
  title: string; authors: string[]; year: number; venue: string;
  doi: string; arxiv_id: string; citation_count: number | null;
  abstract: string; sources: string[]; pdf_url?: string;
  raw?: string; resolved?: boolean;
}

/** 多源检索（SSE）：query/title/doi/arxiv_id/references_text 四选一入口。 */
export async function streamMultiSearch(
  body: { query?: string; title?: string; doi?: string; arxiv_id?: string;
          references_text?: string },
  on: DiscoverHandlers,
): Promise<void> {
  const resp = await fetch(`${API}/api/discover/search`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ") && event) {
          const data = JSON.parse(line.slice(6));
          if (event === "status") on.status?.(data);
          else if (event === "discover_results") on.results?.(data);
          else if (event === "final") on.final?.(data);
          else if (event === "error") on.error?.(data);
          else if (event === "done") on.done?.();
        }
      }
      event = "";
    }
  }
}

export interface TrackingSub {
  id: string; name: string; query_type: string; value: string;
  enabled: number; new_count?: number; last_run?: number;
}
export interface TrackedItem {
  id: string; sub_id: string; arxiv_id: string; title: string;
  published: string; authors: string[]; status: string; added_at: number;
}

export const trackingApi = {
  subs: async (): Promise<TrackingSub[]> => {
    const r = await fetch(`${API}/api/tracking/subscriptions`);
    if (!r.ok) throw await httpError(r);   // HTML 错误页不得当 JSON 解析
    return (await r.json()).subscriptions ?? [];
  },
  addSub: async (name: string, query_type: string, value: string) => {
    const r = await fetch(`${API}/api/tracking/subscriptions`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, query_type, value }),
    });
    if (!r.ok) throw await httpError(r);
  },
  delSub: async (id: string) => {
    const r = await fetch(`${API}/api/tracking/subscriptions/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (!r.ok) throw await httpError(r);   // 删除失败此前被静默吞掉（列表刷新装作成功）
  },
  refresh: async () => {
    const r = await fetch(`${API}/api/tracking/refresh`, { method: "POST" });
    if (!r.ok) throw await httpError(r);
    return (await r.json()).results as { sub_id: string; channel: string; fetched: number; added: number }[];
  },
  items: async (params: { sub_id?: string; status?: string } = {}): Promise<TrackedItem[]> => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][]);
    const r = await fetch(`${API}/api/tracking/items?${q}`, { cache: "no-store" });
    if (!r.ok) throw await httpError(r);   // HTML 错误页不得当 JSON 解析
    return (await r.json()).items ?? [];
  },
  dismiss: async (id: string) => {
    const r = await fetch(`${API}/api/tracking/items/${encodeURIComponent(id)}/dismiss`, { method: "POST" });
    if (!r.ok) throw await httpError(r);
  },
};

export interface Recommendation {
  id: string | null; title: string; arxiv_id: string;
  scores: Record<string, number | null>; reason: string; my_vote?: number;
}

export const recommendApi = {
  list: async (refresh = false): Promise<{ recommendations: Recommendation[]; note?: string; profile_keywords?: Record<string, number> }> => {
    const r = await fetch(`${API}/api/recommendations?refresh=${refresh ? "true" : "false"}`,
      { headers: _uidHeaders(), cache: "no-store" });
    if (!r.ok) throw await httpError(r);   // HTML 错误页不得当 JSON 解析（否则空数据假成功）
    return r.json();
  },
  vote: async (recId: string, vote: 1 | -1) => {
    const r = await fetch(`${API}/api/recommendations/${recId}/feedback`, {
      method: "POST", headers: { "Content-Type": "application/json", ..._uidHeaders() },
      body: JSON.stringify({ vote }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
  },
};
