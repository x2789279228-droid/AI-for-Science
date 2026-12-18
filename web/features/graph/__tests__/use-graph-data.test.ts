/**
 * useGraphData 数据域单测：钉住图谱数据域的行为契约（hook 头注释：模块五 P0-1 批量选择、
 * v3 星野数据保留 + 4s 星野看门狗、孤立节点清理）——
 * 1) 挂载三路拉取（listPapers / fetchGraph / fetchGraphSky）；未选批量时 fetch 收 undefined；
 * 2) 批量选择变化 → 先复位 graph/selected/sky/err 再按精确 paper_ids 重拉；
 * 3) 无引用边的孤立节点被剔除（防 d3-force 斥力撑爆包围盒），图载入后默认首个社区；
 * 4) 星野迟迟不落定时 4s 看门狗放行为 null（时间机不被阻塞）；卸载取消看门狗计时器；
 * 5) graph 拉取失败进 err、sky 拉取失败落 null、listPapers 失败回退空数组不崩。
 * 网络层全部 mock（@/lib/api），不发真实请求；看门狗用 fake timers 驱动。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  FullGraph, GraphCommunity, GraphEdgeW, GraphNode, GraphSky, Paper, SkyRef,
} from "@/lib/api";

const listPapersMock = vi.fn();
const fetchGraphMock = vi.fn();
const fetchGraphSkyMock = vi.fn();

vi.mock("@/lib/api", () => ({
  listPapers: (...a: unknown[]) => listPapersMock(...a),
  fetchGraph: (...a: unknown[]) => fetchGraphMock(...a),
  fetchGraphSky: (...a: unknown[]) => fetchGraphSkyMock(...a),
}));

import { useGraphData } from "../useGraphData";

const paper = (id: string): Paper => ({
  id, title: `论文 ${id}`, arxiv_id: "", page_count: 1,
  supersedes: "", parsed: true, docir_path: "", created_at: 0,
});

const node = (paper_id: string, year: number | null, over: Partial<GraphNode> = {}): GraphNode => ({
  paper_id, title: `标题 ${paper_id}`, pagerank: 0.01, in_degree: 1, out_degree: 1,
  betweenness: 0, year, community: 0, role: "core", ...over,
});

const edge = (source: string, target: string, weight = 1): GraphEdgeW => ({ source, target, weight });

const community = (id: number, size = 1): GraphCommunity => ({ id, size, top_paper: null });

const graphOf = (nodes: GraphNode[], edges: GraphEdgeW[], communities: GraphCommunity[] = []): FullGraph => ({
  backend: "test", edge_count: edges.length, external_count: 0,
  nodes, edges, communities, modularity: null, insights: { cornerstone: [], peripheral: [] },
});

const skyOf = (refs: SkyRef[] = []): GraphSky => ({
  refs, stats: { papers: 2, total_refs: 3, multi_cited: 1, unresolved: 0, min_cited: 2 },
});

function deferred<T>(): { promise: Promise<T>; resolve: (v: T) => void; reject: (e: unknown) => void } {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

/** 泄干微任务队列：mock resolve 的 .then 链在 act 内落地（fake timers 下不走 waitFor）。 */
async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 10; i++) await Promise.resolve();
  });
}

