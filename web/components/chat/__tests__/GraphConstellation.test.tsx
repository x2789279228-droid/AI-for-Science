/**
 * chat/GraphConstellation：引用图谱速览（Top 3 PageRank + 直达图谱中心链接）。
 * 覆盖：按 metrics.nodes 取前 3、标题截 30、PageRank/被引/引出文案、条宽相对最大值、
 * 空节点回落提示、直达链接；无 metrics 时同样为空态。
 */
import { render } from "@testing-library/react";
import { expect, test } from "vitest";

import GraphConstellation from "../GraphConstellation";
import type { GraphData, GraphNode } from "@/lib/api";

const nodeOf = (over: Partial<GraphNode> = {}): GraphNode => ({
  paper_id: "p1", title: "注意力机制论文标题非常长需要超过三十个字符才会被截断显示",
  pagerank: 0.8, in_degree: 5, out_degree: 2, betweenness: 0, year: 2020, community: 0, role: "core",
  ...over,
});

test("最多展示 Top 3：标题截 30 字、PageRank/被引/引出文案、条宽按最大 PageRank 归一", () => {
  const graph: GraphData = {
    nodes: [], edges: [],
    metrics: {
      backend: "networkx", edge_count: 5,
      nodes: [
        nodeOf({ paper_id: "p1", pagerank: 0.8 }),
        nodeOf({ paper_id: "p2", title: "短标题", pagerank: 0.4, in_degree: 2, out_degree: 1 }),
        nodeOf({ paper_id: "p3", title: "", pagerank: 0.2, in_degree: 1, out_degree: 0 }),
        nodeOf({ paper_id: "p4", title: "第四篇不展示", pagerank: 0.1 }),
      ],
    },
  };
  const { container } = render(<GraphConstellation graph={graph} />);
  const rows = [...container.querySelectorAll(".pr-row")];
  expect(rows.length).toBe(3);
  expect(rows[0].querySelector(".ellipsis")!.textContent).toBe(graph.metrics!.nodes[0].title.slice(0, 30));
  expect(rows[0].querySelector(".num")!.textContent).toBe("PageRank 0.8 · 被引 5 · 引出 2");
  expect(rows[0].querySelector(".pr-track i")!.getAttribute("style")).toContain("width: 100%");
  expect(rows[1].querySelector(".ellipsis")!.textContent).toBe("短标题");
  expect(rows[1].querySelector(".pr-track i")!.getAttribute("style")).toContain("width: 50%");
  expect(rows[2].querySelector(".ellipsis")!.textContent).toBe("");
  expect(rows[2].querySelector(".pr-track i")!.getAttribute("style")).toContain("width: 25%");
  expect(container.textContent).not.toContain("第四篇不展示");

  const link = container.querySelector("a.chip.accent")!;
  expect(link.getAttribute("href")).toBe("/graph");
  expect(link.textContent).toContain("在图谱中心打开");
  expect(container.querySelector(".pr-row + p.kv")).toBeTruthy();
});

test("无节点（空 metrics 或缺 metrics）：显示「库内暂无引用边。」但仍保留直达链接", () => {
  const empty1: GraphData = {
    nodes: [], edges: [],
    metrics: { backend: "networkx", edge_count: 0, nodes: [] },
  };
  const { container, rerender } = render(<GraphConstellation graph={empty1} />);
  expect(container.querySelectorAll(".pr-row").length).toBe(0);
  expect(container.textContent).toContain("库内暂无引用边。");
  expect(container.querySelector("a")!.getAttribute("href")).toBe("/graph");

  rerender(<GraphConstellation graph={{ nodes: [], edges: [] }} />);
  expect(container.textContent).toContain("库内暂无引用边。");
  expect(container.querySelectorAll(".pr-row").length).toBe(0);
});
