/**
 * E2E 环境共享工具（T2-4）：论文选择 + 严格模式。
 *
 * E2E_STRICT=1（验收门禁口径）：语料不满足 → 0-preflight 直接 FAIL；
 * 默认（开发口径）：缺数据仍按各用例的 test.skip 如实跳过——跳过清单由
 * preflight 的报告一次性给出，不再散落在 19 个用例里各自静默。
 *
 * E2E_PAPER_ID / E2E_ATTENTION_ID：显式指定目标论文（换库/演示复跑不猜 papers[0]）。
 * E2E_API_BASE：接口基址覆盖——8100 被旧实例占用、不想重启时，
 * 另起一套新代码接口 + 指向它的前端（NEXT_PUBLIC_API_BASE）复跑用例。
 * E2E_API_PORT：E2E_API_BASE 未设时的端口（默认 8100；与 playwright.config.ts 的 webServer 端口一致）。
 */
import { expect } from "@playwright/test";

export const API = process.env.E2E_API_BASE
  || `http://localhost:${process.env.E2E_API_PORT || "8100"}`;
export const STRICT = process.env.E2E_STRICT === "1";

export async function firstPaperId(): Promise<string> {
  if (process.env.E2E_PAPER_ID) return process.env.E2E_PAPER_ID;
  const r = await fetch(`${API}/api/papers`);
  const j = await r.json();
  return j.papers?.[0]?.id ?? "";
}

export async function attentionPaperId(): Promise<string> {
  if (process.env.E2E_ATTENTION_ID) return process.env.E2E_ATTENTION_ID;
  const r = await fetch(`${API}/api/papers`);
  const j = await r.json();
  const hit = j.papers?.find((p: { title?: string }) =>
    (p.title ?? "").includes("Attention"));
  return hit?.id ?? j.papers?.[0]?.id ?? "";
}

/** 语料体检项：id → (ok, 说明)。preflight 全部跑；非严格模式下只报告。 */
export async function corpusChecks(): Promise<Record<string, { ok: boolean; note: string }>> {
  const out: Record<string, { ok: boolean; note: string }> = {};
  // 1) API 健康
  try {
    const h = await (await fetch(`${API}/api/health`)).json();
    out.api_health = { ok: h.status === "ok", note: `llm=${h.llm?.available} papers=${h.papers}` };
  } catch (e) {
    out.api_health = { ok: false, note: `API 不可达：${e}` };
    return out;
  }
  const papers = (await (await fetch(`${API}/api/papers`)).json()).papers ?? [];
  out.papers_present = { ok: papers.length > 0, note: `${papers.length} 篇` };
  const dense = papers
    .filter((p: { page_count?: number }) => (p.page_count ?? 0) > 50)
    .sort((a: { page_count?: number }, b: { page_count?: number }) =>
      (b.page_count ?? 0) - (a.page_count ?? 0))[0];
  out.dense_paper = { ok: !!dense, note: dense ? `${dense.title} (${dense.page_count}p)` : "无 >50 页论文" };
  const attention = papers.find((p: { title?: string }) => (p.title ?? "").includes("Attention"));
  out.attention_paper = { ok: !!attention, note: attention?.title ?? "无 Attention 论文" };
  if (!dense) return out;
  // 2) 密页（双语滚动同步 ①⑨ 依赖）
  let bestBlocks = 0;
  const pageBlockIds: string[] = [];
  for (const p of [10, 20, 40, 60, 80]) {
    const resp = await fetch(`${API}/api/papers/${dense.id}/docir?page=${p - 1}`);
    if (!resp.ok) continue;
    const docir = await resp.json();
    const blocks: { id: string }[] = docir.blocks ?? [];
    bestBlocks = Math.max(bestBlocks, blocks.length);
    pageBlockIds.push(...blocks.map((b) => b.id));
  }
  out.dense_blocks = { ok: bestBlocks >= 12, note: `最密页 ${bestBlocks} 块（需 ≥12）` };
  // 3) 缓存译文：查译文缓存接口。阅读器是拉 /translation 叠加显示的，DocIR 页载荷里
  //    块的 translation 字段后端从不填充——按该字段统计恒为 0，严格模式下必红。
  let translated = 0;
  try {
    const tr = await (await fetch(`${API}/api/papers/${dense.id}/translation?lang=zh`)).json();
    const cached = new Set(Object.keys(tr?.blocks ?? {}));
    translated = pageBlockIds.filter((id) => cached.has(id)).length;
  } catch { /* 缓存接口不可用：按 0 块计，照常判不满足 */ }
  out.translated_blocks = { ok: translated > 0, note: `密页缓存译文 ${translated} 块（⑥⑦ 依赖；无则先跑一次双语视图）` };
  return out;
}

/** 供 0-preflight 使用：严格模式失败、宽松模式报告。 */
export function applyPreflight(checks: Record<string, { ok: boolean; note: string }>): void {
  const bad = Object.entries(checks).filter(([, v]) => !v.ok);
  const report = bad.map(([k, v]) => `${k}: ${v.note}`).join("；") || "全部满足";
  if (STRICT) {
    for (const [k, v] of Object.entries(checks)) {
      expect(v.ok, `E2E_STRICT：${k} 未满足（${v.note}）`).toBe(true);
    }
  } else if (bad.length) {
    console.warn(`[preflight] 宽松模式，以下项不满足（相关用例将如实跳过）：${report}`);
  }
}
