/** 论断图域 API（V2 论断图谱）：GET /api/claims 清单 / 单节点详情 / 冲突面，只读。
 *  节点 = 论断 claim（归一文本 + 极性），边 = supports/contradicts/extends/replicates；
 *  图谱页「论断图」模式消费，不进检索通道（后端约定）。数据来自入库期后台抽取，这里不触发写操作。 */
import { cachedJSON } from "@/lib/data-cache";

import { API } from "./client";

/** 极性（db schema：positive/negative/qualified；否定句绝不并入正句） */
export type ClaimPolarity = "positive" | "negative" | "qualified";
export type ClaimRelation = "supports" | "contradicts" | "extends" | "replicates";
/** 关系来源：rule=规则口径（如实标），llm=模型判定 */
export type ClaimRelationSource = "rule" | "llm";
/** 证据核查状态（claim_evidence.status 注释：supported/needs_check/unsupported/absent） */
export type ClaimEvidenceStatus = "supported" | "needs_check" | "unsupported" | "absent" | "";

/** 论断清单项（GET /api/claims 的 claims[] 列口径） */
export interface ClaimItem {
  id: string;                      // clm_<12hex>（text_norm+scope+polarity 确定性哈希）
  text_norm: string;               // 归一化原文（画布标签 / 抽屉标题）
  polarity: ClaimPolarity;
  paper_id: string;                // 首证据归属
  support_count: number;
  conflict_count: number;
  last_seen: number;
}

/** 论断证据链的一条（稳定 chunk_id，可直达阅读器页码） */
export interface ClaimEvidence {
  chunk_id: string;
  paper_id: string;
  page: number | null;
  quote: string;
  status: ClaimEvidenceStatus;
  artifact_id: string;
  seen_at: number;
}

/** 出边 / 入边（claim_edges 列口径；方向由 edges_out/edges_in 两个桶隐含） */
export interface ClaimEdgeOut { dst_claim_id: string; relation: ClaimRelation; confidence: number; relation_source: ClaimRelationSource }
export interface ClaimEdgeIn { src_claim_id: string; relation: ClaimRelation; confidence: number; relation_source: ClaimRelationSource }

/** 论断节点详情（GET /api/claims/{id} 直接返回对象本体，不存在 404——无外层包装） */
export interface ClaimDetail extends ClaimItem {
  scope: string;                   // paper/experiment/dataset（抽取期缺省空）
  first_seen: number;
  artifact_id: string;
  thread_id: string;
  evidence: ClaimEvidence[];
  edges_out: ClaimEdgeOut[];
  edges_in: ClaimEdgeIn[];
  aliases: string[];               // 近似合并账本（alias_hash）
}

/** 冲突面一条：contradicts 边 + 双方论断文本与论文（GET /api/claims/conflicts） */
export interface ClaimConflict {
  src_claim_id: string;
  dst_claim_id: string;
  confidence: number;
  relation_source: ClaimRelationSource;
  src_text: string;
  dst_text: string;
  src_paper: string;
  dst_paper: string;
}

const clampLimit = (n: number | undefined): number => Math.min(Math.max(n ?? 200, 1), 200);

/** 论断清单。paperIds 缺省 = 全库；后端只收单个 paper_id（claims_routes.list_all）：
 *  恰好选一篇走服务端过滤，多篇由投影层按所选清单过滤（limit 上限 200，与后端护栏一致）。 */
export async function fetchClaims(opts: { paperIds?: string[]; q?: string; limit?: number } = {}): Promise<ClaimItem[]> {
  const q = new URLSearchParams();
  if (opts.paperIds?.length === 1) q.set("paper_id", opts.paperIds[0]);
  if (opts.q) q.set("q", opts.q);
  q.set("limit", String(clampLimit(opts.limit)));
  const qs = q.toString();
  // TTL 120s：与引用图谱 / 实体图同口径
  const j = await cachedJSON<{ claims: ClaimItem[] }>(`${API}/api/claims${qs ? `?${qs}` : ""}`, 120000);
  return j.claims ?? [];
}

/** 论断节点详情：论断 + 全部证据 + 出边/入边 + 近似合并账本（抽屉懒加载）。 */
export async function fetchClaim(claimId: string): Promise<ClaimDetail> {
  return cachedJSON<ClaimDetail>(`${API}/api/claims/${encodeURIComponent(claimId)}`, 120000);
}

/** 冲突面：contradicts 边 + 双方论断文本（图谱页冲突清单分区；limit 上限 200）。 */
export async function fetchClaimConflicts(limit?: number): Promise<ClaimConflict[]> {
  const j = await cachedJSON<{ conflicts: ClaimConflict[] }>(
    `${API}/api/claims/conflicts?limit=${clampLimit(limit)}`, 120000);
  return j.conflicts ?? [];
}
