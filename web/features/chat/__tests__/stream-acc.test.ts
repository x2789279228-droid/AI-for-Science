/**
 * features/chat/stream-acc.ts 单元测试（R11：流式状态机纯函数层首次落测）。
 *
 * 运行：cd web && pnpm test:unit
 * 钉住口径：分级作答切分（「未能回答的部分」标题识别，含 markdown 标题/加粗/冒号变体）、
 * 时间线按索引追加的不可变更新、合帧缓冲初始形状。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import { appendTL, emptyAcc, splitUnanswered, type Turn } from "@/features/chat/stream-acc";

const mkTurn = (over: Partial<Turn> = {}): Turn => ({
  question: "q", answer: "", thinking: "", thinkingActive: false,
  trace: [], retrieval: null, final: null, tl: [], ...over,
});

test("splitUnanswered：无小节 → 原文直返（tail=null）", () => {
  assert.deepEqual(splitUnanswered("正文一段，没有小节。"), { main: "正文一段，没有小节。", tail: null });
  assert.deepEqual(splitUnanswered(""), { main: "", tail: null });
  // 含「未能回答」字样但非独立标题行 → 不切
  assert.deepEqual(splitUnanswered("这一部分未能回答的内容见下。"),
    { main: "这一部分未能回答的内容见下。", tail: null });
});

test("splitUnanswered：识别标题行变体（##/**/冒号/前后空白）；tail 自标题行起（原口径）", () => {
  const { main, tail } = splitUnanswered("主体回答。\n## 未能回答的部分\n- 未明确说明：X");
  assert.equal(main, "主体回答。");
  assert.ok(tail?.startsWith("## 未能回答的部分"), "tail 从标题行起");
  assert.ok(tail?.includes("- 未明确说明：X"));
  const bold = splitUnanswered("A\n**未能回答的部分**：\n细节");
  assert.equal(bold.main, "A");
  assert.equal(bold.tail, "**未能回答的部分**：\n细节");
  const nested = splitUnanswered("A\n### 未能回答的部分\nB");
  assert.equal(nested.main, "A");
  assert.equal(nested.tail, "### 未能回答的部分\nB");
  // 首行即标题（^ 分支）
  assert.deepEqual(splitUnanswered("未能回答的部分\nX"), { main: "", tail: "未能回答的部分\nX" });
});

test("appendTL：按索引不可变追加，越界安全", () => {
  const t0 = mkTurn({ tl: [] });
  const t1 = mkTurn({ tl: [] });
  const next = appendTL([t0, t1], 1, "plan", { round: 1, mode: "m", steps: [] });
  assert.equal(next.length, 2);
  assert.equal(next[1].tl.length, 1);
  assert.equal(next[1].tl[0].kind, "plan");
  assert.equal(next[0].tl.length, 0, "其余轮不受影响");
  assert.equal(t1.tl.length, 0, "原数组不被修改");
  const untouched = appendTL([t0], 5, "trace", { node: "n", title: "t", summary: "s", payload: {} });
  assert.equal(untouched.length, 1);
  assert.equal(untouched[0].tl.length, 0, "越界索引为安全 no-op");
});

test("emptyAcc：idx 透传、各缓冲清零、时间戳为 null", () => {
  const a = emptyAcc(3);
  assert.equal(a.idx, 3);
  assert.equal(a.thinking, "");
  assert.equal(a.answer, "");
  assert.equal(a.applied, "");
  assert.equal(a.thinkingActive, false);
  assert.equal(a.thinkStart, null);
  assert.equal(a.answerStart, null);
});
