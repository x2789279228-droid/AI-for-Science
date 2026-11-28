"use client";

/**
 * 子午星图 P1：3D 引用星图（three + 3d-force-graph，二者均经 loader 惰性加载）。
 * - 库内星   = /api/graph 节点：大小=PageRank、颜色=社区、基石论文鎏金环
 * - 背景星野 = /api/graph/sky 聚合星：被 ≥2 篇库内文献共同引用的外部条目（如实数据）
 * - 主题色  ：社区/边取 CANVAS[theme]（design-tokens 使用规则 6）；
 *             舞台底色/鎏金读 CSS 舞台令牌 --stage-bg / --stage-ring（随皮肤换装）
 * - 生命周期：不可见/切后台/暂停 prop → 停动画；卸载 _destructor() 防 WebGL 上下文泄漏
 * - 交互    ：点库内星 → onSelect(节点)（图谱页据此开星档抽屉）；点空白 → onSelect(null)
 */
import { useEffect, useRef } from "react";
import type { FullGraph, GraphSky, GraphNode } from "@/lib/api";
import { canvasTheme, type Theme } from "@/lib/theme-registry";
import { loadStarMap } from "@/lib/three-loader";

interface SmNode {
  id: string;
  kind: "paper" | "ref";
  title: string;
  pagerank: number;
  community: number;
  role: string;
  year: number | null;
  n: number;
}
interface SmLink { source: string; target: string; kind: "cite" | "ref"; w: number }

type FG3D = InstanceType<(typeof import("3d-force-graph"))["default"]>;

const texCache = new Map<string, HTMLCanvasElement>();

function hexToRgba(hex: string, a: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return hex;
  const v = parseInt(m[1], 16);
  return `rgba(${(v >> 16) & 255},${(v >> 8) & 255},${v & 255},${a})`;
}

/** 星光贴纸（径向光晕 / 基石鎏金环），按颜色缓存，避免每帧重绘。 */
function glowCanvas(color: string, ring: boolean): HTMLCanvasElement {
  const key = `${color}|${ring ? "r" : "g"}`;
  const hit = texCache.get(key);
  if (hit) return hit;
  const size = 96;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const x = c.getContext("2d")!;
  if (ring) {
    const halo = x.createRadialGradient(size / 2, size / 2, size * 0.16, size / 2, size / 2, size / 2);
    halo.addColorStop(0, hexToRgba(color, 0.28));
    halo.addColorStop(1, hexToRgba(color, 0));
    x.fillStyle = halo;
    x.fillRect(0, 0, size, size);
    x.strokeStyle = color;
    x.lineWidth = 3;
    x.beginPath();
    x.arc(size / 2, size / 2, size * 0.3, 0, Math.PI * 2);
    x.stroke();
  } else {
    const g = x.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    g.addColorStop(0, hexToRgba(color, 0.95));
    g.addColorStop(0.18, hexToRgba(color, 0.75));
    g.addColorStop(0.45, hexToRgba(color, 0.16));
    g.addColorStop(1, hexToRgba(color, 0));
    x.fillStyle = g;
    x.fillRect(0, 0, size, size);
  }
  texCache.set(key, c);
  return c;
}

function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

/** FNV-1a → [0,1)：背景星野的确定性偏移（同 StarMapMini）。 */
function hash01(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967295;
}

