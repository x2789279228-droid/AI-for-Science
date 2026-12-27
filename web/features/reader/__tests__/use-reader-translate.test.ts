/**
 * useReaderTranslate 单测（质量审计补测：R12 抽出的阅读器翻译域此前无 hook 级测试）。
 * 钉住迁出前的契约：
 * - 译文缓存按 (论文 id, 方向) 拉取——挂载、换论文、换方向各重拉一次，且重拉前先清空旧译文。
 *   审计发现 R12 迁出时该 effect 丢了 id 依赖（应用内因阅读器换篇必重挂而未暴露），此处回归。
 * - 单块 / 整页 / 整篇三条翻译流共用一把锁（translating 在途即拒绝重入）与一个中断句柄；
 *   tDelta 累积译文并推进进度；error 帧 / 请求异常 / 中断（AbortError）各自的吐司与收尾。
 * - 悬停翻译：满 500ms 才出浮窗；「悬停即译」开关落 localStorage，开启后对未译块自动发起单块翻译。
 * - 卸载：中断在途翻译并清掉悬停计时器。
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MouseEvent as ReactMouseEvent } from "react";

const fetchTranslationMock = vi.fn();
const streamTranslateMock = vi.fn();
const islandEmitMock = vi.fn();

vi.mock("@/lib/api", () => ({
  fetchTranslation: (...a: unknown[]) => fetchTranslationMock(...a),
  streamTranslate: (...a: unknown[]) => streamTranslateMock(...a),
}));
// island.tsx 是 tsx 依赖（见 vitest.config 注释）——hook 测试只关心状态机，打桩掉；
// emit 用稳定 spy 以便断言吐司事件
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: islandEmitMock, dismiss: vi.fn() }),
}));

import type { TranslationEntry } from "@/lib/api";
import { useReaderTranslate, type TranslateOpts } from "../useReaderTranslate";

const opts = (over: Partial<TranslateOpts> = {}): TranslateOpts => ({
  id: "p_a", page: 1, blockCount: 12, askConfirm: async () => true, ...over,
});

const entry = (text: string): TranslationEntry => ({ text, format_ok: true });

type Delta = { block_id: string; text: string; format_ok: boolean; done: number; total: number;
                fidelity_ok?: boolean | null; fidelity_warnings?: { code: string; detail: string; severity: string }[] | null;
                alignment?: TranslationEntry["alignment"] };
type Handlers = {
  tDelta?: (d: Delta) => void;
  final?: (d: Record<string, unknown>) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
};
type StreamCall = { id: string; body: Record<string, unknown>; on: Handlers; signal?: AbortSignal;
                    resolve: () => void; reject: (e: unknown) => void };

/** 手控翻译流：捕获每次调用的实参、回调表与中断 signal，测试里逐帧驱动。 */
function captureStream(): StreamCall[] {
  const calls: StreamCall[] = [];
  streamTranslateMock.mockImplementation((id: string, body: Record<string, unknown>, on: Handlers, signal?: AbortSignal) => {
    let resolve!: () => void;
    let reject!: (e: unknown) => void;
    const p = new Promise<void>((res, rej) => { resolve = res; reject = rej; });
    calls.push({ id, body, on, signal, resolve, reject });
    return p;
  });
  return calls;
}
const aborted = () => new DOMException("aborted", "AbortError");

beforeEach(() => {
  fetchTranslationMock.mockReset();
  streamTranslateMock.mockReset();
  islandEmitMock.mockReset();
  localStorage.clear();
  fetchTranslationMock.mockResolvedValue({ b1: entry("译文一") });
});

