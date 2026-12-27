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
import type { SSEHandlers } from "../api/types.ts";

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

/** 按原始字节分片构造假流（用于 UTF-8 多字节撕裂 / 非法字节场景）。 */
function streamFromBytes(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  let i = 0;
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      if (i < chunks.length) controller.enqueue(chunks[i++]);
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

/** 包装 body：reader.cancel 返回 rejected promise（驱动 `.catch(() => {})` 分支）。 */
function bodyWithRejectingCancel(chunks: string[]): ReadableStream<Uint8Array> {
  const base = streamFrom(chunks);
  return {
    getReader() {
      const reader = base.getReader();
      return {
        read: () => reader.read(),
        cancel: () => Promise.reject(new Error("cancel fail")),
      };
    },
  } as unknown as ReadableStream<Uint8Array>;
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

// ---------------- 补测（2026-12-26 A6）：全事件分发 / 异常分支 / 编码边界 ----------------

// consumeSSE 全部 16 种 chat 事件名都路由到对应回调，载荷（含 delta 仅取 text）原样透传。
test("consumeSSE：全部 chat 事件类型分发到各自回调且载荷原样透传", async () => {
  const seen: Record<string, unknown> = {};
  const on: SSEHandlers = {
    trace: (d) => { seen.trace = d; },
    guardrail: (d) => { seen.guardrail = d; },
    retrieval: (d) => { seen.retrieval = d; },
    delta: (t) => { seen.delta = t; },
    reasoningDelta: (t) => { seen.reasoning = t; },
    meta: (d) => { seen.meta = d; },
    final: (d) => { seen.final = d; },
    plan: (d) => { seen.plan = d; },
    toolCall: (d) => { seen.toolCall = d; },
    toolResult: (d) => { seen.toolResult = d; },
    evidence: (d) => { seen.evidence = d; },
    verifier: (d) => { seen.verifier = d; },
    artifact: (d) => { seen.artifact = d; },
    memoryBrief: (d) => { seen.memoryBrief = d; },
    cacheHit: (d) => { seen.cacheHit = d; },
    done: (d) => { seen.done = d; },
  };
  const frames = [
    'event: trace\ndata: {"step":1}',
    'event: guardrail\ndata: {"message":"截断"}',
    'event: retrieval\ndata: {"channels":["dense"],"hits":[]}',
    'event: delta\ndata: {"text":"增量"}',
    'event: reasoning_delta\ndata: {"text":"思考"}',
    'event: meta\ndata: {"thread_id":"t1"}',
    'event: final\ndata: {"answer":"答案"}',
    'event: plan\ndata: {"steps":[]}',
    'event: tool_call\ndata: {"tool":"search"}',
    'event: tool_result\ndata: {"ok":true}',
    'event: evidence\ndata: {"items":[]}',
    'event: verifier\ndata: {"pass":true}',
    'event: artifact\ndata: {"kind":"compare_table"}',
    'event: memory_brief\ndata: {"empty":true}',
    'event: cache_hit\ndata: {"age_s":3}',
    'event: done\ndata: {"n":1}',
  ].join("\n\n") + "\n\n";
  await consumeSSE({ status: 200, body: streamFrom([frames]) } as unknown as Response, on);
  assert.deepEqual(seen, {
    trace: { step: 1 },
    guardrail: { message: "截断" },
    retrieval: { channels: ["dense"], hits: [] },
    delta: "增量",
    reasoning: "思考",
    meta: { thread_id: "t1" },
    final: { answer: "答案" },
    plan: { steps: [] },
    toolCall: { tool: "search" },
    toolResult: { ok: true },
    evidence: { items: [] },
    verifier: { pass: true },
    artifact: { kind: "compare_table" },
    memoryBrief: { empty: true },
    cacheHit: { age_s: 3 },
    done: { n: 1 },
  });
});

// 未知事件名不匹配任何回调分支；处理器全部缺省时 optional chaining 安全跳过不抛错。
test("consumeSSE：未知事件名被忽略，空处理器对象也不抛错", async () => {
  const delta = vi.fn();
  await consumeSSE({
    status: 200,
    body: streamFrom(['event: unknown\ndata: {"x":1}\n\nevent: delta\ndata: {"text":"ok"}\n\n']),
  } as unknown as Response, { delta });
  assert.deepEqual(delta.mock.calls, [["ok"]]);

  await consumeSSE({
    status: 200,
    body: streamFrom([
      'event: trace\ndata: {"a":1}\n\nevent: delta\ndata: {"text":"x"}\n\nevent: done\ndata: {}\n\n',
    ]),
  } as unknown as Response, {});
});

// handler 抛 Error 与后续帧 JSON 解析失败都只跳过当前帧；warn 每流仅一次；流继续到 final。
test("consumeSSE：handler 抛错与坏 JSON 只跳过当前帧，每条流只告警一次", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const probe = withCancelProbe(streamFrom([
    'event: delta\ndata: {"text":"a"}\n\n',
    "event: delta\ndata: {oops\n\n",
    'event: final\ndata: {"answer":"ok"}\n\n',
  ]));
  let final: unknown = null;
  const deltas: string[] = [];
  await consumeSSE({ status: 200, body: probe.body } as unknown as Response, {
    delta: (t) => {
      deltas.push(t);
      throw new Error("boom");
    },
    final: (d) => { final = d; },
  });
  assert.deepEqual(deltas, ["a"]);
  assert.deepEqual(final, { answer: "ok" });
  assert.equal(warn.mock.calls.length, 1, "每条流只告警一次（第二帧坏 JSON 不再告警）");
  assert.match(String(warn.mock.calls[0][0]), /boom/);
  assert.equal(probe.calls(), 1);
});

// handler 抛非 Error（字符串）走 String(e) 告警分支；reader.cancel 拒绝由 .catch 吞掉不外溢。
test("consumeSSE：handler 抛非 Error 值被字符串化告警，reader.cancel 拒绝也不外溢", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  await consumeSSE({
    status: 200,
    body: bodyWithRejectingCancel(['event: delta\ndata: {"text":"a"}\n\n']),
  } as unknown as Response, {
    delta: () => { throw "plain-string"; },
  });
  assert.equal(warn.mock.calls.length, 1);
  assert.match(String(warn.mock.calls[0][0]), /plain-string/);
});