export default function StarMap3D({ graph, sky, theme, paused, onSelect }: {
  graph: FullGraph;
  sky: GraphSky | null;
  theme: Theme;
  paused?: boolean;
  onSelect: (n: GraphNode | null) => void;
}) {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const fgRef = useRef<FG3D | null>(null);
  const selectRef = useRef(onSelect);
  selectRef.current = onSelect;
  const pausedRef = useRef(paused);
  pausedRef.current = !!paused;

  useEffect(() => {
    let dead = false;
    let cleanup: (() => void) | null = null;
    (async () => {
      const [mod, THREE] = await Promise.all([loadStarMap(), import("three")]);
      const box = boxRef.current;
      if (dead || !box) return;

      const pal = canvasTheme(theme);
      const stageBg = cssVar("--stage-bg", "#16130f");
      const stageRing = cssVar("--stage-ring", "#d9a93c");

      const nodes: SmNode[] = [];
      const links: SmLink[] = [];
      const ids = new Set<string>();
      for (const n of graph.nodes) {
        nodes.push({ id: n.paper_id, kind: "paper", title: n.title, pagerank: n.pagerank,
          community: n.community, role: n.role, year: n.year, n: 1 });
        ids.add(n.paper_id);
      }
      for (const e of graph.edges) links.push({ source: e.source, target: e.target, kind: "cite", w: e.weight });
      for (const r of sky?.refs ?? []) {
        const id = `ref:${r.k}`;
        if (ids.has(id)) continue;
        ids.add(id);
        nodes.push({ id, kind: "ref", title: r.title, pagerank: 0, community: -1, role: "", year: r.year, n: r.n });
        // 星野默认不画线（归属见悬停提示与抽屉）；仅高共引星留一条"星座锚线"
        if (r.n >= 6) for (const p of r.cited_by) if (ids.has(p)) links.push({ source: p, target: id, kind: "ref", w: 0 });
      }

      // 确定性 3D 布局（与 StarMapMini 同族）：
      // 社区按规模落 3D 方位环 → 社区内按 PageRank 黄金角螺旋 → 背景星钉在引用论文质心附近。
      // 全部节点 fx/fy/fz 钉死：布局可复现、免力导向收敛毛球、打开即完整星座。
      const byComm = new Map<number, SmNode[]>();
      for (const n of nodes) {
        if (n.kind === "paper") {
          const a = byComm.get(n.community) ?? [];
          a.push(n);
          byComm.set(n.community, a);
        }
      }
      const comms = [...byComm.keys()].sort((a, b) => byComm.get(b)!.length - byComm.get(a)!.length);
      const R1 = 150, R2 = 56;
      const nodePos = new Map<string, { x: number; y: number; z: number }>();
      comms.forEach((c, i) => {
        const ang = (i / comms.length) * Math.PI * 2;
        const ccx = Math.cos(ang) * R1;
        const ccy = Math.sin(ang * 2 + i) * 70;
        const ccz = Math.sin(ang) * R1 * 0.6;
        const list = byComm.get(c)!.slice().sort((a, b) => b.pagerank - a.pagerank);
        list.forEach((n, j) => {
          const rr = R2 * Math.sqrt((j + 0.6) / list.length);
          const th = j * 2.399 + i;
          nodePos.set(n.id, {
            x: ccx + Math.cos(th) * rr,
            y: ccy + Math.sin(th) * rr * 0.9,
            z: ccz + Math.sin(th) * rr * 0.7,
          });
        });
      });
      for (const r of sky?.refs ?? []) {
        const pts = r.cited_by.map((p) => nodePos.get(p)).filter((p): p is { x: number; y: number; z: number } => !!p);
        if (!pts.length) continue;
        const mx = pts.reduce((s, p) => s + p.x, 0) / pts.length;
        const my = pts.reduce((s, p) => s + p.y, 0) / pts.length;
        const mz = pts.reduce((s, p) => s + p.z, 0) / pts.length;
        const h1 = hash01(r.k), h2 = hash01(`${r.k}#`);
        const d = 24 + h1 * 52;
        const a2 = h2 * Math.PI * 2;
        nodePos.set(`ref:${r.k}`, {
          x: mx + Math.cos(a2) * d,
          y: my + (h1 - 0.5) * 110,
          z: mz + Math.sin(a2) * d * 0.8,
        });
      }
      for (const nd of nodes as (SmNode & { x?: number; y?: number; z?: number; fx?: number; fy?: number; fz?: number })[]) {
        const p = nodePos.get(nd.id);
        if (p) { nd.x = p.x; nd.y = p.y; nd.z = p.z; nd.fx = p.x; nd.fy = p.y; nd.fz = p.z; }
      }

      box.innerHTML = "";   // 防双重挂载残留画布
      const fg: FG3D = new mod.default(box, { controlType: "orbit" });
      fgRef.current = fg;
      const communityColor = (c: number) =>
        pal.community[((c % pal.community.length) + pal.community.length) % pal.community.length];

      fg.backgroundColor(stageBg).showNavInfo(false);
      // 俯角取景：让三个社区环呈现错落的立体感（用户仍可自由环绕/缩放）
      try { fg.cameraPosition({ x: 0, y: 240, z: 430 }); } catch { /* 忽略 */ }
      fg.graphData({ nodes, links });
      fg.nodeThreeObject((raw: object) => {
        const nd = raw as SmNode;
        const color = nd.kind === "paper" ? communityColor(nd.community) : pal.edgeMid;
        const star = new THREE.Sprite(new THREE.SpriteMaterial({
          map: new THREE.CanvasTexture(glowCanvas(color, false)),
          transparent: true, depthWrite: false,
        }));
        const s = nd.kind === "paper"
          ? 9 + Math.min(26, nd.pagerank * 110)
          : 1.9 + Math.min(2.6, nd.n * 0.6);
        star.scale.set(s, s, 1);
        if (nd.role === "cornerstone") {
          const ring = new THREE.Sprite(new THREE.SpriteMaterial({
            map: new THREE.CanvasTexture(glowCanvas(stageRing, true)),
            transparent: true, depthWrite: false,
          }));
          ring.scale.set(s * 1.7, s * 1.7, 1);
          const g = new THREE.Group();
          g.add(star);
          g.add(ring);
          return g;
        }
        return star;
      });
      fg.nodeLabel((raw: object) => {
        const nd = raw as SmNode;
        const meta = nd.kind === "paper"
          ? [nd.year ? String(nd.year) : "", `PageRank ${nd.pagerank}`,
             nd.role === "cornerstone" ? "基石" : ""].filter(Boolean).join(" · ")
          : `被 ${nd.n} 篇库内文献共同引用（背景星）`;
        return `<div style="max-width:280px;font:12px/1.5 'Segoe UI','PingFang SC',sans-serif">`
          + `<b>${nd.title}</b><br/><span style="opacity:.72">${meta}</span></div>`;
      });
      // 暗舞台配色的边：强=主题强边色；弱=社区首色低透明（classic 的 edgeWeak 近白，暗底反白）
      fg.linkColor((raw: object) => {
        const l = raw as SmLink;
        if (l.kind === "ref") return pal.edgeWeak;
        return l.w >= 1 ? pal.edgeStrong : pal.community[0];
      });
      // d.ts 只给了 linkOpacity 的数值签名（运行时支持 accessor）——按库惯例做窄断言
      (fg as unknown as { linkOpacity: (a: (l: object) => number) => FG3D })
        .linkOpacity((raw: object) => {
          const l = raw as SmLink;
          // 背景星连线刻意压暗：星野是"衬托"，不该盖过库内引用骨架
          return l.kind === "cite" ? (l.w >= 1 ? 0.55 : 0.2) : 0.05;
        });
      fg.linkWidth(0);
      const charge = fg.d3Force("charge");
      if (charge) charge.strength(-170);
      const linkForce = fg.d3Force("link");
      if (linkForce) {
        // 库内引用边短而紧（骨架），星野连线长而松（外圈）
        (linkForce as unknown as { distance: (f: (l: object) => number) => unknown })
          .distance((raw: object) => ((raw as SmLink).kind === "cite" ? 26 : 62));
      }
      fg.onEngineStop(() => { try { fgRef.current?.zoomToFit(700, 48); } catch { /* 忽略 */ } });
      fg.onNodeClick((raw: object) => {
        const nd = raw as SmNode;
        if (nd.kind !== "paper") { selectRef.current(null); return; }
        selectRef.current(graph.nodes.find((x) => x.paper_id === nd.id) ?? null);
      });
      fg.onBackgroundClick(() => selectRef.current(null));

      // 尺寸自适应（抽屉开合 / 沉浸切换 / 窗口变化）
      const fit = () => {
        const el = boxRef.current;
        const inst = fgRef.current;
        if (!el || !inst) return;
        const w = el.clientWidth, h = el.clientHeight;
        if (w > 50 && h > 50) inst.width(w).height(h);
      };
      fit();
      const ro = new ResizeObserver(() => fit());
      ro.observe(box);

      // 可见性节能：不可见 / 切后台 / 暂停 prop → 停动画
      const applyPause = () => {
        const inst = fgRef.current;
        if (!inst) return;
        if (pausedRef.current || document.hidden) inst.pauseAnimation();
        else inst.resumeAnimation();
      };
      applyPause();
      const onVis = () => applyPause();
      document.addEventListener("visibilitychange", onVis);
      const io = new IntersectionObserver((es) => {
        for (const e of es) {
          if (!fgRef.current) continue;
          if (e.isIntersecting) { if (!pausedRef.current && !document.hidden) fgRef.current.resumeAnimation(); }
          else fgRef.current.pauseAnimation();
        }
      }, { threshold: 0.02 });
      io.observe(box);

      cleanup = () => {
        document.removeEventListener("visibilitychange", onVis);
        ro.disconnect();
        io.disconnect();
        try { fgRef.current?.pauseAnimation(); } catch { /* 忽略 */ }
        try { fgRef.current?._destructor(); } catch { /* 忽略 */ }
        fgRef.current = null;
        if (boxRef.current) boxRef.current.innerHTML = "";
      };
    })();
    return () => { dead = true; cleanup?.(); };
  }, [graph, sky, theme]);

  return <div ref={boxRef} style={{ width: "100%", height: "100%" }} />;
}
