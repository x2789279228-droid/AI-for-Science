/** 图谱节点标签（纯函数，R14 自 app/graph/page.tsx 迁出；labels.tsx 再导出）：
 *  标题特征简称 → 词典缩写命中 → 冒号前短名 → 前 3 个实词回退；中文取前 10 字。 */
import { LABEL_ABBR, LABEL_TAIL_STOP, TITLE_LABELS } from "./graph-constants";

export function nodeLabel(title: string): string {
  const t = title.replace(/\n/g, " ").trim();
  for (const [re, label] of TITLE_LABELS) {
    if (re.test(t)) return label;
  }
  const pre = t.split(":")[0].trim();
  if (t.includes(":") && /^[A-Z][A-Za-z0-9\-+]{1,14}$/.test(pre)) return pre;
  for (const a of LABEL_ABBR) {
    if (t.toLowerCase().includes(a.toLowerCase())) return a;
  }
  const words = t.split(/\s+/).filter(Boolean);
  if (/[\u4e00-\u9fff]/.test(t)) return words.join("").slice(0, 10);
  // 英文：最多 3 个实词、20 字符，按整词截断——不把最后一个词劈成「Understanding Deep L」
  const out: string[] = [];
  let content = 0;
  for (const w of words) {
    const stop = LABEL_TAIL_STOP.has(w.toLowerCase());
    if (!stop && content >= 3) break;
    if (out.length && out.join(" ").length + 1 + w.length > 20) break;
    if (!stop) content += 1;
    out.push(w);
  }
  while (out.length > 1 && LABEL_TAIL_STOP.has(out[out.length - 1].toLowerCase())) out.pop();
  return out.join(" ") || t.slice(0, 20);
}