describe("useReaderTranslate 译文缓存拉取", () => {
  it("挂载即按 (id, 默认方向 zh) 拉缓存", async () => {
    const { result } = renderHook(() => useReaderTranslate(opts()));
    expect(fetchTranslationMock).toHaveBeenCalledTimes(1);
    expect(fetchTranslationMock).toHaveBeenLastCalledWith("p_a", "zh");
    await waitFor(() => expect(result.current.trans.b1?.text).toBe("译文一"));
  });

  it("换论文（id 变）→ 清空旧译文并按新 id 重拉", async () => {
    const { result, rerender } = renderHook(
      ({ id }: { id: string }) => useReaderTranslate(opts({ id })),
      { initialProps: { id: "p_a" } },
    );
    await waitFor(() => expect(result.current.trans.b1?.text).toBe("译文一"));

    // 第二篇的缓存请求先悬着：此刻旧译文必须已清空（不串篇）
    let resolveB!: (v: Record<string, TranslationEntry>) => void;
    fetchTranslationMock.mockReturnValueOnce(new Promise((r) => { resolveB = r; }));
    rerender({ id: "p_b" });
    expect(fetchTranslationMock).toHaveBeenCalledTimes(2);
    expect(fetchTranslationMock).toHaveBeenLastCalledWith("p_b", "zh");
    expect(result.current.trans).toEqual({});

    resolveB({ b9: entry("译文九") });
    await waitFor(() => expect(result.current.trans.b9?.text).toBe("译文九"));
    expect(Object.keys(result.current.trans)).toEqual(["b9"]);
  });

  it("换方向 → 清空译文并按新方向重拉（同一篇）", async () => {
    fetchTranslationMock.mockResolvedValueOnce({ b1: entry("中译") });
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await waitFor(() => expect(result.current.trans.b1?.text).toBe("中译"));

    let resolveEn!: (v: Record<string, TranslationEntry>) => void;
    fetchTranslationMock.mockReturnValueOnce(new Promise((r) => { resolveEn = r; }));
    act(() => { result.current.setTransLang("en"); });
    expect(fetchTranslationMock).toHaveBeenCalledTimes(2);
    expect(fetchTranslationMock).toHaveBeenLastCalledWith("p_a", "en");
    expect(result.current.trans).toEqual({});

    resolveEn({ b1: entry("英译") });
    await waitFor(() => expect(result.current.trans.b1?.text).toBe("英译"));
  });

  it("同 id 同方向的无关重渲染（翻页）不重拉", async () => {
    const { result, rerender } = renderHook(
      ({ page }: { page: number }) => useReaderTranslate(opts({ page })),
      { initialProps: { page: 1 } },
    );
    await waitFor(() => expect(result.current.trans.b1?.text).toBe("译文一"));
    rerender({ page: 2 });
    rerender({ page: 3 });
    expect(fetchTranslationMock).toHaveBeenCalledTimes(1);
  });
});

