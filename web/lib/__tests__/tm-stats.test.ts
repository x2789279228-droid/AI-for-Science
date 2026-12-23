/**
 * lib/tm-stats.ts 单元测试（星图时间机共享口径）。
 *
 * 运行：cd web && pnpm test:unit    （Vitest，R0 起；断言与原 node:test 版逐字一致）
 *
 * 背景：复检高2——3D 节点字段叫 yearSource 而 paperEffectiveYear 读 year_source，入库年论文
 * 在 3D 里失去「恒显」，而统计行和平面模式仍把它们算作可见。规则本身此前没有任何不依赖
 * 浏览器的测试；这里把「入库年/未知年份恒显」「背景星随最早引用论文出现」逐条钉住。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import type { FullGraph, GraphDynamics, GraphNode, GraphSky, SkyRef } from "@/lib/api";
import { computeWindowStats, paperEffectiveYear, refEffectiveYear, snapshotCommunities, starVisible } from "../tm-stats.ts";

const node = (paper_id: string, year: number | null, year_source?: string): GraphNode =>
  ({ paper_id, title: paper_id, pagerank: 0.01, in_degree: 0, out_degree: 0, betweenness: 0,
    year, community: 0, role: "", ...(year_source ? { year_source } : {}) }) as GraphNode;

test("paperEffectiveYear：入库年（created）按未知，其余来源用 year", () => {
  assert.equal(paperEffectiveYear(node("a", 2026, "created")), null);
  assert.equal(paperEffectiveYear(node("b", 2017, "arxiv")), 2017);
  assert.equal(paperEffectiveYear(node("c", 2020, "pub_year")), 2020);
  assert.equal(paperEffectiveYear(node("d", null, "unknown")), null);
  assert.equal(paperEffectiveYear(node("e", 2019)), 2019, "缺 year_source（旧载荷）按 year");
});

test("starVisible：默认全开；未知/入库年恒显；边界含端点", () => {
  assert.equal(starVisible(2001, [null, null]), true);
  assert.equal(starVisible(null, [2019, null]), true, "未知年份恒显");
  assert.equal(starVisible(2018, [2019, 2021]), false);
  assert.equal(starVisible(2022, [2019, 2021]), false);
  assert.equal(starVisible(2019, [2019, 2021]), true, "下界含");
  assert.equal(starVisible(2021, [2019, 2021]), true, "上界含");
});

test("refEffectiveYear：自有年份优先；无年份随最早引用论文；入库年引用者不参与", () => {
  const eff = (id: string) => ({ p17: 2017, p20: null, p19: 2019 } as Record<string, number | null>)[id] ?? null;
  const ref = (year: number | null, cited_by: string[]): SkyRef =>
    ({ k: `k${year ?? "x"}-${cited_by.join(",")}`, title: "t", year, arxiv_id: "", doi: "", n: cited_by.length, cited_by }) as SkyRef;
  assert.equal(refEffectiveYear(ref(2015, ["p17"]), eff), 2015);
  assert.equal(refEffectiveYear(ref(null, ["p17", "p19"]), eff), 2017, "取最早的引用论文");
  assert.equal(refEffectiveYear(ref(null, ["p20"]), eff), null, "唯一引用者是入库年 → 仍未知");
  assert.equal(refEffectiveYear(ref(null, []), eff), null);
});

test("computeWindowStats：论文星与背景星同一可见性规则", () => {
  const graph = {
    backend: "test", edge_count: 0, external_count: 0, modularity: null,
    nodes: [node("p17", 2017, "arxiv"), node("p20", 2026, "created"), node("pu", null, "unknown")],
    edges: [], communities: [],
    insights: { cornerstone: [], peripheral: [] },
  } as unknown as FullGraph;
  // 注意：函数里「已是论文星的条目不重复计」按 `ref:${k}` 查 paperIds——两边键前缀不同，
  // 该判断实际不生效（StarMap3D 建点处同样写法，两处行为一致）。这里按**实际行为**断言：
  // 三条背景星都计入（dup 是与论文同题的外部条目）。
  const sky = {
    refs: [
      { k: "dup", title: "p17", year: 2017, arxiv_id: "", doi: "", n: 1, cited_by: ["p20"] },
      { k: "r2019", title: "r2019", year: 2019, arxiv_id: "", doi: "", n: 1, cited_by: ["p17"] },
      { k: "rX", title: "rX", year: null, arxiv_id: "", doi: "", n: 1, cited_by: ["p17"] },   // 随 p17(2017) 出现
    ],
    stats: { papers: 1, total_refs: 3, multi_cited: 3, unresolved: 0, min_cited: 2 },
  } as GraphSky;

  const all = computeWindowStats(graph, sky, [null, null]);
  assert.deepEqual(all, { visible: 6, total: 6, papersVisible: 3, refsVisible: 3 });

  // 窗 [2019, 2021]：p17 隐藏；入库年 p20 与未知年份 pu 恒显；r2019 可见；dup 与 rX（随 2017）隐藏
  const mid = computeWindowStats(graph, sky, [2019, 2021]);
  assert.deepEqual(mid, { visible: 3, total: 6, papersVisible: 2, refsVisible: 1 });

  // 复检高2 的回归形态：窗口不含入库年份（2026）时，入库年论文仍必须计入可见
  assert.equal(mid.papersVisible, 2, "入库年论文不因窗口不含其年份而消失");
});

// ---- 图谱动态化：时间机上界年份 → 当时快照的社区归属 ----
const evoOf = (status = "ok"): GraphDynamics => ({
  status: "ok", sub_status: { evolution: status, lineage: "ok", bursts: "ok" },
  evolution: {
    status, years: [2019, 2022], isolated: 0, n_insufficient: 0, caveat: "",
    snapshots: [
      { year: 2019, nodes: 2, edges: 1, insufficient: false, modularity: null, communities: { a: 0, b: 0 } },
      { year: 2021, nodes: 4, edges: 3, insufficient: false, modularity: 0.4, communities: { a: 0, b: 1, c: 1, d: 2 } },
      { year: 2022, nodes: 3, edges: 2, insufficient: false, modularity: 0.5, communities: { a: 0, b: 1, c: 1 } },
    ],
    threads: [
      { id: 0, first_year: 2019, last_year: 2022, peak: 1, size: 1, sizes: [[2019, 1]], members: ["a"],
        final_community: 0, color_index: 0, terms: [] },
      { id: 1, first_year: 2021, last_year: 2022, peak: 2, size: 2, sizes: [[2021, 2]], members: ["b", "c"],
        final_community: 3, color_index: 3, terms: [] },
      { id: 2, first_year: 2021, last_year: 2021, peak: 1, size: 1, sizes: [[2021, 1]], members: ["d"],
        final_community: null, color_index: 7, terms: [] },
    ],
    events: [], trends: {},
  },
  lineage: null, bursts: null, caveats: [],
});

test("snapshotCommunities：取 ≤ 上界年份的最近快照，值 = 演化线 color_index（活线 = 最终社区号）", () => {
  const snap = snapshotCommunities(evoOf(), 2020);
  assert.deepEqual([...snap!], [["a", 0], ["b", 0]], "2020 → 2019 快照：a、b 同社区");
  assert.deepEqual([...snapshotCommunities(evoOf(), 2021)!], [["a", 0], ["b", 3], ["c", 3], ["d", 7]],
    "2021 快照：b、c 属最终社区 3 的演化线；d 属次年中途解散的分支（色号避开社区号）");
});

test("snapshotCommunities：上界 ≥ 末快照年 / 默认区间 / 无演化 / 演化非 ok / 无快照 → null（沿用 enrich 社区号）", () => {
  assert.equal(snapshotCommunities(evoOf(), 2022), null, "拖回末年：与默认视图逐点一致");
  assert.equal(snapshotCommunities(evoOf(), null), null, "默认区间 [null,null]");
  assert.equal(snapshotCommunities(undefined, 2020), null, "旧载荷没有 dynamics 块");
  assert.equal(snapshotCommunities(evoOf("no_edges"), 2020), null, "演化不可用");
  assert.equal(snapshotCommunities(evoOf(), 2010), null, "早于首个快照");
  const empty = evoOf();
  empty.evolution!.snapshots = [];
  assert.equal(snapshotCommunities(empty, 2020), null, "无快照");
});
