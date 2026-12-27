"use client";

/** 阅读器五视图（R13 自 reader 页逐字迁出）：pdf / compare / pdf-bilingual /
 *  text / bilingual。块渲染函数（renderBlockBody/renderTextBlocks）由编排层以
 *  prop 传入（闭包承载阅读顺序开关/引用 chip/批注层），本文件只承载布局与
 *  pdf-bilingual 双向联动 JSX。V9：双语视图另承载句级悬停/点击联动（alignment.ts）。 */
import { useEffect, useMemo, useState } from "react";
import PdfAnchored from "@/components/PdfAnchored";
import PdfScroller, { type PdfScrollerHandle } from "@/components/reader/PdfScroller";
import type { Annotation } from "@/lib/annotations";
import type { DisplayBlock, ViewMode } from "@/features/reader/docir-types";
import type { TranslationAlignment, TranslationEntry } from "@/lib/api";
import { fidelityTip, needsFidelityCheck } from "@/features/reader/fidelity";
import {
  buildSideSegments, hasAlignment, isLowConfidence, type AlignSide,
} from "@/features/reader/alignment";
import { FormulaBlock, InlineMathText } from "@/components/reader/blocks";

/** V9 保真「待核对」小标（O2）：只在 fidelity_ok === false（high 级警告）时出现；
 *  悬浮提示列出具体警告；旧行 / 开关关（null）不显示。 */
function FidelityBadge({ entry }: { entry: TranslationEntry }) {
  if (!needsFidelityCheck(entry)) return null;
  return (
    <span className="chip warn rd-tr-chip rd-fidelity-badge" data-testid="fidelity-check"
      title={fidelityTip(entry)}>
      待核对
    </span>
  );
}

/** V9 句级联动的一次悬停/点选状态：组号（null=未对齐句）+ 组置信度 + 触发段 key。 */
interface AlignHover { group: number | null; conf: number; selfKey: string; }

/** V9 句级联动段列（双语视图）：按 alignment 区间切片渲染成可悬停/点选句段——悬停或点击
 *  一侧的句 → 组对整组（含并组）两侧同时高亮；置信度 <0.5 用更淡的高亮；未对齐句悬停只
 *  弱化它自己；句间间隙不联动。区间索引由 alignment.ts 纯函数构建（旧行/开关关不会进入
 *  本组件——调用方先经 hasAlignment 收窄）。 */
function AlignSegSpans({ text, alignment, side, hover, onHover }: {
  text: string; alignment: TranslationAlignment; side: AlignSide;
  hover: AlignHover | null; onHover: (h: AlignHover | null) => void;
}) {
  const segs = useMemo(() => buildSideSegments(text, alignment, side), [text, alignment, side]);
  // 兜底：区间全部畸形被丢弃时回落整段渲染（宁可没有联动，不能丢正文/裸公式）
  if (!segs.length) return <InlineMathText text={text} />;
  return (
    <>
      {segs.map((s, i) => {
        const key = `${side}${i}`;
        // 句间间隙（空白等）：无组号也未落单 → 不挂联动，但仍渲染行内公式
        if (!s.unmatched && s.group == null) {
          return <span key={key}><InlineMathText text={s.text} /></span>;
        }
        const self = s.unmatched && hover?.selfKey === key;
        const inGroup = s.group != null && hover?.group === s.group;
        const cls = self ? "rd-align-unmatched"
          : inGroup ? (isLowConfidence(hover!.conf) ? "rd-align-low" : "rd-align-on") : "";
        const mark: AlignHover = { group: s.group, conf: s.confidence, selfKey: key };
        return (
          <span key={key} data-align-seg={key}
            data-group={s.group != null ? String(s.group) : undefined}
            data-unaligned={s.unmatched ? "1" : undefined}
            className={cls || undefined}
            onMouseEnter={() => onHover(mark)}
            onMouseLeave={() => onHover(null)}
            onClick={() => onHover(mark)}>
            <InlineMathText text={s.text} />
          </span>
        );
      })}
    </>
  );
}

export interface ReaderPanesProps {
  id: string;
  view: ViewMode;
  page: number;
  pageCount: number;
  blocks: DisplayBlock[];
  immersive: boolean;
  annos: Annotation[];
  bbox: number[] | undefined;
  focusBbox: number[] | undefined;
  setFocusBbox: (bbox: number[] | undefined) => void;
  onTextMouseUp: () => void;
  textPaneRef: React.MutableRefObject<HTMLDivElement | null>;
  origPaneRef: React.MutableRefObject<HTMLDivElement | null>;
  zhPaneRef: React.MutableRefObject<HTMLDivElement | null>;
  pdfBiPaneRef: React.MutableRefObject<HTMLDivElement | null>;
  pdfScrollerRef: React.MutableRefObject<PdfScrollerHandle | null>;
  onPageChange: (page: number) => void;
  onPageStep: (dir: 1 | -1) => void;
  onScrollTrack: () => void;
  flashBid: string | null;
  flash: (bid: string) => void;
  trans: Record<string, TranslationEntry>;
  onBlockEnter: (e: React.MouseEvent, bid: string) => void;
  onBlockLeave: () => void;
  renderBlockBody: (b: DisplayBlock, cite: boolean) => React.ReactNode;
  renderTextBlocks: (cite: boolean) => React.ReactNode;
}

