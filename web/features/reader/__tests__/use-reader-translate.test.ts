/**
 * useReaderTranslate 单测（质量审计补测：R12 抽出的阅读器翻译域此前无 hook 级测试）。
 * 钉住迁出前的契约：译文缓存按 (论文 id, 方向) 拉取——挂载、换论文、换方向各重拉一次，
 * 且重拉前先清空旧译文。审计发现 R12 迁出时该 effect 丢了 id 依赖（应用内因阅读器
 * 换篇必重挂而未暴露），此处回归。
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchTranslationMock = vi.fn();
const streamTranslateMock = vi.fn();

vi.mock("@/lib/api", () => ({
  fetchTranslation: (...a: unknown[]) => fetchTranslationMock(...a),
  streamTranslate: (...a: unknown[]) => streamTranslateMock(...a),
}));
// island.tsx 是 tsx 依赖（见 vitest.config 注释）——hook 测试只关心状态机，打桩掉
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: vi.fn(), dismiss: vi.fn() }),
}));

import type { TranslationEntry } from "@/lib/api";
import { useReaderTranslate, type TranslateOpts } from "../useReaderTranslate";

const opts = (over: Partial<TranslateOpts> = {}): TranslateOpts => ({
  id: "p_a", page: 1, blockCount: 12, askConfirm: async () => true, ...over,
});

const entry = (text: string): TranslationEntry => ({ text, format_ok: true });

describe("useReaderTranslate 译文缓存拉取", () => {
  beforeEach(() => {
    fetchTranslationMock.mockReset();
    streamTranslateMock.mockReset();
    fetchTranslationMock.mockResolvedValue({ b1: entry("译文一") });
  });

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
