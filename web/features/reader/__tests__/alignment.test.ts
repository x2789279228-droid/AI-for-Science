/**
 * features/reader/alignment.ts 单元测试（V9 方针：句级悬停/点击联动的纯逻辑层）。
 *
 * 钉住口径：区间索引（切片连续覆盖整段、含句间间隙）、偏移查所属组、并组整组、
 * 未对齐句弱化口径、畸形区间丢弃、null/缺 pairs（旧行或开关关）→ 功能静默关闭。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import type { TranslationAlignment } from "@/lib/api";
import {
  buildSideSegments, groupAt, hasAlignment, isLowConfidence, segAt,
} from "@/features/reader/alignment";

const s1 = "The model has 110M parameters.";
const s2 = " It was trained on 8 GPUs.";
const SRC = s1 + s2;
const d1 = "该模型有110M参数。";
const d2 = "它在8块GPU上训练。";
const DST = d1 + d2;

/** 一一对应的常规载荷（第二组置信度 0.3 → 低置信档）。 */
const oneToOne: TranslationAlignment = {
  pairs: [
    { src: s1, dst: d1, confidence: 0.9,
      src_span: [0, s1.length], dst_span: [0, d1.length], n_src: 1, n_dst: 1 },
    { src: s2, dst: d2, confidence: 0.3,
      src_span: [s1.length, SRC.length], dst_span: [d1.length, DST.length], n_src: 1, n_dst: 1 },
  ],
  unmatched_src: [], unmatched_dst: [],
  unmatched_src_spans: [], unmatched_dst_spans: [],
  n_src: 2, n_dst: 2, method: "dp",
};

test("hasAlignment：null/undefined/空 pairs（旧行或开关关）→ 关闭；有 pairs → 开", () => {
  assert.equal(hasAlignment(null), false);
  assert.equal(hasAlignment(undefined), false);
  assert.equal(hasAlignment({ ...oneToOne, pairs: [] }), false);
  assert.equal(hasAlignment(oneToOne), true);
});

test("buildSideSegments：null 对齐 → 空索引（功能静默关闭，界面回落整块渲染）", () => {
  assert.deepEqual(buildSideSegments(SRC, null, "src"), []);
  assert.deepEqual(buildSideSegments(DST, undefined, "dst"), []);
  assert.deepEqual(buildSideSegments(SRC, { ...oneToOne, pairs: [] }, "src"), []);
});

test("区间索引：两侧各切出 2 句，文本逐字等于 src/dst 切片，组号按 pairs 下标", () => {
  const srcSegs = buildSideSegments(SRC, oneToOne, "src");
  assert.equal(srcSegs.length, 2);
  assert.deepEqual(srcSegs.map((g) => g.text), [s1, s2]);
  assert.deepEqual(srcSegs.map((g) => g.group), [0, 1]);
  assert.deepEqual(srcSegs.map((g) => g.confidence), [0.9, 0.3]);
  assert.equal(srcSegs.every((g) => !g.unmatched), true);

  const dstSegs = buildSideSegments(DST, oneToOne, "dst");
  assert.deepEqual(dstSegs.map((g) => g.text), [d1, d2]);
  assert.deepEqual(dstSegs.map((g) => g.group), [0, 1]);
});

test("偏移查所属组：同一组号在原文/译文两侧互查即配对（悬停联动的数据基础）", () => {
  const srcSegs = buildSideSegments(SRC, oneToOne, "src");
  const dstSegs = buildSideSegments(DST, oneToOne, "dst");
  assert.equal(groupAt(srcSegs, 5), 0);
  assert.equal(groupAt(srcSegs, s1.length + 1), 1, "第二句起点偏移落到组 1");
  assert.equal(groupAt(dstSegs, 0), 0);
  assert.equal(groupAt(dstSegs, d1.length + 1), 1);
  // 两侧组号一致 → 悬停 src 组 1 高亮 dst 组 1（反之亦然）
  assert.equal(groupAt(srcSegs, 40), groupAt(dstSegs, 15));
  assert.equal(groupAt(srcSegs, -1), null, "负偏移不抛、如实 null");
  assert.equal(segAt(srcSegs, SRC.length + 10), null, "越界偏移 null");
});

