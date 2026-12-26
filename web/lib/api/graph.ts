/** 图谱域 API（R10 自 api.ts 逐字迁出，4.6）：全图/星野只读聚合。
 *  GraphNode 为 types.ts 的原声明合并超集（见 types.ts F13 注）。 */
import { cachedJSON } from "@/lib/data-cache";

import { API } from "./client";
import type { GraphNode } from "./types";

export interface GraphEdgeW {
  source: string; target: string; weight: number;
  year?: number | null;   // 时序生态（第 3 步）：引用方年份
  examples?: { sentence: string; section: string; cls: string; w: number }[];
  /** 论断图（claims 投影）专用：relation = supports/contradicts/extends/replicates；
   *  conflict = 边在冲突面清单里（contradicts），画布走警示色。引用图 / 实体图不设这两个字段。 */
  relation?: string;
  conflict?: boolean;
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
  /** 图谱动态化（社区演化 / 研究谱系 / 主题爆发）；旧后端 / 旧缓存没有该块 → 可选 */
  dynamics?: GraphDynamics;
}

// ---- 图谱动态化（/api/graph 的 dynamics 块；计算结果，非文献证据） ----
/** 演化线：累计快照上经血缘匹配得到的「同一个社区」；活到最后的线 color_index = 最终社区号 */
export interface EvoThread {
  id: number; first_year: number; last_year: number; peak: number; size: number;
  sizes: [number, number][];              // [年份, 规模]
  members: string[];                      // 最后一次出现时的成员
  final_community: number | null;         // null = 中途解散 / 并入其他线
  color_index: number;
  terms: string[];
}
export interface EvoEvent {
  year: number; type: "birth" | "join" | "split" | "merge" | "death";
  thread: number; papers: string[];
  threads?: number[];                     // merge：并入者；death：成员散入哪些线
  children?: number[];                    // split：分出的线
}
export interface EvoTrend {
  trend: "rising" | "stable" | "declining" | null;   // null = 只有一个快照，不判趋势
  first_year: number; first_rank: number; last_rank: number; peak_rank: number;   // 库内相对名次 0~1
}
export interface EvoSnapshot {
  year: number; nodes: number; edges: number; insufficient: boolean;
  modularity: number | null;
  communities: Record<string, number>;    // paper_id → 演化线 id
}
export interface GraphEvolution {
  status: string; years: number[]; isolated: number; n_insufficient: number; caveat: string;
  snapshots: EvoSnapshot[]; threads: EvoThread[]; events: EvoEvent[];
  trends: Record<string, EvoTrend>;
}
export interface LineagePath {
  id: string; kind: "global" | "local" | "key_route";
  papers: string[]; hops: number; weight: number; weight_norm: number;
  years: (number | null)[]; labels: string[];        // labels = 截短的标题
  pivot: string; root: string; front: string; terms: string[];
}
export interface GraphLineage {
  status: string; edge_count: number; cycles_removed: number; max_generation: number;
  paths: LineagePath[];
  network: { nodes: string[]; edges: [string, string][] };   // 全部候选主线的边并集（含分支）
  generations: Record<string, number>; front: string[]; roots: string[]; caveat: string;
}
export interface BurstItem {
  term: string; start: number; end: number; weight: number; level: number;   // level 1 突起 … 3 爆发
  hits: number; docs: number; base: number; share: number;
  series: [number, number][];             // [年份, 命中数]（时间轴全年）
  still_active: boolean; related: string[];
}
export interface GraphBursts {
  status: string; corpus: { docs: number; years: number[]; terms: number };
  items: BurstItem[];
  timeline: { year: number; docs: number; terms: string[] }[];
  caveat: string;
}
export interface GraphDynamics {
  status: string;
  sub_status: { evolution: string; lineage: string; bursts: string };
  evolution: GraphEvolution | null; lineage: GraphLineage | null; bursts: GraphBursts | null;
  caveats: string[];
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
