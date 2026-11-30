"use client";

/**
 * 子午星图 P1：3D 引用星图（three + 3d-force-graph，二者均经 loader 惰性加载）。
 * - 库内星   = /api/graph 节点：大小=PageRank、颜色=社区、基石论文鎏金环
 * - 背景星野 = /api/graph/sky 聚合星：被 ≥2 篇库内文献共同引用的外部条目（如实数据）
 * - 主题色  ：社区/边取 CANVAS[theme]（design-tokens 使用规则 6）；
 *             舞台底色/鎏金读 CSS 舞台令牌 --stage-bg / --stage-ring（随皮肤换装）
 * - 生命周期：不可见/切后台/暂停 prop → 停动画；卸载 _destructor() 防 WebGL 上下文泄漏
 * - 交互    ：点库内星 → onSelect(节点)（图谱页据此开星档抽屉）；点空白 → onSelect(null)
 * - 时序生态（第 4 步）：yearRange 时间机窗口 → nodeVisibility/linkVisibility 切换
 *   （不重建图、不触发力导向重排）；入库年(created)/未知年份论文恒显；背景星无年份
 *   随最早引用它的论文出现；边两端可见才显示；新出现的星一次 600ms 亮起。
 */
import { useEffect, useRef } from "react";
import type { FullGraph, GraphSky, GraphNode } from "@/lib/api";
import { canvasTheme, type Theme } from "@/lib/theme-registry";
import { loadStarMap } from "@/lib/three-loader";
import { paperEffectiveYear, starVisible, type YearRange } from "@/lib/tm-stats";

interface SmNode {
  id: string;
  kind: "paper" | "ref";
  title: string;
  pagerank: number;
  community: number;
  role: string;
  year: number | null;
  // 时序生态：arxiv/pub_year/created/unknown（created=入库年→按未知）。
  // 字段名与后端/共享口径（lib/tm-stats.paperEffectiveYear 读 year_source）一致——
  // 此前叫 yearSource，paperEffectiveYear 读不到，入库年论文失去「恒显」（复检高2）。
  year_source?: string;
  appearYear?: number | null; // 背景星无年份时随最早引用它的论文出现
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

export default function StarMap3D({ graph, sky, theme, paused, onSelect,
                                     yearRange }: {
  graph: FullGraph;
  sky: GraphSky | null;
  theme: Theme;
  paused?: boolean;
  onSelect: (n: GraphNode | null) => void;
  yearRange?: YearRange;                       // 时间机窗口（[null,null]=默认全显）
}) {
  // 窗口统计不再由本组件回传（B3）：页面用 lib/tm-stats 的纯函数统一计算，
  // 3D 与平面共用同一结果——平面模式不再依赖 3D 回传。
  const boxRef = useRef<HTMLDivElement | null>(null);
  const fgRef = useRef<FG3D | null>(null);
  const selectRef = useRef(onSelect);
  selectRef.current = onSelect;
  const pausedRef = useRef(paused);
  pausedRef.current = !!paused;
  // 时序生态：可见性应用器由建图 effect 注册；yearRange effect 经 ref 调用（零重建切换）
  const applyVisRef = useRef<((r: YearRange) => void) | null>(null);
  const visRef = useRef<Set<string> | null>(null);      // 当前可见 id 集（点击/悬停守卫）
  const yearRangeRef = useRef<YearRange>(yearRange ?? [null, null]);
  yearRangeRef.current = yearRange ?? [null, null];
  const prevVisRef = useRef<Set<string> | null>(null);   // 上一窗口可见集（新亮起星检测）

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
      // 时序生态：论文星的有效年份（入库年 created 按未知口径 → null，恒显）
      const paperEffYear = new Map<string, number | null>();
      for (const n of graph.nodes) {
        const ys: string = n.year_source ?? "unknown";
        const eff = paperEffectiveYear(n);
        paperEffYear.set(n.paper_id, eff);
        nodes.push({ id: n.paper_id, kind: "paper", title: n.title, pagerank: n.pagerank,
          community: n.community, role: n.role, year: n.year, year_source: ys, n: 1 });
        ids.add(n.paper_id);
      }
      for (const e of graph.edges) links.push({ source: e.source, target: e.target, kind: "cite", w: e.weight });
      for (const r of sky?.refs ?? []) {
        const id = `ref:${r.k}`;
        if (ids.has(id)) continue;
        ids.add(id);
        // 背景星无年份 → 随最早引用它的论文出现（引用论文年份也未知时恒显）
        const citedYears = r.cited_by
          .map((p) => paperEffYear.get(p))
          .filter((y): y is number => y != null);
        nodes.push({ id, kind: "ref", title: r.title, pagerank: 0, community: -1, role: "",
          year: r.year, appearYear: citedYears.length ? Math.min(...citedYears) : null, n: r.n });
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
      // B4：节点基准尺寸表（id → 建图时的 scale）——亮起动画从这里取基准，
      // 600ms 内隐藏再显示时不再把动画中途的尺寸当基准（星体此后一直偏大的根因）。
      const baseScale = new Map<string, number>();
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
        let obj: import("three").Object3D = star;
        if (nd.role === "cornerstone") {
          const ring = new THREE.Sprite(new THREE.SpriteMaterial({
            map: new THREE.CanvasTexture(glowCanvas(stageRing, true)),
            transparent: true, depthWrite: false,
          }));
          ring.scale.set(s * 1.7, s * 1.7, 1);
          const g = new THREE.Group();
          g.add(star);
          g.add(ring);
          obj = g;
        }
        baseScale.set(nd.id, obj.scale.x);
        return obj;
      });
      fg.nodeLabel((raw: object) => {
        const nd = raw as SmNode;
        // 时序生态：不可见节点不响应悬停（可见性集合守卫）
        if (visRef.current && !visRef.current.has(nd.id)) return "";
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
        // B5：不可见星（含背景星）点击不响应——与悬停守卫共用 visRef 同一可见集
        if (visRef.current && !visRef.current.has(nd.id)) return;
        if (nd.kind !== "paper") { selectRef.current(null); return; }
        selectRef.current(graph.nodes.find((x) => x.paper_id === nd.id) ?? null);
      });
      fg.onBackgroundClick(() => selectRef.current(null));

