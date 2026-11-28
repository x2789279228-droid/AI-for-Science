"use client";

/**
 * 星座卡（子午星图 P4）：Graph Agent 的 graph_data → 迷你星座（StarMapMini 复用）。
 * - graph_data 无 pagerank/community：pagerank 取 metrics（缺失按均值），
 *   community 用 id 哈希着色（仅视觉分色，不冒充 Louvain 结果）
 * - Top PageRank 数字条保留（原有信息不丢），星图作为形态升级并列展示
 */
import { useMemo } from "react";
import Link from "next/link";
import type { FullGraph, GraphData } from "@/lib/api";
import { useShell } from "@/components/ShellContext";
import StarMapMini from "@/components/stage/StarMapMini";

function hash01(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967295;
}

/** GraphData → StarMapMini 所需的 FullGraph 形状（诚实适配：缺省字段显式置默认）。 */
function toMiniGraph(graph: GraphData): FullGraph {
  const n = graph.nodes.length;
  const prOf = (id: string) =>
    graph.metrics?.nodes.find((m) => m.paper_id === id)?.pagerank ?? (n ? 1 / n : 0);
  return {
    backend: graph.metrics?.backend ?? "graph_data",
    edge_count: graph.edges.length,
    external_count: graph.external_count ?? 0,
    nodes: graph.nodes.map((nd) => ({
      paper_id: nd.id, title: nd.title, pagerank: prOf(nd.id),
      in_degree: 0, out_degree: 0, betweenness: 0,
      year: null,
      community: Math.floor(hash01(nd.id) * 6),
      role: "", time_rank: null,
    })),
    edges: graph.edges.map((e) => ({ source: e.source, target: e.target, weight: 0 })),
    communities: [],
    modularity: null,
    insights: { cornerstone: [], peripheral: [] },
  };
}

export default function GraphConstellation({ graph }: { graph: GraphData }) {
  const { theme } = useShell();
  const mini = useMemo(() => toMiniGraph(graph), [graph]);
  const top = (graph.metrics?.nodes ?? []).slice(0, 3);
  const maxPr = Math.max(...top.map((t) => t.pagerank), 0.0001);
  return (
    <>
      <div style={{ border: "1px dashed var(--line)", borderRadius: "var(--radius-md)",
        overflow: "hidden", margin: "var(--space-2) 0 0" }}>
        <StarMapMini graph={mini} sky={null} theme={theme} height={200} />
      </div>
      {top.map((t) => (
        <div key={t.paper_id} style={{ marginTop: 6 }}>
          <div className="kv" style={{ display: "flex", justifyContent: "space-between" }}>
            <span>{t.title.slice(0, 30)}</span>
            <span>PageRank {t.pagerank} · 被引 {t.in_degree} · 引出 {t.out_degree}</span>
          </div>
          <div style={{ height: 6, background: "var(--surface-2)", borderRadius: 3 }}>
            <div style={{ width: `${Math.round((t.pagerank / maxPr) * 100)}%`, height: "100%",
              background: "var(--accent)", borderRadius: 3 }} />
          </div>
        </div>
      ))}
      {top.length === 0 && <p className="kv">库内暂无引用边。</p>}
      <p className="kv" style={{ margin: "var(--space-2) 0 0" }}>
        <Link className="chip accent" style={{ fontSize: 11 }} href="/graph">
          在图谱中心打开 →（3D 星图 · G6 交互 · 社区综述 · 研究缝隙）
        </Link>
      </p>
    </>
  );
}
