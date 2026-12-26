/** 论断图 → 画布投影（纯函数，图谱页「论断图」模式 · V2 论断图谱）：
 *  把论断清单 + 冲突面（contradicts 边）+ 选中论断的出边/入边（详情懒加载）投影成
 *  现有 FullGraph 形状，useGraphCanvas 原样复用——节点大小 = 关系度、颜色 = 极性、
 *  边粗 = 置信度（contradicts 走强档 + 警示色，画布按 relation 字段区分）。
 *  paper_id 字段承载 claim id、title 承载论断文本（画布只认这两个键）；label 直出论断文本。
 *  与实体图同一条画布纪律：没有任何关系边的论断不进画布（d3-force 会把孤立节点甩出视口）。 */
import type { CanvasLayoutOpts } from "./useGraphCanvas";
import type {
  ClaimConflict, ClaimDetail, ClaimItem, ClaimPolarity, FullGraph, GraphEdgeW, GraphNode,
} from "@/lib/api";

export const CLAIMS_POLARITY_LABEL: Record<string, string> = {
  positive: "肯定", negative: "否定", qualified: "限定",
};
/** 筛选行顺序：与 db schema 注释同序（positive/negative/qualified） */
export const CLAIMS_POLARITY_ORDER: ClaimPolarity[] = ["positive", "negative", "qualified"];
/** 极性 → 画布社区色槽位（palette.community 下标）；未知极性 → -1（按「无社区」灰处理） */
export const CLAIMS_POLARITY_COMMUNITY: Record<string, number> = {
  positive: 0, negative: 1, qualified: 2,
};
export const CLAIMS_RELATION_LABEL: Record<string, string> = {
  supports: "支持", contradicts: "矛盾", extends: "扩展", replicates: "复现",
};
/** 关系来源徽标：规则口径如实标（rule），模型判定（llm） */
export const CLAIMS_SOURCE_LABEL: Record<string, string> = { rule: "规则", llm: "模型" };
/** 证据核查状态徽标（claim_evidence.status 口径） */
export const CLAIMS_EVIDENCE_STATUS_LABEL: Record<string, string> = {
  supported: "已支持", needs_check: "待核对", unsupported: "未支持", absent: "缺席",
};

const LABEL_MAX = 24;
/** 常显标签的论断数（清单上限 200，但画布一般远小于此；超过按关系度取前 N 出字） */
export const CLAIMS_LABEL_TOP = 45;
/** 论断图的力导向参数：与实体图同口径（小图、带冲突 hub，引用图参数会把几十个节点摊满视口） */
export const CLAIMS_CANVAS_LAYOUT: CanvasLayoutOpts = {
  linkDistance: 30, nodeStrength: -60, nodeSpacing: 14, distanceMax: 160, edgeStrength: 0.4,
};

/** 论断文本 → 画布标签：只做长度截断（与实体名同一套 24 字口径），空白归一。 */
export function claimLabel(text: string): string {
  const s = text.replace(/\s+/g, " ").trim();
  return s.length > LABEL_MAX ? `${s.slice(0, LABEL_MAX - 1)}…` : s;
}

