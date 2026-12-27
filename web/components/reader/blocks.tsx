"use client";

/** 阅读器块级视图原语（R13 自 reader 页逐字迁出）：
 *  KaTeX 渲染 / 引用 chip（分组逐号）/ 公式块 / 手风琴卡 / 搜索片段高亮。 */
import { Fragment, useMemo, useState } from "react";
import katex from "katex";
import "katex/dist/katex.min.css";
import { copyText } from "@/lib/api";
import { useIsland } from "@/lib/island";
import { Check, ChevronRight } from "@/components/icons";
import { splitInlineMath } from "@/features/reader/inline-math";

function katexHtml(tex: string, display: boolean): string {
  try {
    return katex.renderToString(tex, { displayMode: display, throwOnError: false });
  } catch {
    return `<code>${tex.replace(/</g, "&lt;")}</code>`;
  }
}

/** 行内公式 + 普通文本（不渲染引用 chip）：供双语左栏 cite=false、译文、句级切片与浮窗共用。 */
export function InlineMathText({ text }: { text: string }) {
  const parts = useMemo(() => splitInlineMath(text), [text]);
  return (
    <>
      {parts.map((p, i) => p.type === "math" ? (
        <span key={i} className="rd-inline-math"
          dangerouslySetInnerHTML={{ __html: katexHtml(p.value, false) }} />
      ) : (
        <Fragment key={i}>{p.value}</Fragment>
      ))}
    </>
  );
}

/** [n] / [n, m] 引用标记 chip（正向跳 References，反向由 refsIndex 高亮）；$...$ 始终渲染为公式。 */
export function CitationChips({ text, onCite, highlightRef }: {
  text: string; onCite?: (n: number) => void; highlightRef?: number | null;
}) {
  const parts = useMemo(() => {
    const out: Array<{ math: boolean; value: string }> = [];
    for (const seg of splitInlineMath(text)) {
      if (seg.type === "math") {
        out.push({ math: true, value: seg.value });
      } else {
        for (const sub of seg.value.split(/(\[\d{1,3}(?:[,，]\s*\d{1,3})*\])/g)) {
          if (sub) out.push({ math: false, value: sub });
        }
      }
    }
    return out;
  }, [text]);
  return (
    <>
      {parts.map((p, i) => {
        if (p.math) {
          return <span key={i} className="rd-inline-math"
            dangerouslySetInnerHTML={{ __html: katexHtml(p.value, false) }} />;
        }
        // 分组引用 [13, 14]：逐号渲染独立可点 chip（旧实现只取首个编号，14 既不可点、
        // 反向索引也查不到）；逗号保留为普通文本，单个 [n] 的样式/highlight 语义不变
        const m = p.value.match(/^\[(\d{1,3}(?:[,，]\s*\d{1,3})*)\]$/);
        if (m && onCite) {
          const nums = m[1].split(/[,，]/).map((s) => Number(s.trim()))
            .filter((n) => Number.isFinite(n));
          return (
            <span key={i}>
              {nums.map((n, j) => (
                <Fragment key={j}>
                  {j > 0 ? ", " : null}
                  <span
                    className={`chip anchor-chip clickable${highlightRef === n ? " on" : ""}`}
                    role="button" tabIndex={0}
                    title={`跳转到参考文献 [${n}]`}
                    onClick={() => onCite(n)}
                    onKeyDown={(e) => {
                      if (e.key !== "Enter" && e.key !== " ") return;
                      e.preventDefault();
                      onCite(n);
                    }}>[{n}]</span>
                </Fragment>
              ))}
            </span>
          );
        }
        return <span key={i}>{p.value}</span>;
      })}
    </>
  );
}

/** 公式块：KaTeX 渲染 + LaTeX 复制 + （对照模式）点击联动原文 bbox。 */
export function FormulaBlock({ latex, onLocate }: { latex: string; onLocate?: () => void }) {
  const [copied, setCopied] = useState(false);
  const island = useIsland();
  const html = useMemo(() => katexHtml(latex, true), [latex]);
  return (
    <div className="formula-block">
      <div className="rd-formula-body" dangerouslySetInnerHTML={{ __html: html }} />
      <div className="rd-formula-acts">
        <button type="button" className="mini-btn"
          onClick={() => {
            copyText(latex).then((ok) => {
              if (!ok) throw new Error("clipboard unavailable");
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            }).catch(() => {
              // 此前无 catch：剪贴板不可用时静默失败，用户以为已复制
              island.emit({ key: "rd-copy", kind: "error", title: "复制失败", detail: "剪贴板不可用" });
            });
          }}>
          {copied ? <>已复制 <Check size={12} /></> : "复制 LaTeX"}
        </button>
        {onLocate && (
          <button type="button" className="mini-btn" onClick={onLocate}>
            在原版 PDF 定位 <ChevronRight size={12} />
          </button>
        )}
      </div>
    </div>
  );
}

/** 通用手风琴卡:标题行+计数即触发器,grid-rows 无缝展开(reader 工具页克制档)。 */
export function AccCard({ title, children, defaultOpen = false }: {
  title: React.ReactNode; children: React.ReactNode;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className={`card acc${open ? " open" : ""}`}>
      {/* 触发器是 h2 内的真 <button>（键盘可达 + aria-expanded）；外观沿用标题（reader.css） */}
      <h2 className="acc-trigger">
        <button type="button" className="acc-head-btn" onClick={() => setOpen((v) => !v)}
          aria-expanded={open}>
          {title}<span className="acc-caret"><ChevronRight size={12} /></span>
        </button>
      </h2>
      <div className="acc-body"><div className="acc-inner">{children}</div></div>
    </div>
  );
}

/** D：全文搜索片段高亮（词项 | 分割 + <mark>）。 */
export function markSnippet(snippet: string, q: string) {
  const terms = [...new Set(q.trim().split(/\s+/).filter(Boolean))];
  if (!terms.length) return snippet;
  const escRe = (s: string) => s.replace(/[.*+?${}()|[\]\\]/g, "\\$&");
  const re = new RegExp(`(${terms.map(escRe).join("|")})`, "gi");
  const lower = new Set(terms.map((t) => t.toLowerCase()));
  return snippet.split(re).map((part, i) =>
    lower.has(part.toLowerCase())
      ? <mark key={i} className="rd-hit-mark">{part}</mark>
      : <span key={i}>{part}</span>);
}
