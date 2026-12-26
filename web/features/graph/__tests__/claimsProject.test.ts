/**
 * 论断图 → 画布投影（claimsProject）纯函数单测（图谱页「论断图」模式 · V2 论断图谱）：
 * 1) 投影沿用 FullGraph 形状：paper_id / title 承载 claim id / 归一文本，label 直出论断文本，
 *    节点大小随关系度单调，community = 极性槽位（未知极性 = -1），没有任何关系边的论断不进画布；
 * 2) 边样式按 relation 区分：contradicts 恒为强档 1.0（画布警示色 + conflict 标记），
 *    其余关系按置信度铺开 0.4..0.8；同一 边以冲突面口径优先去重；
 * 3) 冲突面：不给详情也先画出冲突边，并把清单外的冲突对方牵进画布（文本用冲突面兜底）；
 * 4) 极性筛选是投影层过滤：清单内按极性筛、清单外邻接节点极性未知不受筛；
 *    togglePolarityShown 取消 / 恢复 / 勾满回 null；
 * 5) 空输入如实得空图；claimsFacts / claimBrief / claimLabel 如实截断报数。
 */
import { describe, expect, it } from "vitest";
import type { ClaimConflict, ClaimDetail, ClaimItem } from "@/lib/api";
import {
  CLAIMS_POLARITY_ORDER, claimBrief, claimLabel, claimsEdgeWeight, claimsFacts,
  claimsPolarityCounts, projectClaims, togglePolarityShown,
} from "../claimsProject";

const claim = (id: string, over: Partial<ClaimItem> = {}): ClaimItem => ({
  id, text_norm: `论断 ${id}`, polarity: "positive", paper_id: "p1",
  support_count: 2, conflict_count: 1, last_seen: 1, ...over,
});

const conflict = (src: string, dst: string, over: Partial<ClaimConflict> = {}): ClaimConflict => ({
  src_claim_id: src, dst_claim_id: dst, confidence: 0.9, relation_source: "rule",
  src_text: `论断 ${src}`, dst_text: `论断 ${dst}`, src_paper: "p1", dst_paper: "p2", ...over,
});

const detailOf = (id: string, over: Partial<ClaimDetail> = {}): ClaimDetail => ({
  ...claim(id), scope: "paper", first_seen: 0, artifact_id: "", thread_id: "",
  evidence: [], edges_out: [], edges_in: [], aliases: [], ...over,
});