describe("useGraphData 图谱数据域", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    listPapersMock.mockReset();
    fetchGraphMock.mockReset();
    fetchGraphSkyMock.mockReset();
    listPapersMock.mockResolvedValue([paper("p1"), paper("p2"), paper("p3")]);
    fetchGraphSkyMock.mockResolvedValue(skyOf());
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("挂载三路拉取：未选批量时 fetchGraph/fetchGraphSky 收 undefined；论文/图/星野/默认社区就位", async () => {
    fetchGraphMock.mockResolvedValue(
      graphOf([node("p1", 2020), node("p2", 2021)], [edge("p1", "p2")], [community(3, 2)]),
    );
    const { result } = renderHook(() => useGraphData());
    await settle();
    expect(listPapersMock).toHaveBeenCalledTimes(1);
    expect(fetchGraphMock).toHaveBeenCalledTimes(1);
    expect(fetchGraphMock).toHaveBeenLastCalledWith(undefined);
    expect(fetchGraphSkyMock).toHaveBeenLastCalledWith(undefined);
    expect(result.current.papers.map((p) => p.id)).toEqual(["p1", "p2", "p3"]);
    expect(result.current.activeIds).toEqual(["p1", "p2", "p3"]);   // 未选批量 → activeIds=全库
    expect(result.current.graph?.nodes.map((n) => n.paper_id)).toEqual(["p1", "p2"]);
    expect(result.current.sky?.stats.papers).toBe(2);               // undefined=未就绪 → 已落定
    expect(result.current.commId).toBe(3);                          // 默认首个社区
  });

  it("孤立节点清理：无引用边的节点被剔除（边保留）；commId 落在首个社区", async () => {
    fetchGraphMock.mockResolvedValue(graphOf(
      [node("p_a", 2018), node("p_b", 2021), node("p_orphan", 2020), node("p_orphan2", 1999)],
      [edge("p_a", "p_b")],
      [community(7, 2), community(9, 1)],
    ));
    const { result } = renderHook(() => useGraphData());
    await settle();
    expect(result.current.graph?.nodes.map((n) => n.paper_id)).toEqual(["p_a", "p_b"]);
    expect(result.current.graph?.edges).toHaveLength(1);
    expect(result.current.commId).toBe(7);
  });

  it("批量选择重拉：先复位 graph/selected/sky 再按精确 paper_ids 请求，落定后换新图", async () => {
    fetchGraphMock.mockResolvedValue(graphOf([node("p1", 2020), node("p2", 2021)], [edge("p1", "p2")]));
    const { result } = renderHook(() => useGraphData());
    await settle();
    act(() => { result.current.setSelected(result.current.graph?.nodes[0] ?? null); });
    expect(result.current.selected?.paper_id).toBe("p1");

    const d = deferred<FullGraph>();
    fetchGraphMock.mockReturnValueOnce(d.promise);
    act(() => { result.current.setPickedIds(["p1", "p3"]); });
    expect(fetchGraphMock).toHaveBeenLastCalledWith(["p1", "p3"]);
    expect(fetchGraphSkyMock).toHaveBeenLastCalledWith(["p1", "p3"]);
    expect(result.current.graph).toBeNull();          // 重拉前复位
    expect(result.current.selected).toBeNull();
    expect(result.current.sky).toBeUndefined();

    d.resolve(graphOf([node("p1", 2020), node("p3", 2023)], [edge("p1", "p3")], [community(5, 2)]));
    await settle();
    expect(result.current.graph?.nodes.map((n) => n.paper_id)).toEqual(["p1", "p3"]);
    expect(result.current.commId).toBe(5);
  });

  it("togglePick 开关：选中进 pickedIds、再点移出；fetchGraph 相应带/不带 paper_ids", async () => {
    fetchGraphMock.mockResolvedValue(graphOf([node("p1", 2020), node("p2", 2021)], [edge("p1", "p2")]));
    const { result } = renderHook(() => useGraphData());
    await settle();
    act(() => { result.current.togglePick("p1"); });
    expect(result.current.pickedIds).toEqual(["p1"]);
    expect(result.current.activeIds).toEqual(["p1"]);
    expect(fetchGraphMock).toHaveBeenLastCalledWith(["p1"]);
    expect(fetchGraphSkyMock).toHaveBeenLastCalledWith(["p1"]);
    act(() => { result.current.togglePick("p1"); });
    expect(result.current.pickedIds).toEqual([]);
    expect(fetchGraphMock).toHaveBeenLastCalledWith(undefined);   // 回到全库
    expect(fetchGraphMock).toHaveBeenCalledTimes(3);             // 挂载 + 两次开关
    await settle();                                              // 重拉链在 act 内落定，防 act 警告
  });

  it("星野看门狗：sky 迟迟不落定，4s 整点放行为 null（时间机不再被阻塞）", async () => {
    fetchGraphMock.mockResolvedValue(graphOf([node("p1", 2020), node("p2", 2021)], [edge("p1", "p2")]));
    fetchGraphSkyMock.mockReturnValue(new Promise<GraphSky>(() => { /* 悬死不落定 */ }));
    const { result } = renderHook(() => useGraphData());
    await settle();
    expect(result.current.sky).toBeUndefined();      // 未就绪
    act(() => { vi.advanceTimersByTime(3999); });
    expect(result.current.sky).toBeUndefined();      // 未到点不放行
    act(() => { vi.advanceTimersByTime(1); });
    expect(result.current.sky).toBeNull();           // 4s 放行
  });

  it("卸载清理：看门狗计时器被取消（clearTimeout 收到 4s 计时器句柄）", async () => {
    fetchGraphMock.mockResolvedValue(graphOf([node("p1", 2020), node("p2", 2021)], [edge("p1", "p2")]));
    const stSpy = vi.spyOn(window, "setTimeout");
    const ctSpy = vi.spyOn(window, "clearTimeout");
    const { unmount } = renderHook(() => useGraphData());
    await settle();   // 挂载拉取链在 act 内落定
    const wdIdx = stSpy.mock.calls.findIndex((c) => c[1] === 4000);
    expect(wdIdx).toBeGreaterThanOrEqual(0);
    const wdId = stSpy.mock.results[wdIdx]?.value;
    unmount();
    expect(ctSpy).toHaveBeenCalledWith(wdId);
    stSpy.mockRestore();
    ctSpy.mockRestore();
  });

  it("重拉前清掉上一次错误卡：失败 → err 挂上；换批重拉瞬间 err 清空；再失败再次挂上", async () => {
    fetchGraphMock.mockRejectedValueOnce(new Error("图挂了"));
    const { result } = renderHook(() => useGraphData());
    await settle();
    expect(result.current.err).toBe("Error: 图挂了");
    const d = deferred<FullGraph>();
    fetchGraphMock.mockReturnValueOnce(d.promise);
    act(() => { result.current.setPickedIds(["p2"]); });
    expect(result.current.err).toBe("");             // 重拉前即清，不压住 loading 指示
    expect(result.current.graph).toBeNull();
    d.reject(new Error("又挂了"));
    await settle();
    expect(result.current.err).toBe("Error: 又挂了");
  });

  it("graph 拉取失败进 err 且 graph 保持 null；sky 拉取失败落 null（时间机可放行）", async () => {
    fetchGraphMock.mockRejectedValue(new Error("boom"));
    fetchGraphSkyMock.mockRejectedValue(new Error("sky boom"));
    const { result } = renderHook(() => useGraphData());
    await settle();
    expect(result.current.err).toBe("Error: boom");
    expect(result.current.graph).toBeNull();
    expect(result.current.sky).toBeNull();
  });

  it("listPapers 失败回退空数组：不崩、activeIds 为空、fetchGraph 照常 undefined 拉全图", async () => {
    listPapersMock.mockRejectedValue(new Error("list boom"));
    fetchGraphMock.mockResolvedValue(graphOf([node("p1", 2020), node("p2", 2021)], [edge("p1", "p2")]));
    const { result } = renderHook(() => useGraphData());
    await settle();
    expect(result.current.papers).toEqual([]);
    expect(result.current.activeIds).toEqual([]);
    expect(fetchGraphMock).toHaveBeenCalledWith(undefined);
    expect(result.current.graph?.nodes).toHaveLength(2);
    expect(result.current.err).toBe("");
  });
});
