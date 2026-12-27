/** 翻译域 API（R10 自 api.ts 逐字迁出，4.7）：块级流式翻译（内联 SSE 循环逐字保留）/
 *  译文缓存 / 划词翻译 / 术语表。DocIR.references 条目类型一并此文件。 */
import { cachedJSON } from "@/lib/data-cache";

import { API, httpError } from "./client";

export interface FidelityWarning {
  code: string; detail: string; severity: "high" | "medium" | string;
}
/** V9 句级对齐的单组配对（后端 align_sentences）：src/dst 是原文/译文的逐字切片，
 *  *_span 是相对「该块原文文本」/「译文文本」的半开 [起, 止) 字符区间；并组对
 *  （n_src 或 n_dst 大于 1）的区间覆盖整组。 */
export interface AlignPair {
  src: string; dst: string; confidence: number;
  src_span: [number, number]; dst_span: [number, number];
  n_src: number; n_dst: number;
}
/** V9 句级对齐载荷：单边留空的句落 unmatched_*（文本）与 unmatched_*_spans（区间）。
 *  null/undefined = 旧行或开关关——阅读器句级联动静默关闭。 */
export interface TranslationAlignment {
  pairs: AlignPair[];
  unmatched_src: string[]; unmatched_dst: string[];
  unmatched_src_spans: [number, number][];
  unmatched_dst_spans: [number, number][];
  n_src: number; n_dst: number; method: string;
}
export interface TranslationEntry {
  text: string; format_ok: boolean;
  /** V9 保真检查结果：null/undefined = 旧行或开关关（不显示「待核对」） */
  fidelity_ok?: boolean | null;
  fidelity_warnings?: FidelityWarning[] | null;
  /** V9 句级对齐：null/undefined = 旧行或开关关（句级悬停联动静默关闭） */
  alignment?: TranslationAlignment | null;
}
export interface TermHit { term: string; translation: string }
export interface SelectionResult {
  translation: string; term_hit?: TermHit | null; ok: boolean; reason?: string;
}
export interface TermEntry { id: number; term: string; translation: string; source: string }
/** DocIR.references 条目（[n] 双向跳转数据源）。 */
export interface RefEntry { index: number; raw?: string; title?: string; arxiv_id?: string; doi?: string }

export interface TranslateHandlers {
  tDelta?: (d: { block_id: string; text: string; format_ok: boolean; done: number; total: number;
                 fidelity_ok?: boolean | null; fidelity_warnings?: FidelityWarning[] | null;
                 alignment?: TranslationAlignment | null }) => void;
  final?: (d: { done: number; total: number; cached: number; failed: number; format_bad: number; stopped?: boolean }) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
}

/** POST SSE 流式翻译（block 级增量 t_delta → final 统计 → done）。signal 中断整篇翻译。 */
export async function streamTranslate(
  paperId: string,
  body: { lang?: string; page?: number; section?: string; block_ids?: string[];
          include_extras?: boolean },
  on: TranslateHandlers,
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch(`${API}/api/papers/${encodeURIComponent(paperId)}/translate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) throw await httpError(resp);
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
          if (event === "t_delta") on.tDelta?.(data);
          else if (event === "final") on.final?.(data);
          else if (event === "error") on.error?.(data);
          else if (event === "done") on.done?.();
        }
      }
      event = "";
    }
  }
}

/** 拉取已缓存译文（可中断续译：重进页面秒出已完成块）。TTL 60s：译文落库后稳定。 */
export async function fetchTranslation(
  paperId: string, lang = "zh"
): Promise<Record<string, TranslationEntry>> {
  try {
    const d = await cachedJSON<{ blocks?: Record<string, TranslationEntry> }>(
      `${API}/api/papers/${encodeURIComponent(paperId)}/translation?lang=${lang}`, 60000);
    return d.blocks ?? {};
  } catch {
    return {};
  }
}

/** 划词翻译：上下文感知短译 + 术语命中。targetLang 与阅读器翻译方向一致（zh=英→中 / en=中→英）。 */
export async function translateSelection(
  text: string, context = "", targetLang: "zh" | "en" = "zh"
): Promise<SelectionResult> {
  const r = await fetch(`${API}/api/translate/selection`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, context, target_lang: targetLang }),
  });
  if (!r.ok) return { translation: "", ok: false };
  return r.json();
}

export async function fetchTerminology(): Promise<TermEntry[]> {
  const r = await fetch(`${API}/api/terminology`, { cache: "no-store" });
  if (!r.ok) return [];
  return (await r.json()).terms ?? [];
}

export async function addTerm(term: string, translation: string): Promise<TermEntry[]> {
  const r = await fetch(`${API}/api/terminology`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ term, translation }),
  });
  if (!r.ok) throw await httpError(r);   // 失败必须 reject：否则 UI 把未入库显示成「已加入」
  return (await r.json()).terms ?? [];
}
