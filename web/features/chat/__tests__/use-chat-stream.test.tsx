/**
 * useChatStream 状态机单测（T4-1 扩展）：mock 掉 lib/api 的 SSE 层、data-cache 与
 * island tsx 依赖；请求/时钟（performance.now）/rAF 全部打桩，走全流式状态机——
 * ask：事件映射（guardrail/meta/memoryBrief/cacheHit/trace/时间线/retrieval）、
 *      reasoning 合帧 ~50ms、正文平滑 rAF 自适应出队、final 定稿与 toast 三分支、
 *      pending_regen 重置、EOF 无 final → stream_interrupted 合成 final、
 *      catch → request_failed、replaceIndex 重生成、opts 最新闭包（切线程）、卸载中断清理；
 * resumeTurn：前置守卫、按索引原轮更新、EOF/抛错/卸载中断；
 * stopGeneration：优先当前在跑线程（续跑中间轮）、回落末轮 threadId、失败弹岛。
 * 断言口径来自 hook 头注释（2026-12 审查修复记录）：final 一律采用后端整文。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { FinalEvent } from "@/lib/api";

const streamChatMock = vi.fn();
const resumeChatMock = vi.fn();
const stopChatMock = vi.fn();
const invalidateMock = vi.fn();
const islandEmitMock = vi.fn();

vi.mock("@/lib/api", () => ({
  streamChat: (...a: unknown[]) => streamChatMock(...a),
  resumeChat: (...a: unknown[]) => resumeChatMock(...a),
  stopChat: (...a: unknown[]) => stopChatMock(...a),
}));
vi.mock("@/lib/data-cache", () => ({ invalidate: (...a: unknown[]) => invalidateMock(...a) }));
// island.tsx 是唯一 tsx 依赖（vitest 的 esbuild 链对项目 jsx=preserve 的转换在
// vite8 组合下不稳）——hook 测试只关心状态机，island 打桩掉
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: islandEmitMock, dismiss: vi.fn() }),
}));

import { useChatStream, type ChatStreamOpts } from "../useChatStream";
import type { Turn } from "../stream-acc";

const opts = (over: Partial<ChatStreamOpts> = {}): ChatStreamOpts => ({
  selected: new Set<string>(),
  agent: "auto",
  docMode: "paper",
  thinkEffort: "off",
  conversationId: () => "conv_test",
  onGuardrail: vi.fn(),
  onMemoryBrief: vi.fn(),
  refreshConversations: vi.fn(),
  ...over,
});

const finalOf = (over: Partial<FinalEvent> = {}): FinalEvent => ({
  answer: "定稿", claims: [], mode: "none", guardrails: [], ...over,
});

/** 手控 SSE 脚本：按序推帧（on 即 SSEHandlers 形状的回调表）。 */
function scriptedStream(
  frames: Array<(on: Record<string, (d: unknown) => void>) => void>,
) {
  streamChatMock.mockImplementation(
    async (_q: string, _p: string[], on: Record<string, (d: unknown) => void>) => {
      for (const step of frames) step(on);
    });
}

type StreamHandlers = Record<string, (d: unknown) => void>;
interface Script {
  on: StreamHandlers;
  args: unknown[];
  resolve: () => void;
  reject: (e: unknown) => void;
}

function newScript(): Script {
  return { on: {}, args: [], resolve: () => {}, reject: () => {} };
}

/** 挂一个手控 streamChat：ask 发起后由测试逐帧 emit，再 resolve/reject 结束流。 */
function armStream(script: Script, o: { rejectOnAbort?: boolean } = {}): void {
  streamChatMock.mockImplementationOnce((...args: unknown[]) => {
    script.args = args;
    script.on = args[2] as StreamHandlers;
    return new Promise<void>((resolve, reject) => {
      script.resolve = resolve;
      script.reject = reject;
      if (o.rejectOnAbort) {
        const signal = args[7] as AbortSignal;
        signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      }
    });
  });
}

/** 挂一个手控 resumeChat。 */
function armResume(script: Script, o: { rejectOnAbort?: boolean } = {}): void {
  resumeChatMock.mockImplementationOnce((...args: unknown[]) => {
    script.args = args;
    script.on = args[1] as StreamHandlers;
    return new Promise<void>((resolve, reject) => {
      script.resolve = resolve;
      script.reject = reject;
      if (o.rejectOnAbort) {
        const signal = args[2] as AbortSignal;
        signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      }
    });
  });
}

function emit(script: Script, event: string, data?: unknown): void {
  act(() => { script.on[event]?.(data); });
}

function start(
  result: { current: ReturnType<typeof useChatStream> },
  q = "Q",
): Promise<void> {
  let p!: Promise<void>;
  act(() => { p = result.current.ask(q); });
  return p;
}

async function finish(p: Promise<void>, script: Script): Promise<void> {
  await act(async () => { script.resolve(); await p; });
}

/** 一次性把 ask 跑完（最终稿走 scriptedStream 同步推帧）。 */
async function askOnce(
  result: { current: ReturnType<typeof useChatStream> },
  q: string, answer: string, threadId?: string,
): Promise<void> {
  scriptedStream([(on) => on.final?.(finalOf({ answer, thread_id: threadId }) as unknown as Record<string, unknown>)]);
  await act(async () => { await result.current.ask(q); });
}

// ---- rAF / 时钟桩：手动逐帧驱动平滑渲染 ----
type Frame = { id: number; cb: FrameRequestCallback };
let rafFrames: Frame[] = [];
let rafSeq = 0;
let nowMs = 1000;

function installRaf(): void {
  rafFrames = [];
  rafSeq = 0;
  vi.stubGlobal("requestAnimationFrame", vi.fn((cb: FrameRequestCallback) => {
    const id = ++rafSeq;
    rafFrames.push({ id, cb });
    return id;
  }));
  vi.stubGlobal("cancelAnimationFrame", vi.fn((id: number) => {
    rafFrames = rafFrames.filter((f) => f.id !== id);
  }));
}

