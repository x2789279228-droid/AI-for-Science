/**
 * useTimeMachine / useLineage 单测：钉住星图时间机的行为契约（hook 头注释：时序生态
 * 第 4 步 / 评审 B3 统一口径）——
 * 1) 滑块提交 200ms 防抖落地 tmDebounced（内部态不外露，经平面重建 graph2d 观测）；
 *    连续提交重启计时只落最后一次；
 * 2) 窗口统计即时重算（不防抖），按 lib/tm-stats 口径：created/未知年份恒显、
 *    已以论文星身份在图内的背景星不重复计数；graph 为 null 时统计为 null；
 * 3) 上下界取 graph.nodes + sky.refs 年份的 min/max，入库年（year_source=created）不参与；
 *    sky 未就绪（undefined）时不出范围，sky 失败（null）退化为只按论文年份；
 * 4) 平面模式 graph2d 与统计同一口径过滤：窗口外节点与端点出窗的边剔除，
 *    默认 [null,null] 原样返回同一引用（零重建）；graph 为 null 时为 null；
 * 5) 谱系：earlier=它引用的（按被引节点年份）、later=引用它的（edge.year 优先），
 *    年份缺失条目剔除、按年份升序、图外节点标题回退为 id；
 * 6) 图谱动态化：上界落在过去时可见节点按「当时快照的社区」着色（色号 = 演化线
 *    color_index），默认区间 / 拖回末年 / 无演化数据不覆盖；谱系追加 pathsThrough
 *    （经过该节点的主线，按权重降序）与 trend（库内相对名次趋势）。
 * 数据域纯计算（tm-stats 真函数直跑），无网络；防抖用 fake timers 驱动。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { FullGraph, GraphDynamics, GraphEdgeW, GraphNode, GraphSky, LineagePath, SkyRef } from "@/lib/api";

import { useLineage, useTimeMachine } from "../useTimeMachine";

const node = (paper_id: string, year: number | null, over: Partial<GraphNode> = {}): GraphNode => ({
  paper_id, title: `标题 ${paper_id}`, pagerank: 0.01, in_degree: 1, out_degree: 1,
  betweenness: 0, year, community: 0, role: "core", ...over,
});

const edge = (source: string, target: string, weight = 1): GraphEdgeW => ({ source, target, weight });

const graphOf = (nodes: GraphNode[], edges: GraphEdgeW[]): FullGraph => ({
  backend: "test", edge_count: edges.length, external_count: 0,
  nodes, edges, communities: [], modularity: null, insights: { cornerstone: [], peripheral: [] },
});

const skyRef = (k: string, year: number | null, cited_by: string[] = []): SkyRef => ({
  k, title: `背景星 ${k}`, year, arxiv_id: "", doi: "", n: cited_by.length || 1, cited_by,
});

const skyOf = (refs: SkyRef[]): GraphSky => ({
  refs, stats: { papers: 5, total_refs: refs.length, multi_cited: 0, unresolved: 0, min_cited: 2 },
});

type TMProps = { g: FullGraph | null; s: GraphSky | null | undefined };

/** 一条主路径（图谱动态化）。 */
const path = (id: string, papers: string[], weight: number, over: Partial<LineagePath> = {}): LineagePath => ({
  id, kind: "key_route", papers, hops: papers.length - 1, weight, weight_norm: weight / 9,
  years: papers.map((_p, i) => 2018 + i), labels: papers.map((p) => p.toUpperCase()),
  pivot: papers[1] ?? papers[0], root: papers[0], front: papers[papers.length - 1], terms: [], ...over,
});