// 底层 reader.read 抛错时异常向外传播（不吞成正常结束），finally 仍 cancel 释放 reader。
test("consumeSSE：reader.read 抛错向外传播且 finally 释放 reader", async () => {
  const probe = withCancelProbe(new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(enc.encode('event: delta\ndata: {"text":"a"}\n\n'));
      controller.error(new Error("stream broken"));
    },
  }));
  await assert.rejects(
    () => consumeSSE({ status: 200, body: probe.body } as unknown as Response, { delta: () => {} }),
    /stream broken/,
  );
  assert.equal(probe.calls(), 1);
});

// 注释行与「data 先于 event」的孤儿 data 行被忽略；同帧注释不影响后续正常事件。
test("consumeSSE：data 行先于 event 行、注释行均被跳过，同帧后续事件不受影响", async () => {
  const deltas: string[] = [];
  await consumeSSE({
    status: 200,
    body: streamFrom([
      ': keep-alive\ndata: {"text":"orphan"}\n\n',
      'event: delta\n: comment\ndata: {"text":"ok"}\n\n',
    ]),
  } as unknown as Response, { delta: (t) => deltas.push(t) });
  assert.deepEqual(deltas, ["ok"]);
});

// 同帧多条 data 行在 consumeSSE 下各自 JSON.parse 并沿用当前事件名（不做多行拼接）。
test("consumeSSE：同帧多行 data 各自解析并沿用当前事件名", async () => {
  const deltas: string[] = [];
  await consumeSSE({
    status: 200,
    body: streamFrom(['event: delta\ndata: {"text":"a"}\ndata: {"text":"b"}\n\n']),
  } as unknown as Response, { delta: (t) => deltas.push(t) });
  assert.deepEqual(deltas, ["a", "b"], "当前实现逐行 JSON.parse（不做多行拼接）");
});

