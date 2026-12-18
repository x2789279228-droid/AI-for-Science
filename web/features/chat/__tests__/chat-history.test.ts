/**
 * 会话历史水合（2026-12 审查修复）：chat_threads 轮次 + 回放事件流 → Turn。
 *
 * 钉住口径：续跑成功后以最后一版 final 为准、回放还原时间线与思维链、在途轮次标 running。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import type { QaTrace, TurnRecord } from "@/lib/api";
import { lastFinal, turnFromRecord } from "@/features/chat/stream-acc";

const rec = (over: Partial<TurnRecord> = {}): TurnRecord => ({
  thread_id: "conv-1:1", turn: 1, question: "训练用了多少块 GPU？",
  answer: "账本里的答案", status: "done", created_at: 0, ...over,
});

const trace = (...events: { kind: string; data: Record<string, unknown> }[]): QaTrace => ({
  trace_id: "conv-1:1", question: "q", status: "done", events,
});

test("lastFinal：取最后一个 final（失败后续跑成功的轮次账本里有两个）", () => {
  const events = [
    { kind: "final", data: { answer: "[执行失败：X]" } },
    { kind: "final", data: { answer: "成功稿" } },
  ];
  assert.equal(lastFinal(events)?.answer, "成功稿");
  assert.equal(lastFinal([{ kind: "delta", data: { text: "a" } }]), null);
});

test("turnFromRecord：续跑成功的轮次以后者为准，不再显示成「执行失败」", () => {
  const t = turnFromRecord(rec(), trace(
    { kind: "final", data: { answer: "[执行失败：X]", claims: [], mode: "none",
      guardrails: ["graph_error:RuntimeError"] } },
    { kind: "final", data: { answer: "成功稿", claims: [], mode: "generative", guardrails: [] } },
  ), "conv-1");
  assert.equal(t.answer, "成功稿");
  assert.equal(t.failed, false);
  assert.equal(t.running, false);
  assert.equal(t.final?.conversation_id, "conv-1");
  assert.equal(t.final?.thread_id, "conv-1:1");
});

test("turnFromRecord：历史轮次的时间线 / 检索明细 / 思维链从回放还原", () => {
  const card = { node: "retrieve_task", title: "并行检索", summary: "s", payload: {} };
  const t = turnFromRecord(rec(), trace(
    { kind: "plan", data: { round: 1, mode: "single", steps: [] } },
    { kind: "trace", data: card },
    { kind: "tool_call", data: { step_id: "s1", tool: "kb_search", args: {} } },
    { kind: "retrieval", data: { channels: ["bm25"], hits: [{ chunk_id: "c1" }] } },
    { kind: "reasoning_delta", data: { text: "先找实验设置" } },
    { kind: "reasoning_delta", data: { text: "…再看结果" } },
    { kind: "verifier", data: { ok: true } },
  ), "conv-1");
  assert.deepEqual(t.tl.map((e) => e.kind), ["plan", "trace", "tool_call", "verifier"]);
  assert.equal(t.trace.length, 1);
  assert.equal(t.retrieval?.hits.length, 1);
  assert.equal(t.thinking, "先找实验设置…再看结果");
});

test("turnFromRecord：在途轮次标 running、不预填答案；终态失败保留 failed", () => {
  const running = turnFromRecord(rec({ status: "running" }), null, "conv-1");
  assert.equal(running.running, true);
  assert.equal(running.answer, "");
  assert.equal(running.failed, false);
  const failed = turnFromRecord(rec({ status: "failed" }), null, "conv-1");
  assert.equal(failed.running, false);
  assert.equal(failed.failed, true);
  assert.equal(failed.answer, "账本里的答案");
});
