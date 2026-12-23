/** 实体图域 API（GraphRAG 层 2 / 层 3，四通道检索）：GET /api/kg 载荷与实体详情，只读。
 *  节点 = 方法 / 模型 / 数据集 / 任务 / 指标类文献实体；边 = 块内共现 + 类型化关系；
 *  communities = 实体社区（Louvain）及其摘要状态。数据来自后台构建，这里不触发任何写操作。 */
import { cachedJSON } from "@/lib/data-cache";

import { API } from "./client";

export type KgEntityType = "method" | "model" | "dataset" | "task" | "metric" | "other";
export type KgEntitySource = "seed" | "rule" | "llm";
export type KgSummaryStatus = "pending" | "done" | "unavailable" | "failed";

export interface KgNode {
  id: string;                      // kge_ + 归一键哈希（重建幂等）
  name: string;
  type: KgEntityType;
  aliases: string[];
  description: string;             // LLM 二档的一句话说明；空 = 未生成
  source: KgEntitySource;
  paper_count: number;             // 提及论文数
  mention_count: number;
  degree: number;                  // 加权度（画布节点大小）
  community: number;               // 实体社区 id；-1 = 未划分
}

export interface KgEdgeEvidence { chunk_id: string; paper_id: string; page: number }

export interface KgEdge {
  src: string; dst: string;
  relation: string;                // cooccur | uses | evaluated_on | compares | proposes | improves | instance_of
  weight: number;
  evidence: KgEdgeEvidence[];
  source: string;
}

export interface KgAnchor { page: number; section_path: string; paper_id: string; chunk_id?: string }

export interface KgCommunity {
  id: number;
  label: string;                   // 加权度 top-3 实体名（规则，立即可用）
  member_count: number;
  papers: number;
  year_span: number[];
  summary_status: KgSummaryStatus;
  summary: string;                 // [E#] 强制引用的中文综述（done 时非空）
  anchors: Record<string, KgAnchor>;
  members: string[];
}

export interface KgStats {
  built: boolean;
  entities: number; mentions: number; edges: number; papers: number;
  adjacency: Record<string, number>;
  by_source: Record<string, number>;
  by_type: Record<string, number>;
  llm_status: Record<string, number>;
  communities: number; communities_summarized: number;
  built_at: number | null;
  entities_total: number; entities_in_scope: number; isolated_dropped: number;
}

export interface KgPayload {
  nodes: KgNode[];
  edges: KgEdge[];
  communities: KgCommunity[];
  stats: KgStats;
  types: KgEntityType[];
  cached?: boolean;
  cache_age?: number;
}

export interface KgEntityPaper { id: string; title: string; pub_year: number; mentions: number }

export interface KgNeighbor extends KgNode {
  relation: string; weight: number; direction: "in" | "out";
}

export interface KgEntityChunk {
  chunk_id: string; paper_id: string; page: number; section_path: string; kind: string; n: number;
  block_ids: string[]; text: string;
}

export interface KgEntityDetail extends KgNode {
  papers: KgEntityPaper[];
  neighbors: KgNeighbor[];
  chunks: KgEntityChunk[];
  community_info: {
    community_id: number; label: string; summary: string; summary_status: KgSummaryStatus; member_count: number;
  } | null;
}

/** 实体图载荷。paperIds 缺省 = 全库；topN 按加权度取前 N（后端 1..1000）；type 逗号分隔（可空）。 */
export async function fetchKg(opts: { paperIds?: string[]; topN?: number; type?: string } = {}): Promise<KgPayload> {
  const q = new URLSearchParams();
  if (opts.paperIds?.length) q.set("paper_ids", opts.paperIds.join(","));
  if (opts.topN) q.set("top_n", String(opts.topN));
  if (opts.type) q.set("type", opts.type);
  const qs = q.toString();
  // TTL 120s：与引用图谱同口径（服务端另有 300s TTL + data_revision 失效）
  return cachedJSON<KgPayload>(`${API}/api/kg${qs ? `?${qs}` : ""}`, 120000);
}

export async function fetchKgEntity(entityId: string): Promise<KgEntityDetail> {
  return cachedJSON<KgEntityDetail>(`${API}/api/kg/entity/${encodeURIComponent(entityId)}`, 120000);
}
