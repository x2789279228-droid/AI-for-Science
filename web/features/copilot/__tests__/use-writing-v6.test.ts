/**
 * useWritingV6 单测（O1）：提纲生成 → 确认起草 → 每节状态/覆盖 → 续跑 → 导出 MD。
 * 网络层全部 mock：planWriting / streamWritingDraft 由脚本化回调驱动；定时器 fake。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { WritingDraftOut, WritingPlanOut } from "@/lib/api";

const planWritingMock = vi.fn();
const streamWritingDraftMock = vi.fn();
const createObjectURLMock = vi.fn();
const revokeObjectURLMock = vi.fn();

vi.mock("@/lib/api", () => ({
  planWriting: (...a: unknown[]) => planWritingMock(...a),
  streamWritingDraft: (...a: unknown[]) => streamWritingDraftMock(...a),
}));

import { coverageLine, sectionBadge, useWritingV6 } from "../useWritingV6";

const planOut = (): WritingPlanOut => ({
  draft_id: "wd_1", status: "planned", idea: "想法",
  sections: [
    { title: "Abstract", questions: ["q1", "q2"], evidence: [{}, {}, {}], evidence_count: 3 },
    { title: "Method", questions: ["q3"], evidence: [{}], evidence_count: 1 },
  ],
  perspectives: ["视角 A"], guardrails: [],
});

const draftOut = (over: Partial<WritingDraftOut> = {}): WritingDraftOut => ({
  outline: {}, content_md: "# 标题\n\n正文 <x>",
  references: { used: [{ ref_id: 1, title: "T", authors: "A", year: 2024, venue: "V", arxiv_id: "", doi: "" }],
                unused_count: 0, whitelist_size: 1 },
  guardrails: [],
  sections: [
    { title: "Abstract", content: "摘要 [E1]。", cited_refs: [1], evidence_count: 3, status: "done",
      coverage: { claims_n: 4, supported_n: 3, unsupported_n: 1, needs_check_n: 0 } },
    { title: "Method", content: "待补：证据不足", cited_refs: [], evidence_count: 1, status: "no_evidence" },
    { title: "References", content: "[R1] T", cited_refs: [1], deterministic: true },
  ],
  ...over,
});

interface DraftHandlers {
  status?: (d: { stage: string; note: string }) => void;
  final?: (d: WritingDraftOut) => void;
  error?: (d: { message: string }) => void;
}

beforeEach(() => {
  vi.useFakeTimers();
  planWritingMock.mockReset();
  streamWritingDraftMock.mockReset();
  createObjectURLMock.mockReset();
  revokeObjectURLMock.mockReset();
  createObjectURLMock.mockReturnValue("blob:mock");
  (URL as unknown as Record<string, unknown>).createObjectURL = createObjectURLMock;
  (URL as unknown as Record<string, unknown>).revokeObjectURL = revokeObjectURLMock;
  vi.spyOn(HTMLElement.prototype, "click").mockImplementation(() => {});
});

afterEach(() => {
  delete (URL as unknown as Record<string, unknown>).createObjectURL;
  delete (URL as unknown as Record<string, unknown>).revokeObjectURL;
  vi.restoreAllMocks();
  vi.useRealTimers();
});

async function mount() {
  const h = renderHook(() => useWritingV6());
  await act(async () => {});
  return h;
}

describe("useWritingV6 流程", () => {
  it("planWriting：守卫（空 idea / 未选论文）不发起；成功后落 plan 并报节数", async () => {
    const { result } = await mount();
    await act(async () => { await result.current.planWriting(); });
    expect(planWritingMock).not.toHaveBeenCalled();

    act(() => { result.current.setIdea("   "); result.current.setPicked(["p1"]); });
    await act(async () => { await result.current.planWriting(); });
    expect(planWritingMock).not.toHaveBeenCalled();

    act(() => { result.current.setIdea("想法"); });
    planWritingMock.mockResolvedValue(planOut());
    await act(async () => { await result.current.planWriting(); });
    expect(planWritingMock).toHaveBeenCalledWith("想法", ["p1"]);
    expect(result.current.plan?.draft_id).toBe("wd_1");
    expect(result.current.note).toContain("提纲已生成（2 节）");
    expect(result.current.busy).toBe(false);
  });

  it("确认提纲并起草：status 帧更新 note，final 落 draft（含每节覆盖）", async () => {
    planWritingMock.mockResolvedValue(planOut());
    let on!: DraftHandlers;
    streamWritingDraftMock.mockImplementation((_id: string, _opts: unknown, h: DraftHandlers) => {
      on = h;
      return new Promise<void>(() => {});
    });
    const { result } = await mount();
    act(() => { result.current.setIdea("想法"); result.current.setPicked(["p1"]); });
    await act(async () => { await result.current.planWriting(); });
    act(() => { void result.current.confirmAndDraft(); });
    expect(streamWritingDraftMock).toHaveBeenCalledWith("wd_1", { resume: false }, expect.anything());
    act(() => { on.status?.({ stage: "section", note: "起草：Abstract" }); });
    expect(result.current.note).toBe("起草：Abstract");
    act(() => { on.final?.(draftOut()); });
    expect(result.current.draft?.sections).toHaveLength(3);
    expect(coverageLine(result.current.draft!.sections[0])).toBe("支持 3 / 未支持 1（共 4 条论断）");
    expect(result.current.note).toBe("完成：2 节 · 守卫 0 条");
  });

  it("续跑：resume=true 传给 backend；error 帧报出错并复位 busy", async () => {
    planWritingMock.mockResolvedValue(planOut());
    let on!: DraftHandlers;
    streamWritingDraftMock.mockImplementation((_id: string, _opts: unknown, h: DraftHandlers) => {
      on = h;
      return new Promise<void>(() => {});
    });
    const { result } = await mount();
    act(() => { result.current.setIdea("想法"); result.current.setPicked(["p1"]); });
    await act(async () => { await result.current.planWriting(); });
    act(() => { void result.current.resumeDraft(); });
    expect(streamWritingDraftMock).toHaveBeenCalledWith("wd_1", { resume: true }, expect.anything());
    act(() => { on.error?.({ message: "同学节失败" }); });
    expect(result.current.note).toBe("出错：同学节失败");
    expect(result.current.busy).toBe(false);
  });

  it("导出：无 draft 不导出；md 直出 content_md；html 转义 < 并延迟回收", async () => {
    const { result } = await mount();
    act(() => { result.current.exportMd("md"); });
    expect(createObjectURLMock).not.toHaveBeenCalled();

    planWritingMock.mockResolvedValue(planOut());
    streamWritingDraftMock.mockImplementation((_id: string, _opts: unknown, h: DraftHandlers) => {
      h.final?.(draftOut());
      return Promise.resolve();
    });
    act(() => { result.current.setIdea("想法"); result.current.setPicked(["p1"]); });
    await act(async () => { await result.current.planWriting(); });
    await act(async () => { await result.current.confirmAndDraft(); });
    act(() => { result.current.exportMd("md"); });
    const blobMd = createObjectURLMock.mock.calls[0][0] as Blob;
    expect(await blobMd.text()).toBe("# 标题\n\n正文 <x>");
    act(() => { result.current.exportMd("html"); });
    const blobHtml = createObjectURLMock.mock.calls[1][0] as Blob;
    expect(await blobHtml.text()).toContain("&lt;x>");
    vi.advanceTimersByTime(10_000);
    expect(revokeObjectURLMock).toHaveBeenCalledTimes(2);
  });
});

describe("sectionBadge / coverageLine 纯函数", () => {
  it("按 section.status 给出徽标与色调；无 coverage 返回 null", () => {
    expect(sectionBadge({ title: "Abstract", content: "x", cited_refs: [], status: "done" }).label).toBe("已校验");
    expect(sectionBadge({ title: "Method", content: "x", cited_refs: [], status: "no_evidence" }))
      .toMatchObject({ label: "证据不足", tone: "warn" });
    expect(sectionBadge({ title: "Method", content: "x", cited_refs: [], status: "llm_off" }))
      .toMatchObject({ label: "LLM 不可用", tone: "muted" });
    expect(coverageLine({ title: "X", content: "", cited_refs: [] })).toBeNull();
    expect(coverageLine({
      title: "X", content: "", cited_refs: [],
      coverage: { claims_n: 2, supported_n: 1, unsupported_n: 0, needs_check_n: 1 },
    })).toBe("支持 1 / 未支持 0 / 待核对 1（共 2 条论断）");
  });
});
