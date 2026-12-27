/**
 * 阅读器行内公式拆分与规范化（纯 TS，供组件与句级对齐共用）。
 *
 * 数据契约：原文/译文字符串里的公式以 `$...$`（或单行 `$$...$$`）出现——
 * 后端 translate.protect 在送 LLM 前保护公式、restore 时原样回填含 `$` 的文本。
 * 渲染层只负责把定界符内的 TeX 交给 KaTeX，绝不改动原字符串长度/偏移。
 */

export interface InlineMathPart {
  type: "text" | "math";
  /** math 段为去掉定界符的 TeX；text 段为原文逐字切片 */
  value: string;
}

function isEscaped(s: string, pos: number): boolean {
  let slashes = 0;
  for (let i = pos - 1; i >= 0 && s[i] === "\\"; i--) slashes++;
  return slashes % 2 === 1;
}

function isSpace(ch: string | undefined): boolean {
  return ch === undefined || /\s/.test(ch);
}

function isDigit(ch: string | undefined): boolean {
  return ch !== undefined && ch >= "0" && ch <= "9";
}

/**
 * 找出字符串内数学区间的字符范围 `[start, end)`（含 `$` 定界符，互不重叠）。
 * 规则：不跨换行、忽略转义 `\$`；首尾不紧贴空白；闭合 `$` 后不紧跟数字，
 * 以避免把 `$5 and $10` 这类金额当作公式。未闭合的 `$` 按普通文本处理。
 */
export function findInlineMathRanges(text: string): Array<[number, number]> {
  const s = String(text ?? "");
  const ranges: Array<[number, number]> = [];
  let i = 0;
  while (i < s.length) {
    if (s[i] !== "$" || isEscaped(s, i)) { i++; continue; }

    // 单行 $$...$$：只与同一行下一个未转义 $$ 配对
    if (s[i + 1] === "$") {
      let j = i + 2;
      while (j < s.length - 1) {
        if (s[j] === "\n") break;
        if (s[j] === "$" && s[j + 1] === "$" && !isEscaped(s, j)) break;
        j++;
      }
      if (j < s.length - 1 && s[j] === "$" && s[j + 1] === "$") {
        const inner = s.slice(i + 2, j);
        if (inner.trim() && !isSpace(s[i + 2]) && !isSpace(s[j - 1])) {
          ranges.push([i, j + 2]);
          i = j + 2;
          continue;
        }
      }
      i += 2;
      continue;
    }

    // 单个 $：以第一个未转义的非 $$ 美元号为候选闭合点，不跨过候选吞字
    if (isSpace(s[i + 1])) { i++; continue; }
    let j = i + 1;
    while (j < s.length) {
      if (s[j] === "\n") break;
      if (s[j] === "$" && !isEscaped(s, j)) {
        if (s[j + 1] === "$") { j += 2; continue; }
        break;
      }
      j++;
    }
    if (j < s.length && s[j] === "$" && s[j + 1] !== "$") {
      const inner = s.slice(i + 1, j);
      if (inner.trim() && !isSpace(s[j - 1]) && !isDigit(s[j + 1])) {
        ranges.push([i, j + 1]);
        i = j + 1;
        continue;
      }
      // `$5 ... $10`：闭合候选后紧跟数字，连候选一起跳过，避免拿第二个 $ 当新开头
      i = isDigit(s[j + 1]) ? j + 1 : i + 1;
      continue;
    }
    i++;
  }
  return ranges;
}

/** 行内展示规范化：去掉 MinerU 常加的 `\scriptstyle` 前缀（否则行内公式缩成 0.7 倍小字）。 */
export function normalizeInlineTex(tex: string): string {
  const raw = String(tex ?? "").trim();
  return raw.replace(/^\\scriptstyle\b/, "").trim() || raw;
}

/** 图注/摘要预览截断：若截点落在行内公式区间内部则退到公式起点前，避免留下半个未闭合 $。 */
export function truncateInlineMathSafe(text: string, maxLen: number): string {
  const s = String(text ?? "");
  if (maxLen <= 0) return "";
  if (s.length <= maxLen) return s;
  const inside = findInlineMathRanges(s).find(([ms, me]) => ms < maxLen && maxLen < me);
  return s.slice(0, inside ? inside[0] : maxLen).trimEnd();
}

/** 把一段文本切成普通文本与行内公式交替的片段（仅展示层使用，拼接原文不等于去掉 `$` 前的串）。 */
export function splitInlineMath(text: string): InlineMathPart[] {
  const s = String(text ?? "");
  const ranges = findInlineMathRanges(s);
  if (!ranges.length) return s ? [{ type: "text", value: s }] : [];
  const parts: InlineMathPart[] = [];
  let last = 0;
  for (const [start, end] of ranges) {
    if (start > last) parts.push({ type: "text", value: s.slice(last, start) });
    const raw = s.slice(start, end);
    const isDouble = raw.startsWith("$$") && raw.endsWith("$$") && raw.length >= 4;
    const inner = raw.slice(isDouble ? 2 : 1, isDouble ? -2 : -1);
    parts.push({ type: "math", value: normalizeInlineTex(inner) });
    last = end;
  }
  if (last < s.length) parts.push({ type: "text", value: s.slice(last) });
  return parts;
}
