/** 论文域 API（R10 自 api.ts 逐字迁出）：列表/详情/族视图 / DocIR 按需读取 /
 *  模块一 CRUD·批量上传·去重决策 / 全文搜索。写路径统一失效 data-cache。 */
import { cachedJSON, invalidate as _invalidate } from "@/lib/data-cache";

import { API, httpError } from "./client";

/** 去重预警（双向 pending；direction=new 为新上传侧 / existing 为库中既有侧）。 */
export interface DedupAlert {
  id: string;
  score: number;
  breakdown: Record<string, number | boolean>;
  reason: string;
  direction: "new" | "existing";
  other_paper_id: string;
  other_title: string;
  other_version: string;
  /** 旧口径别名（兼容既有断言/展示） */
  duplicate_of: string;
  title: string;
}

/** 双模式：paper=学术文献（专业模式）| general=普通文档（普通模式，教材/报告等）。 */
export type DocType = "paper" | "general";

export interface Paper {
  id: string;
  title: string;
  arxiv_id: string;
  page_count: number;
  version?: string;
  supersedes: string;
  superseded_by?: string;
  family_id?: string;
  status?: "active" | "archived";
  abstract?: string;
  authors?: { name: string; affiliation: string }[];
  venue?: string;
  year?: number;
  doi?: string;
  meta_source?: string;
  doc_type?: DocType;      // 缺省视为 paper（旧数据兼容）
  parsed: boolean;
  docir_path: string;
  created_at: number;
  references_count?: number;
  /** 最近一次解析任务（列表可选载荷）：本地任务表只在内存里，离开页面/刷新后为空——
   *  未解析论文用它兜底显示进度与失败原因（15a）。 */
  last_job?: Job;
  dedup_alert?: DedupAlert;
  dedup_alerts?: DedupAlert[];
}

export interface PaperMeta {   // DocIR meta（outline 载荷），文献信息卡数据源
  title?: string;
  authors?: { name: string; affiliation: string }[];
  abstract?: string;
  venue?: string;
  year?: number;
  doi?: string;
  arxiv_id?: string;
  meta_source?: string;
  appendix?: { start_page: number; sections: string[] };
}

export interface Job {
  id: string;
  status: "queued" | "running" | "done" | "error" | "cancel_requested" | "cancelled";
  progress: number;
  message: string;
}

export interface Health {
  status: string;
  llm: { configured: boolean; available: boolean; provider: string; model: string };
  dense: boolean;
  papers: number;
}

export async function fetchHealth(): Promise<Health> {
  return cachedJSON<Health>(`${API}/api/health`, 5000);
}

export async function listPapers(
  includeArchived = false, docType?: DocType
): Promise<Paper[]> {
  const p = new URLSearchParams();
  if (includeArchived) p.set("include_archived", "1");
  if (docType) p.set("doc_type", docType);
  const q = p.toString() ? `?${p.toString()}` : "";
  // TTL 4s：AppShell 6s 轮询与首页/图谱页/阅读器共享一份内存数据，
  // 过期后经服务端 ETag 重验证（no-cache，304 免下载）
  const d = await cachedJSON<{ papers: Paper[] }>(`${API}/api/papers${q}`, 4000);
  return d.papers;
}

/** 族视图（union-find 版本链）：canonical=族内最新 active；versions 按版本号升序。 */
export interface FamilyVersion {
  id: string;
  title: string;
  version: string;
  arxiv_id: string;
  status: "active" | "archived";
  page_count: number;
  pending_alerts: number;
  created_at: number;
}

export interface FamilyGroup {
  family_id: string;
  canonical_id: string;
  canonical_title: string;
  canonical_version: string;
  pending_alerts: number;
  versions: FamilyVersion[];
}

export async function fetchFamilies(): Promise<FamilyGroup[]> {
  try {
    const d = await cachedJSON<{ families?: FamilyGroup[] }>(`${API}/api/families`, 15000);
    return Array.isArray(d?.families) ? d.families : [];
  } catch {
    return [];                                // 旧后端/降级时端点可能不存在
  }
}

export async function getPaper(id: string): Promise<Paper> {
  return cachedJSON<Paper>(`${API}/api/papers/${encodeURIComponent(id)}`, 20000);
}

// ---------------- DocIR 按需读取（阅读器页缓存 + 相邻页预取的数据底座） ----------------
// TTL 10min：DocIR 仅在 reparse 时变化（reparsePaper 已失效本组缓存）；
// 服务端另有 mtime 键缓存与 ETag 重验证，翻页不再全量读盘/下载。
// 载荷类型由调用方（reader 页本地 DocIR 类型）实例化泛型给出。

/** 阅读器大纲载荷（meta/toc/references/figures/pages，几 KB）。 */
export async function fetchDocirOutline<T>(paperId: string): Promise<T> {
  return cachedJSON<T>(
    `${API}/api/papers/${encodeURIComponent(paperId)}/docir?outline=1`, 600000);
}

/** 按页正文（page 为 0 基页码，与后端一致）。 */
export async function fetchDocirPage<T>(paperId: string, page0: number): Promise<T> {
  return cachedJSON<T>(
    `${API}/api/papers/${encodeURIComponent(paperId)}/docir?page=${page0}`, 600000);
}

// ---------------- 模块一：CRUD / 批量上传 / 去重决策 / DiffLens ----------------

export interface UploadResult {
  paper_id?: string;
  job_id?: string | null;
  dedup?: "exact_file" | null;
  existing_title?: string;
}