/** 论断文本截断（清单行 / 冲突清单行的展示口径，比画布标签略长）。 */
export function claimBrief(text: string, max = 40): string {
  const s = text.replace(/\s+/g, " ").trim();
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

/** 边权 → 画布线宽/档位（contradicts = 1.0 进 edgeStrong 档 + 画布按 relation 给警示色；
 *  其余关系按置信度铺开在中档 0.4..0.8，无置信度按 0 计）。 */
export function claimsEdgeWeight(relation: string, confidence: number): number {
  if (relation === "contradicts") return 1;
  const c = Number.isFinite(confidence) ? Math.max(0, Math.min(1, confidence)) : 0;
  return Math.round((0.4 + 0.4 * c) * 1000) / 1000;
}

/** 各极性论断数（筛选行的计数；口径 = 清单）。 */
export function claimsPolarityCounts(claims: ClaimItem[]): Record<string, number> {
  const out: Record<string, number> = { positive: 0, negative: 0, qualified: 0 };
  for (const c of claims) out[c.polarity] = (out[c.polarity] ?? 0) + 1;
  return out;
}

/** 筛选行的一次点击：shown = 仍显示的极性（null = 未筛选、全显示）。
 *  取消一类 → 记下其余类；重新勾满 → 回到 null（与「未筛选」同态），语义与实体图类型筛选一致。 */
export function togglePolarityShown(shown: string[] | null, t: string): string[] | null {
  const cur = shown ?? [...CLAIMS_POLARITY_ORDER];
  const next = cur.includes(t) ? cur.filter((x) => x !== t) : [...cur, t];
  return next.length === CLAIMS_POLARITY_ORDER.length ? null : next;
}

export function filterClaimsByPolarity(claims: ClaimItem[], polarities: Set<string> | null): ClaimItem[] {
  return polarities ? claims.filter((c) => polarities.has(c.polarity)) : claims;
}

/** 投影输入：清单（必给）+ 冲突面 + 选中论断详情（后两者随加载进度可为空/缺省）。 */
export interface ClaimsProjectInput {
  conflicts?: ClaimConflict[];
  detail?: ClaimDetail | null;
  polarities?: Set<string> | null;
}

/** 清单 + 冲突面 + 选中节点的关系边 → FullGraph。
 *  节点宇宙 = 极性筛选后的清单论断 ∪ 关系边/冲突面牵入的邻接论断（清单外、极性未知的
 *  邻接节点不受极性筛选约束——清单里没有它的极性，不能凭空筛掉）；
 *  画布节点 = 宇宙中至少有一条关系边的论断。冲突边（contradicts）带 conflict 标记，
 *  画布据此给警示色；同一关系边以冲突面口径优先（conflict=true 不被详情同边覆盖）。 */
export function projectClaims(claims: ClaimItem[], input: ClaimsProjectInput = {}): FullGraph {
  const kept = filterClaimsByPolarity(claims, input.polarities ?? null);
  const allById = new Map(claims.map((c) => [c.id, c]));
  const polarities = input.polarities ?? null;
  // 邻接论断是否随边进画布：清单内看极性（筛选口径一致），清单外极性未知 → 进
  const includeNeighbor = (id: string): boolean => {
    const inList = allById.get(id);
    return !inList || !polarities || polarities.has(inList.polarity);
  };
  // 节点宇宙：claim = 清单项（清单外为 null，画布节点仍可点开抽屉，仅证据/关系为空）
  const universe = new Map<string, { claim: ClaimItem | null; text: string; polarity: string }>();
  for (const c of kept) universe.set(c.id, { claim: c, text: c.text_norm, polarity: c.polarity });
  const seed = (id: string, textFallback = "", paperFallback = "") => {
    if (universe.has(id) || !includeNeighbor(id)) return;
    const inList = allById.get(id) ?? null;
    universe.set(id, inList
      ? { claim: inList, text: inList.text_norm, polarity: inList.polarity }
      : {
          claim: {
            id, text_norm: textFallback || id, polarity: "" as ClaimPolarity, paper_id: paperFallback,
            support_count: 0, conflict_count: 0, last_seen: 0,
          },
          text: textFallback || id, polarity: "",
        });
  };

  // 边集：冲突面（contradicts，conflict 标记）在前，选中详情的出边/入边在后，按 去重
  type SeedEdge = { src: string; dst: string; relation: string; confidence: number; source: string; conflict: boolean };
  const raw: SeedEdge[] = [];
  for (const cf of input.conflicts ?? []) {
    seed(cf.src_claim_id, cf.src_text, cf.src_paper);
    seed(cf.dst_claim_id, cf.dst_text, cf.dst_paper);
    raw.push({ src: cf.src_claim_id, dst: cf.dst_claim_id, relation: "contradicts",
      confidence: cf.confidence, source: cf.relation_source, conflict: true });
  }
  const d = input.detail ?? null;
  if (d) {
    seed(d.id);
    for (const e of d.edges_out) {
      seed(e.dst_claim_id);
      raw.push({ src: d.id, dst: e.dst_claim_id, relation: e.relation,
        confidence: e.confidence, source: e.relation_source, conflict: false });
    }
    for (const e of d.edges_in) {
      seed(e.src_claim_id);
      raw.push({ src: e.src_claim_id, dst: d.id, relation: e.relation,
        confidence: e.confidence, source: e.relation_source, conflict: false });
    }
  }
  const seen = new Set<string>();
  const edges: SeedEdge[] = [];
  for (const e of raw) {
    if (!universe.has(e.src) || !universe.has(e.dst)) continue;   // 端点被筛掉 / 不在宇宙 → 边不画
    const key = `${e.src}|${e.dst}|${e.relation}`;
    if (seen.has(key)) continue;
    seen.add(key);
    edges.push(e);
  }

  // 画布节点 = 有关系边的论断；度数 → 节点大小（0.02..0.16，与引用图 / 实体图同槽位）
  const degree = new Map<string, number>();
  for (const e of edges) {
    degree.set(e.src, (degree.get(e.src) ?? 0) + 1);
    degree.set(e.dst, (degree.get(e.dst) ?? 0) + 1);
  }
  const nodes = [...universe.entries()].filter(([id]) => (degree.get(id) ?? 0) > 0);
  const degOf = (id: string) => degree.get(id) ?? 0;
  const topDeg = Math.max(1, ...nodes.map(([id]) => degOf(id)));
  // 常显标签按关系度取前 N（空串 = 不出字，画布不会回退到标题缩写）
  const labelled = new Set([...nodes].sort((a, b) => degOf(b[0]) - degOf(a[0])).slice(0, CLAIMS_LABEL_TOP)
    .map(([id]) => id));
  return {
    backend: "claims",
    edge_count: edges.length,
    external_count: 0,
    nodes: nodes.map(([id, n]): GraphNode & { label: string } => ({
      paper_id: id, title: n.text, label: labelled.has(id) ? claimLabel(n.text) : "",
      pagerank: 0.02 + 0.14 * (degOf(id) / topDeg),
      in_degree: n.claim?.support_count ?? 0,    // 清单口径：支持证据数
      out_degree: n.claim?.conflict_count ?? 0,  // 清单口径：冲突边数
      betweenness: 0,
      year: null,
      community: CLAIMS_POLARITY_COMMUNITY[n.polarity] ?? -1,   // -1 = 极性未知（画布按「无社区」灰处理）
      role: "",
    })),
    edges: edges.map((e): GraphEdgeW => ({
      source: e.src, target: e.dst, weight: claimsEdgeWeight(e.relation, e.confidence),
      relation: e.relation, conflict: e.conflict || undefined, examples: [],
    })),
    communities: [],
    modularity: null,
    insights: { cornerstone: [], peripheral: [] },
  };
}

/** 信息条的事实数字（如实报数：清单 / 冲突面为接口口径，画布只画有关系边的论断）。 */
export function claimsFacts(
  list: ClaimItem[] | null, conflicts: ClaimConflict[], detail: ClaimDetail | null,
): { label: string; title?: string }[] {
  if (!list) return [];
  const papers = new Set(list.map((c) => c.paper_id).filter(Boolean));
  const out = [
    { label: `${list.length} 论断 · ${conflicts.length} 冲突对`,
      title: "清单按 last_seen 倒序（上限 200）；画布只画有关系边的论断，全部论断见下方清单" },
    { label: `覆盖 ${papers.size} 篇论文` },
  ];
  if (detail) {
    out.push({ label: `选中关系：出 ${detail.edges_out.length} · 入 ${detail.edges_in.length}`,
      title: "选中论断的出边 / 入边（详情懒加载后并入画布与抽屉）" });
  }
  return out;
}
