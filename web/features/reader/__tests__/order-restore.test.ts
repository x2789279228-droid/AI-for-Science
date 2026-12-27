/**
 * order-restore.ts 阅读顺序三级还原单测（pure.test.ts 只有粗粒度用例，这里按分支补齐）：
 * - computeOrderOffMode：顺序开 / 关两种模式与 showOrderToggle 门禁；off 时
 *   演示素材（demo，本页 x0_order 非空）→ 解析记录（recorded，0 基页置换非空）→ x0 模拟（simulated）；
 * - computeDisplayBlocks：null 原样返回同一引用；demo 按 x0_order 重排（含容差 / 未命中排末位 /
 *   无 bbox 按 0）；demo 素材缺失回落 simulated；recorded 按置换还原并过滤非法项；
 *   simulated 按 x0 去重升序（同值保序）；跨页标题与无 bbox 块照常参与；空输入安全。
 */
import { describe, expect, it } from "vitest";
import { computeDisplayBlocks, computeOrderOffMode } from "../order-restore";
import type { Block, DemoRawOrder } from "../docir-types";

/** 构造展示块：x 给 undefined 表示静默无 bbox 的块（如跨页标题 / 兜底块）。 */
const blk = (id: string, x: number | undefined, over: Partial<Block> = {}): Block => {
  const b: Record<string, unknown> = {
    id, type: "paragraph", text: id, page: 0, section_path: "1", ...over,
  };
  if (x !== undefined) b.bbox = [x, 0, 0.5, 0.1];
  return b as unknown as Block;
};
const emptyBbox = (id: string, over: Partial<Block> = {}): Block =>
  ({ id, type: "paragraph", text: id, page: 0, bbox: [], section_path: "1", ...over });

describe("computeOrderOffMode 阅读顺序模式判定", () => {
  const demo: DemoRawOrder = { page: 3, x0_order: [0.5, 0.1] };
  const orders = { "4": [0, 1] };

  it("顺序开启（orderOn=true）或非展示视图（showOrderToggle=false）→ null", () => {
    expect(computeOrderOffMode(true, true, demo, orders, 3)).toBeNull();
    expect(computeOrderOffMode(true, false, demo, orders, 3)).toBeNull();
    expect(computeOrderOffMode(false, false, demo, orders, 3)).toBeNull();
    expect(computeOrderOffMode(false, false, undefined, undefined, 1)).toBeNull();
  });

  it("off 时三级优先级：demo（本页 x0_order 非空）优先于 recorded / simulated", () => {
    // demo 命中本页（page===rawOrder.page 且 x0_order 有内容）→ 即使 rawOrders 也有本页记录仍取 demo
    expect(computeOrderOffMode(false, true, demo, { "2": [0, 1] }, 3)).toBe("demo");
    // 本页 demo 仅 page 匹配时生效
    expect(computeOrderOffMode(false, true, demo, undefined, 4)).toBe("simulated");
  });

  it("demo 素材为空数组或页不匹配 → 依次落到 recorded（page-1 0 基键）→ simulated", () => {
    const emptyDemo: DemoRawOrder = { page: 3, x0_order: [] };
    // x0_order 空 → 不算 demo；rawOrders["2"] 有本页置换（page 3 → 键 "2"）→ recorded
    expect(computeOrderOffMode(false, true, emptyDemo, { "2": [1, 0] }, 3)).toBe("recorded");
    expect(computeOrderOffMode(false, true, emptyDemo, undefined, 3)).toBe("simulated");
    // 既有 demo 但页不匹配：落到 recorded
    expect(computeOrderOffMode(false, true, demo, orders, 5)).toBe("recorded");
    // 0 基页码边界：第 1 页 → 键 "0"
    expect(computeOrderOffMode(false, true, undefined, { "0": [0] }, 1)).toBe("recorded");
    expect(computeOrderOffMode(false, true, undefined, { "1": [0] }, 1)).toBe("simulated");
  });

  it("rawOrders 对应页为空数组或缺省 → simulated", () => {
    expect(computeOrderOffMode(false, true, undefined, { "0": [] }, 1)).toBe("simulated");
    expect(computeOrderOffMode(false, true, undefined, {}, 2)).toBe("simulated");
    expect(computeOrderOffMode(false, true, undefined, undefined, 7)).toBe("simulated");
  });
});

