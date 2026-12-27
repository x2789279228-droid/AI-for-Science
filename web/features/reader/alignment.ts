/**
 * V9 方针：阅读器句级悬停/点击联动（纯逻辑层，可独立单测）。
 *
 * 输入是 translation 接口 / t_delta 事件里的 alignment 载荷（后端 align_sentences）：
 * pairs 的 src_span/dst_span 是相对「该块原文文本」「译文文本」的半开 [起, 止) 字符区间，
 * src/dst 就是对应区间的逐字切片；并组对（n_src 或 n_dst 大于 1）的区间覆盖整组；
 * 单边留空的句落 unmatched_*_spans。
 *
 * 这里只做两件事：①由 alignment 建区间索引（切片覆盖整段文本，含句间间隙）；
 * ②由字符偏移查所属组（pair 下标）。旧数据/开关关（alignment 为 null 或缺 pairs）
 * 一律返回空索引——调用方据此回落到既有整块渲染，界面与现在完全一致。
 */
import type { TranslationAlignment } from "@/lib/api";
import { findInlineMathRanges } from "./inline-math";

/** 对齐作用侧：src=原文文本 / dst=译文文本。 */
export type AlignSide = "src" | "dst";

/** 切片：块文本里的一段（配对句/并组/未对齐句/句间间隙）。 */
export interface AlignSeg {
  start: number; end: number; text: string;
  /** 组号 = pairs 下标（悬停高亮按组号在两侧互查）；null=未对齐句或句间间隙 */
  group: number | null;
  /** 组置信度（未对齐/间隙为 0）；低于 0.5 用更淡的高亮 */
  confidence: number;
  /** 真正落单的句（unmatched_*_spans 命中）；句间间隙不算，不参与悬停联动 */
  unmatched: boolean;
}

/** 联动开关：alignment 为 null/undefined（旧行或开关关）→ 功能静默关闭。
 *  pairs 与 unmatched 区间都为空的载荷（真·无可对齐内容）同样视为关闭——
 *  整块全是未对齐句（pairs 空、unmatched 非空）则开，句子按「未对齐」弱化口径联动。
 *  类型守卫：收窄后调用方可直接把值传给渲染层，无需断言。 */
export function hasAlignment(a: TranslationAlignment | null | undefined): a is TranslationAlignment {
  if (!a) return false;
  const hasPairs = Array.isArray(a.pairs) && a.pairs.length > 0;
  const hasUnmatched = [a.unmatched_src_spans, a.unmatched_dst_spans]
    .some((sp) => Array.isArray(sp) && sp.length > 0);
  return hasPairs || hasUnmatched;
}

/** 半开区间裁剪到 [0, len] 且保证 end > start；畸形载荷（越界/倒序/非数组）直接丢弃。 */
function normSpan(span: unknown, len: number): [number, number] | null {
  if (!Array.isArray(span) || span.length !== 2) return null;
  const s = Math.max(0, Math.min(Number(span[0]) || 0, len));
  const e = Math.max(0, Math.min(Number(span[1]) || 0, len));
  return e > s ? [s, e] : null;
}

/**
 * 由 alignment 建某一侧的区间索引：配对区间（带组号）+ 未对齐句区间，之间的句间间隙
 * （空白等）作为无联动的纯文本切片补齐，保证切片连续覆盖整段文本且互不重叠。
 */
export function buildSideSegments(
  text: string, alignment: TranslationAlignment | null | undefined, side: AlignSide,
): AlignSeg[] {
  const t = String(text ?? "");
  if (!hasAlignment(alignment)) return [];
  const a = alignment!;
  type Raw = { span: [number, number]; group: number | null; confidence: number; unmatched: boolean };
  const raws: Raw[] = [];
  (a.pairs ?? []).forEach((p, i) => {
    const span = normSpan(side === "src" ? p.src_span : p.dst_span, t.length);
    if (span) {
      raws.push({ span, group: i, confidence: Number(p.confidence) || 0, unmatched: false });
    }
  });
  const unmatched = side === "src" ? a.unmatched_src_spans : a.unmatched_dst_spans;
  (Array.isArray(unmatched) ? unmatched : []).forEach((sp) => {
    const span = normSpan(sp, t.length);
    if (span) raws.push({ span, group: null, confidence: 0, unmatched: true });
  });
  raws.sort((x, y) => x.span[0] - y.span[0] || x.span[1] - y.span[1]);

  const segs: AlignSeg[] = [];
  const push = (start: number, end: number, r: Raw | null) => {
    segs.push({
      start, end, text: t.slice(start, end),
      group: r?.group ?? null,
      confidence: r?.confidence ?? 0,
      unmatched: r?.unmatched ?? false,
    });
  };
  let cursor = 0;
  for (const r of raws) {
    const [s, e] = r.span;
    if (s < cursor) continue;                 // 重叠区间：保留先到者（pairs 与 unmatched 理论不相交）
    if (s > cursor) push(cursor, s, null);    // 句间间隙
    push(s, e, r);
    cursor = e;
  }
  if (cursor < t.length) push(cursor, t.length, null);

  const mathRanges = findInlineMathRanges(t);
  if (!mathRanges.length || segs.length < 2) return segs;
  const cutsMath = (b: number) => mathRanges.some(([ms, me]) => ms < b && b < me);

  const out: AlignSeg[] = [];
  let i = 0;
  while (i < segs.length) {
    let j = i + 1;
    while (j < segs.length && cutsMath(segs[j].start)) j++;
    const slice = segs.slice(i, j);
    if (slice.length === 1) {
      out.push(slice[0]);
    } else {
      const first = slice[0];
      const end = slice[slice.length - 1].end;
      out.push({
        start: first.start, end, text: t.slice(first.start, end),
        group: null, confidence: 0, unmatched: false,
      });
    }
    i = j;
  }
  return out;
}

/** 由字符偏移查所属切片（半开口径：start <= offset < end）；索引为空/越界 → null。 */
export function segAt(segs: AlignSeg[], offset: number): AlignSeg | null {
  if (offset < 0) return null;
  return segs.find((s) => offset >= s.start && offset < s.end) ?? null;
}

/** 由字符偏移查所属组（pair 下标）；未对齐句/间隙/索引为空 → null。 */
export function groupAt(segs: AlignSeg[], offset: number): number | null {
  return segAt(segs, offset)?.group ?? null;
}

/** 置信度低于 0.5 → 更淡的高亮（未对齐句不走这条，另有弱化样式）。 */
export function isLowConfidence(confidence: number): boolean {
  return confidence > 0 && confidence < 0.5;
}
