"use client";

/**
 * 模块七：记忆因果边图（G6 只读画布）。
 * 复用 g6-loader 惰性加载器 + canvasTheme 色板。构图分两层，坐标确定性计算（不用
 * 力导向——记忆事件绝大多数互不相连，力导向会把零散点甩开再整体缩小成碎屑）：
 *   骨干 = 有因果边的事件：按连通分量分行，行内按时间从左到右，节点带编号，
 *          编号对应画布下方的事件列表；
 *   事件晕 = 暂无因果边的事件：静默排在外圈椭圆上，只表示「存在」，不抢注意力。
 * 构造失败降级为关系列表（不空屏，如实提示）。
 */
import { useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties } from "react";
import type { MemoryEdge, MemoryEvent } from "@/lib/api";
import { loadG6 } from "@/lib/g6-loader";
import { canvasTheme } from "@/lib/canvas-palette";
import { useShell } from "@/components/ShellContext";
import type { Theme } from "@/lib/theme";

/** 事件类型语义色（月面色板，与 tokens.css 对齐，无字面量；随主题取两套）：
 *  假设=琥珀（未验证）/ 实验=绿 / 结论=蓝 / 决定=紫 / 偏好=橙 / 话题=墨灰。 */
export function kindColors(theme: Theme): Record<string, string> {
  const pal = canvasTheme(theme);
  return {
    hypothesis: pal.cornerBadge,
    experiment_result: pal.community[2],
    finding: pal.community[0],
    decision: pal.community[1],
    preference: pal.community[3],
    topic: pal.edgeMid,
  };
}

/** 边语义色：refutes=红 / supersedes=琥珀 / supports=绿，其余中性。 */
function edgeColors(theme: Theme): Record<string, string> {
  const pal = canvasTheme(theme);
  return {
    refutes: pal.cornerStroke, supersedes: pal.cornerBadge, supports: pal.peripheralStroke,
  };
}

export const KIND_LABEL: Record<string, string> = {
  hypothesis: "假设", experiment_result: "实验", finding: "结论",
  decision: "决定", preference: "偏好", topic: "话题",
};

/** 事件类型徽章：实验=绿 / 假设=琥珀 / 其余中性灰。 */
const KIND_BADGE: Record<string, string> = {
  experiment_result: "badge ok", hypothesis: "badge warn",
};
export const kindBadge = (kind: string) => KIND_BADGE[kind] ?? "badge gray";

/** 边的中文标签。 */
const EDGE_LABEL: Record<string, string> = {
  refutes: "反驳", supersedes: "取代", supports: "支持",
  elaborates: "细化", same_topic: "同主题", cause: "导致",
};

/** 构图常量（像素）：事件晕离画布边的内缩 / 骨干与事件晕的最小间隙 / 骨干左右留白 /
 *  骨干相邻节点的期望节距。 */
const RING_INSET = 16;
const CORE_GAP = 24;
const CORE_SIDE = 36;
const NODE_PITCH = 48;

type Pos = { x: number; y: number };

