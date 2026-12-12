"use client";

/** 图谱展示原语（R14 自 app/graph/page.tsx 逐字迁出）：节点标签（纯函数在 node-label.ts，
 *  此处再导出保持原导入面）与 [E#] 证据 chip 文本。角色徽章常量在 graph-constants。 */
export { nodeLabel } from "./node-label";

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
