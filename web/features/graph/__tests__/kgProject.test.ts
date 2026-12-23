/**
 * 实体图 → 画布投影（kgProject）纯函数单测（GraphRAG 四通道检索 · 段 6）：
 * 1) 投影沿用 FullGraph 形状：paper_id / title 承载实体 id / 名，label 直出实体名（不走标题缩写），
 *    节点大小随加权度单调，社区号原样（-1 = 未划分，不改写）；
 * 2) 过滤后没有任何边的实体不进画布；边只留两端都在的；
 * 3) 类型筛选是投影层过滤；toggleKgShown 取消 / 恢复 / 勾满回 null；parseKgTypes 容错；
 * 4) 边权刻度：共现按对数铺开且封顶 1.2，类型化关系给 0.4 下限；
 * 5) 画布骨干：每个实体选出最强 k 条共现边取并集（最弱的边不画），类型化关系全保留，结果与输入顺序无关；
 * 6) 常显标签取加权度前 KG_LABEL_TOP 个，其余节点 label 为空串；
 * 7) kgLabel 只截长不缩写；kgTypeCounts / kgFacts 如实报数（未构建时不编 0）。
 */
import { describe, expect, it } from "vitest";
import type { KgEdge, KgNode, KgPayload } from "@/lib/api";
import {
  KG_BACKBONE_K, KG_LABEL_TOP, filterKgNodes, kgBackboneEdges, kgEdgeScale, kgFacts, kgLabel,
  kgTypeCounts, parseKgTypes, projectKg, toggleKgShown,
} from "../kgProject";

const node = (id: string, over: Partial<KgNode> = {}): KgNode => ({
  id, name: id, type: "method", aliases: [], description: "", source: "seed",
  paper_count: 2, mention_count: 3, degree: 2, community: 0, ...over,
});

const edge = (src: string, dst: string, over: Partial<KgEdge> = {}): KgEdge => ({
  src, dst, relation: "cooccur", weight: 1, evidence: [], source: "seed", ...over,
});

const payloadOf = (nodes: KgNode[], edges: KgEdge[]): KgPayload => ({
  nodes, edges, communities: [],
  stats: {
    built: true, entities: nodes.length, mentions: 0, edges: edges.length, papers: 2,
    adjacency: {}, by_source: {}, by_type: {}, llm_status: {},
    communities: 0, communities_summarized: 0, built_at: 0,
    entities_total: nodes.length, entities_in_scope: nodes.length, isolated_dropped: 0,
  },
  types: ["method", "model", "dataset", "task", "metric", "other"],
});

