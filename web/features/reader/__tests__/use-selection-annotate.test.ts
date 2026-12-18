/**
 * useSelectionAnnotate 单测：钉住划词浮窗与批注层契约（island 动态岛打桩）——
 * ① 注释层按 id 拉取（listAnnotations），失败静默保持空列表，换 id 重拉；
 * ② 划词捕获 onTextMouseUp：选区 trim 后 3~2000 字符才入窗；坐标取 range 包围盒，
 *    blockId 取自选区落点 [data-bid]，context/bbox 取该块（无块则缺省不锚定）；
 * ③ addHighlight：无块锚点 / 在途忙（annoBusy）直接拒绝；重复块幂等跳过（仅 info
 *    提示，不发请求）；成功以 (paper_id, block_id, page, quote, bbox) 入库、即时入列、
 *    success 提示并收忙；失败 error 提示、列表不变、收忙；
 * ④ removeHighlight：删除后本地过滤 + success 提示；失败 error 提示且列表不动。
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const listAnnotationsMock = vi.fn();
const createAnnotationMock = vi.fn();
const deleteAnnotationMock = vi.fn();
const islandEmitMock = vi.fn();

vi.mock("@/lib/annotations", () => ({
  listAnnotations: (...a: unknown[]) => listAnnotationsMock(...a),
  createAnnotation: (...a: unknown[]) => createAnnotationMock(...a),
  deleteAnnotation: (...a: unknown[]) => deleteAnnotationMock(...a),
}));
// island.tsx 是 tsx 依赖（见 vitest.config 注释）——emit 收拢到 islandEmitMock 供断言
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: (...a: unknown[]) => islandEmitMock(...a), dismiss: vi.fn() }),
}));

import type { Annotation } from "@/lib/annotations";
import type { PagePayload } from "../docir-types";
import { useSelectionAnnotate } from "../useSelectionAnnotate";

const anno = (id: string, blockId: string): Annotation => ({
  id, block_id: blockId, page: 1, quote: "q", note: "", bbox: [], created_at: 1,
});

const pageDataOf = (defs: { id: string; text?: string; bbox?: number[] }[]): PagePayload => ({
  blocks: defs.map((d) => ({
    id: d.id, type: "paragraph", text: d.text ?? d.id, page: 0,
    bbox: d.bbox ?? [0, 0, 1, 1], section_path: "",
  })),
  tables: [], figures: [],
});

const fakeSelection = (text: string, opts: { bid?: string | null } = {}): Selection => {
  const blockEl = { dataset: { bid: opts.bid ?? "" } } as unknown as HTMLElement;
  return {
    toString: () => text,
    getRangeAt: (i: number) => {
      if (i !== 0) throw new Error("no range");
      return { getBoundingClientRect: () => ({ left: 11, bottom: 22, top: 0, right: 0, width: 0, height: 0 }) as DOMRect };
    },
    focusNode: { parentElement: { closest: (sel: string) => (sel === "[data-bid]" && opts.bid ? blockEl : null) } },
  } as unknown as Selection;
};

interface AnnoProps { id: string; page: number; pageData: PagePayload }

const renderAnno = (over: Partial<AnnoProps> = {}) => {
  const initial: AnnoProps = {
    id: over.id ?? "p_a",
    page: over.page ?? 3,
    pageData: over.pageData ?? pageDataOf([{ id: "b1", text: "块一正文", bbox: [0, 0, 0.5, 0.2] }]),
  };
  const utils = renderHook(
    (p: AnnoProps) => useSelectionAnnotate(p.id, p.page, p.pageData),
    { initialProps: initial },
  );
  const rerenderWith = (o: Partial<AnnoProps>) => utils.rerender({ ...initial, ...o });
  return { ...utils, rerenderWith };
};

describe("useSelectionAnnotate 划词与批注层", () => {
  beforeEach(() => {
    listAnnotationsMock.mockReset().mockResolvedValue([]);
    createAnnotationMock.mockReset();
    deleteAnnotationMock.mockReset().mockResolvedValue(undefined);
    islandEmitMock.mockReset();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("挂载按 id 拉注释层；换 id 重拉；拉取失败静默保持空列表", async () => {
    listAnnotationsMock.mockResolvedValue([anno("a1", "b1")]);
    const { result, rerenderWith } = renderAnno();
    await waitFor(() => expect(result.current.annos.map((a) => a.id)).toEqual(["a1"]));
    expect(listAnnotationsMock).toHaveBeenCalledWith("p_a");
    rerenderWith({ id: "p_b" });
    await waitFor(() => expect(listAnnotationsMock).toHaveBeenCalledTimes(2));
    expect(listAnnotationsMock).toHaveBeenLastCalledWith("p_b");

    listAnnotationsMock.mockReset().mockRejectedValue(new Error("HTTP 500"));
    const r2 = renderAnno({ id: "p_c" });
    await act(async () => {});
    expect(r2.result.current.annos).toEqual([]);
  });

  it("onTextMouseUp 捕获选区：坐标/文本(trim)/块锚点/上下文/bbox 一次成窗", async () => {
    const spy = vi.spyOn(window, "getSelection").mockReturnValue(fakeSelection("  被选中的句子  ", { bid: "b1" }));
    const { result } = renderAnno();
    expect(result.current.sel).toBeNull();
    act(() => { result.current.onTextMouseUp(); });
    expect(result.current.sel).toEqual({
      x: 11, y: 22, text: "被选中的句子", context: "块一正文", blockId: "b1", bbox: [0, 0, 0.5, 0.2],
    });
    spy.mockRestore();
    await act(async () => {});   // 让挂载期 listAnnotations 拉取在 act 内落定
  });

  it("选区过短（trim<3）不入窗；选区落点无块 → 不锚定 blockId、无上下文与 bbox", async () => {
    const spy = vi.spyOn(window, "getSelection").mockReturnValue(fakeSelection(" 短 "));
    const { result } = renderAnno();
    act(() => { result.current.onTextMouseUp(); });
    expect(result.current.sel).toBeNull();
    spy.mockReturnValue(fakeSelection("足够长的选区文本", { bid: null }));
    act(() => { result.current.onTextMouseUp(); });
    expect(result.current.sel).toEqual({
      x: 11, y: 22, text: "足够长的选区文本", context: "", blockId: undefined, bbox: undefined,
    });
    spy.mockRestore();
    await act(async () => {});   // 让挂载期 listAnnotations 拉取在 act 内落定
  });

  it("addHighlight 成功：以块锚点入库、即时入列、success 提示、忙标志收起", async () => {
    createAnnotationMock.mockResolvedValue(anno("an1", "b1"));
    const spy = vi.spyOn(window, "getSelection").mockReturnValue(fakeSelection("被选中的句子", { bid: "b1" }));
    const { result } = renderAnno({ page: 3 });
    act(() => { result.current.onTextMouseUp(); });
    await act(async () => { await result.current.addHighlight(); });
    expect(createAnnotationMock).toHaveBeenCalledTimes(1);
    expect(createAnnotationMock).toHaveBeenCalledWith({
      paper_id: "p_a", block_id: "b1", page: 3, quote: "被选中的句子", bbox: [0, 0, 0.5, 0.2],
    });
    expect(result.current.annos.map((a) => a.id)).toEqual(["an1"]);
    expect(result.current.annoBusy).toBe(false);
    expect(islandEmitMock).toHaveBeenCalledWith({ key: "anno", kind: "success", title: "已划线", detail: "第 3 页 · 被选中的句子…" });
    spy.mockRestore();
  });

  it("addHighlight 守卫：块已划线 → 仅 info 提示不入库；无锚点拒绝；在途忙忽略第二次", async () => {
    listAnnotationsMock.mockResolvedValue([anno("a1", "b1")]);
    const spy = vi.spyOn(window, "getSelection").mockReturnValue(fakeSelection("被选中的句子", { bid: "b1" }));
    const { result, rerenderWith } = renderAnno();
    await waitFor(() => expect(result.current.annos).toHaveLength(1));   // b1 已有划线
    act(() => { result.current.onTextMouseUp(); });
    await act(async () => { await result.current.addHighlight(); });
    expect(createAnnotationMock).not.toHaveBeenCalled();
    expect(islandEmitMock).toHaveBeenCalledWith({ key: "anno", kind: "info", title: "该块已划线", detail: "点击块上划线可删除" });

    spy.mockReturnValue(fakeSelection("足够长的选区文本", { bid: null }));   // 无块锚点
    act(() => { result.current.onTextMouseUp(); });
    await act(async () => { await result.current.addHighlight(); });
    expect(createAnnotationMock).not.toHaveBeenCalled();

    // 在途忙守卫：换一个尚未划线的块 b2（避免命中幂等分支）
    rerenderWith({ pageData: pageDataOf([
      { id: "b1", text: "块一正文", bbox: [0, 0, 0.5, 0.2] },
      { id: "b2", text: "块二正文", bbox: [0, 0, 0.6, 0.2] },
    ]) });
    spy.mockReturnValue(fakeSelection("被选中的句子", { bid: "b2" }));
    act(() => { result.current.onTextMouseUp(); });
    let release!: (v: Annotation) => void;
    createAnnotationMock.mockImplementationOnce(() => new Promise<Annotation>((r) => { release = r; }));
    let inFlight!: Promise<void>;
    act(() => { inFlight = result.current.addHighlight(); });
    expect(result.current.annoBusy).toBe(true);
    act(() => { void result.current.addHighlight(); });   // busy → 忽略
    act(() => { release(anno("an2", "b2")); });
    await act(async () => { await inFlight; });
    expect(createAnnotationMock).toHaveBeenCalledTimes(1);
    expect(result.current.annoBusy).toBe(false);
    expect(result.current.annos.map((a) => a.id)).toEqual(["a1", "an2"]);
    spy.mockRestore();
  });

  it("入库失败 → error 提示（detail 带错误），列表不变，忙标志收起", async () => {
    createAnnotationMock.mockRejectedValueOnce(new Error("boom"));
    const spy = vi.spyOn(window, "getSelection").mockReturnValue(fakeSelection("被选中的句子", { bid: "b1" }));
    const { result } = renderAnno();
    act(() => { result.current.onTextMouseUp(); });
    await act(async () => { await result.current.addHighlight(); });
    expect(islandEmitMock).toHaveBeenCalledWith({ key: "anno", kind: "error", title: "划线失败", detail: "Error: boom" });
    expect(result.current.annos).toEqual([]);
    expect(result.current.annoBusy).toBe(false);
    spy.mockRestore();
  });

  it("removeHighlight：删除后本地过滤并提示；失败提示且列表不动", async () => {
    listAnnotationsMock.mockResolvedValue([anno("a1", "b1"), anno("a2", "b2")]);
    const { result } = renderAnno();
    await waitFor(() => expect(result.current.annos).toHaveLength(2));
    await act(async () => { await result.current.removeHighlight("a2"); });
    expect(deleteAnnotationMock).toHaveBeenCalledWith("a2");
    expect(result.current.annos.map((a) => a.id)).toEqual(["a1"]);
    expect(islandEmitMock).toHaveBeenCalledWith({ key: "anno", kind: "success", title: "已删除划线" });

    deleteAnnotationMock.mockRejectedValueOnce(new Error("nope"));
    await act(async () => { await result.current.removeHighlight("a1"); });
    expect(result.current.annos.map((a) => a.id)).toEqual(["a1"]);
    expect(islandEmitMock).toHaveBeenCalledWith({ key: "anno", kind: "error", title: "删除失败", detail: "Error: nope" });
  });
});