/** /api/graph 的 dynamics 块：三个快照（2019 / 2021 / 2022）、三条演化线（线 1 的色号 ≠ 线号）。 */
const dynOf = (over: Partial<GraphDynamics> = {}): GraphDynamics => ({
  status: "ok", sub_status: { evolution: "ok", lineage: "ok", bursts: "ok" },
  evolution: {
    status: "ok", years: [2019, 2022], isolated: 0, n_insufficient: 0, caveat: "",
    snapshots: [
      { year: 2019, nodes: 2, edges: 1, insufficient: false, modularity: null, communities: { a: 0, b: 0 } },
      { year: 2021, nodes: 4, edges: 3, insufficient: false, modularity: 0.4,
        communities: { a: 0, b: 1, c: 1, d: 2 } },
      { year: 2022, nodes: 4, edges: 3, insufficient: false, modularity: 0.5,
        communities: { a: 0, b: 1, c: 1, d: 2 } },
    ],
    threads: [
      { id: 0, first_year: 2019, last_year: 2022, peak: 1, size: 1, sizes: [[2019, 1]], members: ["a"],
        final_community: 0, color_index: 0, terms: ["attention"] },
      { id: 1, first_year: 2021, last_year: 2022, peak: 2, size: 2, sizes: [[2021, 2]], members: ["b", "c"],
        final_community: 3, color_index: 3, terms: ["bert"] },
      { id: 2, first_year: 2021, last_year: 2022, peak: 1, size: 1, sizes: [[2021, 1]], members: ["d"],
        final_community: 2, color_index: 2, terms: [] },
    ],
    events: [],
    trends: { b: { trend: "rising", first_year: 2019, first_rank: 0.5, last_rank: 0.1, peak_rank: 0.1 } },
  },
  lineage: {
    status: "ok", edge_count: 20, cycles_removed: 0, max_generation: 3,
    paths: [
      path("P2", ["x", "b", "y"], 4),                 // 权重小，排在前面 → 结果须按权重降序
      path("P1", ["a", "b", "c"], 9, { kind: "global" }),
      path("P3", ["x", "y", "z"], 8),                 // 不经过 b
    ],
    network: { nodes: ["a", "b", "c", "x", "y", "z"], edges: [["a", "b"], ["b", "c"], ["x", "b"], ["b", "y"], ["x", "y"], ["y", "z"]] },
    generations: {}, front: ["c", "z"], roots: ["a", "x"], caveat: "",
  },
  bursts: null, caveats: [],
  ...over,
});

