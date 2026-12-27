/**
 * useKgData 实体图数据域单测（GraphRAG 四通道检索 · 段 6）：
 * 1) active=false 不发请求、投影为 null（默认引用图视图零额外请求）；
 * 2) 激活 → 按所选论文拉 /api/kg（未选 = 全库，不带参数）→ 载荷就绪、投影为实体图；
 * 3) 同一论文集合切走再切回不清屏；集合变化 → 清载荷与选中实体后重拉；
 * 4) 选中实体 → 懒加载详情；换选 / 取消选中 → 详情复位；详情失败落 detailErr；
 * 5) 载荷失败进 err、loading 复位，不抛。
 * 网络层全部 mock（@/lib/api），不发真实请求。
 */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { KgEntityDetail, KgNode, KgPayload } from "@/lib/api";

const fetchKgMock = vi.fn();
const fetchKgEntityMock = vi.fn();

vi.mock("@/lib/api", () => ({
  fetchKg: (...a: unknown[]) => fetchKgMock(...a),
  fetchKgEntity: (...a: unknown[]) => fetchKgEntityMock(...a),
}));

import { useKgData } from "../useKgData";

const node = (id: string): KgNode => ({
  id, name: id, type: "method", aliases: [], description: "", source: "seed",
  paper_count: 1, mention_count: 1, degree: 1, community: 0,
});

const payloadOf = (ids: string[]): KgPayload => ({
  nodes: ids.map(node),
  edges: ids.length > 1
    ? [{ src: ids[0], dst: ids[1], relation: "cooccur", weight: 1, evidence: [], source: "seed" }]
    : [],
  communities: [],
  stats: {
    built: true, entities: ids.length, mentions: ids.length, edges: ids.length > 1 ? 1 : 0, papers: 1,
    adjacency: {}, by_source: {}, by_type: {}, llm_status: {},
    communities: 0, communities_summarized: 0, built_at: 0,
    entities_total: ids.length, entities_in_scope: ids.length, isolated_dropped: 0,
  },
  types: ["method"],
});

const detailOf = (id: string): KgEntityDetail => ({
  ...node(id), papers: [], neighbors: [], chunks: [], community_info: null,
});

/** 泄干微任务队列：mock resolve 的 .then 链在 act 内落地。 */
async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 10; i++) await Promise.resolve();
  });
}

describe("useKgData 实体图数据域", () => {
  beforeEach(() => {
    fetchKgMock.mockReset();
    fetchKgEntityMock.mockReset();
  });

  it("未激活时不发请求、投影为 null", () => {
    const { result } = renderHook(() => useKgData(false, ["p1"]));
    expect(fetchKgMock).not.toHaveBeenCalled();
    expect(result.current.graph).toBeNull();
    expect(result.current.loading).toBe(false);
  });

  it("激活后按所选论文拉载荷并投影；未选论文 = 全库（不带参数）", async () => {
    fetchKgMock.mockResolvedValue(payloadOf(["a", "b"]));
    const { result, rerender } = renderHook(
      ({ active, picked }) => useKgData(active, picked),
      { initialProps: { active: false, picked: ["p1"] as string[] } });
    rerender({ active: true, picked: ["p1"] });
    expect(result.current.loading).toBe(true);
    expect(fetchKgMock).toHaveBeenCalledTimes(1);
    expect(fetchKgMock).toHaveBeenCalledWith({ paperIds: ["p1"] });
    await settle();
    expect(result.current.loading).toBe(false);
    expect(result.current.err).toBe("");
    expect(result.current.payload?.nodes.map((n) => n.id)).toEqual(["a", "b"]);
    expect(result.current.graph?.backend).toBe("kg");
    expect(result.current.graph?.nodes.length).toBe(2);

    rerender({ active: true, picked: [] });
    expect(fetchKgMock).toHaveBeenLastCalledWith({ paperIds: undefined });
    await settle();                                  // 收尾重拉的 Promise，避免测试结束后 setState
    expect(result.current.loading).toBe(false);
    expect(result.current.payload?.nodes.map((n) => n.id)).toEqual(["a", "b"]);
  });

  it("同一论文集合切走再切回不清屏；集合变化 → 清载荷与选中实体后重拉", async () => {
    fetchKgMock.mockResolvedValue(payloadOf(["a", "b"]));
    fetchKgEntityMock.mockImplementation((id: string) => Promise.resolve(detailOf(id)));
    const { result, rerender } = renderHook(
      ({ active, picked }) => useKgData(active, picked),
      { initialProps: { active: true, picked: ["p1"] as string[] } });
    await settle();
    act(() => result.current.setSelectedId("a"));
    expect(result.current.node?.id).toBe("a");

    rerender({ active: false, picked: ["p1"] });
    expect(result.current.graph).toBeNull();        // 画布数据随视图置空（G6 实例随之销毁）
    expect(result.current.payload).not.toBeNull();  // 载荷保留
    expect(fetchKgMock).toHaveBeenCalledTimes(1);    // 切走不重拉

    rerender({ active: true, picked: ["p1"] });
    expect(fetchKgMock).toHaveBeenCalledTimes(2);    // 切回重验（走接口缓存）
    expect(result.current.loading).toBe(false);     // 同一集合不闪「加载中」
    await settle();
    expect(result.current.graph?.nodes.length).toBe(2);

    rerender({ active: true, picked: ["p1", "p2"] });
    expect(result.current.loading).toBe(true);
    expect(result.current.payload).toBeNull();
    expect(result.current.selectedId).toBeNull();
    expect(fetchKgMock).toHaveBeenLastCalledWith({ paperIds: ["p1", "p2"] });
    await settle();                                  // 收尾重拉的 Promise，避免测试结束后 setState
    expect(result.current.loading).toBe(false);
    expect(result.current.payload?.nodes.map((n) => n.id)).toEqual(["a", "b"]);
  });

  it("选中实体 → 懒加载详情；换选 / 取消选中 → 详情复位；详情失败落 detailErr", async () => {
    fetchKgMock.mockResolvedValue(payloadOf(["a", "b"]));
    fetchKgEntityMock.mockImplementation((id: string) => Promise.resolve(detailOf(id)));
    const { result } = renderHook(() => useKgData(true, []));
    await settle();
    expect(fetchKgEntityMock).not.toHaveBeenCalled();

    act(() => result.current.setSelectedId("a"));
    expect(fetchKgEntityMock).toHaveBeenCalledWith("a");
    expect(result.current.detail).toBeNull();
    await settle();
    expect(result.current.detail?.id).toBe("a");
    expect(result.current.node?.name).toBe("a");

    act(() => result.current.setSelectedId("b"));
    expect(result.current.detail).toBeNull();       // 换选：旧详情不残留
    await settle();
    expect(result.current.detail?.id).toBe("b");

    act(() => result.current.setSelectedId(null));
    expect(result.current.detail).toBeNull();
    expect(result.current.node).toBeNull();

    fetchKgEntityMock.mockRejectedValueOnce(new Error("boom"));
    act(() => result.current.setSelectedId("a"));
    await settle();
    expect(result.current.detail).toBeNull();
    expect(result.current.detailErr).toContain("boom");
  });

  it("载荷失败进 err、loading 复位，不抛", async () => {
    fetchKgMock.mockRejectedValue(new Error("500"));
    const { result } = renderHook(() => useKgData(true, []));
    await settle();
    expect(result.current.err).toContain("实体图加载失败");
    expect(result.current.err).toContain("500");
    expect(result.current.loading).toBe(false);
    expect(result.current.graph).toBeNull();
  });
});