test("并组（n_src=2）：组区间覆盖整组 → 原文侧单切片成组，两侧同组号整组联动", () => {
  const merged: TranslationAlignment = {
    pairs: [{
      src: SRC, dst: d1 + d2, confidence: 0.8,
      src_span: [0, SRC.length], dst_span: [0, DST.length], n_src: 2, n_dst: 1,
    }],
    unmatched_src: [], unmatched_dst: [],
    unmatched_src_spans: [], unmatched_dst_spans: [],
    n_src: 2, n_dst: 1, method: "dp",
  };
  const srcSegs = buildSideSegments(SRC, merged, "src");
  assert.equal(srcSegs.length, 1, "并组的 src_span 覆盖两句 → 单切片整组高亮");
  assert.equal(srcSegs[0].group, 0);
  assert.equal(srcSegs[0].text, SRC);
  const dstSegs = buildSideSegments(DST, merged, "dst");
  assert.equal(dstSegs[0].group, 0);
  assert.equal(groupAt(srcSegs, 3), groupAt(dstSegs, 3), "整组内任意偏移都落到同一组");
});

test("未对齐：unmatched_*_spans → group=null + unmatched=true，偏移查组得 null", () => {
  const orphan: TranslationAlignment = {
    pairs: [],
    unmatched_src: [SRC], unmatched_dst: [DST],
    unmatched_src_spans: [[0, SRC.length]], unmatched_dst_spans: [[0, DST.length]],
    n_src: 1, n_dst: 1, method: "dp",
  };
  const srcSegs = buildSideSegments(SRC, orphan, "src");
  const dstSegs = buildSideSegments(DST, orphan, "dst");
  assert.equal(srcSegs.length, 1);
  assert.equal(srcSegs[0].unmatched, true);
  assert.equal(srcSegs[0].group, null);
  assert.equal(dstSegs[0].unmatched, true);
  assert.equal(groupAt(srcSegs, 2), null);
  assert.equal(segAt(dstSegs, 1)?.unmatched, true);
});

test("句间间隙与畸形区间：间隙补成无联动纯文本切片；越界/倒序区间丢弃不抛", () => {
  const src = `前言。${s1}后记。`;
  const mid: TranslationAlignment = {
    pairs: [{ src: s1, dst: d1, confidence: 0.9,
      src_span: [3, 3 + s1.length], dst_span: [0, d1.length], n_src: 1, n_dst: 1 }],
    unmatched_src: [], unmatched_dst: [],
    unmatched_src_spans: [], unmatched_dst_spans: [],
    n_src: 3, n_dst: 1, method: "dp",
  };
  const segs = buildSideSegments(src, mid, "src");
  assert.equal(segs.length, 3, "前隙 + 配对句 + 后隙");
  assert.equal(segs[0].text, "前言。");
  assert.equal(segs[0].group, null);
  assert.equal(segs[0].unmatched, false, "间隙不是未对齐句（不参与悬停弱化）");
  assert.equal(segs[1].group, 0);
  assert.equal(segs[2].text, "后记。");
  // 畸形区间：倒序（起 > 止）直接丢弃；正常 pair 照常保留，尾部补间隙
  const messy: TranslationAlignment = {
    pairs: [
      { src: "x", dst: "x", confidence: 1, src_span: [999, 2], dst_span: [0, 1], n_src: 1, n_dst: 1 },
      { src: s1, dst: d1, confidence: 1, src_span: [0, s1.length], dst_span: [0, d1.length], n_src: 1, n_dst: 1 },
    ],
    unmatched_src: [], unmatched_dst: [],
    unmatched_src_spans: [[SRC.length, 0]],           // 倒序 → 丢弃
    unmatched_dst_spans: [], n_src: 2, n_dst: 1, method: "dp",
  };
  const segs2 = buildSideSegments(SRC, messy, "src");
  assert.deepEqual(segs2.map((g) => [g.start, g.end]), [[0, s1.length], [s1.length, SRC.length]]);
  assert.deepEqual(segs2.map((g) => g.group), [1, null]);
  assert.equal(segs2.every((g) => !g.unmatched), true, "唯一一条 unmatched 已随倒序区间被丢弃");
});