describe("useTimeMachine 时间机", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("滑块提交防抖 200ms：未到点不重建平面数据，连续提交重启计时只落最后一次", () => {
    // tmDebounced 为 hook 内部态不外露；防抖契约经 graph2d（平面重建）观测
    const g = graphOf([node("a", 2018), node("b", 2020), node("c", 2022)], [edge("a", "b")]);
    const { result } = renderHook(() => useTimeMachine(g, null));
    expect(result.current.tmRange).toEqual([null, null]);
    expect(result.current.graph2d).toBe(g);
    act(() => { result.current.setTmRange([2019, null]); });
    expect(result.current.tmRange).toEqual([2019, null]);
    act(() => { vi.advanceTimersByTime(100); });
    expect(result.current.graph2d).toBe(g);                     // 200ms 未到，零重建
    act(() => { result.current.setTmRange([2020, 2021]); });    // 二次提交重启计时
    act(() => { vi.advanceTimersByTime(150); });
    expect(result.current.graph2d).toBe(g);                     // 距二次提交仅 150ms，不落地
    act(() => { vi.advanceTimersByTime(50); });
    expect(result.current.graph2d).not.toBe(g);                 // 只落最后一次 [2020,2021]
    expect(result.current.graph2d?.nodes.map((n) => n.paper_id)).toEqual(["b"]);
    expect(result.current.graph2d?.edges).toEqual([]);
    expect(result.current.tmRange).toEqual([2020, 2021]);
  });

  it("窗口统计即时重算：created/未知年份恒显、图内背景星不重复计；graph 为 null 时统计为 null", () => {
    const g = graphOf(
      [node("a", 2018), node("b", 2020), node("c", 2025, { year_source: "created" }),
        node("d", null), node("ref:dup", 2005)],
      [],
    );
    const sky = skyOf([skyRef("k1", 2020, ["b"]), skyRef("k2", 1999), skyRef("dup", 1999)]);
    const { result } = renderHook(({ g, s }: TMProps) => useTimeMachine(g, s), { initialProps: { g, s: sky } });
    // 默认 [null,null] 全开：5 论文星 + 2 背景星（k=dup 已以论文星身份在图内，不重复计）
    expect(result.current.tmStats).toEqual({ visible: 7, total: 7, papersVisible: 5, refsVisible: 2 });

    act(() => { result.current.setTmRange([2019, 2021]); });   // 统计走 tmRange，即时（不防抖）
    // [2019,2021]：b(2020) 命中；c=created、d=未知恒显；a(2018)、ref:dup(2005) 出窗；
    // 背景星 k1(2020) 命中、k2(1999) 出窗、dup 仍被跳过
    expect(result.current.tmStats).toEqual({ visible: 4, total: 7, papersVisible: 3, refsVisible: 1 });

    const r2 = renderHook(() => useTimeMachine(null, sky));
    expect(r2.result.current.tmStats).toBeNull();
  });

  it("上下界：sky 未就绪为 [null,null]；落定后含 sky.refs 年份；入库年（created）不参与；sky 失败按论文年", () => {
    const g = graphOf([node("a", 2018), node("b", 2022), node("c", 2050, { year_source: "created" })], []);
    const sky = skyOf([skyRef("k1", 2010), skyRef("k2", 2030)]);
    const { result, rerender } = renderHook(({ g, s }: TMProps) => useTimeMachine(g, s), { initialProps: { g, s: undefined } as TMProps });
    expect(result.current.tmBounds).toEqual([null, null]);   // sky 未就绪不出范围（防播放中跳变）
    rerender({ g, s: sky });
    expect(result.current.tmBounds).toEqual([2010, 2030]);   // created 2050 不参与边界
    rerender({ g, s: null });                                 // sky 加载失败/超时放行
    expect(result.current.tmBounds).toEqual([2018, 2022]);   // 退化为只按论文年份
    const onlyCreated = graphOf([node("x", 2050, { year_source: "created" })], []);
    rerender({ g: onlyCreated, s: null });
    expect(result.current.tmBounds).toEqual([null, null]);   // 全为入库年 → 无界
  });

  it("平面过滤与统计同口径：窗口外节点与端点出窗的边剔除，created/未知年恒显；默认区间原样返回同一引用", () => {
    const g = graphOf(
      [node("n18", 2018), node("n20", 2020), node("nCr", 2015, { year_source: "created" }), node("nUn", null)],
      [edge("n20", "nCr"), edge("n18", "n20"), edge("nUn", "n18")],
    );
    const { result } = renderHook(() => useTimeMachine(g, null));
    expect(result.current.graph2d).toBe(g);   // 默认 [null,null]：零重建，同一引用
    act(() => { result.current.setTmRange([2019, 2021]); });
    act(() => { vi.advanceTimersByTime(200); });   // 防抖落地
    expect(result.current.graph2d?.nodes.map((n) => n.paper_id)).toEqual(["n20", "nCr", "nUn"]);
    expect(result.current.graph2d?.edges).toEqual([{ source: "n20", target: "nCr", weight: 1 }]);
    const r2 = renderHook(() => useTimeMachine(null, null));
    expect(r2.result.current.graph2d).toBeNull();
  });

  it("图谱动态化：上界落在过去时按当时快照的社区着色（色号=演化线 color_index）；默认区间 / 拖回末年 / 无演化数据不覆盖", () => {
    const g = graphOf([node("a", 2018), node("b", 2019), node("c", 2020), node("d", 2021)],
      [edge("a", "b"), edge("b", "c"), edge("c", "d")]);
    const { result } = renderHook(() => useTimeMachine({ ...g, dynamics: dynOf() }, null));
    const byId = () => Object.fromEntries(
      (result.current.graph2d?.nodes ?? []).map((n) => [n.paper_id, n.community]));
    expect(byId()).toEqual({ a: 0, b: 0, c: 0, d: 0 });       // 默认区间：enrich 的社区号原样
    const drag = (upper: number) => {
      act(() => { result.current.setTmRange([null, upper]); });
      act(() => { vi.advanceTimersByTime(200); });             // 防抖落地
    };
    drag(2020);
    // 2020 → 最近的 2019 快照：a、b 同社区；c 不在该快照里 → 不覆盖，保留 enrich 的社区号
    expect(byId()).toEqual({ a: 0, b: 0, c: 0 });
    drag(2021);
    expect(byId()).toEqual({ a: 0, b: 3, c: 3, d: 2 });        // 2021 快照：b、c 分出（色号 = 最终社区 3）
    drag(2022);
    expect(byId()).toEqual({ a: 0, b: 0, c: 0, d: 0 });        // 末年：恢复默认社区号（与默认视图逐点一致）
    // 无演化数据（旧后端 / 旧缓存 / 演化失败）→ 不覆盖
    const r2 = renderHook(() => useTimeMachine({ ...g, dynamics: dynOf({ evolution: null }) }, null));
    act(() => { r2.result.current.setTmRange([null, 2021]); });
    act(() => { vi.advanceTimersByTime(200); });
    expect(r2.result.current.graph2d?.nodes.map((n) => [n.paper_id, n.community]))
      .toEqual([["a", 0], ["b", 0], ["c", 0], ["d", 0]]);
  });
});

