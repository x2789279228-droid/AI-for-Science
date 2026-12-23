/** Trace 回放与健康报告域 API（R10 自 api.ts 逐字迁出）：
 *  /api/qa/*（回放/最近问答）+ /api/health-report（健康中心聚合）。
 *  QaTrace / TLEvent 等协议类型在 types.ts。 */
import { API } from "./client";
import type { QaTrace } from "./types";

export interface HealthScore {
  value: number;
  weight: number;
  formula: string;
  raw?: Record<string, unknown>;
  n?: number;
  ci?: [number, number] | null;
  /** 2026-12-22：degraded = 低于底线 / 关键校验缺席（只标记，不改数）。 */
  state?: "ok" | "degraded";
  /** 计量单位：attempt | claim | question | paper | request | alert。 */
  unit?: string;
}

/** 当日健康快照（health_snapshots，按日 upsert；total 为空 = 样本不足或置灰）。
 *  文件内类型，不对外导出（lib/api 的公开导出名由 api-surface 测试钉住）。 */
interface HealthSnapshot {
  date: string;
  ts: number;
  total: number | null;
  runtime_total: number | null;
  coverage: number | null;
  git_head: string;
  insufficient: boolean;
  greyed: boolean;
  scores: Record<string, { value?: number | null; n?: number | null; state?: string }>;
  alerts: unknown[];
}

/** 环比：最近一条有总分的快照 vs ≥7 天前最近一条有总分的快照。 */
interface HealthChange {
  delta: number | null;
  regression: boolean;
  drivers?: { key: string; delta_value: number; impact: number }[];
  reason?: string;
  ref_date?: string;
  cur_date?: string;
  from?: number | null;
  to?: number | null;
  git_head?: string[];
}