/** 确定性构图：骨干（按时间编号）/ 事件晕 / 可画出的边 / 每个节点的画布坐标。 */
export function causalLayout(events: MemoryEvent[], edges: MemoryEdge[], w: number, h: number) {
  const known = new Set(events.map((e) => e.id));
  const parent = new Map<string, string>();
  const find = (id: string): string => {
    const p = parent.get(id);
    if (p === undefined) return id;
    const r = find(p);
    parent.set(id, r);
    return r;
  };
  const links = edges.filter((e) => e.src !== e.dst && known.has(e.src) && known.has(e.dst));
  for (const e of links) {
    const rs = find(e.src), rd = find(e.dst);
    if (rs !== rd) parent.set(rs, rd);
  }
  const linked = new Set(links.flatMap((e) => [e.src, e.dst]));

  const byTime = (a: MemoryEvent, b: MemoryEvent) =>
    a.ts_iso.localeCompare(b.ts_iso) || a.id.localeCompare(b.id);
  const core = events.filter((e) => linked.has(e.id)).sort(byTime);
  const halo = events.filter((e) => !linked.has(e.id));

  // 连通分量 → 行（大分量在前）
  const groups = new Map<string, MemoryEvent[]>();
  for (const e of core) {
    const r = find(e.id);
    const g = groups.get(r);
    if (g) g.push(e); else groups.set(r, [e]);
  }
  const rows = [...groups.values()].sort((a, b) => b.length - a.length || byTime(a[0], b[0]));

  const cx = w / 2, cy = h / 2;
  const pos: Record<string, Pos> = {};
  const seat = new Map<string, { row: number; col: number }>();
  // 事件晕：外圈椭圆，正上方起顺时针均分
  const ra = w / 2 - RING_INSET, rb = h / 2 - RING_INSET;
  halo.forEach((e, i) => {
    const t = -Math.PI / 2 + (2 * Math.PI * (i + 0.5)) / Math.max(1, halo.length);
    pos[e.id] = { x: cx + ra * Math.cos(t), y: cy + rb * Math.sin(t) };
  });
  // 骨干：行落在内切椭圆的竖直范围内；每行想要「节点数 × 节距 / 2」的半宽，再按最窄一行
  // 等比收缩——各行节距一致，且骨干始终包在事件晕里
  const ia = ra - CORE_GAP, ib = rb - CORE_GAP;
  const cap = w / 2 - CORE_SIDE;
  const ys = rows.map((_, r) => cy - ib + (2 * ib * (r + 0.5)) / rows.length);
  const chord = (y: number) => Math.min(cap, ia * Math.sqrt(Math.max(0, 1 - ((y - cy) / ib) ** 2)));
  const fit = Math.min(1, ...rows.map((row, r) => chord(ys[r]) / (row.length * NODE_PITCH)));
  rows.forEach((row, r) => {
    const half = row.length * NODE_PITCH * fit;
    row.forEach((e, j) => {
      pos[e.id] = { x: cx - half + (2 * half * (j + 0.5)) / row.length, y: ys[r] };
      seat.set(e.id, { row: r, col: j });
    });
  });
  return { pos, core, halo, links, seat };
}