function runFrame(): void {
  act(() => {
    const frames = rafFrames;
    rafFrames = [];
    for (const f of frames) f.cb(nowMs);
  });
}

/** 逐帧（每帧推进 500ms，dt 钳到上界 500）把平滑队列排空，最多 50 帧。 */
function drainSmooth(pending: () => number): void {
  for (let i = 0; i < 50 && pending() > 0; i++) {
    nowMs += 500;
    runFrame();
  }
}

function advance(ms: number): void {
  act(() => { vi.advanceTimersByTime(ms); });
}

let convRefreshCount = 0;
const onConvRefresh = () => { convRefreshCount += 1; };

describe("useChatStream.ask", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    installRaf();
    nowMs = 1000;
    vi.spyOn(performance, "now").mockImplementation(() => nowMs);
    streamChatMock.mockReset();
    resumeChatMock.mockReset();
    stopChatMock.mockReset();
    stopChatMock.mockResolvedValue(undefined);
    invalidateMock.mockReset();
    islandEmitMock.mockReset();
    convRefreshCount = 0;
    window.addEventListener("meridian:conv-refresh", onConvRefresh);
  });

  afterEach(() => {
    window.removeEventListener("meridian:conv-refresh", onConvRefresh);
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("流式增量累积进对应轮，final 用后端整文定稿并收 busy（含岛提示 + 会话刷新）", async () => {
    const refresh = vi.fn();
    scriptedStream([
      (on) => on.delta?.("第一段"),
      (on) => on.delta?.("，第二段"),
      (on) => on.final?.(finalOf({
        answer: "后端定稿全文（过校验版）", mode: "generative", thread_id: "t1",
      }) as unknown as Record<string, unknown>),
      (on) => on.done?.({}),
    ]);
    const { result } = renderHook(() => useChatStream(opts({ refreshConversations: refresh })));
    await act(async () => { await result.current.ask("问题一"); });
    expect(result.current.busy).toBe(false);
    expect(result.current.turns).toHaveLength(1);
    const turn = result.current.turns[0];
    expect(turn.question).toBe("问题一");
    expect(turn.answer).toBe("后端定稿全文（过校验版）");   // 不是流式拼接文本
    expect(turn.final).not.toBeNull();
    expect(turn.failed).toBeFalsy();
    expect(turn.running).toBe(false);
    expect(turn.threadId).toBe("t1");
    // 成功提示 + 会话刷新链路（invalidate 10s 轮次缓存 + 侧栏事件）
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "qa", kind: "success", title: "问答完成 · 用时 0s", detail: "论断 0 条已逐条校验",
    });
    expect(invalidateMock).toHaveBeenCalledWith("api/conversations");
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(convRefreshCount).toBe(1);
  });

  it("streamChat 参数：selected 转数组、conversationId 取当前值、thinking 由 thinkEffort 派生、mode/agent/effort 透传并带 AbortSignal", async () => {
    const conversationId = vi.fn(() => "conv_42");
    scriptedStream([
      (on) => on.final?.(finalOf({ answer: "A1", thread_id: "t1" }) as unknown as Record<string, unknown>),
    ]);
    const o = opts({
      selected: new Set(["p1", "p2"]), agent: "reader", docMode: "general",
      thinkEffort: "deep", conversationId,
    });
    const { result } = renderHook(() => useChatStream(o));
    await act(async () => { await result.current.ask("问题"); });
    const args = streamChatMock.mock.calls[0];
    expect(args[0]).toBe("问题");
    expect(args[1]).toEqual(["p1", "p2"]);
    expect(typeof args[2]).toBe("object");
    expect(args[3]).toBe("conv_42");
    expect(args[4]).toBe("reader");
    expect(args[5]).toBe("general");
    expect(args[6]).toBe(true);                 // thinkEffort !== "off" → thinking true
    expect(args[7]).toBeInstanceOf(AbortSignal);
    expect(args[8]).toBe("deep");
    expect(conversationId).toHaveBeenCalledTimes(1);   // 每次提问时读取（不是渲染期快照）
  });

  it("流抛错 → 合成 final（request_failed）+ 错误追加正文 + 弹「问答请求失败」+ 仍刷新会话", async () => {
    const refresh = vi.fn();
    streamChatMock.mockImplementation(async () => { throw new Error("network down"); });
    const { result } = renderHook(() => useChatStream(opts({ refreshConversations: refresh })));
    await act(async () => { await result.current.ask("会失败的问题"); });
    expect(result.current.busy).toBe(false);
    const turn = result.current.turns[0];
    expect(turn.final).not.toBeNull();
    expect((turn.final?.guardrails ?? []).join()).toContain("request_failed");
    expect(turn.answer).toContain("[请求失败：network down]");
    expect(turn.final?.answer).toBe(turn.answer);
    expect(turn.thinkingActive).toBe(false);
    expect(turn.running).toBe(false);
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "qa", kind: "error", title: "问答请求失败", detail: "network down",
    });
    expect(invalidateMock).toHaveBeenCalledWith("api/conversations");
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(convRefreshCount).toBe(1);
  });

  it("流抛非 Error 值 → String(e) 进错误文本与岛提示", async () => {
    streamChatMock.mockImplementation(async () => { throw "plain failure"; });
    const { result } = renderHook(() => useChatStream(opts()));
    await act(async () => { await result.current.ask("Q"); });
    const turn = result.current.turns[0];
    expect(turn.answer).toContain("[请求失败：plain failure]");
    expect(islandEmitMock).toHaveBeenCalledWith(expect.objectContaining({ detail: "plain failure" }));
  });

  it("ask 追加第二轮不覆盖第一轮", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "A1", "t1");
    await askOnce(result, "Q2", "A2", "t2");
    expect(result.current.turns.map((t) => t.question)).toEqual(["Q1", "Q2"]);
    expect(result.current.turns.map((t) => t.answer)).toEqual(["A1", "A2"]);
  });

  it("busy 在 ask 发起时同步置位、终态收起；hook 层无重入守卫（守卫在 UI 层）", async () => {
    // 实际契约：ask() 第一行就是 setBusy(true)，无 busy 检查——连续两次 ask 两轮都入列。
    // 防重入由调用方（ChatScreen/Composer busy 态禁用）承担；此测试钉住现状防「顺手加守卫」。
    scriptedStream([
      (on) => on.final?.(finalOf({ answer: "A1", thread_id: "t1" }) as unknown as Record<string, unknown>),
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

  it("流事件映射：guardrail / memoryBrief / meta / cacheHit 更新对外状态与回调", async () => {
    const onGuardrail = vi.fn();
    const onMemoryBrief = vi.fn();
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts({ onGuardrail, onMemoryBrief })));
    const p = start(result);

    emit(script, "guardrail", { message: "选文超限" });
    emit(script, "guardrail", {});                 // message 缺省 → 空串
    expect(onGuardrail).toHaveBeenNthCalledWith(1, "选文超限");
    expect(onGuardrail).toHaveBeenNthCalledWith(2, "");

    const brief = { empty: true };
    emit(script, "memoryBrief", brief);
    expect(onMemoryBrief).toHaveBeenCalledWith(brief);

    emit(script, "meta", { thread_id: "t-meta" });
    expect(result.current.turns[0].threadId).toBe("t-meta");

    emit(script, "cacheHit", { data_revision: 12, age_s: 5 });
    expect(result.current.turns[0].cacheNote).toBe("缓存答案 · 数据版本 12 · 5s 前");
    emit(script, "cacheHit", { data_revision: 7 });        // 无 age_s
    expect(result.current.turns[0].cacheNote).toBe("缓存答案 · 数据版本 7");
    emit(script, "cacheHit", {});                          // 数据版本缺省 → ?
    expect(result.current.turns[0].cacheNote).toBe("缓存答案 · 数据版本 ?");

    emit(script, "final", finalOf({ answer: "完", thread_id: "t-meta" }));
    await finish(p, script);
    expect(result.current.turns[0].answer).toBe("完");
  });

  it("trace 卡与 plan/toolCall/toolResult/evidence/verifier/retrieval 事件按序追加时间线", async () => {
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts()));
    const p = start(result);
    const card = { node: "retrieval", title: "检索", summary: "s", payload: {} };
    const plan = { steps: ["a"] };
    const toolCall = { name: "search", args: {} };
    const toolResult = { name: "search", ok: true };
    const evidence = { eid: "E1" };
    const verifier = { verdict: "ok" };
    const retrieval = { channels: ["dense"], hits: [] };

    emit(script, "trace", card);
    emit(script, "plan", plan);
    emit(script, "toolCall", toolCall);
    emit(script, "toolResult", toolResult);
    emit(script, "evidence", evidence);
    emit(script, "verifier", verifier);
    emit(script, "retrieval", retrieval);

    expect(result.current.turns[0].trace).toEqual([card]);
    expect(result.current.turns[0].tl.map((e) => e.kind)).toEqual([
      "trace", "plan", "tool_call", "tool_result", "evidence", "verifier",
    ]);
    expect(result.current.turns[0].tl[0].data).toEqual(card);
    expect(result.current.turns[0].tl[1].data).toEqual(plan);
    expect(result.current.turns[0].tl[2].data).toEqual(toolCall);
    expect(result.current.turns[0].tl[3].data).toEqual(toolResult);
    expect(result.current.turns[0].tl[4].data).toEqual(evidence);
    expect(result.current.turns[0].tl[5].data).toEqual(verifier);
    expect(result.current.turns[0].retrieval).toEqual(retrieval);

    emit(script, "final", finalOf({ answer: "完" }));
    await finish(p, script);
    expect(result.current.turns[0].tl).toHaveLength(6);   // 定稿保留时间线
  });

  it("reasoning_delta 合帧 ~50ms：思考累积、thinkingActive；正文首 delta 收起思考并记录思考用时", async () => {
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts()));
    const p = start(result);

    emit(script, "reasoningDelta", "思考A");
    expect(result.current.turns[0].thinking).toBe("");           // 未到 50ms 不应用
    expect(result.current.turns[0].thinkingActive).toBe(false);
    advance(50);
    expect(result.current.turns[0].thinking).toBe("思考A");
    expect(result.current.turns[0].thinkingActive).toBe(true);

    nowMs = 1040;
    emit(script, "reasoningDelta", "B");
    expect(result.current.turns[0].thinking).toBe("思考A");      // 二次合帧前不重复应用
    advance(50);
    expect(result.current.turns[0].thinking).toBe("思考AB");

    nowMs = 1200;                                               // 首正文：answerStart
    emit(script, "delta", "正文A");
    nowMs = 1208;
    runFrame();                                                  // dt 8ms → 出队 1 字
    expect(result.current.turns[0].answer).toBe("正");
    expect(result.current.turns[0].thinkingActive).toBe(false);  // 正文首字自动收起思考
    expect(result.current.turns[0].thinkingMs).toBe(200);        // 1200 - 1000
    for (let i = 0; i < 4; i++) runFrame();
    expect(result.current.turns[0].answer).toBe("正文A");
    expect(result.current.pendingChars()).toBe(0);

    emit(script, "final", finalOf({ answer: "整文" }));
    await finish(p, script);
    expect(result.current.turns[0].answer).toBe("整文");
    expect(result.current.turns[0].thinkingMs).toBe(200);        // 定稿保留思考用时
  });

  it("正文平滑渲染：pendingChars 反映队列存量；rAF 按真实时间自适应出队（dt 钳制 [8,500]）", async () => {
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts()));
    const p = start(result);

    nowMs = 1000;
    emit(script, "delta", "a".repeat(300));
    expect(rafFrames).toHaveLength(1);                           // startSmooth 只排一帧
    emit(script, "delta", "b".repeat(50));                       // 已在跑 → 不重复排帧
    expect(rafFrames).toHaveLength(1);
    expect(result.current.pendingChars()).toBe(350);

    nowMs = 1008;                                                // dt 钳到下界 8
    runFrame();
    expect(result.current.turns[0].answer).toBe("aa");            // ceil(350/1500*8)=2
    expect(result.current.pendingChars()).toBe(348);
    expect(rafFrames).toHaveLength(1);                           // 继续排下一帧

    nowMs = 1500;                                                // dt 492
    runFrame();
    expect(result.current.turns[0].answer).toHaveLength(2 + 115); // ceil(348/1500*492)=115
    expect(result.current.pendingChars()).toBe(233);

    nowMs = 5000;                                                // dt 4400 → 钳到上界 500
    runFrame();
    expect(result.current.turns[0].answer).toHaveLength(2 + 115 + 78); // ceil(233/1500*500)=78

    emit(script, "final", finalOf({ answer: "整文" }));
    expect(result.current.pendingChars()).toBe(0);               // final 清空平滑队列
    await finish(p, script);
    expect(result.current.turns[0].answer).toBe("整文");
  });

  it("trace pending_regen：清空已流出旧版与思考、重置缓冲下标，新正文正常累积", async () => {
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts()));
    const p = start(result);

    emit(script, "reasoningDelta", "旧思考");
    advance(50);
    emit(script, "delta", "旧");
    drainSmooth(() => result.current.pendingChars());
    expect(result.current.turns[0].answer).toBe("旧");
    expect(result.current.turns[0].thinking).toBe("旧思考");

    emit(script, "trace", { node: "answer", title: "定向重生成", summary: "", payload: { mode: "pending_regen" } });
    expect(result.current.turns[0].answer).toBe("");             // 已流出旧版清掉
    expect(result.current.turns[0].thinking).toBe("");
    expect(result.current.turns[0].thinkingActive).toBe(false);
    expect(result.current.turns[0].thinkingMs).toBeUndefined();
    expect(result.current.turns[0].trace).toHaveLength(1);       // 重生成卡仍在
    expect(result.current.pendingChars()).toBe(0);
    expect(rafFrames).toHaveLength(0);                           // stopSmooth 取消 rAF

    emit(script, "reasoningDelta", "新思考");
    advance(50);
    emit(script, "delta", "新正文");
    drainSmooth(() => result.current.pendingChars());
    expect(result.current.turns[0].answer).toBe("新正文");
    expect(result.current.turns[0].thinking).toBe("新思考");

    emit(script, "final", finalOf({ answer: "新定稿", thread_id: "t-regen" }));
    await finish(p, script);
    expect(result.current.turns[0].answer).toBe("新定稿");
  });

  it("流以 EOF 结束却没等到 final：保留已打正文，合成 stream_interrupted final 并弹「连接中断」", async () => {
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts()));
    const p = start(result);
    const card = { node: "a", title: "卡", summary: "", payload: {} };
    emit(script, "trace", card);
    emit(script, "meta", { thread_id: "t-eof" });
    emit(script, "delta", "半截回答");
    drainSmooth(() => result.current.pendingChars());
    expect(result.current.turns[0].answer).toBe("半截回答");

    await finish(p, script);
    const turn = result.current.turns[0];
    expect(turn.answer).toBe("半截回答");                        // 已打出的正文保留
    expect(turn.final?.answer).toBe("半截回答");
    expect(turn.final?.guardrails).toEqual(["stream_interrupted"]);
    expect(turn.final?.thread_id).toBe("t-eof");
    expect(turn.final?.trace).toEqual([card]);
    expect(turn.thinkingActive).toBe(false);
    expect(turn.running).toBe(false);
    expect(turn.failed).toBeFalsy();
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "qa", kind: "error", title: "连接中断", detail: "回答可能不完整，可点「重新生成」重试",
    });
  });

  it("流以 EOF 结束且没有产出：正文兜底为占位文本，final.trace 缺省", async () => {
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts()));
    const p = start(result);
    await finish(p, script);
    const turn = result.current.turns[0];
    expect(turn.answer).toBe("（连接中断，本次未产出内容。）");
    expect(turn.final?.answer).toBe("（连接中断，本次未产出内容。）");
    expect(turn.final?.guardrails).toEqual(["stream_interrupted"]);
    expect(turn.final?.trace).toBeUndefined();
  });

  it("final 定稿细节：空 answer 保留已打正文、trace 覆盖、thread_id 缺省保留 meta、graph_error 标 failed 并弹「图执行中断」", async () => {
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts()));
    const p = start(result);
    emit(script, "meta", { thread_id: "t-meta" });
    emit(script, "delta", "流式旧正文");
    drainSmooth(() => result.current.pendingChars());
    expect(result.current.turns[0].answer).toBe("流式旧正文");
    const card = { node: "verify", title: "校验", summary: "", payload: {} };
    emit(script, "reasoningDelta", "临门思考");                 // 合帧定时器未到点即 final → flushNow 清定时器
    emit(script, "final", finalOf({
      answer: "", guardrails: ["graph_error:boom"], trace: [card],
    }));                                                        // 无 thread_id
    await finish(p, script);
    const turn = result.current.turns[0];
    expect(turn.thinking).toBe("临门思考");                      // 强制 flush 已应用
    expect(turn.answer).toBe("流式旧正文");                      // 后端空稿 → 保留已打出正文
    expect(turn.final?.answer).toBe("");
    expect(turn.trace).toEqual([card]);
    expect(turn.threadId).toBe("t-meta");                        // 缺省保留 meta 下发
    expect(turn.failed).toBe(true);
    expect(turn.thinkingActive).toBe(false);
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "qa", kind: "info", title: "图执行中断", detail: "断点已保存,可从失败节点恢复",
    });
  });

  it("终态 toast：超时 / 失败稿 / 成功（用时秒数与论断条数，claims 缺省按 0）", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    // 超时：answer 以 [执行超时 开头
    scriptedStream([(on) => on.final?.(finalOf({
      answer: "[执行超时] 300s 无数据", guardrails: ["timeout"],
    }) as unknown as Record<string, unknown>)]);
    await act(async () => { await result.current.ask("Q1"); });
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "qa", kind: "error", title: "问答超时 · 用时 0s",
      detail: "后端可能仍在执行，稍后重开会话查看结果",
    });
    expect(result.current.turns[0].failed).toBeFalsy();

    // 图级失败：answer 以 [执行失败 开头
    scriptedStream([(on) => on.final?.(finalOf({
      answer: "[执行失败] 图炸了", guardrails: [],
    }) as unknown as Record<string, unknown>)]);
    await act(async () => { await result.current.ask("Q2"); });
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "qa", kind: "info", title: "图执行中断", detail: "断点已保存,可从失败节点恢复",
    });
    expect(result.current.turns[1].failed).toBe(true);

    // 成功：人工推进时钟 3.2s → 用时 3s；claims 2 条
    const script = newScript();
    armStream(script);
    const p = start(result, "Q3");
    nowMs += 3200;
    emit(script, "final", finalOf({
      answer: "成功稿", claims: [{}, {}] as FinalEvent["claims"],
    }));
    await finish(p, script);
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "qa", kind: "success", title: "问答完成 · 用时 3s", detail: "论断 2 条已逐条校验",
    });

    // 成功但 claims 字段缺失（旧后端）→ 0 条
    const script2 = newScript();
    armStream(script2);
    const p2 = start(result, "Q4");
    emit(script2, "final", { answer: "旧稿", mode: "none", guardrails: [] });
    await finish(p2, script2);
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "qa", kind: "success", title: "问答完成 · 用时 0s", detail: "论断 0 条已逐条校验",
    });
  });

  it("replaceIndex 重新生成：移除旧轮 + 新轮落位，流式缓冲下标与轮次一致（思考/正文不落空）", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "A1", "t1");
    await askOnce(result, "Q2", "A2", "t2");

    const script = newScript();
    armStream(script);
    let p!: Promise<void>;
    act(() => { p = result.current.ask("Q1 重生成", 0); });
    expect(result.current.turns.map((t) => t.question)).toEqual(["Q2", "Q1 重生成"]);
    expect(result.current.turns[0].answer).toBe("A2");           // 旧轮 0 被移除，Q2 前移

    emit(script, "meta", { thread_id: "t-regen" });
    expect(result.current.turns[1].threadId).toBe("t-regen");    // 新轮恒在末尾
    expect(result.current.turns[0].threadId).toBe("t2");

    emit(script, "trace", { node: "x", title: "x", summary: "", payload: {} });
    expect(result.current.turns[1].trace).toHaveLength(1);
    expect(result.current.turns[0].trace).toHaveLength(0);

    emit(script, "reasoningDelta", "想");
    advance(50);
    expect(result.current.turns[1].thinking).toBe("想");         // 缓冲下标 = 1（不落到已被移除的 0）
    emit(script, "delta", "新流");
    drainSmooth(() => result.current.pendingChars());
    expect(result.current.turns[1].answer).toBe("新流");
    expect(result.current.turns[0].answer).toBe("A2");

    emit(script, "final", finalOf({ answer: "重生成定稿", thread_id: "t-regen" }));
    await finish(p, script);
    expect(result.current.turns[1].answer).toBe("重生成定稿");
    expect(result.current.turns[1].thinking).toBe("想");
    expect(result.current.turns[0].final?.answer).toBe("A2");
  });

  it("外部 setTurns 清空轮次后，在途事件安全忽略（applyAcc / adoptFinal 空轮守卫）", async () => {
    const script = newScript();
    armStream(script);
    const { result } = renderHook(() => useChatStream(opts()));
    const p = start(result);
    emit(script, "reasoningDelta", "想");                        // 排 50ms 合帧
    act(() => { result.current.setTurns([]); });
    advance(50);                                                 // applyAcc：无对应轮 → 原样返回
    expect(result.current.turns).toEqual([]);
    emit(script, "final", finalOf({ answer: "X" }));             // adoptFinal：无对应轮 → 原样返回
    expect(result.current.turns).toEqual([]);
    await finish(p, script);
    expect(result.current.turns).toEqual([]);
  });

  it("历史回放水合后提问：新轮追加在历史轮之后，流式缓冲下标与历史轮数一致（不吞提问、不串轮）", async () => {
    const historic: Turn = {
      question: "历史问题", answer: "历史回答", thinking: "", thinkingActive: false,
      trace: [], retrieval: null, final: null, tl: [], threadId: "t-old",
    };
    const { result } = renderHook(() => useChatStream(opts()));
    act(() => { result.current.setTurns([historic]); });    // 模拟切换线程后历史水合完成
    const script = newScript();
    armStream(script);
    const p = start(result, "新线程问题");
    expect(result.current.turns).toHaveLength(2);
    expect(result.current.turns[0]).toEqual(historic);       // 历史轮保持原样

    emit(script, "meta", { thread_id: "t-new" });
    emit(script, "delta", "回复");
    drainSmooth(() => result.current.pendingChars());
    expect(result.current.turns[1].answer).toBe("回复");    // 缓冲下标 = 历史轮数（1）
    expect(result.current.turns[0].answer).toBe("历史回答");
    expect(result.current.turns[0].threadId).toBe("t-old");
    expect(result.current.turns[1].threadId).toBe("t-new");

    emit(script, "final", finalOf({ answer: "新回复", thread_id: "t-new" }));
    await finish(p, script);
    expect(result.current.turns.map((t) => t.question)).toEqual(["历史问题", "新线程问题"]);
    expect(result.current.turns[1].answer).toBe("新回复");
    expect(result.current.turns[0].answer).toBe("历史回答");
    expect(result.current.turns[0].final).toBeNull();
  });

  it("卸载中断：abort 在途请求、不定稿不弹岛；清理合帧定时器与 rAF 平滑循环", async () => {
    const script = newScript();
    armStream(script, { rejectOnAbort: true });
    const refresh = vi.fn();
    const { result, unmount } = renderHook(() => useChatStream(opts({ refreshConversations: refresh })));
    const p = start(result);
    emit(script, "reasoningDelta", "想");                        // 排 50ms 合帧定时器
    emit(script, "delta", "正文");
    expect(rafFrames).toHaveLength(1);
    const signal = script.args[7] as AbortSignal;
    expect(signal.aborted).toBe(false);

    act(() => { unmount(); });
    expect(signal.aborted).toBe(true);                           // 卸载 effect 中止在途请求
    expect(rafFrames).toHaveLength(0);                           // 平滑 rAF 已取消
    expect(result.current.pendingChars()).toBe(0);               // 平滑队列清空
    await act(async () => { await p; });                         // abort → catch 早退 → finally
    expect(islandEmitMock).not.toHaveBeenCalled();               // 组件已不在：不定稿、不弹提示
    expect(invalidateMock).toHaveBeenCalledWith("api/conversations");
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);                          // 合帧定时器已清理
  });

  it("切换线程 / 选项刷新：opts 经 ref 每次渲染取最新闭包，下一次提问用新 conversationId 与参数", async () => {
    const oldGuard = vi.fn();
    const oldRefresh = vi.fn();
    const newGuard = vi.fn();
    const newRefresh = vi.fn();
    const { result, rerender } = renderHook(
      ({ o }: { o: ChatStreamOpts }) => useChatStream(o),
      {
        initialProps: {
          o: opts({
            conversationId: () => "conv_old", agent: "auto", docMode: "paper",
            thinkEffort: "deep", selected: new Set(["old"]),
            onGuardrail: oldGuard, refreshConversations: oldRefresh,
          }),
        },
      });

    const script = newScript();
    armStream(script);
    rerender({
      o: opts({
        conversationId: () => "conv_new", agent: "reader", docMode: "general",
        thinkEffort: "off", selected: new Set(["new1", "new2"]),
        onGuardrail: newGuard, refreshConversations: newRefresh,
      }),
    });
    const p = start(result, "新问题");
    const args = streamChatMock.mock.calls[0];
    expect(args[3]).toBe("conv_new");
    expect(args[1]).toEqual(["new1", "new2"]);
    expect(args[4]).toBe("reader");
    expect(args[5]).toBe("general");
    expect(args[6]).toBe(false);                                 // thinkEffort off → thinking false
    expect(args[8]).toBe("off");

    emit(script, "guardrail", { message: "新提示" });
    expect(newGuard).toHaveBeenCalledWith("新提示");
    expect(oldGuard).not.toHaveBeenCalled();

    emit(script, "final", finalOf({ answer: "完" }));
    await finish(p, script);
    expect(newRefresh).toHaveBeenCalledTimes(1);
    expect(oldRefresh).not.toHaveBeenCalled();
  });
});