test("isLowConfidence：低于 0.5 → true；0.5 及以上 / 未对齐的 0 → false（不把落单当低置信）", () => {
  assert.equal(isLowConfidence(0.3), true);
  assert.equal(isLowConfidence(0.49), true);
  assert.equal(isLowConfidence(0.5), false);
  assert.equal(isLowConfidence(0.9), false);
  assert.equal(isLowConfidence(0), false);
});

test("防切断公式：旧 alignment 切在 $...$ 内部时合并切片，拼接逐字不变且不切碎公式", () => {
  const text = "Let $x _ { t }$ be input. Next $y _ { i }$ is output.";
  // 人为构造两个切在公式内部的 pair 区间（模拟旧分句在公式内断开）
  const p1End = text.indexOf("x _ { t }$") + 2; // 切在 x _ 与 { t } 之间
  const cut = p1End;
  const align: TranslationAlignment = {
    pairs: [
      { src: text.slice(0, cut), dst: "d0", confidence: 0.9,
        src_span: [0, cut], dst_span: [0, 2], n_src: 1, n_dst: 1 },
      { src: text.slice(cut), dst: "d1", confidence: 0.8,
        src_span: [cut, text.length], dst_span: [2, 4], n_src: 1, n_dst: 1 },
    ],
    unmatched_src: [], unmatched_dst: [],
    unmatched_src_spans: [], unmatched_dst_spans: [],
    n_src: 2, n_dst: 2, method: "dp",
  };
  const segs = buildSideSegments(text, align, "src");
  assert.equal(segs.map((s) => s.text).join(""), text, "合并后拼接逐字等于原文");
  for (let i = 1; i < segs.length; i++) assert.equal(segs[i].start, segs[i - 1].end, "连续无重叠");
  // 任意两个 $ 之间不允许存在切片边界（即边界绝不在一对 $ 之间）
  for (const s of segs) {
    for (const boundary of [s.start, s.end]) {
      const before = text.slice(0, boundary);
      const openDollars = (before.match(/(?<!\\)\$/g) ?? []).length;
      assert.equal(openDollars % 2, 0, `切片边界 ${boundary} 不得落在 $...$ 内`);
    }
  }
});

test("防切断公式：合并跨越公式的相邻切片时落成中性段（不高亮也不弱化），文本不变", () => {
  const text = "Use $\\epsilon \\sim \\mathcal{N}(0, I)$ here.";
  const cut = text.indexOf("mathcal") + 3;
  const mk = (spans: Array<[number, number]>, pairsMeta: Array<[string, string]>): TranslationAlignment => ({
    pairs: pairsMeta.map(([s, d], i) => ({
      src: s, dst: d, confidence: 0.9,
      src_span: spans[i], dst_span: [0, d.length], n_src: 1, n_dst: 1,
    })),
    unmatched_src: [], unmatched_dst: [], unmatched_src_spans: [], unmatched_dst_spans: [],
    n_src: 2, n_dst: 2, method: "dp",
  });
  const segs = buildSideSegments(text, mk([[0, cut], [cut, text.length]], [["a", "b"], ["c", "d"]]), "src");
  assert.equal(segs.length, 1);
  assert.equal(segs[0].group, null);
  assert.equal(segs[0].unmatched, false);
  assert.equal(segs[0].text, text);
});
