/** 中英对照导出拼装（R12 自 reader 页 exportDoc 逐字迁出，模块三 G）：
 *  MD/HTML 两种形态的全文拼装（公式保留 LaTeX 英文；已译块附对照）。
 *  纯字符串拼装——取数/确认/下载编排留在页面。 */
import type { Block } from "./docir-types";
import type { TranslationEntry } from "@/lib/api";
import { fidelityTip, needsFidelityCheck } from "./fidelity";

export interface ExportTable { id: string; page: number; markdown: string }

export interface BuiltDoc {
  content: string;
  mime: string;
  ext: string;             // zh-en.md / en-zh.html …（下载扩展名）
}

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/** fmt + 方向 → 文件名扩展与对照标签（md/html 共用）。 */
export function pairLabelOf(transLang: "zh" | "en"): string {
  return transLang === "zh" ? "中英对照" : "英中对照";
}

export function buildBilingualDoc(
  fmt: "md" | "html",
  ctx: {
    title: string;
    blocks: Block[];
    tables: ExportTable[];
    trans: Record<string, TranslationEntry>;
    transLang: "zh" | "en";
    stamp: string;
  },
): BuiltDoc {
  const { title, blocks: allBlocks, tables: allTables, trans, transLang, stamp } = ctx;
  const pairLabel = pairLabelOf(transLang);
  if (fmt === "md") {
    const lines: string[] = [`# ${title}`, "",
      `> ${pairLabel}导出（公式/代码保留英文 LaTeX；未译块仅原文）· ${stamp}`, ""];
    for (const b of allBlocks) {
      if (b.type === "heading") { lines.push(`## ${b.text}`, ""); continue; }
      if (b.type === "formula") { lines.push(`$$${b.latex ?? b.text}$$`, ""); continue; }
      lines.push(b.text, "");
      const t = trans[b.id];
      if (t) {
        lines.push(`> ${t.text}`, "");
        if (needsFidelityCheck(t)) lines.push(`> ⚠ ${fidelityTip(t)}`, "");
      }
    }
    if (allTables.length) {
      lines.push(`## 附：表格（${allTables.length}）`, "");
      for (const t of allTables) lines.push(`### 表 ${t.id}（p${t.page + 1}）`, "", t.markdown, "");
    }
    return {
      content: lines.join("\n"),
      mime: "text/markdown;charset=utf-8",
      ext: transLang === "zh" ? "zh-en.md" : "en-zh.md",
    };
  }
  const parts: string[] = [
    "<!DOCTYPE html><html lang=\"zh\"><head><meta charset=\"utf-8\">",
    `<title>${esc(title)} · ${pairLabel}</title></head>`,
    "<body style=\"max-width:820px;margin:24px auto;font-family:system-ui,sans-serif;line-height:1.7;color:#222\">",
    `<h1>${esc(title)}</h1>`,
    `<p style="color:#888;font-size:13px">${pairLabel}导出 · 公式以 LaTeX 源码（$…$）保留英文 · ${stamp}</p>`,
  ];
  for (const b of allBlocks) {
    if (b.type === "heading") { parts.push(`<h2>${esc(b.text)}</h2>`); continue; }
    if (b.type === "formula") {
      parts.push(`<pre style="background:#f6f8fa;padding:8px 12px;border-radius:6px;overflow-x:auto">$$${esc(b.latex ?? b.text)}$$</pre>`);
      continue;
    }
    parts.push(`<p>${esc(b.text)}</p>`);
    const t = trans[b.id];
    if (t) {
      parts.push(`<blockquote style="border-left:3px solid #2563eb;margin:4px 0;padding:2px 12px;color:#444">${esc(t.text)}</blockquote>`);
      if (needsFidelityCheck(t)) {
        parts.push(`<p style="color:#b45309;font-size:12px">⚠ ${esc(fidelityTip(t))}</p>`);
      }
    }
  }
  for (const t of allTables) {
    parts.push(`<h3>表 ${esc(t.id)}（p${t.page + 1}）</h3>`,
      `<pre style="background:#f6f8fa;padding:8px 12px;border-radius:6px;overflow-x:auto">${esc(t.markdown)}</pre>`);
  }
  parts.push("</body></html>");
  return {
    content: parts.join("\n"),
    mime: "text/html;charset=utf-8",
    ext: transLang === "zh" ? "zh-en.html" : "en-zh.html",
  };
}

/** 下载文件名清洗（同 exportDoc 原实现：非法字符转下划线、截 60）。 */
export function downloadName(title: string, ext: string): string {
  return `${title.replace(/[\\/:*?"<>|]/g, "_").slice(0, 60)}.${ext}`;
}