      // ---- 时序生态（第 4 步）：时间机可见性应用器（yearRange effect 经 ref 调用） ----
      const effYearOf = (nd: SmNode): number | null => {
        if (nd.kind === "paper") return paperEffectiveYear(nd);
        return nd.year ?? nd.appearYear ?? null;   // 背景星无年份随最早引用论文出现
      };
      // B4 + 复检低8：亮起动画按「批」管理——同一节点只允许属于一个活跃循环
      // （新批与旧批**重叠**时才取消旧批并复位尺寸，防两循环同写一颗星污染基准）；
      // 播放逐年推进时相邻批次节点不相交，旧批动画自然播完，不再每帧被全局截断。
      type PulseObj = NonNullable<(SmNode & {
        __threeObj?: { scale: { x: number; setScalar: (v: number) => void } } })["__threeObj"]>;
      type PulseLoop = { ids: Set<string>; objs: { id: string; obj: PulseObj }[]; raf: number | null };
      const activePulses: PulseLoop[] = [];
      const cancelLoop = (loop: PulseLoop) => {
        if (loop.raf != null) { cancelAnimationFrame(loop.raf); loop.raf = null; }
        for (const { id, obj } of loop.objs) obj.scale.setScalar(baseScale.get(id) ?? obj.scale.x);
        const i = activePulses.indexOf(loop);
        if (i >= 0) activePulses.splice(i, 1);
      };
      const cancelOverlappingPulses = (ids: Iterable<string>) => {
        const set = ids instanceof Set ? ids : new Set(ids);
        for (const loop of [...activePulses]) {
          for (const id of set) {
            if (loop.ids.has(id)) { cancelLoop(loop); break; }
          }
        }
      };
      const applyVis = (range: YearRange) => {
        const vis = new Set<string>();
        for (const nd of nodes) {
          if (!starVisible(effYearOf(nd), range)) continue;
          vis.add(nd.id);
        }
        visRef.current = vis;
        // 可见星数写到 DOM：e2e 据此断言「3D 实际可见数 = 页面统计数」——两处口径
        // 分叉时（如此前 yearSource/year_source 字段名不一致导致入库年论文被隐藏）可被自动化发现
        if (boxRef.current) boxRef.current.dataset.visibleStars = String(vis.size);
        try {
          // nodeVisibility/linkVisibility：只切换可见性，不重建图、不触发力导向重排
          // （重建/重排会破坏确定性布局，且 onEngineStop 会再次 zoomToFit 使镜头每年跳）
          (fg as unknown as { nodeVisibility: (f: (n: object) => boolean) => unknown })
            .nodeVisibility((raw: object) => vis.has((raw as SmNode).id));
          (fg as unknown as { linkVisibility: (f: (l: object) => boolean) => unknown })
            .linkVisibility((raw: object) => {
              const l = raw as SmLink;
              const sid = typeof l.source === "object" ? (l.source as unknown as SmNode).id : String(l.source);
              const tid = typeof l.target === "object" ? (l.target as unknown as SmNode).id : String(l.target);
              return vis.has(sid) && vis.has(tid);
            });
        } catch { /* 运行时不支持 → 退回全显（默认视图语义不变） */ }
        // 新出现的星：一次 600ms 亮起（rAF 驱动；prefers-reduced-motion 时关闭）。
        // 统计改由页面按 lib/tm-stats 纯函数计算（B3），此处不再回传。
        const prev = prevVisRef.current;
        prevVisRef.current = vis;
        const reduceMotion = typeof window !== "undefined"
          && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        const incoming = prev && !reduceMotion
          ? [...vis].filter((id) => !prev.has(id))
          : [];
        cancelOverlappingPulses(incoming);   // 仅取消与新批重叠的旧循环（复检低8）
        if (incoming.length) {
          const dataNodes = fg.graphData().nodes as (SmNode & { __threeObj?: PulseObj })[];
          const objById = new Map(dataNodes.map((n) => [n.id, n.__threeObj]));   // 集合查找，免 O(n²) 扫描
          const batch = incoming
            .map((id) => ({ id, obj: objById.get(id) }))
            .filter((x): x is { id: string; obj: PulseObj } => !!x.obj);
          if (batch.length) {
            const loop: PulseLoop = { ids: new Set(batch.map((b) => b.id)), objs: batch, raf: null };
            activePulses.push(loop);
            const t0 = performance.now();
            const pulse = (t: number) => {
              const k = Math.min(1, (t - t0) / 600);
              for (const { id, obj } of loop.objs) {
                const base = baseScale.get(id) ?? obj.scale.x;
                obj.scale.setScalar(base * (1 + 0.6 * Math.sin(Math.PI * k)));
              }
              if (k < 1) {
                loop.raf = requestAnimationFrame(pulse);
              } else {
                for (const { id, obj } of loop.objs) obj.scale.setScalar(baseScale.get(id) ?? obj.scale.x);
                loop.raf = null;
                const i = activePulses.indexOf(loop);
                if (i >= 0) activePulses.splice(i, 1);
              }
            };
            loop.raf = requestAnimationFrame(pulse);
          }
        }
      };
      applyVisRef.current = applyVis;
      applyVis(yearRangeRef.current);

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
        for (const loop of [...activePulses]) cancelLoop(loop);   // B4：卸载/重建取消全部亮起循环并复位尺寸
        applyVisRef.current = null;           // B5：清空重建期残留（应用器/可见集/上一窗口集）
        visRef.current = null;
        prevVisRef.current = null;
        try { fgRef.current?.pauseAnimation(); } catch { /* 忽略 */ }
        try { fgRef.current?._destructor(); } catch { /* 忽略 */ }
        fgRef.current = null;
        if (boxRef.current) boxRef.current.innerHTML = "";
      };
    })();
    return () => { dead = true; cleanup?.(); };
  }, [graph, sky, theme]);

  // 时序生态（第 4 步）：时间机窗口变化 → 可见性切换（不重建图、镜头不跳）
  useEffect(() => {
    applyVisRef.current?.(yearRange ?? [null, null]);
  }, [yearRange, graph, sky]);

  return <div ref={boxRef} style={{ width: "100%", height: "100%" }} />;
}
