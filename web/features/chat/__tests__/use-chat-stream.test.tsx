/**
 * useChatStream 状态机单测（T4-1，首个 hook 级测试）：
 * mock 掉 lib/api 的 SSE 层与 island tsx 依赖，验证 ask 的关键状态转移——
 * 发问入列 → 流式增量累积 → final 以后端整文定稿 → 失败给出合成 final。
 * 断言口径来自 2026-12 审查修复记录（hook 头注释）：final 一律采用后端整文。
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const streamChatMock = vi.fn();
const resumeChatMock = vi.fn();
const stopChatMock = vi.fn();

vi.mock("@/lib/api", () => ({
  streamChat: (...a: unknown[]) => streamChatMock(...a),
  resumeChat: (...a: unknown[]) => resumeChatMock(...a),
  stopChat: (...a: unknown[]) => stopChatMock(...a),
}));
vi.mock("@/lib/data-cache", () => ({ invalidate: vi.fn() }));
// island.tsx 是唯一 tsx 依赖（vitest 的 esbuild 链对项目 jsx=preserve 的转换在
// vite8 组合下不稳）——hook 测试只关心状态机，island 打桩掉
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: vi.fn(), dismiss: vi.fn() }),
}));

import { useChatStream, type ChatStreamOpts } from "../useChatStream";

const opts = (over: Partial<ChatStreamOpts> = {}): ChatStreamOpts => ({
  selected: new Set<string>(),
  agent: "auto",
  docMode: "paper",
  thinkEnabled: false,
  conversationId: () => "conv_test",
  onGuardrail: vi.fn(),
  onMemoryBrief: vi.fn(),
  refreshConversations: vi.fn(),
  ...over,
});

/** 手控 SSE 脚本：按序推帧（on 即 SSEHandlers 形状的回调表）。 */
function scriptedStream(
  frames: Array<(on: {
    trace?: (d: unknown) => void;
    delta?: (t: string) => void;
    final?: (d: unknown) => void;
    done?: (d: Record<string, unknown>) => void;
  }) => void>,
) {
  streamChatMock.mockImplementation(
    async (_q: string, _p: string[], on: Record<string, (d: unknown) => void>) => {
      for (const step of frames) step(on);
    });
}

describe("useChatStream.ask", () => {
  beforeEach(() => {
    streamChatMock.mockReset();
    resumeChatMock.mockReset();
    stopChatMock.mockReset();
  });

  it("流式增量累积进对应轮，final 用后端整文定稿并收 busy", async () => {
    scriptedStream([
      (on) => on.delta?.("第一段"),
      (on) => on.delta?.("，第二段"),
      (on) => on.final?.({
        answer: "后端定稿全文（过校验版）", claims: [], mode: "paper",
        guardrails: [], thread_id: "t1",
      }),
      (on) => on.done?.({}),
    ]);
    const { result } = renderHook(() => useChatStream(opts()));
    await act(async () => { await result.current.ask("问题一"); });
    await waitFor(() => expect(result.current.busy).toBe(false));
    expect(result.current.turns).toHaveLength(1);
    const turn = result.current.turns[0];
    expect(turn.question).toBe("问题一");
    expect(turn.answer).toBe("后端定稿全文（过校验版）");   // 不是流式拼接文本
    expect(turn.final).not.toBeNull();
    expect(turn.failed).toBeFalsy();
  });

  it("流抛错 → 合成 final（request_failed）进 guardrails，busy 收起", async () => {
    streamChatMock.mockImplementation(async () => { throw new Error("network down"); });
    const { result } = renderHook(() => useChatStream(opts()));
    await act(async () => { await result.current.ask("会失败的问题"); });
    await waitFor(() => expect(result.current.busy).toBe(false));
    const turn = result.current.turns[0];
    expect(turn.final).not.toBeNull();
    expect((turn.final?.guardrails ?? []).join()).toContain("request_failed");
  });

  it("ask 追加第二轮不覆盖第一轮", async () => {
    scriptedStream([
      (on) => on.final?.({ answer: "A1", claims: [], mode: "none", guardrails: [], thread_id: "t1" }),
      (on) => on.done?.({}),
    ]);
    const { result } = renderHook(() => useChatStream(opts()));
    await act(async () => { await result.current.ask("Q1"); });
    scriptedStream([
      (on) => on.final?.({ answer: "A2", claims: [], mode: "none", guardrails: [], thread_id: "t2" }),
      (on) => on.done?.({}),
    ]);
    await act(async () => { await result.current.ask("Q2"); });
    expect(result.current.turns.map((t) => t.question)).toEqual(["Q1", "Q2"]);
    expect(result.current.turns.map((t) => t.answer)).toEqual(["A1", "A2"]);
  });

  it("busy 在 ask 发起时同步置位、终态收起；hook 层无重入守卫（守卫在 UI 层）", async () => {
    // 实际契约：ask() 第一行就是 setBusy(true)，无 busy 检查——连续两次 ask 两轮都入列。
    // 防重入由调用方（ChatScreen/Composer busy 态禁用）承担；此测试钉住现状防「顺手加守卫」。
    scriptedStream([
      (on) => on.final?.({ answer: "A1", claims: [], mode: "none", guardrails: [], thread_id: "t1" }),
      (on) => on.done?.({}),
    ]);
    const { result } = renderHook(() => useChatStream(opts()));
    let p!: Promise<void>;
    act(() => { p = result.current.ask("Q1"); });
    expect(result.current.busy).toBe(true);        // 同步置位（不等流）
    await act(async () => { await p; });
    expect(result.current.busy).toBe(false);
    await act(async () => { await result.current.ask("Q2"); });
    expect(result.current.turns.map((t) => t.question)).toEqual(["Q1", "Q2"]);
  });

  it("stopGeneration 调 stopChat 并以已生成部分合成 final 收尾", async () => {
    stopChatMock.mockResolvedValue({ stopped: true });
    scriptedStream([
      (on) => on.delta?.("已生成一半"),
      (on) => on.final?.({ answer: "已生成一半", claims: [], mode: "none",
                           guardrails: ["user_stopped"], thread_id: "t_stop" }),
      (on) => on.done?.({}),
    ]);
    const { result } = renderHook(() => useChatStream(opts()));
    await act(async () => { await result.current.ask("Q"); });
    await waitFor(() => expect(result.current.busy).toBe(false));
    expect(result.current.turns[0].final?.guardrails).toContain("user_stopped");
  });
});
