"use client";

/** 图谱数据域（R14 自 app/graph/page.tsx 逐字迁出，模块五 P0-1）：
 *  库内论文列表 + 批量选择 + 全图/星野拉取（含 4s 星野看门狗与孤立节点清理）。 */
import { useEffect, useState } from "react";
import { FullGraph, GraphNode, GraphSky, Paper, fetchGraph, fetchGraphSky, listPapers } from "@/lib/api";

export function useGraphData() {
  // 模块五 P0-1：批量选择（默认全库；2–50 护栏与后端一致）
  const [papers, setPapers] = useState<Paper[]>([]);
  const [pickedIds, setPickedIds] = useState<string[]>([]);
  const [showPicker, setShowPicker] = useState(false);
  const [infoOpen, setInfoOpen] = useState(true);   // 图谱信息条(默认展开,保持统计可见)
  const [graph, setGraph] = useState<FullGraph | null>(null);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [selectedEdges, setSelectedEdges] = useState<FullGraph["edges"]>([]);
  const [err, setErr] = useState("");
  // v3：3D 星图下线（three / 3d-force-graph 移除），G6 平面画布为唯一模式；
  // 背景星野数据（/api/graph/sky）保留——时间机统计与「背景星」chip 仍消费
  // undefined=尚未就绪 / null=加载失败或超时放行：时间机上下界含 sky.refs 年份，
  // 必须等星野落定再出范围（否则先按论文年份出范围、星野到达后再跳变，播放中会重启）
  const [sky, setSky] = useState<GraphSky | null | undefined>(undefined);
  // 社区选择（图谱信息条/社区综述共用；图载入后默认首个社区）
  const [commId, setCommId] = useState<number>(0);

  const activeIds = pickedIds.length ? pickedIds : papers.map((p) => p.id);

  useEffect(() => {
    listPapers().then((ps) => setPapers(ps)).catch(() => setPapers([]));
  }, []);

  useEffect(() => {
    setErr("");   // 重拉前清掉上一次的错误卡：否则失败→重试成功后旧错误仍挂着并压住 loading 指示
    setGraph(null);
    setSelected(null);
    setSky(undefined);
    // 星野迟迟不返回（后端卡住）时 4s 后放行：时间机退化为只按论文年份出范围，不被星野阻塞
    const skyWatchdog = window.setTimeout(
      () => setSky((s) => (s === undefined ? null : s)), 4000);
    fetchGraph(pickedIds.length ? pickedIds : undefined).then((g) => {
      // 修复「主体图缩成小团」：无引用边的孤立节点（如普通文档/测试页）会被
      // d3-force 的多体斥力推到几千像素外，撑爆包围盒——fitView 为装下它们
      // 将缩放压到 ~0.23，主体图被缩成小团。引用图谱只展示有引用关系的节点。
      const isolated = new Set(g.nodes
        .filter((n) => !g.edges.some((e) => e.source === n.paper_id || e.target === n.paper_id))
        .map((n) => n.paper_id));
      const cleaned: FullGraph = isolated.size
        ? { ...g, nodes: g.nodes.filter((n) => !isolated.has(n.paper_id)) }
        : g;
      setGraph(cleaned);
      setErr("");
      if (cleaned.communities.length) setCommId(cleaned.communities[0].id);
    }).catch((e) => setErr(String(e)));
    fetchGraphSky(pickedIds.length ? pickedIds : undefined).then(setSky).catch(() => setSky(null));
    return () => window.clearTimeout(skyWatchdog);
  }, [pickedIds]); // eslint-disable-line react-hooks/exhaustive-deps

  const togglePick = (id: string) => {
    setPickedIds((prev) => prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]);
  };

  return {
    papers, pickedIds, setPickedIds, togglePick, activeIds,
    showPicker, setShowPicker, infoOpen, setInfoOpen,
    graph, setGraph, selected, setSelected, selectedEdges, setSelectedEdges,
    err, setErr, sky, commId, setCommId,
  };
}