// _consumeSse 在 data 行后重置事件名，因此同帧第二行 data 被忽略。
test("_consumeSse：同帧第二行 data 因事件名已重置而被忽略", async () => {
  const events: [string, unknown][] = [];
  await _consumeSse(streamFrom(['event: status\ndata: {"n":1}\ndata: {"n":2}\n\n']),
    (ev, d) => events.push([ev, d]));
  assert.deepEqual(events, [["status", { n: 1 }]]);
});

// 中文 UTF-8 三字节字符在 chunk 边界被切开（半包）：decoder stream:true 正确拼回不产乱码。
test("consumeSSE：中文多字节字符跨 chunk 撕裂仍正确解码（decoder stream flush）", async () => {
  const full = enc.encode('event: delta\ndata: {"text":"你好"}\n\n');
  const needle = enc.encode("你");
  // 在「你」的 UTF-8 三字节中间切开（半包）
  let at = -1;
  for (let i = 0; i < full.length - needle.length + 1; i++) {
    if (needle.every((b, j) => full[i + j] === b)) { at = i; break; }
  }
  assert.ok(at > 0, "测试样例必须包含『你』");
  const deltas: string[] = [];
  await consumeSSE({
    status: 200,
    body: streamFromBytes([full.slice(0, at + 1), full.slice(at + 1)]),
  } as unknown as Response, { delta: (t) => deltas.push(t) });
  assert.deepEqual(deltas, ["你好"]);
});

// 非法 UTF-8 字节解码为替换符使当前帧 JSON 非法 → 告警跳过；后续正常帧照常送达。
test("consumeSSE：非法 UTF-8 字节只让当前帧告警跳过，后续正常帧继续送达", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const deltas: string[] = [];
  let final: unknown = null;
  await consumeSSE({
    status: 200,
    body: streamFromBytes([
      enc.encode("event: delta\ndata: "),
      new Uint8Array([0xff, 0xfe]),
      enc.encode('\n\nevent: final\ndata: {"answer":"ok"}\n\n'),
    ]),
  } as unknown as Response, { delta: (t) => deltas.push(t), final: (d) => { final = d; } });
  assert.deepEqual(deltas, []);
  assert.deepEqual(final, { answer: "ok" });
  assert.equal(warn.mock.calls.length, 1);
});

// CRLF 行尾当前不被识别（event 名带 \r 不匹配）：不得误派发，后续 LF 帧仍正常送达（限制见报告）。
test("consumeSSE：CRLF 行尾的帧不误派发，混入的 LF 帧仍正常送达", async () => {
  let final: unknown = null;
  await consumeSSE({
    status: 200,
    body: streamFrom([
      'event: delta\r\ndata: {"text":"crlf"}\r\n\r\nevent: final\ndata: {"answer":"ok"}\n\n',
    ]),
  } as unknown as Response, { final: (d) => { final = d; } });
  assert.deepEqual(final, { answer: "ok" });
});

// 空流（立即 done）：无帧可分发时正常 resolve，不抛错不挂起。
test("consumeSSE：空流正常 resolve", async () => {
  await consumeSSE({ status: 200, body: streamFrom([]) } as unknown as Response, { delta: () => {} });
});

// _consumeSse 的 EOF 尾帧（无 \n\n 结尾）JSON 非法：只告警一次，不向调用方抛错。
test("_consumeSse：EOF 尾帧坏 JSON 只告警不抛错", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  await _consumeSse(streamFrom(["event: status\ndata: {bad"]), () => {});
  assert.equal(warn.mock.calls.length, 1);
});

// _consumeSse handler 抛字符串时走非 Error 分支，且 reader.cancel 拒绝被吞掉。
test("_consumeSse：handler 抛非 Error 值被字符串化告警，reader.cancel 拒绝不外溢", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  await _consumeSse(bodyWithRejectingCancel(['event: status\ndata: {"n":1}\n\n']), () => {
    throw "raw";
  });
  assert.equal(warn.mock.calls.length, 1);
  assert.match(String(warn.mock.calls[0][0]), /raw/);
});
