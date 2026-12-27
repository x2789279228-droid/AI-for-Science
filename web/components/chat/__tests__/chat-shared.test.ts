/**
 * 对话页共享工具：guardrail 标签（2026-12 审查修复新增的前缀族）。
 * 钉住口径：动态键取值进标签；未知键返回空串（调用方据此不渲染）。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import {
  AGENT_LABEL, AGENT_OPTIONS, guardLabel, isFailedFinal, isTimeoutFinal,
  lsGet, lsRemove, lsSet, secName,
} from "@/components/chat/chat-shared";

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

test("guardLabel：对比 / 部分回答 / 文档收窄 / Agent 未实装 / 数值待核对 / 预算耗尽等前缀族", () => {
  assert.equal(guardLabel("compare_coverage_low:3"), "对比表命中不足：3 格");
  assert.equal(guardLabel("compare_conflict:2"), "2 个维度双侧数值冲突");
  assert.equal(guardLabel("compare_one_sided:1"), "对比单侧风险：叙述仅覆盖 1 篇");
  assert.equal(
    guardLabel("partial_answer:2/3"),
    "部分回答：2/3 个子问题有据可答，其余如实标注未明确说明",
  );
  assert.equal(guardLabel("doc_scope_pruned"), "未指定文档：已按相关度自动收窄检索范围");
  assert.equal(guardLabel("doc_scope_pruned:3"), "未指定文档：已按相关度自动收窄检索范围");
  assert.equal(guardLabel("agent_unready:writer"), "Agent 未实装降级：writer");
  assert.equal(guardLabel("number_not_in_evidence:2"), "2 条论断数值待核对");
  assert.equal(guardLabel("react_budget_exhausted"), "模型复盘超出时间预算，已停止追加调用");
  assert.equal(guardLabel("react_budget_exhausted:3"), "模型复盘超出时间预算，已停止追加调用");
});

test("guardLabel：精确键表有标签；无冒号 / 前缀不匹配 / 空串回落空串", () => {
  assert.equal(guardLabel("no_citation_found"), "回答无引用锚点");
  assert.equal(guardLabel("invalid_citation_removed"), "无效引用已剔除");
  assert.equal(guardLabel("empty_index"), "索引为空");
  assert.equal(guardLabel("timeout"), "执行超时");
  assert.equal(guardLabel("user_stopped"), "已手动停止生成");
  assert.equal(guardLabel("semantic_judge_skipped"), "语义 judge 跳过（LLM 不可用）");
  assert.equal(guardLabel("semantic_judge_off"), "语义 judge 关闭，论断仅过 L1-L3");
  assert.equal(guardLabel("rerank_degraded"), "Rerank 精排失败，降级为融合排序");
  assert.equal(guardLabel("rerank_not_configured"), "Rerank 未配置，融合排序后截断");
  assert.equal(guardLabel("aspect_judge_applied"), "检索面可答性复核（LLM judge 修正覆盖判定）");
  assert.equal(guardLabel("graph_error"), "");           // 缺冒号 → 不算动态键
  assert.equal(guardLabel("graph_error_extra:1"), "");   // 前缀不匹配
  assert.equal(guardLabel(""), "");
});

test("isTimeoutFinal / isFailedFinal：空 guardrails 与仅单条件命中分支", () => {
  assert.equal(isTimeoutFinal({ answer: "正常", guardrails: [] }), false);
  assert.equal(isTimeoutFinal({ answer: "x", guardrails: ["graph_error:X"] }), false);
  assert.equal(isFailedFinal({ answer: "x", guardrails: ["timeout"] }), false);
  assert.equal(isFailedFinal({ answer: "[执行失败", guardrails: ["timeout"] }), true);
});

test("secName：_front 与空串（含 undefined）归一为前言，其余原样", () => {
  assert.equal(secName("_front"), "前言");
  assert.equal(secName(""), "前言");
  assert.equal(secName(undefined as unknown as string), "前言");
  assert.equal(secName("Introduction"), "Introduction");
  assert.equal(secName("2. Method"), "2. Method");
});

test("AGENT_LABEL / AGENT_OPTIONS：六 Agent 映射与选择器选项齐备（auto 带说明）", () => {
  assert.deepEqual(Object.keys(AGENT_LABEL), ["reader", "compare", "graph", "writer", "viz", "none"]);
  assert.equal(AGENT_LABEL.reader, "Reader · 单篇精读");
  assert.equal(AGENT_LABEL.compare, "Compare · 跨文对比");
  assert.equal(AGENT_LABEL.graph, "Graph · 图谱综述");
  assert.equal(AGENT_LABEL.writer, "Writer · 写作");
  assert.equal(AGENT_LABEL.viz, "Viz · 数据出图");
  assert.equal(AGENT_LABEL.none, "闲聊应答");
  assert.deepEqual(AGENT_OPTIONS.map((o) => o.value), ["auto", "reader", "compare", "graph", "writer", "viz"]);
  assert.equal(AGENT_OPTIONS[0].label, "自动路由");
  assert.equal(AGENT_OPTIONS[0].note, "按问题类型分派");
  assert.ok(AGENT_OPTIONS.every((o) => o.ready === true));
  assert.equal(AGENT_OPTIONS[1].note, "单篇精读");
});

test("localStorage 安全读写再导出：set / get / remove 往返", () => {
  localStorage.clear();
  lsSet("chat_shared_probe", "v1");
  assert.equal(lsGet("chat_shared_probe"), "v1");
  lsRemove("chat_shared_probe");
  assert.equal(lsGet("chat_shared_probe"), null);
});
