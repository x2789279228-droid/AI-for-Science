"use client";

/**
 * 引用图谱速览行（v3 去星图）：Graph Agent 的 graph_data → Top PageRank 条 + 图谱直达链接。
 * 原迷你星座画布（StarMapMini）已随装饰层下线，信息由文字与数字条完整承载。
 * 外框由调用方（GraphView 的 .artifact-card）提供，本组件只渲染条目。
 */
import Link from "next/link";
import type { GraphData } from "@/lib/api";

export default function GraphConstellation({ graph }: { graph: GraphData }) {
  const top = (graph.metrics?.nodes ?? []).slice(0, 3);
  const maxPr = Math.max(...top.map((t) => t.pagerank), 0.0001);
  return (
    <>
      {top.map((t) => (
        <div key={t.paper_id} className="pr-row">
          <div className="pr-meta">
            <span className="ellipsis">{t.title.slice(0, 30)}</span>
            <span className="num">PageRank {t.pagerank} · 被引 {t.in_degree} · 引出 {t.out_degree}</span>
          </div>
          <div className="pr-track">
            <i style={{ width: `${Math.round((t.pagerank / maxPr) * 100)}%` }} />
          </div>
        </div>
      ))}
      {top.length === 0 && <p className="kv">库内暂无引用边。</p>}
      <p className="kv" style={{ marginTop: "var(--space-2)" }}>
        <Link className="chip accent" href="/graph">
          在图谱中心打开（G6 交互 · 时间机 · 社区综述 · 研究缝隙）
        </Link>
      </p>
    </>
  );
}