describe("useReaderTranslate 译文保真字段（O2）", () => {
  it("tDelta 携带 fidelity_ok/fidelity_warnings → 存进译文条目；旧行不带字段 → 不凭空造", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});

    act(() => { result.current.translateOneBlock("b7"); });
    await act(async () => {
      calls[0].on.tDelta?.({
        block_id: "b7", text: "该模型有参数。", format_ok: true, done: 1, total: 1,
        fidelity_ok: false,
        fidelity_warnings: [{ code: "number_missing", detail: "110M", severity: "high" }],
      });
    });
    expect(result.current.trans.b7?.fidelity_ok).toBe(false);
    expect(result.current.trans.b7?.fidelity_warnings?.[0]?.code).toBe("number_missing");

    await act(async () => { calls[0].on.final?.({}); calls[0].resolve(); });

    // 旧行/开关关：tDelta 不带保真字段 → 条目里也没有（needsFidelityCheck 不会报）
    act(() => { result.current.translateOneBlock("b8"); });
    await act(async () => {
      calls[1].on.tDelta?.({ block_id: "b8", text: "旧译文", format_ok: true, done: 1, total: 1 });
    });
    expect("fidelity_ok" in (result.current.trans.b8 ?? {})).toBe(false);
    expect("fidelity_warnings" in (result.current.trans.b8 ?? {})).toBe(false);
    await act(async () => { calls[1].on.final?.({}); calls[1].resolve(); });
  });

  it("tDelta 携带 alignment（V9 句级对齐）透传进译文条目；未携带时不凭空造键；fidelity_ok=null 保留 null", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});
    const alignment = {
      pairs: [{ src: "A.", dst: "甲。", confidence: 0.9,
                src_span: [0, 2] as [number, number], dst_span: [0, 2] as [number, number],
                n_src: 1, n_dst: 1 }],
      unmatched_src: [], unmatched_dst: [], unmatched_src_spans: [], unmatched_dst_spans: [],
      n_src: 1, n_dst: 1, method: "rule",
    };

    act(() => { result.current.translateOneBlock("b7"); });
    await act(async () => {
      calls[0].on.tDelta?.({
        block_id: "b7", text: "甲。", format_ok: true, done: 1, total: 1,
        fidelity_ok: null, alignment,
      });
    });
    expect(result.current.trans.b7?.alignment).toEqual(alignment);
    expect(result.current.trans.b7?.fidelity_ok).toBeNull();
    expect("fidelity_warnings" in (result.current.trans.b7 ?? {})).toBe(false);
    await act(async () => { calls[0].on.final?.({}); calls[0].resolve(); });

    // 旧行 / 开关关：无 alignment 键 → 条目不凭空造
    act(() => { result.current.translateOneBlock("b8"); });
    await act(async () => {
      calls[1].on.tDelta?.({ block_id: "b8", text: "旧行", format_ok: true, done: 1, total: 1 });
    });
    expect("alignment" in (result.current.trans.b8 ?? {})).toBe(false);
    await act(async () => { calls[1].on.final?.({}); calls[1].resolve(); });
  });
});

describe("useReaderTranslate 单块翻译（translateOneBlock）", () => {
  it("按 (id, [bid], 方向) 发起流；tDelta 累积译文并推进进度；final 后收起进度", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});                       // 挂载期缓存拉取落定

    act(() => { result.current.translateOneBlock("b7"); });
    expect(streamTranslateMock).toHaveBeenCalledTimes(1);
    expect(calls[0].id).toBe("p_a");
    expect(calls[0].body).toEqual({ block_ids: ["b7"], lang: "zh" });
    expect(result.current.translating).toBeNull();  // 首帧到达前不计进度

    await act(async () => { calls[0].on.tDelta?.({ block_id: "b7", text: "译文七", format_ok: true, done: 1, total: 1 }); });
    expect(result.current.trans.b7).toEqual({ text: "译文七", format_ok: true });
    expect(result.current.translating).toEqual({ done: 1, total: 1 });

    await act(async () => { calls[0].on.final?.({}); calls[0].resolve(); });
    expect(result.current.translating).toBeNull();
  });

  it("三条翻译流共用一把锁：在途时单块重入与整页翻译都被忽略；error 帧报「翻译失败」并收起进度", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts()));
    act(() => { result.current.translateOneBlock("b1"); });
    await act(async () => { calls[0].on.tDelta?.({ block_id: "b1", text: "半", format_ok: true, done: 1, total: 2 }); });

    act(() => { result.current.translateOneBlock("b2"); });   // translating 非空 → 忽略
    act(() => { result.current.translatePage(); });           // 同一把锁
    expect(streamTranslateMock).toHaveBeenCalledTimes(1);

    await act(async () => { calls[0].on.error?.({ message: "上游限流" }); calls[0].resolve(); });
    expect(islandEmitMock).toHaveBeenCalledWith({ key: "trans", kind: "error", title: "翻译失败", detail: "上游限流" });
    expect(result.current.translating).toBeNull();
  });

  it("请求以 AbortError 拒绝 → 静默（卸载中断不打失败吐司）；其它异常 → 报「翻译请求失败」", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts()));
    act(() => { result.current.translateOneBlock("b1"); });
    await act(async () => { calls[0].reject(aborted()); });
    expect(islandEmitMock).not.toHaveBeenCalled();
    expect(result.current.translating).toBeNull();

    act(() => { result.current.translateOneBlock("b2"); });
    await act(async () => { calls[1].reject(new Error("network down")); });
    expect(islandEmitMock).toHaveBeenCalledWith({ key: "trans", kind: "error", title: "翻译请求失败", detail: "Error: network down" });
  });

  it("单块翻译：done 帧同样收起进度（与 final 幂等）", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});
    act(() => { result.current.translateOneBlock("b1"); });
    await act(async () => {
      calls[0].on.tDelta?.({ block_id: "b1", text: "v", format_ok: true, done: 1, total: 1 });
    });
    expect(result.current.translating).toEqual({ done: 1, total: 1 });
    await act(async () => { calls[0].on.done?.(); });
    expect(result.current.translating).toBeNull();
    await act(async () => { calls[0].resolve(); });
  });
});