describe("claimsProject 论断图投影", () => {
  const list = [
    claim("a", { text_norm: "Transformer（big）在英译法上取得 41.0 BLEU", polarity: "positive" }),
    claim("b", { text_norm: "该模型英译法 BLEU 低于 40", polarity: "negative", paper_id: "p2" }),
    claim("c", { text_norm: "限定：仅词级贪光束解码下成立", polarity: "qualified" }),
    claim("lonely"),   // 无任何关系边：不进画布
  ];
  const conflicts = [conflict("a", "b")];

  it("投影成 FullGraph 形状：paper_id/title 承载 claim id/文本，label 直出，极性落社区槽位", () => {
    const g = projectClaims(list, { conflicts });
    expect(g.backend).toBe("claims");
    expect(g.nodes.map((n) => n.paper_id).sort()).toEqual(["a", "b"]);   // lonely 无边不进画布
    const a = g.nodes.find((n) => n.paper_id === "a")!;
    expect(a.title).toBe("Transformer（big）在英译法上取得 41.0 BLEU");
    expect(a.label).toBe("Transformer（big）在英译法上取得…");
    expect(a.community).toBe(0);          // positive → 槽位 0
    expect(g.nodes.find((n) => n.paper_id === "b")!.community).toBe(1);  // negative
    // 清单口径的支持 / 冲突计数落在 in/out degree 槽位
    expect(a.in_degree).toBe(2);
    expect(a.out_degree).toBe(1);
    expect(g.edge_count).toBe(1);
    expect(g.external_count).toBe(0);
    expect(g.modularity).toBeNull();
    expect(g.communities).toEqual([]);
    expect(g.insights).toEqual({ cornerstone: [], peripheral: [] });
  });

  it("边样式：contradicts 恒为强档 1.0 + conflict 标记；其余按置信度铺开 0.4..0.8；越界置信度收进区间", () => {
    const d = detailOf("a", {
      edges_out: [
        { dst_claim_id: "x", relation: "supports", confidence: 0.8, relation_source: "llm" },
        { dst_claim_id: "y", relation: "extends", confidence: 1.7, relation_source: "rule" },
      ],
      edges_in: [{ src_claim_id: "z", relation: "replicates", confidence: -1, relation_source: "rule" }],
    });
    const g = projectClaims(list, { conflicts, detail: d });
    const byKey = (src: string, dst: string) =>
      g.edges.find((e) => e.source === src && e.target === dst);
    const ab = byKey("a", "b")!;
    expect(ab.weight).toBe(1);
    expect(ab.relation).toBe("contradicts");
    expect(ab.conflict).toBe(true);
    const ax = byKey("a", "x")!;
    expect(ax.weight).toBeCloseTo(0.4 + 0.4 * 0.8, 6);   // 0.72
    expect(ax.conflict).toBeUndefined();
    expect(byKey("a", "y")!.weight).toBe(0.8);           // 置信度 >1 收敛到 1
    expect(byKey("z", "a")!.weight).toBe(0.4);           // 置信度 <0 收敛到 0（下限保底可见）
    // 节点大小随关系度单调：a 有 3 条出边（+1 条冲突边）> 单边节点
    const rank = (id: string) => g.nodes.find((n) => n.paper_id === id)!.pagerank;
    expect(rank("a")).toBeGreaterThan(rank("b"));
    expect(rank("b")).toBeCloseTo(rank("x"), 9);   // 都只有 1 条边
  });

  it("同一关系边以冲突面口径优先：详情里的同边 contradicts 不会盖掉 conflict 标记，也不重复出边", () => {
    const d = detailOf("a", {
      edges_out: [{ dst_claim_id: "b", relation: "contradicts", confidence: 0.4, relation_source: "llm" }],
    });
    const g = projectClaims(list, { conflicts, detail: d });
    const ab = g.edges.filter((e) => e.source === "a" && e.target === "b");
    expect(ab).toHaveLength(1);
    expect(ab[0].conflict).toBe(true);
    expect(ab[0].weight).toBe(1);
    expect(ab[0].examples).toEqual([]);
  });

  it("冲突面：不给详情也先画出冲突边，并把清单外的对方牵进画布（文本用冲突面兜底、极性未知 = -1）", () => {
    const cs = [conflict("a", "ghost", { dst_text: "清单外的幽灵论断", dst_paper: "p9" })];
    const g = projectClaims(list, { conflicts: cs });
    expect(g.nodes.map((n) => n.paper_id).sort()).toEqual(["a", "ghost"]);
    const ghost = g.nodes.find((n) => n.paper_id === "ghost")!;
    expect(ghost.title).toBe("清单外的幽灵论断");
    expect(ghost.community).toBe(-1);     // 极性未知 → 画布按「无社区」灰处理
    expect(ghost.in_degree).toBe(0);      // 清单外没有计数，如实为 0
    expect(g.edges[0].target).toBe("ghost");
  });

  it("极性筛选：清单内按极性过滤（边随端点消失）；清单外邻接节点极性未知不受筛；勾选语义与实体图一致", () => {
    const onlyPositive = new Set(["positive"]);
    const g = projectClaims(list, { conflicts, polarities: onlyPositive });
    expect(g.nodes.map((n) => n.paper_id)).toEqual([]);   // a-b 边两端只剩 a，边不成立，a 也进不了画布
    // 有详情时：a 的正极性邻居 x（清单外）照常牵入
    const d = detailOf("a", {
      edges_out: [{ dst_claim_id: "x", relation: "supports", confidence: 0.8, relation_source: "llm" }],
    });
    const gd = projectClaims(list, { conflicts, detail: d, polarities: onlyPositive });
    expect(gd.nodes.map((n) => n.paper_id).sort()).toEqual(["a", "x"]);
    expect(gd.edge_count).toBe(1);
    // 计数与勾选语义
    expect(claimsPolarityCounts(list)).toEqual({ positive: 2, negative: 1, qualified: 1 });
    expect(CLAIMS_POLARITY_ORDER).toEqual(["positive", "negative", "qualified"]);
    const afterHide = togglePolarityShown(null, "negative");
    expect(afterHide).toEqual(["positive", "qualified"]);
    expect(togglePolarityShown(afterHide, "negative")).toBeNull();
    expect(togglePolarityShown(afterHide, "qualified")).toEqual(["positive"]);
  });

  it("空输入如实得空图；claimsFacts / claimBrief / claimLabel 如实截断报数", () => {
    const g = projectClaims([], {});
    expect(g.backend).toBe("claims");
    expect(g.nodes).toEqual([]);
    expect(g.edge_count).toBe(0);
    expect(projectClaims(list)).toBeTruthy();   // 冲突面 / 详情缺省可用
    expect(claimsFacts(null, [], null)).toEqual([]);
    const facts = claimsFacts(list, conflicts, null);
    expect(facts[0].label).toBe("4 论断 · 1 冲突对");
    expect(facts[1].label).toBe("覆盖 2 篇论文");
    const withDetail = claimsFacts(list, conflicts, detailOf("a", {
      edges_out: [{ dst_claim_id: "x", relation: "supports", confidence: 1, relation_source: "llm" }],
      edges_in: [],
    }));
    expect(withDetail[2].label).toBe("选中关系：出 1 · 入 0");
    expect(claimLabel("  a   b\n")).toBe("a b");
    expect(claimLabel("x".repeat(40))).toBe(`${"x".repeat(23)}…`);
    expect(claimBrief("y".repeat(50))).toBe(`${"y".repeat(39)}…`);
    expect(claimsEdgeWeight("contradicts", 0)).toBe(1);
    expect(claimsEdgeWeight("supports", 0.5)).toBeCloseTo(0.6, 6);
  });
});
