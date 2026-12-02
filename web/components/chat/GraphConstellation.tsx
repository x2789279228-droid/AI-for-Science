"use client";

/**
 * 星座摘要卡（v3 去星图）：Graph Agent 的 graph_data → Top PageRank 条 + 图谱直达链接。
 * 原迷你星座画布（StarMapMini）已随装饰层下线，信息由文字与数字条完整承载。
 */
import Link from "next/link";
import type { GraphData } from "@/lib/api";

export default function GraphConstellation({ graph }: { graph: GraphData }) {
  const top = (graph.metrics?.nodes ?? []).slice(0, 3);
  const maxPr = Math.max(...top.map((t) => t.pagerank), 0.0001);
  return (
    <div style={{ marginTop: "var(--space-3)", border: "1px dashed var(--line)",
      borderRadius: "var(--radius-md)", padding: "var(--space-3)" }}>
      <p className="kv" style={{ margin: "0 0 var(--space-2)" }}>
        <b>引用图谱速览</b> · {graph.nodes.length} 篇 · {graph.edges.length} 条库内边
        {graph.external_count ? ` · ${graph.external_count} 条外部引用` : ""}
      </p>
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
          在图谱中心打开 →（G6 交互 · 时间机 · 社区综述 · 研究缝隙）
        </Link>
      </p>
    </div>
  );
}