describe("useReaderTranslate 整页翻译（translatePage）", () => {
  it("同步置进度 {0,0} 与不定态吐司；页码转 0 基；tDelta 推进比例；done 报「第 N 页翻译完成」", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts({ page: 3 })));

    act(() => { result.current.translatePage(); });
    expect(result.current.translating).toEqual({ done: 0, total: 0 });
    expect(calls[0].id).toBe("p_a");
    expect(calls[0].body).toEqual({ page: 2, lang: "zh" });   // 人读第 3 页 → 0 基 2
    expect(islandEmitMock).toHaveBeenLastCalledWith({ key: "trans-page", kind: "progress", title: "翻译第 3 页中", indeterminate: true });

    await act(async () => { calls[0].on.tDelta?.({ block_id: "b1", text: "一", format_ok: true, done: 1, total: 4 }); });
    expect(result.current.translating).toEqual({ done: 1, total: 4 });
    expect(islandEmitMock).toHaveBeenLastCalledWith({ key: "trans-page", kind: "progress", title: "翻译第 3 页中",
      detail: "1/4 块", progress: 0.25, indeterminate: false });

    await act(async () => { calls[0].on.done?.(); calls[0].resolve(); });
    expect(result.current.translating).toBeNull();
    expect(islandEmitMock).toHaveBeenLastCalledWith({ key: "trans-page", kind: "success", title: "第 3 页翻译完成" });
  });

  it("停止：中断在途流的 signal；以 AbortError 收尾时提示「已停止」（续译靠缓存）而非失败，随后守卫释放", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts({ page: 2 })));
    act(() => { result.current.translatePage(); });
    const signal = calls[0].signal!;
    expect(signal.aborted).toBe(false);

    act(() => { result.current.stopTranslateAll(); });
    expect(signal.aborted).toBe(true);
    await act(async () => { calls[0].reject(aborted()); });
    expect(islandEmitMock).toHaveBeenLastCalledWith({ key: "trans-page", kind: "info", title: "第 2 页翻译已停止",
      detail: "已完成块已落缓存,重试即续译" });
    expect(result.current.translating).toBeNull();

    act(() => { result.current.translatePage(); });           // 进度态已收起 → 可再次发起
    expect(streamTranslateMock).toHaveBeenCalledTimes(2);
    await act(async () => { calls[1].resolve(); });
  });

  it("整页翻译：tDelta total=0 进度不定态；非 Abort 异常同样报「翻译请求失败」并收进度", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts({ page: 4 })));
    act(() => { result.current.translatePage(); });
    await act(async () => {
      calls[0].on.tDelta?.({ block_id: "b1", text: "x", format_ok: true, done: 0, total: 0 });
    });
    expect(result.current.translating).toEqual({ done: 0, total: 0 });
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "trans-page", kind: "progress", title: "翻译第 4 页中",
      detail: "0/0 块", progress: undefined, indeterminate: true,
    });

    await act(async () => { calls[0].reject(new Error("page down")); });
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "trans-page", kind: "error", title: "翻译请求失败", detail: "Error: page down",
    });
    expect(result.current.translating).toBeNull();
    act(() => { result.current.translatePage(); });           // 进度态已收起 → 可再次发起
    expect(streamTranslateMock).toHaveBeenCalledTimes(2);
    await act(async () => { calls[1].resolve(); });
  });

  it("整页翻译：error 帧报「翻译失败」并收进度；final 帧只收 translating", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts({ page: 2 })));
    act(() => { result.current.translatePage(); });
    await act(async () => { calls[0].on.error?.({ message: "页失败" }); });
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "trans-page", kind: "error", title: "翻译失败", detail: "页失败",
    });
    expect(result.current.translating).toBeNull();
    await act(async () => { calls[0].resolve(); });

    act(() => { result.current.translatePage(); });
    await act(async () => { calls[1].on.final?.({}); });
    expect(result.current.translating).toBeNull();
    expect(result.current.translatingAll).toBe(false);
    await act(async () => { calls[1].resolve(); });
  });
});

