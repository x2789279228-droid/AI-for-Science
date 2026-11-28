"use client";

/**
 * 观星台首屏（子午星图 P4）：品牌 + 主张 + 星野 + 三道门闸。
 * - 星野 = 零依赖 2D canvas（确定性布点，resize 重绘；无 rAF 常驻循环，
 *   闪烁用一次性 CSS 呼吸，reduced-motion 下静止）——首页首包零增量
 * - 数字带与门闸只做展示与跳转；文献数据复用 fetchGraph 的 120s 客户端缓存
 * - 不引入任何 e2e 锚点（wb-stats/wb-qa/wb-graph 原样保留在下方工作台）
 */
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { fetchGraph } from "@/lib/api";

/** FNV-1a → [0,1)：确定性星野布点（与 StarMapMini 同族）。 */
function hash01(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967295;
}

export default function ObservatoryHero({ paperCount }: { paperCount: number }) {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  const [edges, setEdges] = useState<number | null>(null);
  const [external, setExternal] = useState<number | null>(null);

  useEffect(() => {
    fetchGraph().then((g) => {
      setEdges(g.edge_count);
      setExternal(g.external_count);
    }).catch(() => { /* 数据带失败静默：星野与门闸不受影响 */ });
  }, []);

  useEffect(() => {
    const draw = () => {
      const cv = cvRef.current;
      if (!cv) return;
      const w = cv.clientWidth || 800;
      const h = cv.clientHeight || 480;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      cv.width = Math.round(w * dpr);
      cv.height = Math.round(h * dpr);
      const ctx = cv.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      // 深空底：读舞台令牌 --stage-bg（随皮肤换装；fallback 玄墨）
      const stageBg = getComputedStyle(document.documentElement)
        .getPropertyValue("--stage-bg").trim() || "#16130f";
      const g = ctx.createRadialGradient(w * 0.62, h * 0.4, h * 0.05, w * 0.5, h * 0.5, Math.max(w, h) * 0.85);
      g.addColorStop(0, stageBg);
      g.addColorStop(0.55, stageBg);
      g.addColorStop(1, "#0a0912");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
      // 浑天仪环（两道椭圆弧线，纯装饰）
      ctx.strokeStyle = "rgba(217,169,60,0.20)";
      ctx.lineWidth = 1;
      for (const [rx, ry, rot] of [[w * 0.34, h * 0.30, -0.22], [w * 0.44, h * 0.38, 0.18]] as const) {
        ctx.beginPath();
        ctx.ellipse(w * 0.62, h * 0.46, rx, ry, rot, 0, Math.PI * 2);
        ctx.stroke();
      }
      // 星野：三层亮度 + 少量鎏金
      for (let i = 0; i < 170; i++) {
        const x = hash01(`x${i}`) * w;
        const y = hash01(`y${i}`) * h;
        const r = 0.5 + hash01(`r${i}`) * 1.1;
        const gold = hash01(`g${i}`) > 0.86;
        ctx.fillStyle = gold
          ? `rgba(232,189,88,${0.4 + hash01(`a${i}`) * 0.5})`
          : `rgba(237,230,214,${0.12 + hash01(`a${i}`) * 0.5})`;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
      }
      // 主星（右上的最亮一颗，带十字光芒）
      const sx = w * 0.78, sy = h * 0.30;
      const sg = ctx.createRadialGradient(sx, sy, 0, sx, sy, 26);
      sg.addColorStop(0, "rgba(246,227,166,0.95)");
      sg.addColorStop(0.4, "rgba(217,169,60,0.35)");
      sg.addColorStop(1, "rgba(217,169,60,0)");
      ctx.fillStyle = sg;
      ctx.beginPath();
      ctx.arc(sx, sy, 26, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = "rgba(246,227,166,0.6)";
      ctx.lineWidth = 0.8;
      ctx.beginPath();
      ctx.moveTo(sx - 14, sy); ctx.lineTo(sx + 14, sy);
      ctx.moveTo(sx, sy - 14); ctx.lineTo(sx, sy + 14);
      ctx.stroke();
    };
    draw();
    window.addEventListener("resize", draw);
    return () => window.removeEventListener("resize", draw);
  }, []);

  const scrollDown = () => {
    document.querySelector(".wb-section-title")
      ?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const stats: [string, string][] = [
    [paperCount > 0 ? String(paperCount) : "—", "篇文献"],
    [edges != null ? String(edges) : "—", "库内引用边"],
    [external != null ? String(external) : "—", "外部引用追踪"],
  ];

  return (
    <section className="obs-hero" aria-label="观星台">
      <canvas ref={cvRef} className="obs-hero-sky" aria-hidden="true" />
      <div className="obs-hero-inner">
        <div className="obs-hero-brand">
          <span className="obs-wordmark">MERIDIAN</span>
          <span className="obs-hero-badge">科研助手 Agent</span>
        </div>
        <p className="obs-eyebrow">循证 · 可审计的科研证据系统</p>
        <h2 className="obs-title">让每个结论，<br />都能点回原文那一行</h2>
        <p className="obs-sub">把论文读成星图：每颗星是一篇文献，每条连线是一次引用，每次回答都回得到出处。</p>
        <div className="obs-stats num">
          {stats.map(([v, k]) => (
            <div key={k} className="obs-stat">
              <b className="obs-stat-num">{v}</b>
              <span>{k}</span>
            </div>
          ))}
        </div>
        <div className="obs-gates">
          <Link className="btn primary obs-gate" href="/chat">开始提问</Link>
          <Link className="btn obs-gate" href="/graph">打开星图</Link>
          <button type="button" className="btn ghost obs-gate" onClick={scrollDown}>
            浏览文献 ↓
          </button>
        </div>
      </div>
      <div className="obs-cue" aria-hidden>下滚 · 进入工作台</div>
    </section>
  );
}
