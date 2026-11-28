"use client";

/**
 * 子午星图 P2：首页星图速览（零依赖 2D canvas，确定性布局）。
 * - 不加载 three / G6（首页首包零增量；此前 G6 缩略在此处近乎空白，一并换掉）
 * - 布局：社区按规模落在大圆方位角，社区内按 PageRank 排序落小圆——确定性可复现
 * - 数据：fetchGraph()（库内星+引用边）+ 可选 fetchGraphSky()（背景星野，如实数据）
 * - 主题：社区/边取 CANVAS[theme]；鎏金读舞台令牌 --stage-ring
 */
import { useEffect, useRef } from "react";
import type { FullGraph, GraphSky, GraphNode } from "@/lib/api";
import { canvasTheme, type Theme } from "@/lib/theme-registry";

function hash01(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967295;
}

function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

export default function StarMapMini({ graph, sky, theme, height }: {
  graph: FullGraph;
  sky: GraphSky | null;
  theme: Theme;
  height: number;
}) {
  const cvRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const cv = cvRef.current;
    if (!cv) return;
    const w = cv.clientWidth || 300;
    const h = height;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
    const ctx = cv.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const pal = canvasTheme(theme);
    const ring = cssVar("--stage-ring", "#d9a93c");
    const communityColor = (c: number) =>
      pal.community[((c % pal.community.length) + pal.community.length) % pal.community.length];

    // 孤立节点过滤（与 /graph 页同一口径：引用图谱只画有引用关系的星）
    const linked = new Set<string>();
    for (const e of graph.edges) { linked.add(e.source); linked.add(e.target); }
    const nodes: GraphNode[] = graph.nodes.filter((n) => linked.has(n.paper_id));
    if (!nodes.length) return;

    // 确定性布局：社区按规模排大圆方位，社区内按 PageRank 排小圆
    const byComm = new Map<number, GraphNode[]>();
    for (const n of nodes) {
      const a = byComm.get(n.community) ?? [];
      a.push(n);
      byComm.set(n.community, a);
    }
    const comms = [...byComm.keys()].sort((a, b) => byComm.get(b)!.length - byComm.get(a)!.length);
    const cx = w / 2, cy = h / 2;
    const R = Math.min(w, h) * 0.30;
    const r2 = Math.min(w, h) * 0.155;
    const pos = new Map<string, { x: number; y: number; n: GraphNode }>();
    comms.forEach((c, i) => {
      const ang = (i / comms.length) * Math.PI * 2 - Math.PI / 2;
      const ccx = cx + Math.cos(ang) * R;
      const ccy = cy + Math.sin(ang) * R * 0.74;
      const list = byComm.get(c)!.slice().sort((a, b) => b.pagerank - a.pagerank);
      list.forEach((n, j) => {
        const a2 = (j / Math.max(1, list.length)) * Math.PI * 2 + (i % 2) * 0.5;
        const rr = r2 * (list.length <= 2 ? 0.4 : j % 2 ? 0.62 : 1);
        pos.set(n.paper_id, { x: ccx + Math.cos(a2) * rr, y: ccy + Math.sin(a2) * rr * 0.72, n });
      });
    });

    // 背景星野：落在其引用论文质心附近（哈希偏移，确定性）
    const skyDots: { x: number; y: number; a: number }[] = [];
    for (const r of sky?.refs ?? []) {
      const pts = r.cited_by.map((p) => pos.get(p)).filter((p): p is { x: number; y: number; n: GraphNode } => !!p);
      if (!pts.length) continue;
      const mx = pts.reduce((s, p) => s + p.x, 0) / pts.length;
      const my = pts.reduce((s, p) => s + p.y, 0) / pts.length;
      const h1 = hash01(r.k), h2 = hash01(r.k + "#");
      const d = 26 + h1 * 46;
      const ang = h2 * Math.PI * 2;
      skyDots.push({ x: mx + Math.cos(ang) * d, y: my + Math.sin(ang) * d * 0.8, a: 0.16 + Math.min(0.5, r.n * 0.14) });
    }

    // 引用边（轻微弧线）
    ctx.lineWidth = 0.7;
    for (const e of graph.edges) {
      const a = pos.get(e.source), b = pos.get(e.target);
      if (!a || !b) continue;
      const mx = (a.x + b.x) / 2 + (b.y - a.y) * 0.08;
      const my = (a.y + b.y) / 2 - (b.x - a.x) * 0.08;
      ctx.strokeStyle = e.weight >= 1
        ? pal.edgeStrong
        : e.weight > 0 ? pal.edgeMid : pal.edgeWeak;
      ctx.globalAlpha = e.weight >= 1 ? 0.5 : 0.24;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.quadraticCurveTo(mx, my, b.x, b.y);
      ctx.stroke();
    }

    // 背景星野
    ctx.globalAlpha = 1;
    for (const d of skyDots) {
      ctx.fillStyle = pal.edgeMid;
      ctx.globalAlpha = d.a;
      ctx.beginPath();
      ctx.arc(d.x, d.y, 1.1, 0, Math.PI * 2);
      ctx.fill();
    }

    // 库内星（光晕 + 星核 + 基石鎏金环）
    for (const [, p] of pos) {
      const color = communityColor(p.n.community);
      const r = 3 + Math.min(9, p.n.pagerank * 60);
      const g = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r * 2.4);
      g.addColorStop(0, color);
      g.addColorStop(0.35, color);
      g.addColorStop(1, "transparent");
      ctx.globalAlpha = 0.55;
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r * 2.4, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(p.x, p.y, Math.max(1.8, r * 0.5), 0, Math.PI * 2);
      ctx.fill();
      if (p.n.role === "cornerstone") {
        ctx.strokeStyle = ring;
        ctx.globalAlpha = 0.85;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r + 2.4, 0, Math.PI * 2);
        ctx.stroke();
        ctx.globalAlpha = 1;
      }
    }
  }, [graph, sky, theme, height]);

  return <canvas ref={cvRef} style={{ width: "100%", height, display: "block" }} aria-hidden="true" />;
}