describe("useReaderTranslate 整篇翻译（translateAll）", () => {
  it("确认框被拒 → 不发请求；同意 → include_extras + 进度吐司，done 报「整篇翻译完成」并收 translatingAll", async () => {
    const askConfirm = vi.fn(async (_o: Parameters<TranslateOpts["askConfirm"]>[0]) => false);
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts({ blockCount: 40, askConfirm })));

    await act(async () => { await result.current.translateAll(); });
    expect(streamTranslateMock).not.toHaveBeenCalled();
    expect(result.current.translatingAll).toBe(false);
    expect(askConfirm).toHaveBeenCalledTimes(1);
    expect(askConfirm.mock.calls[0]?.[0]).toMatchObject({ title: "整篇翻译", confirmLabel: "开始" });
    expect(askConfirm.mock.calls[0]?.[0].desc).toContain("整篇翻译约 40 个块");

    askConfirm.mockResolvedValueOnce(true);
    await act(async () => { await result.current.translateAll(); });
    expect(result.current.translatingAll).toBe(true);
    expect(calls[0].body).toEqual({ include_extras: true, lang: "zh" });
    expect(islandEmitMock).toHaveBeenLastCalledWith({ key: "trans-all", kind: "progress", title: "整篇翻译进行中",
      detail: "已完成块落缓存,可中断续译", progress: 0 });

    await act(async () => { calls[0].on.tDelta?.({ block_id: "b1", text: "一", format_ok: true, done: 1, total: 40 }); });
    expect(result.current.translating).toEqual({ done: 1, total: 40 });
    await act(async () => { calls[0].on.done?.(); calls[0].resolve(); });
    expect(result.current.translatingAll).toBe(false);
    expect(result.current.translating).toBeNull();
    expect(islandEmitMock).toHaveBeenLastCalledWith({ key: "trans-all", kind: "success", title: "整篇翻译完成",
      detail: "公式块不译,占位符已校验" });
  });

  it("中途停止 → 中断 signal，以 AbortError 收尾时提示「整篇翻译已停止」并释放守卫；error 帧同样收起", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts({ blockCount: 12, askConfirm: async () => true })));
    await act(async () => { await result.current.translateAll(); });

    act(() => { result.current.stopTranslateAll(); });
    expect(calls[0].signal?.aborted).toBe(true);
    await act(async () => { calls[0].reject(aborted()); });
    expect(islandEmitMock).toHaveBeenLastCalledWith({ key: "trans-all", kind: "info", title: "整篇翻译已停止",
      detail: "已完成块已落缓存,重试即续译" });
    expect(result.current.translatingAll).toBe(false);

    await act(async () => { await result.current.translateAll(); });   // 守卫已释放
    expect(streamTranslateMock).toHaveBeenCalledTimes(2);
    await act(async () => { calls[1].on.error?.({ message: "配额耗尽" }); calls[1].resolve(); });
    expect(islandEmitMock).toHaveBeenCalledWith({ key: "trans-all", kind: "error", title: "翻译失败", detail: "配额耗尽" });
    expect(result.current.translatingAll).toBe(false);
  });

  it("整篇翻译：translating / translatingAll 重入守卫；final 帧收起 translating；非 Abort 异常报「翻译请求失败」", async () => {
    const askConfirm = vi.fn(async () => true);
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts({ blockCount: 5, askConfirm })));
    await act(async () => {});

    // 单块流进行中（translating 非空）→ translateAll 被守卫拦下，连确认框都不弹
    act(() => { result.current.translateOneBlock("b1"); });
    await act(async () => {
      calls[0].on.tDelta?.({ block_id: "b1", text: "一", format_ok: true, done: 1, total: 1 });
    });
    expect(result.current.translating).not.toBeNull();
    await act(async () => { await result.current.translateAll(); });
    expect(askConfirm).not.toHaveBeenCalled();
    expect(streamTranslateMock).toHaveBeenCalledTimes(1);
    await act(async () => { calls[0].on.final?.({}); calls[0].resolve(); });

    // 整篇翻译在跑（translatingAll=true）→ 再次调用被忽略
    await act(async () => { await result.current.translateAll(); });
    expect(streamTranslateMock).toHaveBeenCalledTimes(2);
    expect(result.current.translatingAll).toBe(true);
    await act(async () => { await result.current.translateAll(); });
    expect(streamTranslateMock).toHaveBeenCalledTimes(2);
    expect(askConfirm).toHaveBeenCalledTimes(1);

    // final 帧只收 translating，translatingAll 等 done / finally 复位
    await act(async () => { calls[1].on.final?.({}); });
    expect(result.current.translating).toBeNull();
    expect(result.current.translatingAll).toBe(true);
    await act(async () => { calls[1].resolve(); });
    expect(result.current.translatingAll).toBe(false);

    // 非 Abort 异常（普通 Error）→ 报「翻译请求失败」并收 translatingAll
    await act(async () => { await result.current.translateAll(); });
    expect(streamTranslateMock).toHaveBeenCalledTimes(3);
    await act(async () => { calls[2].reject(new Error("all down")); });
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "trans-all", kind: "error", title: "翻译请求失败", detail: "Error: all down",
    });
    expect(result.current.translatingAll).toBe(false);
    expect(result.current.translating).toBeNull();
  });
});