describe("useChatStream.resumeTurn", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    installRaf();
    nowMs = 1000;
    vi.spyOn(performance, "now").mockImplementation(() => nowMs);
    streamChatMock.mockReset();
    resumeChatMock.mockReset();
    stopChatMock.mockReset();
    stopChatMock.mockResolvedValue(undefined);
    invalidateMock.mockReset();
    islandEmitMock.mockReset();
    convRefreshCount = 0;
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("前置守卫：无该轮 / 该轮无 threadId / busy 中 → 一律不调 resumeChat", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await act(async () => { await result.current.resumeTurn(0); });
    expect(resumeChatMock).not.toHaveBeenCalled();

    // 轮次存在但没拿到 threadId（旧接口 / 未连上）
    scriptedStream([(on) => on.final?.(finalOf({ answer: "A" }) as unknown as Record<string, unknown>)]);
    await act(async () => { await result.current.ask("Q1"); });
    await act(async () => { await result.current.resumeTurn(0); });
    expect(resumeChatMock).not.toHaveBeenCalled();

    // 有 threadId 但 busy（另一条流在跑）
    await askOnce(result, "Q2", "A2", "t2");
    const script = newScript();
    armStream(script);
    const p = start(result, "占位");
    expect(result.current.busy).toBe(true);
    await act(async () => { await result.current.resumeTurn(1); });
    expect(resumeChatMock).not.toHaveBeenCalled();
    await finish(p, script);   // 占位流无 final → 收尾
  });

  it("按索引原轮更新：先清空该轮再重放事件（不追加、不影响其他轮），final 定稿并收 busy", async () => {
    const refresh = vi.fn();
    const { result } = renderHook(() => useChatStream(opts({ refreshConversations: refresh })));
    await askOnce(result, "Q1", "旧踩坑稿", "t1");
    await askOnce(result, "Q2", "A2", "t2");
    refresh.mockClear();
    invalidateMock.mockClear();

    const script = newScript();
    armResume(script);
    let p!: Promise<void>;
    act(() => { p = result.current.resumeTurn(0); });
    expect(resumeChatMock).toHaveBeenCalledTimes(1);
    const args = resumeChatMock.mock.calls[0];
    expect(args[0]).toBe("t1");
    expect(args[2]).toBeInstanceOf(AbortSignal);
    expect(result.current.busy).toBe(true);
    // 恢复重放前先清空该轮，防文本串接；其他轮不动
    expect(result.current.turns[0]).toMatchObject({
      answer: "", thinking: "", thinkingActive: false, trace: [], retrieval: null, final: null,
      tl: [], threadId: "t1",
    });
    expect(result.current.turns[0].thinkingMs).toBeUndefined();
    expect(result.current.turns[1].answer).toBe("A2");

    const card = { node: "resume", title: "续跑", summary: "", payload: {} };
    emit(script, "trace", card);
    emit(script, "plan", { steps: ["a"] });
    emit(script, "toolCall", { name: "t" });
    emit(script, "toolResult", { ok: true });
    emit(script, "evidence", { eid: "E1" });
    emit(script, "verifier", { verdict: "ok" });
    emit(script, "retrieval", { channels: ["bm25"], hits: [] });
    emit(script, "reasoningDelta", "恢复思考");
    advance(50);
    expect(result.current.turns[0].thinking).toBe("恢复思考");
    emit(script, "delta", "恢复正文");
    drainSmooth(() => result.current.pendingChars());
    expect(result.current.turns[0].answer).toBe("恢复正文");
    expect(result.current.turns[0].tl.map((e) => e.kind)).toEqual([
      "trace", "plan", "tool_call", "tool_result", "evidence", "verifier",
    ]);
    expect(result.current.turns[0].retrieval).toEqual({ channels: ["bm25"], hits: [] });
    expect(result.current.turns[0].trace).toEqual([card]);
    expect(result.current.turns[1].answer).toBe("A2");            // 另一轮未被波及
    expect(result.current.turns[1].tl).toEqual([]);

    emit(script, "final", finalOf({ answer: "恢复定稿", thread_id: "t1" }));
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "qa", kind: "success", title: "问答完成 · 用时 0s", detail: "论断 0 条已逐条校验",
    });
    await finish(p, script);
    expect(result.current.busy).toBe(false);
    expect(result.current.turns).toHaveLength(2);               // 按索引更新，不追加
    expect(result.current.turns[0].answer).toBe("恢复定稿");
    expect(result.current.turns[0].final?.answer).toBe("恢复定稿");
    expect(result.current.turns[0].thinking).toBe("恢复思考");
    expect(result.current.turns[1].answer).toBe("A2");
    expect(invalidateMock).toHaveBeenCalledWith("api/conversations");
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("续跑流仅思考增量（无正文 delta）即 final：终态 thinkingActive=false、running=false，思考文本已应用", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "[执行失败] 断点保存", "t1");
    islandEmitMock.mockClear();                                 // 忽略建夹具时失败稿的岛提示

    const script = newScript();
    armResume(script);
    let p!: Promise<void>;
    act(() => { p = result.current.resumeTurn(0); });
    emit(script, "reasoningDelta", "续跑思考");                 // 只有思考增量，全程无正文 delta
    advance(50);
    expect(result.current.turns[0].thinking).toBe("续跑思考");
    expect(result.current.turns[0].thinkingActive).toBe(true);  // 流式进行中：思考态打开

    emit(script, "final", finalOf({ answer: "仅思考后的定稿", thread_id: "t1" }));
    await finish(p, script);
    const turn = result.current.turns[0];
    expect(turn.thinkingActive).toBe(false);                    // final 收起的思考态不得被 finally flush 打回 true
    expect(turn.running).toBe(false);
    expect(turn.thinking).toBe("续跑思考");                     // 思考文本已应用且未被清掉
    expect(turn.answer).toBe("仅思考后的定稿");
    expect(turn.final?.answer).toBe("仅思考后的定稿");
    expect(turn.final?.guardrails).toEqual([]);
    expect(result.current.busy).toBe(false);
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "qa", kind: "success", title: "问答完成 · 用时 0s", detail: "论断 0 条已逐条校验",
    });
  });

  it("仅思考增量的续跑流以 EOF 结束且无 final：合成 stream_interrupted，终态 thinkingActive=false", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "[执行失败] 断点保存", "t1");
    islandEmitMock.mockClear();                                 // 忽略建夹具时失败稿的岛提示

    const script = newScript();
    armResume(script);
    let p!: Promise<void>;
    act(() => { p = result.current.resumeTurn(0); });
    emit(script, "reasoningDelta", "断流前思考");               // 只有思考增量，无正文 delta
    advance(50);
    expect(result.current.turns[0].thinking).toBe("断流前思考");
    expect(result.current.turns[0].thinkingActive).toBe(true);

    await finish(p, script);                                    // EOF，无 final
    const turn = result.current.turns[0];
    expect(turn.final?.guardrails).toEqual(["stream_interrupted"]);
    expect(turn.answer).toBe("（连接中断，本次未产出内容。）");
    expect(turn.final?.answer).toBe("（连接中断，本次未产出内容。）");
    expect(turn.thinking).toBe("断流前思考");                   // 思考文本已应用
    expect(turn.thinkingActive).toBe(false);                    // EOF 收起的思考态不得被 finally flush 打回 true
    expect(turn.running).toBe(false);
    expect(result.current.busy).toBe(false);
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "qa", kind: "error", title: "连接中断",
      detail: "续跑的流被断开，可再次点「继续执行」",
    });
  });

  it("续跑流 EOF 无 final：合成 stream_interrupted（保留已生成正文 / 空正文兜底）并弹「续跑断开」提示", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "[执行失败] 断点保存", "t1");
    await askOnce(result, "Q2", "[执行失败] 断点保存", "t2");

    // 第 0 轮：已产出部分正文 → 保留
    const s1 = newScript();
    armResume(s1);
    let p1!: Promise<void>;
    act(() => { p1 = result.current.resumeTurn(0); });
    emit(s1, "delta", "续跑半");
    drainSmooth(() => result.current.pendingChars());
    await finish(p1, s1);
    expect(result.current.turns[0].answer).toBe("续跑半");
    expect(result.current.turns[0].final?.guardrails).toEqual(["stream_interrupted"]);
    expect(result.current.turns[0].thinkingActive).toBe(false);
    expect(result.current.turns[0].running).toBe(false);
    expect(islandEmitMock).toHaveBeenLastCalledWith({
      key: "qa", kind: "error", title: "连接中断",
      detail: "续跑的流被断开，可再次点「继续执行」",
    });

    // 第 1 轮：无任何产出 → 占位文本
    const s2 = newScript();
    armResume(s2);
    let p2!: Promise<void>;
    act(() => { p2 = result.current.resumeTurn(1); });
    await finish(p2, s2);
    expect(result.current.turns[1].answer).toBe("（连接中断，本次未产出内容。）");
    expect(result.current.turns[1].final?.answer).toBe("（连接中断，本次未产出内容。）");
    expect(result.current.turns[1].final?.guardrails).toEqual(["stream_interrupted"]);
  });

  it("续跑抛错：追加 [恢复请求失败：msg] + synthetic request_failed，不弹岛，最终收尾刷新会话", async () => {
    const refresh = vi.fn();
    const { result } = renderHook(() => useChatStream(opts({ refreshConversations: refresh })));
    await askOnce(result, "Q1", "[执行失败] 断点保存", "t1");
    islandEmitMock.mockClear();                                 // 忽略建夹具时失败稿的岛提示
    refresh.mockClear();

    const script = newScript();
    armResume(script);
    let p!: Promise<void>;
    act(() => { p = result.current.resumeTurn(0); });
    emit(script, "delta", "半");
    drainSmooth(() => result.current.pendingChars());
    await act(async () => { script.reject(new Error("resume down")); await p; });

    const turn = result.current.turns[0];
    expect(turn.answer).toBe("半\n[恢复请求失败：resume down]");
    expect(turn.final?.guardrails).toEqual(["request_failed"]);
    expect(turn.final?.answer).toBe(turn.answer);
    expect(turn.thinkingActive).toBe(false);
    expect(turn.running).toBe(false);
    expect(islandEmitMock).not.toHaveBeenCalled();              // 续跑失败不弹岛（现状）
    expect(result.current.busy).toBe(false);
    expect(invalidateMock).toHaveBeenCalledWith("api/conversations");
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("续跑卸载中断：abort 在途请求、不定稿不弹岛，清理合帧定时器", async () => {
    const { result, unmount } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "[执行失败] 断点保存", "t1");
    islandEmitMock.mockClear();                                 // 忽略建夹具时失败稿的岛提示

    const script = newScript();
    armResume(script, { rejectOnAbort: true });
    let p!: Promise<void>;
    act(() => { p = result.current.resumeTurn(0); });
    emit(script, "reasoningDelta", "想");
    const signal = script.args[2] as AbortSignal;
    expect(signal.aborted).toBe(false);
    act(() => { unmount(); });
    expect(signal.aborted).toBe(true);
    await act(async () => { await p; });
    expect(islandEmitMock).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("useChatStream.stopGeneration", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    installRaf();
    nowMs = 1000;
    vi.spyOn(performance, "now").mockImplementation(() => nowMs);
    streamChatMock.mockReset();
    resumeChatMock.mockReset();
    stopChatMock.mockReset();
    stopChatMock.mockResolvedValue(undefined);
    invalidateMock.mockReset();
    islandEmitMock.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("没有任何 threadId 时不调用 stopChat", () => {
    const { result } = renderHook(() => useChatStream(opts()));
    act(() => { result.current.stopGeneration(); });
    expect(stopChatMock).not.toHaveBeenCalled();
    expect(islandEmitMock).not.toHaveBeenCalled();
  });

  it("停止生成打给当前在跑的线程：续跑中间轮时优先 activeThread，而不是末轮 threadId", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "A1", "t0");
    await askOnce(result, "Q2", "A2", "t1");

    const script = newScript();
    armResume(script);
    let p!: Promise<void>;
    act(() => { p = result.current.resumeTurn(0); });           // 当前在跑的是第 0 轮的 t0
    act(() => { result.current.stopGeneration(); });
    expect(stopChatMock).toHaveBeenCalledTimes(1);
    expect(stopChatMock).toHaveBeenCalledWith("t0");            // 不是末轮的 t1

    emit(script, "final", finalOf({ answer: "停止后收尾", guardrails: ["user_stopped"], thread_id: "t0" }));
    await finish(p, script);
    expect(result.current.turns[0].final?.guardrails).toContain("user_stopped");
  });

  it("无在跑流时回落末轮 threadId；流式问答进行中打给 meta 下发的当前线程，最终 user_stopped 定稿", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "A1", "t-done");
    act(() => { result.current.stopGeneration(); });
    expect(stopChatMock).toHaveBeenLastCalledWith("t-done");   // 已完成的末轮

    // 新提问在跑：meta 先行下发 thread_id → 停止打给它
    const script = newScript();
    armStream(script);
    const p = start(result, "Q2");
    emit(script, "meta", { thread_id: "t-live" });
    emit(script, "delta", "已生成一半");
    act(() => { result.current.stopGeneration(); });
    expect(stopChatMock).toHaveBeenLastCalledWith("t-live");
    emit(script, "final", finalOf({
      answer: "已生成一半", guardrails: ["user_stopped"], thread_id: "t-live",
    }));
    await finish(p, script);
    expect(result.current.turns[1].final?.guardrails).toContain("user_stopped");
    expect(result.current.turns[1].answer).toBe("已生成一半");
  });

  it("stopChat 失败 → 弹「停止失败」岛提示，不影响在途流", async () => {
    const { result } = renderHook(() => useChatStream(opts()));
    await askOnce(result, "Q1", "A1", "t-gone");
    stopChatMock.mockRejectedValueOnce(new Error("404"));
    act(() => { result.current.stopGeneration(); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(islandEmitMock).toHaveBeenCalledWith({
      key: "qa", kind: "error", title: "停止失败", detail: "线程不存在或已结束",
    });
  });
});