describe("useLineage 谱系", () => {
  it("earlier=它引用的（按被引节点年份，剔未知）；later=引用它的（edge.year 优先、图外节点回退 id 标题）；按年份升序", () => {
    const g = graphOf(
      [node("s", 2020), node("a", 2018), node("b", null), node("c", 2015), node("d", 2005)],
      [
        { ...edge("s", "a"), year: 2020 },        // earlier 用被引节点 meta 年（a=2018），非 edge.year
        edge("s", "b"),                            // b 无年份 → 剔除
        { ...edge("c", "s"), year: 2021 },         // later：edge.year 优先
        edge("d", "s"),                            // 无 edge.year → 用 d 的 meta 年
        { ...edge("x_out", "s"), year: 2019 },     // x_out 不在图内 → 标题回退 id
        edge("y_out", "s"),                        // 图外且无年份 → 剔除
      ],
    );
    const { result } = renderHook(() => useLineage(g, node("s", 2020)));
    expect(result.current?.earlier).toEqual([{ id: "a", year: 2018, title: "标题 a" }]);
    expect(result.current?.later).toEqual([
      { id: "d", year: 2005, title: "标题 d" },
      { id: "x_out", year: 2019, title: "x_out" },
      { id: "c", year: 2021, title: "标题 c" },
    ]);
  });

  it("未选中或无图时谱系为 null", () => {
    const g = graphOf([node("s", 2020)], []);
    const r1 = renderHook(() => useLineage(g, null));
    expect(r1.result.current).toBeNull();
    const r2 = renderHook(() => useLineage(null, node("s", 2020)));
    expect(r2.result.current).toBeNull();
  });

  it("图谱动态化：pathsThrough = 经过该节点的主线（按权重降序）；trend 取演化趋势；无 dynamics 时为空 / null", () => {
    const g = graphOf([node("b", 2019), node("z", 2020)], []);
    const { result } = renderHook(() => useLineage({ ...g, dynamics: dynOf() }, node("b", 2019)));
    expect(result.current?.pathsThrough.map((p) => p.id)).toEqual(["P1", "P2"]);   // 9 > 4；P3 不经过 b
    expect(result.current?.trend?.trend).toBe("rising");
    const r2 = renderHook(() => useLineage({ ...g, dynamics: dynOf() }, node("z", 2020)));
    expect(r2.result.current?.pathsThrough.map((p) => p.id)).toEqual(["P3"]);
    expect(r2.result.current?.trend).toBeNull();                                     // 无名次记录
    const r3 = renderHook(() => useLineage(g, node("b", 2019)));
    expect(r3.result.current).toMatchObject({ pathsThrough: [], trend: null });      // 旧载荷无 dynamics
  });
});