describe("useReaderTranslate 悬停翻译（模块三 F / P1）", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  const enter = (result: { current: ReturnType<typeof useReaderTranslate> }, bid: string) =>
    result.current.onBlockEnter({ clientX: 120, clientY: 40 } as ReactMouseEvent, bid);

  it("悬停满 500ms 才出浮窗（坐标=进入点）；500ms 内移开则不出", async () => {
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});                       // 挂载期缓存拉取落定

    act(() => { enter(result, "b1"); });
    act(() => { vi.advanceTimersByTime(499); });
    expect(result.current.hoverTrans).toBeNull();
    act(() => { vi.advanceTimersByTime(1); });
    expect(result.current.hoverTrans).toEqual({ x: 120, y: 40, bid: "b1" });

    act(() => { result.current.onBlockLeave(); });
    act(() => { enter(result, "b2"); });
    act(() => { result.current.onBlockLeave(); });   // 未满 500ms 移开：计时器被清
    act(() => { vi.advanceTimersByTime(1000); });
    expect(result.current.hoverTrans).toEqual({ x: 120, y: 40, bid: "b1" });   // 仍是上一次的
  });

  it("悬停即译开关：默认关，悬停未译块也只出浮窗不翻译；开启后落 localStorage 并自动发起单块翻译", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});
    expect(result.current.autoHover).toBe(false);

    act(() => { enter(result, "b2"); });                         // b2 无缓存译文（区别于此处的只有开关）
    act(() => { vi.advanceTimersByTime(600); });
    expect(result.current.hoverTrans?.bid).toBe("b2");
    expect(streamTranslateMock).not.toHaveBeenCalled();          // 开关关：只出浮窗，不翻译

    act(() => { result.current.toggleAutoHover(); });
    expect(result.current.autoHover).toBe(true);
    expect(localStorage.getItem("hover_auto_translate")).toBe("1");

    act(() => { result.current.onBlockLeave(); });
    act(() => { enter(result, "b3"); });                         // 同样无缓存译文，开关已开
    act(() => { vi.advanceTimersByTime(600); });
    expect(streamTranslateMock).toHaveBeenCalledTimes(1);
    expect(calls[0].body).toEqual({ block_ids: ["b3"], lang: "zh" });
    await act(async () => { calls[0].resolve(); });

    act(() => { result.current.toggleAutoHover(); });
    expect(result.current.autoHover).toBe(false);
    expect(localStorage.getItem("hover_auto_translate")).toBe("0");
  });

  it("已有缓存译文的块：即使开了悬停即译也不重复翻译", async () => {
    const calls = captureStream();
    localStorage.setItem("hover_auto_translate", "1");           // 挂载即从存档读开关
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});
    expect(result.current.autoHover).toBe(true);

    act(() => { enter(result, "b1"); });                         // b1 有缓存译文（见 beforeEach）
    act(() => { vi.advanceTimersByTime(600); });
    expect(result.current.hoverTrans?.bid).toBe("b1");
    expect(streamTranslateMock).not.toHaveBeenCalled();
    expect(calls).toHaveLength(0);
  });

  it("卸载：中断在途翻译并清掉悬停计时器（离开阅读器后不在后台跑完）", async () => {
    const calls = captureStream();
    const { result, unmount } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});
    act(() => { result.current.translatePage(); });
    act(() => { enter(result, "b9"); });
    expect(vi.getTimerCount()).toBe(1);

    unmount();
    expect(calls[0].signal?.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
    await act(async () => { calls[0].reject(aborted()); });      // 卸载后的中断收尾：静默
  });

  it("悬停即译开启但已有翻译流在跑（translating 非空）：只出浮窗，不自动发起单块翻译", async () => {
    const calls = captureStream();
    localStorage.setItem("hover_auto_translate", "1");
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});
    expect(result.current.autoHover).toBe(true);

    act(() => { result.current.translatePage(); });   // translating={0,0} 非空
    act(() => { enter(result, "b9"); });              // b9 无缓存译文，但已有流在跑
    act(() => { vi.advanceTimersByTime(600); });
    expect(result.current.hoverTrans?.bid).toBe("b9");
    expect(streamTranslateMock).toHaveBeenCalledTimes(1);   // 只有 translatePage 那条
    expect(calls[0].body).toEqual({ page: 0, lang: "zh" });
    await act(async () => { calls[0].resolve(); });
  });
});