describe("computeDisplayBlocks 块重排", () => {
  it("orderOffMode=null → 原样返回同一数组引用（不克隆、含空输入）", () => {
    const bs = [blk("a", 0.3), blk("b", 0.1)];
    expect(computeDisplayBlocks(bs, null, undefined, undefined, 1)).toBe(bs);
    const empty: Block[] = [];
    expect(computeDisplayBlocks(empty, null, undefined, undefined, 1)).toBe(empty);
  });

  it("demo 模式：按 x0_order 重排并标注 rawIdx / orderMode；未命中项排末位；不修改原数组", () => {
    const rawOrder: DemoRawOrder = { page: 1, x0_order: [0.6, 0.1, 0.3] };
    const bs = [
      blk("a", 0.1),          // idx 1
      blk("b", 0.6),          // idx 0
      blk("c", 0.3),          // idx 2
      blk("d", 0.05),         // 不在 x0_order → idx = xs.length = 3
      blk("e", 0.3000001),    // 容差 0.01 内 → 命中 0.3（idx 2）
    ];
    const out = computeDisplayBlocks(bs, "demo", rawOrder, undefined, 1);
    expect(out.map((b) => b.id)).toEqual(["b", "a", "c", "e", "d"]);
    expect(out.map((b) => b.rawIdx)).toEqual([0, 1, 2, 2, 3]);
    expect(out.every((b) => b.orderMode === "demo")).toBe(true);
    // 原数组顺序与对象不被就地修改；输出是新对象
    expect(bs.map((b) => b.id)).toEqual(["a", "b", "c", "d", "e"]);
    expect(out[0]).not.toBe(bs[1]);
    expect(out[0]).toMatchObject({ id: "b", rawIdx: 0, orderMode: "demo", bbox: [0.6, 0, 0.5, 0.1] });
  });

  it("demo 模式：无 bbox / 空 bbox 的块按 x0=0 参与排序（未命中排末位）", () => {
    const rawOrder: DemoRawOrder = { page: 1, x0_order: [0.5, 0.2] };
    const bs = [blk("x", undefined), emptyBbox("y"), blk("z", 0.2)];
    const out = computeDisplayBlocks(bs, "demo", rawOrder, undefined, 1);
    // z 命中 idx 1；x / y 的 0 不在 xs → idx 2，稳定排序保持 x 在 y 前
    expect(out.map((b) => b.id)).toEqual(["z", "x", "y"]);
    expect(out.map((b) => b.rawIdx)).toEqual([1, 2, 2]);
  });

  it("demo 模式缺 rawOrder / x0_order 为空 → 回落 simulated 重排并标注 simulated", () => {
    const bs = [blk("a", 0.3), blk("b", 0.1), blk("c", 0.2)];
    const noRaw = computeDisplayBlocks(bs, "demo", undefined, undefined, 1);
    expect(noRaw.map((b) => b.id)).toEqual(["b", "c", "a"]);
    expect(noRaw.every((b) => b.orderMode === "simulated")).toBe(true);

    const emptyRaw = computeDisplayBlocks(bs, "demo", { page: 1, x0_order: [] }, undefined, 1);
    expect(emptyRaw.map((b) => b.id)).toEqual(["b", "c", "a"]);
    expect(emptyRaw.map((b) => b.rawIdx)).toEqual([0, 1, 2]);
  });

  it("recorded 模式：按置换还原（perm[k]=原始序第 k 块在重排后数组中的索引），并过滤负数 / 非整数 / 越界", () => {
    const bs = [blk("a", 0.1), blk("b", 0.6), blk("c", 0.3)];
    const out = computeDisplayBlocks(bs, "recorded", undefined, { "0": [2, 0] }, 1);
    expect(out.map((b) => b.id)).toEqual(["c", "a"]);
    expect(out.map((b) => b.rawIdx)).toEqual([0, 1]);
    expect(out.every((b) => b.orderMode === "recorded")).toBe(true);

    const messy = computeDisplayBlocks(
      bs, "recorded", undefined,
      { "1": [1, 1.5, -1, 3, Number.NaN, 0] }, 2,   // 0 基页 1 → 第 2 页
    );
    expect(messy.map((b) => b.id)).toEqual(["b", "a"]);
    expect(messy.map((b) => b.rawIdx)).toEqual([0, 1]);
  });

  it("recorded 模式：缺页 / 缺 rawOrders / 空输入 → 空数组", () => {
    const bs = [blk("a", 0.1), blk("b", 0.2)];
    expect(computeDisplayBlocks(bs, "recorded", undefined, undefined, 1)).toEqual([]);
    expect(computeDisplayBlocks(bs, "recorded", undefined, { "0": [0] }, 2)).toEqual([]);
    expect(computeDisplayBlocks([], "recorded", undefined, { "0": [0, 1] }, 1)).toEqual([]);
  });

  it("simulated 模式：按 x0 升序重排，同 x0 保序且 rawIdx 相同；无 bbox 按 0 排最前", () => {
    const bs = [
      blk("c", 0.3), blk("a", 0.1), blk("d", 0.3), blk("b", 0.2),
    ];
    const out = computeDisplayBlocks(bs, "simulated", undefined, undefined, 1);
    expect(out.map((b) => b.id)).toEqual(["a", "b", "c", "d"]);
    expect(out.map((b) => b.rawIdx)).toEqual([0, 1, 2, 2]);   // 同 x0 共用 rawIdx
    expect(out.every((b) => b.orderMode === "simulated")).toBe(true);

    const withNoBbox = [emptyBbox("y"), blk("a", 0.4), blk("h", undefined), blk("b", 0.2)];
    const out2 = computeDisplayBlocks(withNoBbox, "simulated", undefined, undefined, 1);
    expect(out2.map((b) => b.id)).toEqual(["y", "h", "b", "a"]);   // 无 bbox → 0 排最前，保序
    expect(out2.map((b) => b.rawIdx)).toEqual([0, 0, 1, 2]);
  });

  it("跨页标题与无 bbox 块：heading 块（page 与当前页不同）三种模式下均保留并照常参与重排", () => {
    const heading = blk("h", undefined, { type: "heading", page: 5, text: "跨页标题" });
    const tail = blk("t", undefined, { type: "paragraph", page: 5 });
    const bs = [blk("a", 0.4), tail, blk("b", 0.2), heading];

    const sim = computeDisplayBlocks(bs, "simulated", undefined, undefined, 1);
    // 无 bbox 的 heading / tail 按 x0=0 排前（保序：tail 在前，heading 在后）
    expect(sim.map((b) => b.id)).toEqual(["t", "h", "b", "a"]);
    expect(sim.find((b) => b.id === "h")).toMatchObject({ type: "heading", page: 5, orderMode: "simulated" });

    const rec = computeDisplayBlocks(bs, "recorded", undefined, { "0": [3, 0, 2] }, 1);
    expect(rec.map((b) => b.id)).toEqual(["h", "a", "b"]);
    expect(rec[0]).toMatchObject({ id: "h", type: "heading", rawIdx: 0, orderMode: "recorded" });

    const demo = computeDisplayBlocks(bs, "demo", { page: 1, x0_order: [0.2, 0.4] }, undefined, 1);
    expect(demo.map((b) => b.id)).toEqual(["b", "a", "t", "h"]);   // 无 bbox 未命中 → 排末位（保序）
    expect(demo.find((b) => b.id === "h")?.rawIdx).toBe(2);
  });

  it("空输入：三种模式（含 demo 带素材）均安全返回空数组", () => {
    const empty: Block[] = [];
    expect(computeDisplayBlocks(empty, "demo", { page: 1, x0_order: [0.1] }, undefined, 1)).toEqual([]);
    expect(computeDisplayBlocks(empty, "recorded", undefined, { "0": [0] }, 1)).toEqual([]);
    expect(computeDisplayBlocks(empty, "simulated", undefined, undefined, 1)).toEqual([]);
  });
});
