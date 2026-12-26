/** 实体图 → 画布投影（纯函数，GraphRAG 四通道检索 · 图谱页「实体图」模式）：
 *  把 GET /api/kg 的载荷投影成现有 FullGraph 形状，useGraphCanvas 原样复用——
 *  节点大小 = 加权度、颜色 = 实体社区、边粗 = 边权（对数刻度）；边只画共现骨干
 *  （kgBackboneEdges），常显标签取加权度前 KG_LABEL_TOP 个。
 *  paper_id 字段承载实体 id、title 承载实体名（画布只认这两个键）；label 直出实体名。 */
import type { CanvasLayoutOpts } from "./useGraphCanvas";
import type { FullGraph, GraphEdgeW, GraphNode, KgEdge, KgEntityType, KgNode, KgPayload } from "@/lib/api";

export type GraphMode = "citation" | "kg" | "claims";

export const KG_TYPE_LABEL: Record<KgEntityType, string> = {
  method: "方法", model: "模型", dataset: "数据集", task: "任务", metric: "指标", other: "其他",
};
/** 筛选行顺序：与后端 types 数组同序（方法 / 模型 / 数据集 / 任务 / 指标 / 其他） */
export const KG_TYPE_ORDER: KgEntityType[] = ["method", "model", "dataset", "task", "metric", "other"];
export const KG_SOURCE_LABEL: Record<KgNode["source"], string> = {
  seed: "种子词表", rule: "规则发现", llm: "模型抽取",
};
export const KG_SUMMARY_LABEL: Record<KgPayload["communities"][number]["summary_status"], string> = {
  pending: "摘要待生成", done: "已生成", unavailable: "暂不可用（LLM 未配置 / 不可用）", failed: "生成失败",
};

const LABEL_MAX = 24;
/** 画布骨干：每个实体选出最强的 k 条共现边，取并集（类型化关系全保留）。
 *  20 篇库的 top-150 实体之间共现边 3372 条，全画是一团黑线、标签互相压住；骨干只留骨架。 */
export const KG_BACKBONE_K = 3;
/** 常显标签的实体数（按加权度取前 N；其余是无字节点，点击 / 放大后再看） */
export const KG_LABEL_TOP = 45;
/** 实体图的力导向参数：骨干图边少、带 hub，沿用引用图的 linkDistance 130 / -400 会把图摊到
 *  几千像素（适配视口后节点只剩几像素）；缩短链长、减弱斥力让社区成簇。 */
export const KG_CANVAS_LAYOUT: CanvasLayoutOpts = {
  linkDistance: 30, nodeStrength: -60, nodeSpacing: 14, distanceMax: 160, edgeStrength: 0.4,
};

/** 画布边集 = 全部类型化关系 + 各实体权重最高的 k 条共现边（并集：hub 会多于 k 条）。并列按端点 id 定序，结果稳定。 */
export function kgBackboneEdges(edges: KgEdge[], k = KG_BACKBONE_K): KgEdge[] {
  const typed = edges.filter((e) => e.relation !== "cooccur");
  const byNode = new Map<string, KgEdge[]>();
  for (const e of edges) {
    if (e.relation === "cooccur") {
      for (const id of [e.src, e.dst]) {
        const arr = byNode.get(id) ?? [];
        arr.push(e);
        byNode.set(id, arr);
      }
    }
  }
  const picked = new Set<KgEdge>();
  for (const arr of byNode.values()) {
    arr.sort((a, b) => b.weight - a.weight || `${a.src}${a.dst}`.localeCompare(`${b.src}${b.dst}`));
    for (const e of arr.slice(0, k)) picked.add(e);
  }
  return [...typed, ...picked];
}

/** 各类型实体数（筛选行的计数；载荷只含画布内的 top-N 实体，计数口径同为画布内）。 */
export function kgTypeCounts(payload: KgPayload): Record<KgEntityType, number> {
  const out = { method: 0, model: 0, dataset: 0, task: 0, metric: 0, other: 0 };
  for (const n of payload.nodes) out[n.type] += 1;
  return out;
}

/** 筛选行的一次点击：shown = 仍显示的类型（null = 未筛选、全显示）。
 *  取消一类 → 记下其余类；重新勾满 → 回到 null（与「未筛选」同态，请求参数不残留）。 */
export function toggleKgShown(shown: KgEntityType[] | null, t: KgEntityType): KgEntityType[] | null {
  const cur = shown ?? [...KG_TYPE_ORDER];
  const next = cur.includes(t) ? cur.filter((x) => x !== t) : [...cur, t];
  return next.length === KG_TYPE_ORDER.length ? null : next;
}

export function parseKgTypes(raw: string | null | undefined): Set<KgEntityType> | null {
  const got = new Set<KgEntityType>((raw ?? "").split(",").map((s) => s.trim().toLowerCase() as KgEntityType)
    .filter((t) => KG_TYPE_ORDER.includes(t)));
  return got.size ? got : null;
}