describe("useReaderTranslate 缓存失败 / 空闲清理 / 异常边界", () => {
  it("缓存拉取失败静默：不写译文、不弹岛、不抛", async () => {
    fetchTranslationMock.mockRejectedValueOnce(new Error("cache 500"));
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(result.current.trans).toEqual({});
    expect(islandEmitMock).not.toHaveBeenCalled();
  });

  it("单块翻译：DOMException 非 AbortError 走失败吐司（不是静默中断）", async () => {
    const calls = captureStream();
    const { result } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});
    act(() => { result.current.translateOneBlock("b1"); });
    await act(async () => { calls[0].reject(new DOMException("timeout", "TimeoutError")); });
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "trans", kind: "error", title: "翻译请求失败", detail: expect.stringContaining("timeout"),
    });
    expect(result.current.translating).toBeNull();
  });

  it("空闲时 onBlockLeave / stopTranslateAll 安全（可选链分支），空闲卸载不抛", async () => {
    const { result, unmount } = renderHook(() => useReaderTranslate(opts()));
    await act(async () => {});
    expect(() => act(() => { result.current.onBlockLeave(); })).not.toThrow();    // hoverTimer=null
    expect(() => act(() => { result.current.stopTranslateAll(); })).not.toThrow(); // abortRef=null
    expect(() => unmount()).not.toThrow();   // abortRef / hoverTimer 都为空的卸载清理
    expect(islandEmitMock).not.toHaveBeenCalled();
  });
});