export default function MemoryGraph({ events, edges, height = 320 }: {
  events: MemoryEvent[];
  edges: MemoryEdge[];
  height?: number;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  const [width, setWidth] = useState(0);
  // 主题决定整套取色；换面时画布整幅重建（G6 不支持原地换色）
  const { theme } = useShell();
  const pal = canvasTheme(theme);
  const KIND_COLOR = useMemo(() => kindColors(theme), [theme]);
  const EDGE_COLOR = useMemo(() => edgeColors(theme), [theme]);

  // 画布宽度由容器决定：首帧测量 + 跟随窗口缩放（坐标按像素构图，宽度变了要重排）
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [events.length]);

  const layout = useMemo(
    () => (width ? causalLayout(events, edges, width, height) : null),
    [events, edges, width, height],
  );

  useEffect(() => {
    if (!layout || !containerRef.current) return;
    let disposed = false;
    let inst: { destroy?: () => void } | null = null;
    loadG6().then(({ Graph }) => {
      if (disposed || !containerRef.current) return;
      const { pos, core, halo, links, seat } = layout;
      try {
        // dev StrictMode 双挂载/依赖变化会重复实例化：先清空容器防 canvas 叠加
        containerRef.current.innerHTML = "";
        const g6 = new Graph({
          container: containerRef.current,
          data: {
            nodes: [
              // 注意：G6 5.1 的合并顺序是 数据级 style → 图配置 node.style，后者会盖掉前者，
              // 所以随节点变化的 fill / stroke / lineWidth 都写在数据级，图配置只留共用的标签样式。
              ...halo.map((e) => ({
                id: e.id, data: { ...e },
                style: { ...pos[e.id], size: e.importance >= 7 ? 6 : 5, fill: pal.edgeMid, stroke: pal.edgeMid, lineWidth: 1, opacity: 0.8, labelText: "" },
              })),
              ...core.map((e, i) => ({
                id: e.id, data: { ...e },
                style: {
                  ...pos[e.id], size: e.importance >= 7 ? 26 : 22,
                  fill: pal.surface, stroke: KIND_COLOR[e.kind] ?? pal.edgeMid, lineWidth: 2.5,
                  labelText: String(i + 1),
                },
              })),
            ],
            edges: links.map((e, i) => {
              // 同行跨越中间节点的边走上方弧线，避免压住中间节点
              const arc = Math.abs(seat.get(e.src)!.col - seat.get(e.dst)!.col) > 1;
              return {
                id: e.id || `e${i}`, source: e.src, target: e.dst, data: { ...e },
                ...(arc ? {
                  type: "quadratic",
                  style: { controlOffset: pos[e.dst].x >= pos[e.src].x ? -36 : 36 },
                } : {}),
              };
            }),
          },
          node: {
            style: {
              labelPlacement: "center", labelFontSize: 11, labelFontWeight: 600, labelFill: pal.ink,
            },
          },
          edge: {
            style: {
              stroke: (d) => {
                const rel = (d as { data?: MemoryEdge }).data?.relation ?? "";
                return EDGE_COLOR[rel] ?? pal.edgeMid;
              },
              lineWidth: 1.5,
              labelText: (d) => {
                const rel = (d as { data?: MemoryEdge }).data?.relation ?? "";
                return EDGE_LABEL[rel] ?? rel;
              },
              labelFontSize: 11, labelFill: pal.text,
              labelBackground: true, labelBackgroundFill: pal.surface,
              labelBackgroundStroke: pal.axisLine, labelBackgroundLineWidth: 1,
              labelBackgroundRadius: 4, labelPadding: [1, 6],
              endArrow: true,
            },
          },
          // 画布是长页面里的卡片：滚轮留给页面滚动，Ctrl+滚轮才缩放
          behaviors: [
            { type: "zoom-canvas", enable: (event: { ctrlKey?: boolean }) => Boolean(event.ctrlKey) },
            "drag-canvas", "drag-element",
          ],
        });
        inst = g6 as unknown as { destroy?: () => void };
        void g6.render();
      } catch {
        setFailed(true);   // 构造失败 → 关系列表兜底（不空屏）
      }
    }).catch(() => setFailed(true));
    return () => {
      disposed = true;
      try { inst?.destroy?.(); } catch { /* 画布已卸载 */ }
    };
  }, [layout, pal, KIND_COLOR, EDGE_COLOR]);

  const { core, halo } = layout ?? { core: [], halo: [] };
  const relations = [...new Set((layout?.links ?? []).map((e) => e.relation))];

  if (!events.length) {
    return (
      <div className="kv muted" data-testid="memory-graph-empty">
        暂无记忆节点——随问答轮次自动积累（轮末异步抽取 + agent 主动写入）。
      </div>
    );
  }
  if (failed) {
    return (
      <div data-testid="memory-graph-fallback">
        <div className="kv muted">图引擎不可用，已降级为关系列表：</div>
        <ul className="kv">
          {edges.slice(0, 12).map((e) => (
            <li key={e.id}>
              {e.src.slice(0, 10)} —[{e.relation}×{e.confirm_count}]→ {e.dst.slice(0, 10)}
            </li>
          ))}
        </ul>
      </div>
    );
  }
  return (
    <div className="mm-graph-wrap">
      <div ref={containerRef} className="mm-graph" style={{ height }} data-testid="memory-graph"
        role="img" aria-label="记忆因果图（节点=记忆事件 · 边=因果/支持等关系）" />
      {core.length > 0 ? (
        <>
          <div className="mm-legend">
            {relations.map((rel) => (
              <span key={rel} className="mm-legend-item">
                <i className="mm-legend-line" style={{ "--c": EDGE_COLOR[rel] ?? pal.edgeMid } as CSSProperties} />
                {EDGE_LABEL[rel] ?? rel}
              </span>
            ))}
            {halo.length > 0 && (
              <span className="mm-legend-item">
                <i className="mm-legend-dot" style={{ "--c": pal.edgeMid } as CSSProperties} />
                另有 {halo.length} 条事件暂无因果边
              </span>
            )}
          </div>
          <ol className="mm-core-list">
            {core.map((e, i) => (
              <li key={e.id} className="mm-core-item" title={e.content}>
                <span className="mm-core-num" style={{ "--kind": KIND_COLOR[e.kind] ?? pal.edgeMid } as CSSProperties}>
                  {i + 1}
                </span>
                <span className={kindBadge(e.kind)}>{KIND_LABEL[e.kind] ?? e.kind}</span>
                <span className="mm-core-text ellipsis">{e.content}</span>
              </li>
            ))}
          </ol>
        </>
      ) : (
        <div className="mm-graph-empty kv muted">
          {halo.length} 条事件之间暂无因果边——出现「支持 / 反驳 / 取代」关系后在此连成骨干
        </div>
      )}
    </div>
  );
}
