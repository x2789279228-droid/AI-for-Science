/**
 * 对话页共享工具：guardrail 标签（2026-12 审查修复新增的前缀族）。
 * 钉住口径：动态键取值进标签；未知键返回空串（调用方据此不渲染）。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import { isFailedFinal, isTimeoutFinal, guardLabel } from "@/components/chat/chat-shared";

test("guardLabel：越界引用 / 记忆引用 / 时间窗失配把编号带进标签", () => {
  assert.equal(guardLabel("invalid_citation:E9"), "越界引用 E9 已剔除");
  assert.equal(guardLabel("invalid_memory_citation:M3"), "越界记忆引用 M3 已剔除");
  assert.match(guardLabel("time_window_mismatch:E2,E4"), /^引用了时间窗之外的证据：E2,E4$/);
  assert.equal(guardLabel("memory_qa_path"), "由你的历史研究记忆作答");
  assert.equal(guardLabel("stream_interrupted"), "连接中断：回答可能不完整");
  assert.equal(guardLabel("request_failed"), "请求失败");
});

test("guardLabel：未知键返回空串；有编号的已知前缀按族解析", () => {
  assert.equal(guardLabel("totally_unknown"), "");
  assert.match(guardLabel("quote_unverified:2"), /^2 条引文/);
  assert.match(guardLabel("graph_error:RuntimeError"), /^图执行异常：RuntimeError$/);
});

test("guardLabel：Agent 编排（Function Calling / ReAct）的回退与追加提示", () => {
  assert.equal(guardLabel("react_tool_calling_unsupported"), "LLM 端点不支持 Function Calling，已回退查询改写规划");
  assert.equal(guardLabel("react_no_tool_calls"), "模型未给出工具调用，已回退规则规划");
  assert.equal(guardLabel("react_refine:2"), "模型查看工具结果后自主追加检索（第 2 轮）");
  assert.equal(guardLabel("react_refine_stop:2"), "模型复盘：证据已足，不再追加调用");
  assert.equal(guardLabel("react_rejected:1"), "1 次模型调用因参数不合法被拒绝");
});

test("isTimeoutFinal：超时稿不是成功稿，也不该被当成可续跑的图级失败", () => {
  assert.equal(isTimeoutFinal({ answer: "[执行超时]", guardrails: [] }), true);
  assert.equal(isTimeoutFinal({ answer: "x", guardrails: ["timeout"] }), true);
  assert.equal(isFailedFinal({ answer: "[执行超时]", guardrails: [] }), false);
  assert.equal(isFailedFinal({ answer: "[执行失败：X]", guardrails: [] }), true);
  assert.equal(isFailedFinal({ answer: "x", guardrails: ["graph_error:ValueError"] }), true);
  assert.equal(isFailedFinal({ answer: "正常回答", guardrails: [] }), false);
});
