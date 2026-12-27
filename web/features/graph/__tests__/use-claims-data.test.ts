/**
 * useClaimsData 论断图数据域单测（V2 论断图谱）：
 * 1) 默认引用图（active=false）不发任何 /api/claims 请求、投影为 null；
 * 2) 切到论断 → 清单与冲突面并行拉取（未选论文 = 全库）→ 载荷就绪后投影为画布；
 * 3) 同一论文集合切走再切回不清屏；集合变化 → 清清单与选中项后重拉；
 * 4) 加载 / 错误 / 空数据状态；后发先至的防竞态（旧请求不得覆盖新集合结果）；
 * 5) 选中论断 → 详情懒加载（并入画布 / 换选与取消复位 / 失败落 detailErr / 旧选中晚到不串台）；
 * 6) 选中项（清单优先、画布外邻接兜底、都不在 → null）、相关冲突对、极性筛选投影。
 * 网络层全部 mock（@/lib/api），不发真实请求。
 */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ClaimConflict, ClaimDetail, ClaimItem } from "@/lib/api";

const fetchClaimsMock = vi.fn();
const fetchClaimMock = vi.fn();
const fetchClaimConflictsMock = vi.fn();

vi.mock("@/lib/api", () => ({
  fetchClaims: (...a: unknown[]) => fetchClaimsMock(...a),
  fetchClaim: (...a: unknown[]) => fetchClaimMock(...a),
  fetchClaimConflicts: (...a: unknown[]) => fetchClaimConflictsMock(...a),
}));

import { useClaimsData } from "../useClaimsData";

const claim = (id: string, over: Partial<ClaimItem> = {}): ClaimItem => ({
  id, text_norm: `论断 ${id}`, polarity: "positive", paper_id: "p1",
  support_count: 1, conflict_count: 0, last_seen: 1, ...over,
});

const conflict = (src: string, dst: string, over: Partial<ClaimConflict> = {}): ClaimConflict => ({
  src_claim_id: src, dst_claim_id: dst, confidence: 0.9, relation_source: "rule",
  src_text: `论断 ${src}`, dst_text: `论断 ${dst}`, src_paper: "p1", dst_paper: "p2", ...over,
});

const detailOf = (id: string, over: Partial<ClaimDetail> = {}): ClaimDetail => ({
  ...claim(id), scope: "", first_seen: 0, artifact_id: "", thread_id: "",
  evidence: [], edges_out: [], edges_in: [], aliases: [], ...over,
});

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

/** 泄干微任务队列：mock resolve / reject 的 .then 链在 act 内落地。 */
async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 12; i++) await Promise.resolve();
  });
}

