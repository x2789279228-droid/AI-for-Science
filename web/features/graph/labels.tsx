"use client";

/** 图谱展示原语（R14 自 app/graph/page.tsx 逐字迁出）：
 *  节点标签词典（缩写命中 → 冒号前短名 → 前 3 词回退；中文取前 10 字）、
 *  [E#] 证据 chip 文本。角色徽章常量在 graph-constants。 */
import { LABEL_ABBR } from "./graph-constants";

export function nodeLabel(title: string): string {
  const t = title.replace(/\n/g, " ").trim();
  const pre = t.split(":")[0].trim();
  if (t.includes(":") && /^[A-Z][A-Za-z0-9\-+]{1,14}$/.test(pre)) return pre;
  for (const a of LABEL_ABBR) {
    if (t.toLowerCase().includes(a.toLowerCase())) return a;
  }
  const words = t.split(/\s+/).filter(Boolean);
  if (/[\u4e00-\u9fff]/.test(t)) return words.join("").slice(0, 10);
  return words.slice(0, 3).join(" ").slice(0, 20);
}

/** [E#] → 可点击 chip（悬停显示对应锚点信息）。 */
export function EvidenceText({ text, anchors }: { text: string; anchors: Record<string, unknown> }) {
  const parts = text.split(/(\[E\d+\])/g);
  return (
    <p className="gp-evidence">
      {parts.map((p, i) => {
        const m = p.match(/^\[E(\d+)\]$/);
        if (m) {
          const a = anchors[p] as { page?: number; section_path?: string } | undefined;
          return (
            <span key={i} className="chip anchor-chip"
              title={a ? `p${a.page} · §${a.section_path ?? ""}` : "锚点信息"}>
              [E{m[1]}]
            </span>
          );
        }
        return <span key={i}>{p}</span>;
      })}
    </p>
  );
}
