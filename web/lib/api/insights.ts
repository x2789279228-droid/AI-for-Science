/** 学术洞察域 API（R10 自 api.ts 逐字迁出，模块五）：整批综述 / 外部进展核查 /
 *  社区综述 / Future Work 去重。status/final 类流经 sse._consumeSse 分发，
 *  含 delta/done 的流保留内联帧循环（逐字不动）。 */
import { API, httpError } from "./client";
import { _consumeSse } from "./sse";

// ---- 模块五：整批领域综述 / 外部进展核查 ----

export interface SurveySection {
  title: string; content: string;
  claims: Record<string, unknown>[];
  anchors: Record<string, unknown>;
}
export interface SurveyOut {
  sections: SurveySection[]; stats: Record<string, unknown>;
  guardrails?: string[]; cached?: boolean;
}

export async function streamSurvey(
  paperIds: string[], on: {
    status?: (d: { stage: string; note: string }) => void;
    delta?: (d: { section: string; text: string }) => void;
    final?: (d: SurveyOut) => void;
    error?: (d: { message: string }) => void;
  }, refresh = false,
): Promise<void> {
  const resp = await fetch(`${API}/api/graph/survey`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paper_ids: paperIds, refresh }),
  });
  if (!resp.ok || !resp.body) throw await httpError(resp);   // detail 数组/HTML 错误页统一口径
  await _consumeSse(resp.body, (ev, data) => {
    if (ev === "status") on.status?.(data);
    else if (ev === "delta") on.delta?.(data);
    else if (ev === "final") on.final?.(data);
    else if (ev === "error") on.error?.(data);
  });
}

export interface FutureCheckItem {
  idea_text: string; source_paper: string; mention_papers?: string[];
  verdict: "solved" | "partial" | "open" | "open_unverified";
  confidence: number; reason: string;
  external: { title: string; year: number; citation_count: number | null; abstract: string }[];
}

export async function streamFutureChecks(
  paperIds: string[], on: {
    status?: (d: { stage: string; note: string }) => void;
    final?: (d: { items: FutureCheckItem[]; total: number }) => void;
    error?: (d: { message: string }) => void;
  },
): Promise<void> {
  const resp = await fetch(`${API}/api/future-checks`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paper_ids: paperIds }),
  });
  if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
  await _consumeSse(resp.body, (ev, data) => {
    if (ev === "status") on.status?.(data);
    else if (ev === "final") on.final?.(data);
    else if (ev === "error") on.error?.(data);
  });
}

export interface SummaryHandlers {
  status?: (d: { stage: string; note: string }) => void;
  delta?: (d: { text: string }) => void;
  final?: (d: { summary: string; claims: Record<string, unknown>[]; anchors: Record<string, unknown>; guardrails: string[] }) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
}

/** 社区综述 SSE（每句带 [E#]，经 ClaimTrace 标注，标注式不回写）。 */
export async function streamCommunitySummary(
  paperIds: string[], communityId: number, on: SummaryHandlers
): Promise<void> {
  const resp = await fetch(`${API}/api/graph/summary`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paper_ids: paperIds, community_id: communityId }),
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
          else if (event === "delta") on.delta?.(data);
          else if (event === "final") on.final?.(data);
          else if (event === "error") on.error?.(data);
          else if (event === "done") on.done?.();
        }
      }
      event = "";
    }
  }
}

export interface IdeaItem {
  id: number; idea_text: string; source_paper: string;
  anchor: { page: number | null; bbox: number[]; section_path: string };
  successors: string[]; cited_count: number;
  status: string; reason: string;
  evidence: { paper_id: string; page: number; text: string }[];
  /** 图谱动态化：想法命中的爆发主题（所属主题是否正在升温）；无命中则无此字段 */
  topic_burst?: { term: string; start: number; end: number; level: number; still_active: boolean; weight: number };
}
export interface IdeasHandlers {
  status?: (d: { stage: string; note: string }) => void;
  final?: (d: { solved: IdeaItem[]; open: IdeaItem[]; total: number }) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
}

/** Future Work 去重过滤 SSE。 */
export async function streamIdeas(paperIds: string[], on: IdeasHandlers): Promise<void> {
  const resp = await fetch(`${API}/api/ideas`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paper_ids: paperIds }),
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
          else if (event === "final") on.final?.(data);
          else if (event === "error") on.error?.(data);
          else if (event === "done") on.done?.();
        }
      }
      event = "";
    }
  }
}