/** 单文件上传（XHR 带字节进度，onProgress 0~1）。docType 决定文档归属模式。
 *  120s 超时：无超时的 XHR 遇网络停滞永不落定，会把顺序上传队列整条卡死。 */
export function uploadPaperWithProgress(
  file: File, onProgress: (frac: number) => void, docType: DocType = "paper"
): Promise<UploadResult> {
  return new Promise<UploadResult>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API}/api/papers`);
    xhr.timeout = 120_000;
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try { resolve(JSON.parse(xhr.responseText) as UploadResult); }
        catch { reject(new Error(`HTTP ${xhr.status}`)); }
        return;
      }
      // 统一错误口径（httpError）：detail 数组（FastAPI 校验错误）拼接 msg，
      // HTML 错误页兜底——不再出现「[object Object]」
      httpError(new Response(xhr.responseText, { status: xhr.status || 599 }))
        .then(reject, () => reject(new Error(`HTTP ${xhr.status}`)));
    };
    xhr.ontimeout = () => reject(new Error("上传超时：120 秒无响应，请检查网络后重试"));
    xhr.onerror = () => reject(new Error("网络错误"));
    const fd = new FormData();
    fd.append("file", file);
    fd.append("doc_type", docType);
    xhr.send(fd);
  }).then((res) => {
    _invalidate("api/papers");               // 新文献入库 → 列表/族视图缓存失效
    _invalidate("api/families");
    return res;
  });
}

export interface BatchItemResult {
  filename: string;
  paper_id?: string;
  job_id?: string | null;
  dedup?: string | null;
  existing_title?: string;
  error?: string;
}

/** 批量上传（后端逐文件独立处理，单个失败不影响其他）。docType 决定文档归属模式。 */
export async function batchUploadPapers(
  files: File[], onProgress?: (done: number, total: number, item: BatchItemResult) => void,
  docType: DocType = "paper"
): Promise<BatchItemResult[]> {
  const fd = new FormData();
  for (const f of files) fd.append("files", f);
  fd.append("doc_type", docType);
  const r = await fetch(`${API}/api/papers/batch`, { method: "POST", body: fd });
  if (!r.ok) throw await httpError(r);
  const data = await r.json();
  data.results.forEach((item: BatchItemResult, i: number) =>
    onProgress?.(i + 1, data.results.length, item));
  _invalidate("api/papers");
  _invalidate("api/families");
  return data.results;
}

export async function deletePaper(id: string): Promise<{ deleted: string; title: string }> {
  const r = await fetch(`${API}/api/papers/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const out = await r.json();
  _invalidate("api/papers");                // 级联删除 → 全部列表/详情缓存失效
  _invalidate("api/families");
  _invalidate("api/graph");
  return out;
}

export async function renamePaper(id: string, title: string): Promise<{ id: string }> {
  const r = await fetch(`${API}/api/papers/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  if (!r.ok) throw await httpError(r);
  const out = await r.json();
  _invalidate("api/papers");
  return out;
}

export async function restorePaper(id: string): Promise<{ id: string; status: string }> {
  const r = await fetch(`${API}/api/papers/${encodeURIComponent(id)}/restore`, { method: "POST" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const out = await r.json();
  _invalidate("api/papers");
  _invalidate("api/families");
  return out;
}

export async function reparsePaper(id: string): Promise<{ paper_id: string; job_id: string }> {
  const r = await fetch(`${API}/api/papers/${encodeURIComponent(id)}/reparse`, { method: "POST" });
  if (!r.ok) throw await httpError(r);
  const out = await r.json();
  _invalidate("docir");                     // DocIR 将被重写 → 页缓存/大纲缓存失效
  _invalidate("api/papers");
  return out;
}

export async function cancelJob(jobId: string): Promise<Job> {
  const r = await fetch(`${API}/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export type DedupDecision = "cover" | "keep" | "coexist";

export interface DecisionResult {
  decision: DedupDecision;
  new: { id: string; title: string; status: string; supersedes: string; superseded_by: string; family_id: string };
  target: { id: string; title: string; status: string; supersedes: string; superseded_by: string; family_id: string };
  diff_available: boolean;
}

/** 去重三态决策：cover=旧归档（新接管）/ keep=新归档（保留既有）/ coexist=并存。 */
export async function dedupDecision(
  paperId: string, decision: DedupDecision, targetId: string
): Promise<DecisionResult> {
  const r = await fetch(`${API}/api/papers/${encodeURIComponent(paperId)}/dedup-decision`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision, target_id: targetId }),
  });
  if (!r.ok) throw await httpError(r);
  const out = await r.json();
  _invalidate("api/papers");               // 软归档/族变更 → 列表/族视图失效
  _invalidate("api/families");
  return out;
}

// ---------------- 模块三 D：全文搜索 ----------------

/** 全文搜索命中（snippet 为纯文本，前端自行 <mark> 高亮）。 */
export interface SearchHit {
  chunk_id: string; page: number; section_path: string;
  snippet: string; score: number; block_ids: string[];
}

/** GET /papers/{id}/search：FTS5 chunk 级全文检索（跨页跳转用 block_ids[0]）。 */
export async function searchPaper(
  paperId: string, q: string, topK = 10
): Promise<{ results: SearchHit[]; total: number }> {
  const r = await fetch(
    `${API}/api/papers/${encodeURIComponent(paperId)}/search`
    + `?q=${encodeURIComponent(q)}&top_k=${topK}`,
    { cache: "no-store" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