export function filterKgNodes(payload: KgPayload, types: Set<KgEntityType> | null): KgNode[] {
  return types ? payload.nodes.filter((n) => types.has(n.type)) : payload.nodes;
}

export function toggleKgType(sel: readonly KgEntityType[], t: KgEntityType): KgEntityType[] {
  return sel.includes(t) ? sel.filter((x) => x !== t) : [...sel, t];
}

/** 实体名 → 画布标签：只做长度截断，不走标题缩写（「learning rate warmup」不能被砍成「learning rate」）。 */
export function kgLabel(name: string): string {
  const s = name.replace(/\s+/g, " ").trim();
  return s.length > LABEL_MAX ? `${s.slice(0, LABEL_MAX - 1)}…` : s;
}

/** 边权 → 画布线宽刻度（0..1.2；≥1.0 走强边色）：共现次数取对数铺开，类型化关系给 0.4 的下限保证可见。 */
export function kgEdgeScale(weight: number, maxWeight: number, relation: string): number {
  if (!(weight > 0)) return 0;
  const w = relation === "cooccur" ? Math.log1p(weight) / Math.log1p(Math.max(1, maxWeight)) : 0;
  return Math.round(Math.max(relation === "cooccur" ? 0.05 : 0.4, Math.min(1.2, w * 1.2)) * 1000) / 1000;
}

export function projectKg(payload: KgPayload, types: Set<KgEntityType> | null): FullGraph {
  const kept = filterKgNodes(payload, types);
  const ids = new Set(kept.map((n) => n.id));
  const edges = kgBackboneEdges(payload.edges.filter((e) => ids.has(e.src) && ids.has(e.dst)));
  const linked = new Set<string>(edges.flatMap((e) => [e.src, e.dst]));
  // 过滤后没有任何边的实体不进画布（d3-force 会把孤立节点甩到几千像素外把图撑爆）
  const nodes = kept.filter((n) => linked.has(n.id));
  const maxDeg = Math.max(1, ...nodes.map((n) => n.degree));
  const maxW = Math.max(1, ...edges.map((e) => (e.relation === "cooccur" ? e.weight : 0)));
  // 常显标签按加权度排序取前 N（空串 = 不出字，画布不会回退到标题缩写）
  const labelled = new Set([...nodes].sort((a, b) => b.degree - a.degree).slice(0, KG_LABEL_TOP)
    .map((n) => n.id));
  return {
    backend: "kg",
    edge_count: edges.length,
    external_count: 0,
    nodes: nodes.map((n): GraphNode & { label: string; type: KgEntityType; source: KgNode["source"] } => ({
      paper_id: n.id, title: n.name, label: labelled.has(n.id) ? kgLabel(n.name) : "",
      pagerank: 0.02 + 0.14 * (n.degree / maxDeg),
      in_degree: n.paper_count, out_degree: n.mention_count, betweenness: 0,
      year: null,
      community: n.community,   // -1 = 未划分（社区不足 / 孤立分量）：画布按「无社区」处理
      role: "",
      type: n.type, source: n.source,
    })),
    edges: edges.map((e): GraphEdgeW => ({
      source: e.src, target: e.dst, weight: kgEdgeScale(e.weight, maxW, e.relation), examples: [],
    })),
    communities: payload.communities.map((c) => ({ id: c.id, size: c.member_count, top_paper: c.label })),
    modularity: null,
    insights: { cornerstone: [], peripheral: [] },
  };
}

/** 信息条的事实数字（与后端 stats 同口径；未构建时如实说明，不编造 0）。 */
export function kgFacts(payload: KgPayload | null): { label: string; title?: string }[] {
  if (!payload) return [];
  const s = payload.stats;
  if (!s.built) {
    return [{ label: "实体图尚未构建", title: "入库后后台自动构建；也可运行 scripts/build_kg.py" }];
  }
  const src = s.by_source ?? {};
  const out = [
    { label: `${payload.nodes.length} 实体 · ${payload.edges.length} 关系`,
      title: `库内共 ${s.entities} 个实体，画布按加权度取前 ${payload.nodes.length + s.isolated_dropped}`
        + `（孤立 ${s.isolated_dropped} 个不进画布）；边只画共现骨干（每实体最强 ${KG_BACKBONE_K} 条）与全部类型化关系` },
    { label: `${payload.communities.length} 实体社区`, title: "实体共现图上的 Louvain 划分；社区摘要见实体抽屉" },
    { label: `覆盖 ${s.papers} 篇论文` },
    { label: `来源：种子 ${src.seed ?? 0} · 规则 ${src.rule ?? 0} · 模型 ${src.llm ?? 0}`,
      title: "种子词表（人工）> 模型抽取（LLM 二档）> 规则发现（提示语投票，类型可信度有限）" },
  ];
  if (s.communities) out.push({ label: `社区摘要 ${s.communities_summarized}/${s.communities}` });
  return out;
}
