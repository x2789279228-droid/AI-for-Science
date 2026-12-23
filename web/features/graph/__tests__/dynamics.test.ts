/**
 * features/graph/dynamics.ts 单元测试（图谱动态化的视图小工具）。
 *
 * 运行：cd web && pnpm test:unit
 * 钉住与后端 insights.dynamics 提示词数据块一致的措辞：活到最后的演化线叫「社区 N」
 * （N = 最终社区号，与画布一致）、中途解散的叫「分支 N」；事件文案五类；经过某节点的主线
 * 按权重降序；趋势三分；爆发等级标签；色号 → --viz-N 令牌；hasDynamics 判定入口是否渲染。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import type { EvoEvent, GraphDynamics, LineagePath } from "@/lib/api";
import {
  BURST_LEVEL, burstWidth, eventText, hasDynamics, pathsThrough, threadName, trendText, vizVar,
} from "../dynamics";

const path = (id: string, papers: string[], weight: number): LineagePath => ({
  id, kind: "key_route", papers, hops: papers.length - 1, weight, weight_norm: weight / 9,
  years: papers.map(() => 2019), labels: papers, pivot: papers[0], root: papers[0], front: papers[0], terms: [],
});

const dyn: GraphDynamics = {
  status: "ok", sub_status: { evolution: "ok", lineage: "ok", bursts: "ok" },
  evolution: {
    status: "ok", years: [2019, 2022], isolated: 0, n_insufficient: 0, caveat: "",
    snapshots: [], events: [], trends: {},
    threads: [
      { id: 0, first_year: 2019, last_year: 2022, peak: 3, size: 3, sizes: [[2019, 3]], members: ["a", "b"],
        final_community: 2, color_index: 2, terms: ["bert"] },
      { id: 1, first_year: 2020, last_year: 2021, peak: 2, size: 2, sizes: [[2020, 2]], members: ["c"],
        final_community: null, color_index: 9, terms: [] },
      { id: 2, first_year: 2021, last_year: 2022, peak: 2, size: 2, sizes: [[2021, 2]], members: ["d"],
        final_community: 0, color_index: 0, terms: [] },
    ],
  },
  lineage: {
    status: "ok", edge_count: 20, cycles_removed: 0, max_generation: 2,
    paths: [path("P2", ["c", "d"], 4), path("P1", ["a", "d", "e"], 9), path("P3", ["x", "y"], 8)],
    network: { nodes: [], edges: [] }, generations: {}, front: [], roots: [], caveat: "",
  },
  bursts: null, caveats: [],
};

const ev = (over: Partial<EvoEvent>): EvoEvent => ({ year: 2020, type: "birth", thread: 0, papers: [], ...over });

test("threadName：活到最后的线叫「社区 N」（N = 最终社区号）；中途解散 / 并入的叫「分支 N」", () => {
  assert.equal(threadName(dyn, 0), "社区 2");
  assert.equal(threadName(dyn, 2), "社区 0");
  assert.equal(threadName(dyn, 1), "分支 1");
  assert.equal(threadName(dyn, 42), "分支 42", "未知线号回退分支");
  assert.equal(threadName(null, 0), "分支 0", "无 dynamics");
});

test("eventText：诞生 / 加入 / 分裂 / 并入 / 解散 五类文案，涉及的线都换成称呼", () => {
  assert.equal(eventText(dyn, ev({ type: "birth", papers: ["a", "b"] })), "社区 2 诞生（2 篇）");
  assert.equal(eventText(dyn, ev({ type: "join", papers: ["a", "b", "c"] })), "3 篇论文加入社区 2");
  assert.equal(eventText(dyn, ev({ type: "split", thread: 0, children: [1, 2] })), "社区 2 分裂出分支 1、社区 0");
  assert.equal(eventText(dyn, ev({ type: "merge", thread: 2, threads: [1] })), "分支 1 并入社区 0");
  assert.equal(eventText(dyn, ev({ type: "death", thread: 1, threads: [0, 2] })), "分支 1 解散（成员散入社区 2、社区 0）");
});

test("pathsThrough：经过该节点的主线，按权重降序；不在任何主线上为空", () => {
  assert.deepEqual(pathsThrough(dyn, "d").map((p) => p.id), ["P1", "P2"]);
  assert.deepEqual(pathsThrough(dyn, "c").map((p) => p.id), ["P2"]);
  assert.deepEqual(pathsThrough(dyn, "nope"), []);
  assert.deepEqual(pathsThrough(null, "d"), []);
  assert.deepEqual(pathsThrough({ ...dyn, lineage: null }, "d"), []);
});

test("trendText：上升 / 下降 / 稳定；无趋势（单快照）或无记录为空串", () => {
  const t = (trend: EvoTrendLike) => ({ trend, first_year: 2019, first_rank: 0.5, last_rank: 0.2, peak_rank: 0.2 });
  assert.equal(trendText(t("rising")), "↑ 影响力上升");
  assert.equal(trendText(t("declining")), "↓ 影响力下降");
  assert.equal(trendText(t("stable")), "→ 影响力稳定");
  assert.equal(trendText(t(null)), "");
  assert.equal(trendText(null), "");
  assert.equal(trendText(undefined), "");
});
type EvoTrendLike = NonNullable<GraphDynamics["evolution"]>["trends"][string]["trend"];

test("爆发等级标签 / 强度条 / 色号令牌 / hasDynamics", () => {
  assert.deepEqual(BURST_LEVEL, { 1: "突起", 2: "升温", 3: "爆发" });
  assert.equal(burstWidth(10, 20), 50);
  assert.equal(burstWidth(20, 20), 100);
  assert.equal(burstWidth(0.001, 100), 6, "极弱也留 6% 可见");
  assert.equal(burstWidth(5, 0), 100, "最大值为 0 时不除零");
  assert.equal(vizVar(0), "var(--viz-1)");
  assert.equal(vizVar(5), "var(--viz-6)");
  assert.equal(vizVar(6), "var(--viz-1)", "色环取模");
  assert.equal(vizVar(9), "var(--viz-4)");
  assert.equal(hasDynamics(dyn), true);
  assert.equal(hasDynamics(undefined), false, "旧载荷");
  assert.equal(hasDynamics({ ...dyn, evolution: null, lineage: null }), false, "三块全空");
  assert.equal(hasDynamics({ ...dyn, evolution: null, lineage: null, bursts: { status: "ok", corpus: { docs: 1, years: [2019, 2019], terms: 1 }, items: [], timeline: [], caveat: "" } }), true);
});