describe("useClaimsData 论断图数据域", () => {
  beforeEach(() => {
    fetchClaimsMock.mockReset();
    fetchClaimMock.mockReset();
    fetchClaimConflictsMock.mockReset();
  });

  it("未激活（默认引用图）时不发请求、投影为 null", () => {
    const { result } = renderHook(() => useClaimsData(false, ["p1"]));
    expect(fetchClaimsMock).not.toHaveBeenCalled();
    expect(fetchClaimConflictsMock).not.toHaveBeenCalled();
    expect(fetchClaimMock).not.toHaveBeenCalled();
    expect(result.current.list).toBeNull();
    expect(result.current.graph).toBeNull();
    expect(result.current.loading).toBe(false);
    expect(result.current.err).toBe("");
  });

  it("切到论断后并行拉取清单与冲突面：loading 置位，载荷就绪后投影为画布（冲突边进图）", async () => {
    const list = [claim("c1", { polarity: "positive" }), claim("c2", { polarity: "negative", paper_id: "p2" })];
    const conflicts = [conflict("c1", "c2")];
    fetchClaimsMock.mockResolvedValue(list);
    fetchClaimConflictsMock.mockResolvedValue(conflicts);
    const { result, rerender } = renderHook(
      ({ active, picked }) => useClaimsData(active, picked),
      { initialProps: { active: false, picked: ["p1"] as string[] } });

    rerender({ active: true, picked: ["p1"] });
    expect(result.current.loading).toBe(true);
    expect(fetchClaimsMock).toHaveBeenCalledTimes(1);
    expect(fetchClaimsMock).toHaveBeenCalledWith({ paperIds: ["p1"] });
    expect(fetchClaimConflictsMock).toHaveBeenCalledTimes(1);

    await settle();
    expect(result.current.loading).toBe(false);
    expect(result.current.err).toBe("");
    expect(result.current.list).toEqual(list);
    expect(result.current.conflicts).toEqual(conflicts);
    expect(result.current.graph?.backend).toBe("claims");
    expect(result.current.graph?.nodes.map((n) => n.paper_id)).toEqual(["c1", "c2"]);
    expect(result.current.graph?.edges).toEqual([
      expect.objectContaining({ source: "c1", target: "c2", conflict: true, relation: "contradicts" }),
    ]);
  });

  it("未选论文 = 全库（paperIds: undefined）", async () => {
    fetchClaimsMock.mockResolvedValue([]);
    fetchClaimConflictsMock.mockResolvedValue([]);
    const { result } = renderHook(() => useClaimsData(true, []));
    expect(fetchClaimsMock).toHaveBeenCalledWith({ paperIds: undefined });
    await settle();
    expect(result.current.loading).toBe(false);
  });

  it("空数据：list 为空数组、画布为空图（非 null）且不报错", async () => {
    fetchClaimsMock.mockResolvedValue([]);
    fetchClaimConflictsMock.mockResolvedValue([]);
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();
    expect(result.current.list).toEqual([]);
    expect(result.current.loading).toBe(false);
    expect(result.current.err).toBe("");
    expect(result.current.graph).not.toBeNull();
    expect(result.current.graph?.nodes).toEqual([]);
    expect(result.current.graph?.edges).toEqual([]);
  });

  it("同一论文集合切走再切回不清屏；集合变化 → 清清单与选中项后重拉", async () => {
    fetchClaimsMock.mockResolvedValue([claim("c1")]);
    fetchClaimConflictsMock.mockResolvedValue([conflict("c1", "c2")]);
    fetchClaimMock.mockImplementation((id: string) => Promise.resolve(detailOf(id)));
    const { result, rerender } = renderHook(
      ({ active, picked }) => useClaimsData(active, picked),
      { initialProps: { active: true, picked: ["p1"] as string[] } });
    await settle();
    act(() => result.current.setSelectedId("c1"));
    expect(result.current.node?.id).toBe("c1");

    rerender({ active: false, picked: ["p1"] });
    expect(result.current.graph).toBeNull();       // 画布数据随视图置空
    expect(result.current.list).not.toBeNull();    // 清单保留
    expect(fetchClaimsMock).toHaveBeenCalledTimes(1);   // 切走不重拉

    rerender({ active: true, picked: ["p1"] });
    expect(fetchClaimsMock).toHaveBeenCalledTimes(2);   // 切回重验（走接口缓存）
    expect(result.current.loading).toBe(false);         // 同一集合不闪「加载中」
    await settle();
    expect(result.current.graph?.nodes.length).toBe(2);

    rerender({ active: true, picked: ["p1", "p2"] });
    expect(result.current.loading).toBe(true);
    expect(result.current.list).toBeNull();
    expect(result.current.selectedId).toBeNull();
    expect(fetchClaimsMock).toHaveBeenLastCalledWith({ paperIds: ["p1", "p2"] });
    await settle();
    expect(result.current.loading).toBe(false);
    expect(result.current.list?.map((c) => c.id)).toEqual(["c1"]);
  });

  it("加载失败：err 带「论断图加载失败」与原始错误、loading 复位、画布为 null", async () => {
    fetchClaimsMock.mockRejectedValue(new Error("500"));
    fetchClaimConflictsMock.mockResolvedValue([]);
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();
    expect(result.current.err).toContain("论断图加载失败");
    expect(result.current.err).toContain("500");
    expect(result.current.loading).toBe(false);
    expect(result.current.graph).toBeNull();
  });

  it("冲突面失败同样进 err（Promise.all 任一失败即失败）", async () => {
    fetchClaimsMock.mockResolvedValue([claim("c1")]);
    fetchClaimConflictsMock.mockRejectedValue(new Error("conflicts down"));
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();
    expect(result.current.err).toContain("conflicts down");
    expect(result.current.loading).toBe(false);
    expect(result.current.list).toBeNull();
  });

  it("防竞态：切换论文集合后旧请求晚到，不得覆盖新集合的清单与 loading", async () => {
    const d1 = deferred<ClaimItem[]>();
    const d2 = deferred<ClaimItem[]>();
    fetchClaimsMock.mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise);
    fetchClaimConflictsMock.mockResolvedValue([]);
    const { result, rerender } = renderHook(
      ({ active, picked }) => useClaimsData(active, picked),
      { initialProps: { active: true, picked: ["p1"] as string[] } });

    rerender({ active: true, picked: ["p2"] });   // 后发
    d2.resolve([claim("new")]);                    // 后发先至
    await settle();
    expect(result.current.list?.map((c) => c.id)).toEqual(["new"]);
    expect(result.current.loading).toBe(false);

    d1.resolve([claim("stale")]);                  // 旧请求晚到
    await settle();
    expect(result.current.list?.map((c) => c.id)).toEqual(["new"]);
    expect(result.current.loading).toBe(false);
  });

  it("防竞态：旧集合请求晚到失败也不得污染新集合的 err", async () => {
    const d1 = deferred<ClaimItem[]>();
    const d2 = deferred<ClaimItem[]>();
    fetchClaimsMock.mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise);
    fetchClaimConflictsMock.mockResolvedValue([]);
    const { result, rerender } = renderHook(
      ({ active, picked }) => useClaimsData(active, picked),
      { initialProps: { active: true, picked: ["p1"] as string[] } });

    rerender({ active: true, picked: ["p2"] });
    d2.resolve([claim("new")]);
    await settle();
    d1.reject(new Error("old failed"));
    await settle();
    expect(result.current.err).toBe("");
    expect(result.current.list?.map((c) => c.id)).toEqual(["new"]);
  });

  it("选中论断 → 懒加载详情；换选 / 取消选中复位；详情失败落 detailErr；旧选中晚到不串台", async () => {
    fetchClaimsMock.mockResolvedValue([claim("c1"), claim("c2")]);
    fetchClaimConflictsMock.mockResolvedValue([]);
    fetchClaimMock.mockImplementation((id: string) => Promise.resolve(detailOf(id)));
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();
    expect(fetchClaimMock).not.toHaveBeenCalled();
    expect(result.current.detail).toBeNull();
    expect(result.current.detailErr).toBe("");

    act(() => result.current.setSelectedId("c1"));
    expect(fetchClaimMock).toHaveBeenCalledWith("c1");
    expect(result.current.detail).toBeNull();       // 懒加载期间不残留旧详情
    await settle();
    expect(result.current.detail?.id).toBe("c1");
    expect(result.current.node?.id).toBe("c1");

    act(() => result.current.setSelectedId("c2"));
    expect(result.current.detail).toBeNull();       // 换选复位
    await settle();
    expect(result.current.detail?.id).toBe("c2");

    act(() => result.current.setSelectedId(null));
    expect(result.current.detail).toBeNull();
    expect(result.current.node).toBeNull();
    expect(result.current.detailErr).toBe("");

    fetchClaimMock.mockRejectedValueOnce(new Error("detail boom"));
    act(() => result.current.setSelectedId("c1"));
    await settle();
    expect(result.current.detail).toBeNull();
    expect(result.current.detailErr).toContain("detail boom");
  });

  it("旧选中详情晚到不串台（含晚到失败不污染 detailErr）", async () => {
    fetchClaimsMock.mockResolvedValue([claim("c1"), claim("c2")]);
    fetchClaimConflictsMock.mockResolvedValue([]);
    const d1 = deferred<ClaimDetail>();
    const d2 = deferred<ClaimDetail>();
    fetchClaimMock.mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise);
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();

    act(() => result.current.setSelectedId("c1"));
    act(() => result.current.setSelectedId("c2"));
    d2.resolve(detailOf("c2"));
    await settle();
    expect(result.current.detail?.id).toBe("c2");

    d1.reject(new Error("stale detail error"));
    await settle();
    expect(result.current.detail?.id).toBe("c2");
    expect(result.current.detailErr).toBe("");
  });

  it("详情加载后关系边并入画布（清单外邻接论断随边进图）", async () => {
    fetchClaimsMock.mockResolvedValue([claim("c1")]);
    fetchClaimConflictsMock.mockResolvedValue([]);
    fetchClaimMock.mockResolvedValue(detailOf("c1", {
      edges_out: [{ dst_claim_id: "c3", relation: "supports", confidence: 0.8, relation_source: "rule" }],
      edges_in: [{ src_claim_id: "c4", relation: "extends", confidence: 0.7, relation_source: "llm" }],
    }));
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();
    expect(result.current.graph?.nodes).toEqual([]);   // 无关系边 → 清单论断不进画布

    act(() => result.current.setSelectedId("c1"));
    await settle();
    expect(result.current.detail?.id).toBe("c1");
    expect(result.current.graph?.nodes.map((n) => n.paper_id).sort()).toEqual(["c1", "c3", "c4"]);
    expect(result.current.graph?.edges).toHaveLength(2);
  });

  it("选中项：清单优先；清单外的画布邻接论断用画布节点兜底成清单形状；都没有 → null", async () => {
    fetchClaimsMock.mockResolvedValue([claim("c1", { text_norm: "清单里的论断" })]);
    fetchClaimConflictsMock.mockResolvedValue([
      conflict("c1", "x", { dst_text: "画布上的邻接论断", dst_paper: "p9" }),
    ]);
    fetchClaimMock.mockImplementation((id: string) => Promise.resolve(detailOf(id)));
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();

    act(() => result.current.setSelectedId("c1"));
    expect(result.current.node).toEqual(expect.objectContaining({
      id: "c1", text_norm: "清单里的论断", polarity: "positive", paper_id: "p1",
    }));

    act(() => result.current.setSelectedId("x"));
    expect(result.current.node).toEqual({
      id: "x", text_norm: "画布上的邻接论断", polarity: "",
      paper_id: "", support_count: 0, conflict_count: 0, last_seen: 0,
    });

    act(() => result.current.setSelectedId("ghost"));
    expect(result.current.node).toBeNull();
    await settle();
  });

  it("nodeConflicts：只保留与选中论断相关的冲突对；未选中为空", async () => {
    fetchClaimsMock.mockResolvedValue([claim("c1"), claim("c2"), claim("c3")]);
    fetchClaimConflictsMock.mockResolvedValue([
      conflict("c1", "x"),
      conflict("c2", "y"),
    ]);
    fetchClaimMock.mockImplementation((id: string) => Promise.resolve(detailOf(id)));
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();
    expect(result.current.nodeConflicts).toEqual([]);

    act(() => result.current.setSelectedId("c1"));
    expect(result.current.nodeConflicts).toHaveLength(1);
    expect(result.current.nodeConflicts[0]).toMatchObject({ src_claim_id: "c1", dst_claim_id: "x" });

    act(() => result.current.setSelectedId("x"));   // 作为 dst 命中
    expect(result.current.nodeConflicts).toHaveLength(1);
    expect(result.current.nodeConflicts[0].src_claim_id).toBe("c1");

    act(() => result.current.setSelectedId("c3"));
    expect(result.current.nodeConflicts).toEqual([]);
    await settle();
  });

  it("极性筛选：togglePolarity 取消一类后投影只剩对应节点，再点恢复全量", async () => {
    fetchClaimsMock.mockResolvedValue([
      claim("c1", { polarity: "positive" }),
      claim("c2", { polarity: "negative" }),
      claim("c3", { polarity: "qualified" }),
    ]);
    fetchClaimConflictsMock.mockResolvedValue([conflict("c1", "c2"), conflict("c2", "c3")]);
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();
    expect(result.current.shown).toBeNull();
    expect(result.current.graph?.nodes.map((n) => n.paper_id).sort()).toEqual(["c1", "c2", "c3"]);

    act(() => result.current.togglePolarity("positive"));
    expect(result.current.shown).toEqual(["negative", "qualified"]);
    // c1 被筛掉 → c1-c2 冲突边不画；c2-c3 保留
    expect(result.current.graph?.nodes.map((n) => n.paper_id).sort()).toEqual(["c2", "c3"]);
    expect(result.current.graph?.edges).toHaveLength(1);

    act(() => result.current.togglePolarity("negative"));
    expect(result.current.shown).toEqual(["qualified"]);
    expect(result.current.graph?.nodes).toEqual([]);

    act(() => result.current.togglePolarity("positive"));
    expect(result.current.shown).toEqual(["qualified", "positive"]);
    expect(result.current.graph?.nodes).toEqual([]);

    act(() => result.current.togglePolarity("negative"));
    expect(result.current.shown).toBeNull();   // 重新勾满 → 回到「未筛选」同态
    expect(result.current.graph?.nodes.map((n) => n.paper_id).sort()).toEqual(["c1", "c2", "c3"]);
  });

  it("setErr 可清空 / 设置错误提示（暴露给调用方）", async () => {
    fetchClaimsMock.mockResolvedValue([]);
    fetchClaimConflictsMock.mockResolvedValue([]);
    const { result } = renderHook(() => useClaimsData(true, []));
    await settle();
    act(() => result.current.setErr("手动错误"));
    expect(result.current.err).toBe("手动错误");
    act(() => result.current.setErr(""));
    expect(result.current.err).toBe("");
  });
});
