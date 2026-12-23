"use client";

/** 星图时间机域（R14 自 app/graph/page.tsx 逐字迁出，时序生态第 4 步）：
 *  区间防抖 / 窗口统计 / 上下界（graph.nodes + sky.refs；入库年不参与边界）/
 *  平面模式过滤（与统计同一口径）/ 谱系派生。 */
import { useEffect, useMemo, useState } from "react";
import { FullGraph, GraphNode, GraphSky, LineagePath, EvoTrend } from "@/lib/api";
import { computeWindowStats, paperEffectiveYear, snapshotCommunities, starVisible, type WindowStats } from "@/lib/tm-stats";
import { pathsThrough as findPathsThrough } from "./dynamics";

export interface LineageEntry { id: string; year: number | null; title: string }

export function useTimeMachine(
  graph: FullGraph | null, sky: GraphSky | null | undefined,
) {
  // ---- 时序生态（第 4 步）：星图时间机 ----
  // tmRange=[null,null] 为默认（与今天渲染一致）；上/下界取自 graph.nodes 与 sky.refs
  //（入库年 created 按未知口径不参与边界）。3D 走可见性切换（零重建）；平面模式按
  // 同一规则过滤数据，滑块提交后防抖 200ms 重建（tmDebounced）。
  const [tmRange, setTmRange] = useState<[number | null, number | null]>([null, null]);
  const [tmDebounced, setTmDebounced] = useState<[number | null, number | null]>([null, null]);
  useEffect(() => {
    const t = setTimeout(() => setTmDebounced(tmRange), 200);
    return () => clearTimeout(t);
  }, [tmRange]);
  // B3：窗口统计由页面按 lib/tm-stats 纯函数统一计算（数据/星野/区间任一变化即重算），
  // 3D 与平面共用同一结果——此前只有 3D 回传，平面模式 tm-stats 恒为 —/—。
  const tmStats = useMemo<WindowStats | null>(
    () => (graph ? computeWindowStats(graph, sky ?? null, tmRange) : null),
    [graph, sky, tmRange],
  );
  const tmBounds = useMemo<[number | null, number | null]>(() => {
    if (!graph || sky === undefined) return [null, null];
    const ys: number[] = [];
    for (const n of graph.nodes) {
      if (n.year_source !== "created" && n.year != null) ys.push(n.year);
    }
    for (const r of sky?.refs ?? []) if (r.year != null) ys.push(r.year);
    if (!ys.length) return [null, null];
    return [Math.min(...ys), Math.max(...ys)];
  }, [graph, sky]);
  // 平面模式（G6）时间过滤：与 3D/统计同一口径（lib/tm-stats 的 paperEffectiveYear +
  // starVisible：created/未知年份恒显）——不再内联等价规则，避免两处口径分叉
  const graph2d = useMemo(() => {
    if (!graph) return graph;
    if (tmDebounced[0] == null && tmDebounced[1] == null) return graph;
    const vis = new Set<string>();
    for (const n of graph.nodes) {
      if (starVisible(paperEffectiveYear(n), tmDebounced)) vis.add(n.paper_id);
    }
    // 图谱动态化：上界落在过去时，节点按「当时快照的社区」着色——useGraphCanvas 只读 community，
    // 配色与社区凸包自动跟随，拖动 / 播放时间机即看到社区生长、分裂、并入；默认区间不覆盖
    const snap = snapshotCommunities(graph.dynamics, tmDebounced[1]);
    return { ...graph,
      nodes: graph.nodes.filter((n) => vis.has(n.paper_id)).map((n) => {
        const community = snap?.get(n.paper_id);
        return community == null ? n : { ...n, community };
      }),
      edges: graph.edges.filter((e) => vis.has(e.source) && vis.has(e.target)),
    };
  }, [graph, tmDebounced]);

  return { tmRange, setTmRange, tmStats, tmBounds, graph2d };
}

/** 谱系（抽屉块）：更早的（它引用的）/ 更晚的（引用它的），带年份（edge.year=引用方年份）；
 *  主线谱系（图谱动态化）：经过该节点的主路径 + 该节点的库内影响力趋势。 */
export function useLineage(graph: FullGraph | null, selected: GraphNode | null) {
  const lineage = useMemo(() => {
    if (!graph || !selected) return null;
    const meta = new Map(graph.nodes.map((n) => [n.paper_id, n]));
    const earlier = graph.edges.filter((e) => e.source === selected.paper_id)
      .map((e) => ({ id: e.target, year: meta.get(e.target)?.year ?? null,
                     title: meta.get(e.target)?.title ?? e.target }))
      .filter((x) => x.year != null)
      .sort((a, b) => (a.year ?? 0) - (b.year ?? 0));
    const later = graph.edges.filter((e) => e.target === selected.paper_id)
      .map((e) => ({ id: e.source, year: e.year ?? meta.get(e.source)?.year ?? null,
                     title: meta.get(e.source)?.title ?? e.source }))
      .filter((x) => x.year != null)
      .sort((a, b) => (a.year ?? 0) - (b.year ?? 0));
    return {
      earlier, later,
      pathsThrough: findPathsThrough(graph.dynamics, selected.paper_id),
      trend: graph.dynamics?.evolution?.trends?.[selected.paper_id] ?? null,
    };
  }, [graph, selected]);
  return lineage;
}