export interface HealthReport {
  total: number | null;
  runtime_total: number;
  cap: number | null;
  cap_applied: boolean;
  insufficient: boolean;
  insufficient_reason: string;
  window: { days: number; cutoff: number; min_traces: number; traces: number };
  weights: Record<string, number>;
  missing: string[];
  scores: Record<string, HealthScore>;
  samples: {
    traces: number; failed: number; resumable?: number;
    /** 2026-12-22：尚无结局的轨迹（可恢复中断 + 运行中）、拒答与回答率——只披露不计分。 */
    running?: number; pending?: number; refusals?: number;
    refusal_rate?: number | null; answer_rate?: number | null;
    answered: number;
    /** 真没答出（终态失败 + 空答）；拒答与尚无结局的不在其中。 */
    no_answer: number;
    modes: Record<string, number>; jobs: number; jobs_failed: number;
    llm_calls: number; llm_errors: number; llm_error_rate: number | null;
  };
  trace: { samples: number; claims: Record<string, number>;
           verifier_pass: number; verifier_fail: number; plans: number; replans: number;
           modes: Record<string, number>;
           unchecked?: number; unchecked_ratio?: number | null;
           judge_skipped_traces?: number; invalid_citation_traces?: number };
  qa_perf: { count: number; avg_latency_ms: number; p50_ms: number | null;
             p95_ms: number | null; error_rate: number | null;
             slo_ms?: [number, number];
             /** [P(整轮 ≤ SLO 典型), P(≤ SLO 深度)]；样本 <20 为 null。 */
             attainment?: [number, number] | null;
             slowest?: { q: string; ms: number }[];
             by_mode?: Record<string, { n: number; p50_ms: number | null;
                                       p95_ms: number | null }> };
  parse: { value: number | null; page_weighted: number | null;
           parse_success?: number | null;
           quality_coverage: number | null; mean_text_coverage: number | null;
           mean_ref_parse: number | null; papers_with_quality: number;
           papers_total: number; scanned_papers: number; parse_fail: number;
           failed_ids?: string[];
           worst_papers?: { id: string; title: string; quality: number; pages: number }[];
           page_total: number } | null;
  dedup: { total: number; pending: number; stale_pending: number; covered: number;
           kept: number; coexisted: number };
  offline: { available: boolean; round?: string; date?: string;
             gates_passed?: number; gates_total?: number; gates_failed?: string[];
             hallucination_rate?: number | null; supported_ratio?: number | null;
             anchor_precision?: number | null; quote_unverified_rate?: number | null;
             recall_at5?: number | null; mrr_at5?: number | null;
             refusal_accuracy?: number | null;
             /** 2026-12-22：轮次口径与时效。 */
             profile?: string; scope?: "full" | "partial"; git_head?: string;
             age_days?: number | null; stale?: boolean; invalid_citation_count?: number;
             retrieval?: { round: string; date: string; value: number;
                           source: "core_recall_at5" | "recall_at5" };
             abstention?: { round: string; date: string; git_head?: string;
                            abstain_ood: number | null; abstain_in_corpus: number | null;
                            counts?: Record<string, [number, number]> } };
  external: { available: boolean; cap?: number | null } & Record<string, unknown>;
  /** 2026-12-22 口径修订新增（全部可选：旧后端的响应仍可渲染）。 */
  caps?: { key: string; value: number; reason: string }[];
  greyed?: boolean;
  greyed_reason?: string;
  validation?: "full" | "partial" | "none";
  offline_dims?: string[];
  states?: Record<string, "ok" | "degraded" | "insufficient" | "absent">;
  coverage?: number | null;
  q_obs?: number | null;
  sensitivity?: { perturbation: number; max_delta: number | null };
  alerts?: { key: string; level: "warn" | "danger"; detail: string }[];
  history?: HealthSnapshot[];
  change?: HealthChange;
  calibration?: {
    judge_kappa: number | null;
    pipeline_kappa: number | null;
    kappa_note: string;
    n?: number | null;
    judge_ci95?: [number, number] | null;
    pipeline_ci95?: [number, number] | null;
    ci_note?: string;
    caveat?: string;
    evaluated_at: string;
    grounded_note: string;
  };
  trend?: { dir: string; time?: string; profile?: string; scope?: "full" | "partial";
            recall_at5: number | null;
            hallucination_rate: number | null; anchor_precision: number | null }[];
  retrieval_health?: {
    dense_vec_coverage: number | null;
    papers_missing_vec: number;
    note: string;
    healthy: boolean;
  };
  /** 模块七：记忆子系统只读披露（不入 7 子分权重，模块明细区展示）。 */
  memory_health?: {
    events: number;
    hypotheses: number;
    hypotheses_active: number;
    active_edges: number;
    stale_events: number;
    llm_extract_share: number | null;
    note: string;
    healthy: boolean;
  } | null;
}

/** 系统健康报告(健康中心页;只读聚合 + 当日快照 upsert,公式随返回值下发)。
 *  signal:页面卸载即中止——晚到的响应不再 setState。 */
export async function fetchHealthReport(signal?: AbortSignal): Promise<HealthReport> {
  const r = await fetch(`${API}/api/health-report`, { cache: "no-store", signal });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export interface QaRecentItem {
  thread_id: string;
  question: string;
  status: string;
  ts: number;
  elapsed?: number;
  claims: { supported: number; needs_check: number; unsupported: number; absent: number };
}

/** 最近问答轻列表(首页工作台左卡;§3.3 唯一后端新增点 /api/qa/recent)。 */
export async function fetchQaRecent(limit = 3): Promise<QaRecentItem[]> {
  const r = await fetch(`${API}/api/qa/recent?limit=${limit}`, { cache: "no-store" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const d = await r.json();
  return Array.isArray(d?.items) ? d.items : [];
}

/** 回放：GET /api/qa/{trace_id}（trace_id = thread_id，含断点续跑并入的完整事件流）。 */
export async function fetchQaTrace(traceId: string): Promise<QaTrace> {
  const r = await fetch(`${API}/api/qa/${encodeURIComponent(traceId)}`, { cache: "no-store" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
