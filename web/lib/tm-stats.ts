/**
 * 星图时间机共享口径（时序生态第 4 步 / 评审整改 B3）：
 * 可见性判定与窗口统计的纯函数——3D（StarMap3D）与平面（G6）共用同一结果，
 * 此前只有 3D 回传统计，平面模式下 tm-stats 恒为 —/—。
 */
import type { FullGraph, GraphDynamics, GraphSky } from "@/lib/api";

export type YearRange = [number | null, number | null];

export interface WindowStats {
  visible: number;
  total: number;
  papersVisible: number;
  refsVisible: number;
}

/** 论文星有效年份：created=入库年按未知口径（恒显），其余用 year。 */
export function paperEffectiveYear(n: { year: number | null; year_source?: string }): number | null {
  return n.year_source === "created" ? null : n.year;
}

/** 背景星有效年份：无年份随最早引用它的论文出现（引用论文年份也全未知时恒显）。 */
export function refEffectiveYear(
  r: { year: number | null; cited_by: string[] },
  paperEff: (id: string) => number | null,
): number | null {
  const cited = r.cited_by.map(paperEff).filter((y): y is number => y != null);
  return r.year ?? (cited.length ? Math.min(...cited) : null);
}

/** 窗口可见性：未知/入库年恒显；[null,null] 默认全开。 */
export function starVisible(effectiveYear: number | null | undefined, range: YearRange): boolean {
  if (range[0] == null && range[1] == null) return true;
  if (effectiveYear == null) return true;
  if (range[0] != null && effectiveYear < range[0]) return false;
  if (range[1] != null && effectiveYear > range[1]) return false;
  return true;
}

/**
 * 时间窗统计（纯函数）：论文星 + 背景星按同一可见性规则计数。
 * graph 须传与画布同一份（页面已剔除孤立节点）；sky 为背景星野。
 */
export function computeWindowStats(
  graph: FullGraph, sky: GraphSky | null, range: YearRange,
): WindowStats {
  const eff = new Map<string, number | null>();
  const paperIds = new Set<string>();
  for (const n of graph.nodes) {
    eff.set(n.paper_id, paperEffectiveYear(n));
    paperIds.add(n.paper_id);
  }
  let papersVisible = 0;
  for (const n of graph.nodes) {
    if (starVisible(eff.get(n.paper_id) ?? null, range)) papersVisible++;
  }
  let refsVisible = 0;
  let total = graph.nodes.length;
  for (const r of sky?.refs ?? []) {
    // 与 3D 星野同口径：该条目已以论文星身份在图内时不再重复成背景星
    if (paperIds.has(`ref:${r.k}`)) continue;
    total++;
    if (starVisible(refEffectiveYear(r, (id) => eff.get(id) ?? null), range)) refsVisible++;
  }
  return { visible: papersVisible + refsVisible, total, papersVisible, refsVisible };
}

/**
 * 图谱动态化：时间机上界年份对应的快照社区归属（paper_id → 演化线色号）。
 * 拖到过去时节点按「当时的社区」着色，社区随年份生长 / 分裂 / 并入；拖回末年或未拖动
 * 返回 null（沿用 enrich 的社区号 = 默认视图，与改动前逐点一致）。
 */
export function snapshotCommunities(
  dynamics: GraphDynamics | undefined, year: number | null,
): Map<string, number> | null {
  const evo = dynamics?.evolution;
  const snaps = evo?.snapshots ?? [];
  if (!evo || evo.status !== "ok" || year == null || !snaps.length) return null;
  if (year >= snaps[snaps.length - 1].year) return null;
  const snap = [...snaps].reverse().find((s) => s.year <= year);
  if (!snap) return null;
  const colors = new Map((evo.threads ?? []).map((t) => [t.id, t.color_index]));
  return new Map(Object.entries(snap.communities).map(([pid, tid]) => [pid, colors.get(tid) ?? tid]));
}