export default function ReaderPanes(p: ReaderPanesProps) {
  const resolved = p.bbox ?? p.focusBbox;
  const focus = resolved?.length === 4 ? resolved : undefined;
  // V9：双语视图句级联动状态（悬停/点选的组号；其它视图不读它）
  const [alignHover, setAlignHover] = useState<AlignHover | null>(null);
  // PDF↔译文 左栏 PDF 宽度占比（默认 60%），持久化到 localStorage
  const [pdfRatio, setPdfRatio] = useState<50 | 60 | 70>(60);
  useEffect(() => {
    try {
      const saved = Number(window.localStorage.getItem("rd-pdf-bi-ratio"));
      if (saved === 50 || saved === 60 || saved === 70) setPdfRatio(saved);
    } catch { /* 隐私模式等不可写场景忽略 */ }
  }, []);
  const choosePdfRatio = (r: 50 | 60 | 70) => {
    setPdfRatio(r);
    try { window.localStorage.setItem("rd-pdf-bi-ratio", String(r)); } catch { /* ignore */ }
  };
  return (
    <>
      {p.view === "pdf" ? (
        <div className="card rd-pane rd-pane-pdf">
          <PdfScroller ref={p.pdfScrollerRef} paperId={p.id} page={p.page}
            totalPages={p.pageCount} onPageChange={p.onPageChange}
            onMouseUp={p.onTextMouseUp}
            annotations={p.annos} bbox={focus} bboxPage={p.page} />
        </div>
      ) : p.view === "compare" ? (
        <div className="grid rd-grid">
          <div className="card rd-pane">
            <h2 className="rd-pane-head">原版 PDF（p{p.page}）</h2>
            <PdfAnchored paperId={p.id} page={p.page}
              highlights={p.annos.filter((a) => a.page === p.page)}
              bbox={focus}
              onMouseUp={p.onTextMouseUp} />
          </div>
          <div className="card rd-pane" ref={p.textPaneRef} onMouseUp={p.onTextMouseUp}
            onScroll={p.onScrollTrack}>
            <h2 className="rd-pane-head">结构化文本（DocIR）{p.focusBbox ? " · 公式已联动定位" : ""}</h2>
            {p.renderTextBlocks(true)}
          </div>
        </div>
      ) : p.view === "pdf-bilingual" ? (
        <div className={`grid rd-grid rd-grid-pdf-bi rd-pdf-ratio-${pdfRatio}`}>
          <div className="card rd-pane rd-pane-bi-pdf">
            <h2 className="rd-pane-head rd-bi-pdf-head">
              <span className="rd-bi-head-text">原版 PDF（p{p.page}）{p.focusBbox ? " · 已锚定滚动块" : " · 右栏滚动自动锚定"}</span>
              <span className="rd-bi-nav rd-pdf-ratio" role="group" aria-label="PDF 宽度占比">
                {([50, 60, 70] as const).map((r) => (
                  <button key={r} type="button" className="mini-btn rd-ratio-btn"
                    aria-pressed={pdfRatio === r} title={`PDF 占 ${r}% · 译文占 ${100 - r}%`}
                    onClick={() => choosePdfRatio(r)}>{r}%</button>
                ))}
              </span>
            </h2>
            <PdfScroller ref={p.pdfScrollerRef} paperId={p.id} page={p.page}
              totalPages={p.pageCount} onPageChange={p.onPageChange}
              bbox={p.focusBbox?.length === 4 ? p.focusBbox : undefined}
              bboxPage={p.page}
              onMouseUp={p.onTextMouseUp}
              annotations={p.annos}
              blocks={p.blocks.map((b) => ({ id: b.id, bbox: b.bbox ?? [] }))}
              onBlockClick={(bid) => {
                // Round4 反向联动：点 PDF 块热点 → 右栏译文滚动定位 + 闪高亮
                p.pdfBiPaneRef.current?.querySelector(`[data-bid="${bid}"]`)
                  ?.scrollIntoView({ block: "center", behavior: "smooth" });
                p.flash(bid);
              }} />
          </div>
          <div className="card rd-pane" ref={p.pdfBiPaneRef} onMouseUp={p.onTextMouseUp}
            onScroll={p.onScrollTrack}>
            <h2 className="rd-pane-head rd-pane-sticky rd-bi-head">
              <span className="rd-bi-head-text">译文（第 {p.page} 页 · 点击块锚定 PDF）</span>
              <span className="rd-bi-nav">
                <button type="button" className="mini-btn" data-testid="bi-prev-page"
                  disabled={p.page <= 1} onClick={() => p.onPageStep(-1)}
                  aria-label="译文上一页" title="上一页（左栏 PDF 同步滚动）">上一页</button>
                <button type="button" className="mini-btn" data-testid="bi-next-page"
                  disabled={p.page >= p.pageCount} onClick={() => p.onPageStep(1)}
                  aria-label="译文下一页" title="下一页（左栏 PDF 同步滚动）">下一页</button>
              </span>
            </h2>
            {p.blocks.map((b) => {
              const t = p.trans[b.id];
              return (
                <div key={b.id} data-bid={b.id}
                  className={`block-item rd-bi-block${p.flashBid === b.id ? " flash" : ""}${t || b.type === "formula" ? "" : " rd-block-dim"}`}
                  role="button" tabIndex={0}
                  onClick={() => { if (b.bbox?.length === 4) p.setFocusBbox(b.bbox); p.flash(b.id); }}
                  onKeyDown={(e) => {
                    if (e.key !== "Enter" && e.key !== " ") return;
                    e.preventDefault();
                    if (b.bbox?.length === 4) p.setFocusBbox(b.bbox);
                    p.flash(b.id);
                  }}>
                  {b.type === "formula" && b.latex ? (
                    <FormulaBlock latex={b.latex} />
                  ) : b.type === "formula" ? (
                    <p className="kv">（公式块不翻译 · 原样见左栏 PDF）</p>
                  ) : t ? (
                    <p className={t.format_ok ? undefined : "rd-tr-warn"}>
                      <InlineMathText text={t.text} />
                      {!t.format_ok && <span className="chip warn rd-tr-chip">占位符校验未过 · 已回退原文</span>}
                      <FidelityBadge entry={t} />
                    </p>
                  ) : (
                    /* Round4 对齐修复：未译块显示原文（dimmed）而非空壳占位——
                       右栏空壳使两侧块高结构悬殊（实测 22px vs 202px），块级
                       滚动同步的量化误差被放大；渲染原文后两侧逐块等高对齐 */
                    <p className="kv" title="未翻译（点上方「翻译本页」）——暂显原文">
                      <InlineMathText text={b.text} />
                    </p>
                  )}
                </div>
              );
            })}
            {p.blocks.length === 0 && <p className="kv">本页无内容。</p>}
          </div>
        </div>
      ) : p.view === "text" ? (
        <div className="card rd-pane" ref={p.textPaneRef} onMouseUp={p.onTextMouseUp}
          onScroll={p.onScrollTrack}>
          {p.renderTextBlocks(true)}
        </div>
      ) : (
        <div className="grid rd-grid">
          <div className="card rd-pane" ref={p.origPaneRef} onMouseUp={p.onTextMouseUp}
            onScroll={p.onScrollTrack}>
            <h2 className="rd-pane-head rd-pane-sticky">原文</h2>
            {p.blocks.map((b) => {
              const al = p.trans[b.id]?.alignment;
              return (
                <div key={b.id} data-bid={b.id}
                  className={`block-item${p.flashBid === b.id ? " flash" : ""}`}
                  onMouseEnter={(e) => p.onBlockEnter(e, b.id)}
                  onMouseLeave={p.onBlockLeave}>
                  {b.type !== "formula" && hasAlignment(al) ? (
                    /* V9：该块带句级对齐 → 原文按区间切片渲染（悬停/点选联动译文句）；
                       旧行/开关关走 renderBlockBody，与既有界面完全一致 */
                    <p>
                      <AlignSegSpans side="src" text={b.text} alignment={al}
                        hover={alignHover} onHover={setAlignHover} />
                    </p>
                  ) : p.renderBlockBody(b, false)}
                </div>
              );
            })}
            {p.blocks.length === 0 && <p className="kv">本页无内容。</p>}
          </div>
          <div className="card rd-pane" ref={p.zhPaneRef}>
            <h2 className="rd-pane-head rd-pane-sticky">译文（block 级对齐）</h2>
            {p.blocks.map((b) => {
              const t = p.trans[b.id];
              return (
                <div key={b.id} data-bid={b.id}
                  className={`block-item${t || b.type === "formula" ? "" : " rd-block-pending"}`}>
                  {b.type === "formula" && b.latex ? (
                    <FormulaBlock latex={b.latex} />
                  ) : b.type === "formula" ? (
                    <p className="kv">（公式块不翻译 · KaTeX 见左栏）</p>
                  ) : t ? (
                    <p className={t.format_ok ? undefined : "rd-tr-warn"}>
                      {hasAlignment(t.alignment) ? (
                        /* V9：译文句切片（组对高亮与原文侧共用同一状态）——
                           「待核对」小标等既有小标跟在句段之后，不受影响 */
                        <AlignSegSpans side="dst" text={t.text} alignment={t.alignment}
                          hover={alignHover} onHover={setAlignHover} />
                      ) : <InlineMathText text={t.text} />}
                      {!t.format_ok && <span className="chip warn rd-tr-chip">占位符校验未过 · 已回退原文</span>}
                      <FidelityBadge entry={t} />
                    </p>
                  ) : (
                    /* Round4 对齐修复：未译块显示原文（dimmed）而非空壳占位——
                       右栏空壳使两侧块高结构悬殊（实测 22px vs 202px），块级
                       滚动同步的量化误差被放大；渲染原文后两侧逐块等高对齐 */
                    <p className="kv" title="未翻译（点上方「翻译本页」）——暂显原文">
                      <InlineMathText text={b.text} />
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </>
  );
}
