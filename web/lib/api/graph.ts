/** 图谱域 API（R10 自 api.ts 逐字迁出，4.6）：全图/星野只读聚合。
 *  GraphNode 为 types.ts 的原声明合并超集（见 types.ts F13 注）。 */
import { cachedJSON } from "@/lib/data-cache";

import { API } from "./client";
import type { GraphNode } from "./types";

export interface GraphEdgeW {
  source: string; target: string; weight: number;
  year?: number | null;   // 时序生态（第 3 步）：引用方年份
  examples?: { sentence: string; section: string; cls: string; w: number }[];
}
export interface GraphCommunity { id: number; size: number; top_paper: string | null }
export interface GraphInsights {
  cornerstone: GraphNode[]; peripheral: GraphNode[];
  class_stat?: Record<string, number>; mention_count?: number;
}
export interface FullGraph {
  backend: string; edge_count: number; external_count: number;
  nodes: GraphNode[]; edges: GraphEdgeW[]; communities: GraphCommunity[];
  modularity: number | null; insights: GraphInsights;
}

export async function fetchGraph(paperIds?: string[]): Promise<FullGraph> {
  const q = paperIds?.length ? `?paper_ids=${paperIds.join(",")}` : "";
  // TTL 120s：图谱是重计算载荷（服务端另有 300s TTL），批次切换在客户端收敛
  return cachedJSON<FullGraph>(`${API}/api/graph${q}`, 120000);
}

// ---- 子午星图：参考文献星野（背景星层，只读聚合 /api/graph/sky） ----

/** 一颗背景星 = 被 ≥min_cited 篇库内文献共同引用的外部条目（title_norm 聚合）。 */
export interface SkyRef {
  k: string;              // 聚合键（title_norm）
  title: string;
  year: number | null;    // 0 视为未知 → null
  arxiv_id: string;
  doi: string;
  n: number;              // 被多少篇所选论文引用
  cited_by: string[];     // 引用它的所选论文 id 列表
}

export interface GraphSky {
  refs: SkyRef[];
  stats: { papers: number; total_refs: number; multi_cited: number; unresolved: number; min_cited: number };
  cached?: boolean;
  cache_age?: number;
}

export async function fetchGraphSky(paperIds?: string[]): Promise<GraphSky> {
  const q = paperIds?.length ? `?paper_ids=${paperIds.join(",")}` : "";
  return cachedJSON<GraphSky>(`${API}/api/graph/sky${q}`, 120000);
}
