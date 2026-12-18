/**
 * lib/api/sse.ts 帧解析健壮性单元测试（2026-12 审查修复）。
 *
 * 背景：consumeSSE/_consumeSse 此前一遇坏 data 行或 handler 抛错就中断整条流
 * （reader 也不释放）；EOF 时未以 \n\n 结尾的尾帧被丢弃；resp.body! 为空时抛
 * 不透明 TypeError。这里用假 ReadableStream 把「坏帧跳过、尾帧分发、空 body
 * 可读报错、finally 必须 cancel reader」逐条钉住。
 *
 * 运行：cd web && pnpm test:unit
 */
import assert from "node:assert/strict";
import { afterEach, test, vi } from "vitest";

import { _consumeSse, consumeSSE } from "../api/sse.ts";

const enc = new TextEncoder();

/** 按给定分片构造假流。 */
function streamFrom(chunks: string[]): ReadableStream<Uint8Array> {
  let i = 0;
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      if (i < chunks.length) controller.enqueue(enc.encode(chunks[i++]));
      else controller.close();
    },
  });
}

/** 包装 body：给 reader.cancel 加计数探针（finally 里必须释放 reader——
 *  直接断言底层 source.cancel 在已关闭的流上不可观测，故在 reader 层拦截）。 */
function withCancelProbe(body: ReadableStream<Uint8Array>): { calls: () => number; body: ReadableStream<Uint8Array> } {
  let calls = 0;
  const wrapped = {
    getReader() {
      const reader = body.getReader();
      const orig = reader.cancel.bind(reader);
      reader.cancel = () => { calls += 1; return orig(); };
      return reader;
    },
  } as unknown as ReadableStream<Uint8Array>;
  return { calls: () => calls, body: wrapped };
}

afterEach(() => {
  vi.restoreAllMocks();
});

test("_consumeSse：完整帧与 EOF 尾帧（无 \\n\\n 结尾）都分发", async () => {
  const events: [string, unknown][] = [];
  await _consumeSse(streamFrom([
    'event: status\ndata: {"stage":"s1"}\n\nevent: final\ndata: {"note":"done"}',
  ]), (ev, d) => events.push([ev, d]));
  assert.deepEqual(events, [["status", { stage: "s1" }], ["final", { note: "done" }]]);
});

test("_consumeSse：跨 chunk 撕裂的帧正确拼装", async () => {
  const events: [string, unknown][] = [];
  await _consumeSse(streamFrom([
    "event: stat", 'us\ndata: {"a":1}\n\nevent: do', 'ne\ndata: {"b":2}\n\n',
  ]), (ev, d) => events.push([ev, d]));
  assert.deepEqual(events, [["status", { a: 1 }], ["done", { b: 2 }]]);
});

test("_consumeSse：坏 data 行只跳过当前帧，流继续且 reader 被 cancel（每流告警一次）", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const probe = withCancelProbe(streamFrom([
    'event: status\ndata: {oops\n\nevent: final\ndata: {"ok":1}\n\n',
  ]));
  const events: [string, unknown][] = [];
  await _consumeSse(probe.body, (ev, d) => events.push([ev, d]));
  assert.deepEqual(events, [["final", { ok: 1 }]], "坏帧之后的正常帧必须照常到达");
  assert.equal(warn.mock.calls.length, 1, "每条流只告警一次");
  assert.equal(probe.calls(), 1, "finally 必须 cancel reader 释放底层流");
});

test("_consumeSse：handler 抛错不中断流", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const events: string[] = [];
  await _consumeSse(streamFrom([
    'event: status\ndata: {"a":1}\n\nevent: final\ndata: {"b":2}\n\n',
  ]), (ev) => {
    events.push(ev);
    if (ev === "status") throw new Error("boom");
  });
  assert.deepEqual(events, ["status", "final"]);
  assert.equal(warn.mock.calls.length, 1);
});

test("_consumeSse：流中途出错 → 异常向外传播且 reader 被 cancel", async () => {
  const probe = withCancelProbe(new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(enc.encode('event: status\ndata: {"a":1}\n\n'));
      controller.error(new Error("net down"));
    },
  }));
  await assert.rejects(() => _consumeSse(probe.body, () => {}), /net down/);
  assert.equal(probe.calls(), 1, "早退路径 finally 也要 cancel reader");
});

test("consumeSSE：body 为空给出可读错误（不再 TypeError）", async () => {
  const resp = { status: 599, body: null } as unknown as Response;
  await assert.rejects(() => consumeSSE(resp, {}), /响应无内容/);
});

test("consumeSSE：chat 协议帧分发 + EOF 尾帧 + reader 释放", async () => {
  const deltas: string[] = [];
  let final: unknown = null;
  let doneCount = 0;
  const probe = withCancelProbe(streamFrom([
    'event: delta\ndata: {"text":"你"}\n\n',
    'event: final\ndata: {"answer":"你好"}',
  ]));
  await consumeSSE({ status: 200, body: probe.body } as unknown as Response, {
    delta: (t) => deltas.push(t),
    final: (d) => { final = d; },
    done: () => { doneCount += 1; },
  });
  assert.deepEqual(deltas, ["你"]);
  assert.deepEqual(final, { answer: "你好" });
  assert.equal(doneCount, 0, "流未发 done 帧 → done 回调不得触发");
  assert.equal(probe.calls(), 1, "finally 必须 cancel reader 释放底层流");
});