describe("kgProject 实体图投影", () => {
  it("投影成 FullGraph 形状：paper_id/title 承载实体 id/名，label 直出，社区号原样", () => {
    const g = projectKg(payloadOf(
      [node("a", { name: "in-context learning", community: -1 }), node("b", { degree: 4 }),
        node("c", { degree: 8 })],
      [edge("a", "b"), edge("b", "c", { relation: "uses", weight: 2 })]), null);
    expect(g.backend).toBe("kg");
    expect(g.nodes.map((n) => n.paper_id)).toEqual(["a", "b", "c"]);
    const a = g.nodes[0];
    expect(a.title).toBe("in-context learning");
    expect(a.label).toBe("in-context learning");
    expect(a.community).toBe(-1);
    // 节点大小 = 加权度：8 > 4 > 2
    expect(g.nodes[2].pagerank).toBeGreaterThan(g.nodes[1].pagerank);
    expect(g.nodes[1].pagerank).toBeGreaterThan(a.pagerank);
    // 提及数 / 论文数落到 in/out degree 两个槽位；边不带引用例句（类型化关系在前、共现骨干在后）
    expect(a.in_degree).toBe(2);
    expect(a.out_degree).toBe(3);
    expect(g.edges.map((e) => [e.source, e.target])).toEqual([["b", "c"], ["a", "b"]]);
    expect(g.edges[0].examples).toEqual([]);
    expect(g.edge_count).toBe(2);
    expect(g.external_count).toBe(0);
    expect(g.modularity).toBeNull();
    expect(g.insights).toEqual({ cornerstone: [], peripheral: [] });
    expect(g.communities).toEqual([]);
  });

  it("过滤后没有任何边的实体不进画布；边只留两端都在的", () => {
    const p = payloadOf(
      [node("a"), node("b"), node("c", { type: "dataset" }), node("lonely")],
      [edge("a", "b"), edge("b", "c"), edge("c", "lonely")]);
    const g = projectKg(p, null);
    expect(g.nodes.map((n) => n.paper_id)).toEqual(["a", "b", "c", "lonely"]);
    expect(g.edge_count).toBe(3);
    // 隐藏 dataset：c 及其边消失；lonely 失去唯一的边 → 也不进画布
    const f = projectKg(p, new Set(["method"]));
    expect(f.nodes.map((n) => n.paper_id)).toEqual(["a", "b"]);
    expect(f.edge_count).toBe(1);
    const none = projectKg(p, new Set());
    expect(none.nodes).toEqual([]);
    expect(none.edge_count).toBe(0);
    expect(filterKgNodes(p, null)).toHaveLength(4);
  });

  it("toggleKgShown：从「未筛选」取消一类 → 记下其余类；重新勾满回到 null", () => {
    const afterHide = toggleKgShown(null, "model");
    expect(afterHide).toEqual(["method", "dataset", "task", "metric", "other"]);
    expect(toggleKgShown(afterHide, "model")).toBeNull();
    expect(toggleKgShown(afterHide, "dataset")).toEqual(["method", "task", "metric", "other"]);
    expect(toggleKgShown(["method"], "method")).toEqual([]);
  });

  it("parseKgTypes：逗号串 → 集合；大小写 / 空白容错；无有效类型 → null（= 不筛选）", () => {
    expect(parseKgTypes("Method, MODEL")).toEqual(new Set(["method", "model"]));
    expect(parseKgTypes("bogus,,")).toBeNull();
    expect(parseKgTypes("")).toBeNull();
    expect(parseKgTypes(null)).toBeNull();
    expect(parseKgTypes(undefined)).toBeNull();
  });

  it("kgEdgeScale：共现按对数铺开且封顶 1.2；类型化关系给 0.4 下限；零权 → 0", () => {
    expect(kgEdgeScale(0, 100, "cooccur")).toBe(0);
    expect(kgEdgeScale(1, 100, "cooccur")).toBeCloseTo(0.18, 2);
    expect(kgEdgeScale(100, 100, "cooccur")).toBe(1.2);
    expect(kgEdgeScale(50, 100, "cooccur")).toBeGreaterThan(kgEdgeScale(5, 100, "cooccur"));
    expect(kgEdgeScale(7, 100, "uses")).toBe(0.4);
    expect(kgEdgeScale(0.5, 100, "evaluated_on")).toBe(0.4);
  });

  it("kgBackboneEdges：每个实体选出最强 k 条共现边取并集（最弱的不画）；类型化关系全保留；与输入顺序无关", () => {
    // K6 完全图 15 条边、权重互不相同
    const names = "abcdef";
    const w: Record<string, number> = {
      ab: 15, ac: 14, ad: 13, bc: 12, bd: 11, cd: 10, ae: 9, be: 8, ce: 7, de: 6, ef: 5, af: 4, bf: 3, cf: 2, df: 1,
    };
    const k6: KgEdge[] = [];
    for (let i = 0; i < 6; i++) {
      for (let j = i + 1; j < 6; j++) k6.push(edge(names[i], names[j], { weight: w[`${names[i]}${names[j]}`] }));
    }
    const out = kgBackboneEdges(k6, 3);
    expect(out).toHaveLength(12);
    const key = (e: KgEdge) => `${e.src}${e.dst}`;
    expect(out.map(key)).not.toContain("de");   // d、e 各自的前 3 都轮不到它
    expect(out.map(key)).not.toContain("cf");
    expect(out.map(key)).not.toContain("df");
    expect(out.map(key)).toContain("ab");
    expect(out.map(key)).toContain("ef");
    expect(kgBackboneEdges([...k6].reverse(), 3).map(key).sort()).toEqual(out.map(key).sort());
    // 类型化关系权重再小也保留
    const typed = edge("d", "f", { relation: "uses", weight: 1 });
    expect(kgBackboneEdges([...k6, typed], 3).map(key)).toContain("df");
    expect(kgBackboneEdges(k6, KG_BACKBONE_K)).toHaveLength(kgBackboneEdges(k6, 3).length);
  });

  it("常显标签取加权度前 KG_LABEL_TOP 个：其余节点 label 为空串但仍在画布里", () => {
    const n = KG_LABEL_TOP + 5;
    const nodes = Array.from({ length: n }, (_, i) => node(`n${i}`, { name: `实体 ${i}`, degree: n - i }));
    const g = projectKg(payloadOf(nodes, nodes.slice(1).map((b, i) => edge(`n${i}`, b.id))), null);
    expect(g.nodes).toHaveLength(n);
    expect(g.nodes.filter((x) => x.label !== "")).toHaveLength(KG_LABEL_TOP);
    expect(g.nodes.filter((x) => x.label === "").map((x) => x.title))
      .toEqual(["实体 45", "实体 46", "实体 47", "实体 48", "实体 49"]);
  });

  it("kgLabel：只截长（24 字）不缩写，空白归一；kgTypeCounts 按类型计数", () => {
    expect(kgLabel("learning   rate\nwarmup")).toBe("learning rate warmup");
    expect(kgLabel("BERT")).toBe("BERT");
    expect(kgLabel("x".repeat(40))).toBe(`${"x".repeat(23)}…`);
    const p = payloadOf([node("a"), node("b", { type: "model" }), node("c", { type: "model" })], []);
    expect(kgTypeCounts(p)).toEqual({ method: 1, model: 2, dataset: 0, task: 0, metric: 0, other: 0 });
  });

  it("kgFacts：无载荷 → 空；未构建如实说明；已构建报实体 / 关系 / 社区 / 来源数", () => {
    expect(kgFacts(null)).toEqual([]);
    const p = payloadOf([node("a"), node("b")], [edge("a", "b")]);
    const unbuilt = { ...p, stats: { ...p.stats, built: false } };
    expect(kgFacts(unbuilt).map((f) => f.label)).toEqual(["实体图尚未构建"]);
    const facts = kgFacts(p);
    expect(facts[0].label).toBe("2 实体 · 1 关系");
    expect(facts[1].label).toBe("0 实体社区");
    expect(facts[2].label).toBe("覆盖 2 篇论文");
    expect(facts[3].label).toBe("来源：种子 0 · 规则 0 · 模型 0");
    const withComms = { ...p, stats: { ...p.stats, communities: 2, communities_summarized: 1 } };
    const more = kgFacts(withComms);
    expect(more[more.length - 1].label).toBe("社区摘要 1/2");
  });
});
