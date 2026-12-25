"use client";

/** 阅读器五视图（R13 自 reader 页逐字迁出）：pdf / compare / pdf-bilingual /
 *  text / bilingual。块渲染函数（renderBlockBody/renderTextBlocks）由编排层以
 *  prop 传入（闭包承载阅读顺序开关/引用 chip/批注层），本文件只承载布局与
 *  pdf-bilingual 双向联动 JSX。 */
import PdfAnchored from "@/components/PdfAnchored";
import type { Annotation } from "@/lib/annotations";
import type { DisplayBlock, ViewMode } from "@/features/reader/docir-types";
import type { TranslationEntry } from "@/lib/api";
import { fidelityTip, needsFidelityCheck } from "@/features/reader/fidelity";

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

export interface ReaderPanesProps {
  id: string;
  view: ViewMode;
  page: number;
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
  return (
    <>
      {p.view === "pdf" ? (
        <div className="card rd-pane rd-pane-pdf">
          <PdfAnchored paperId={p.id} page={p.page}
            highlights={p.annos.filter((a) => a.page === p.page)}
            bbox={focus}
            width={p.immersive ? 880 : 680} onMouseUp={p.onTextMouseUp} />
        </div>
      ) : p.view === "compare" ? (
        <div className="grid rd-grid">
          <div className="card rd-pane">
            <h2 className="rd-pane-head">原版 PDF（p{p.page}）</h2>
            <PdfAnchored paperId={p.id} page={p.page}
              highlights={p.annos.filter((a) => a.page === p.page)}
              bbox={focus}
              width={480} onMouseUp={p.onTextMouseUp} />
          </div>
          <div className="card rd-pane" ref={p.textPaneRef} onMouseUp={p.onTextMouseUp}
            onScroll={p.onScrollTrack}>
            <h2 className="rd-pane-head">结构化文本（DocIR）{p.focusBbox ? " · 公式已联动定位" : ""}</h2>
            {p.renderTextBlocks(true)}
          </div>
        </div>
      ) : p.view === "pdf-bilingual" ? (
        <div className="grid rd-grid">
          <div className="card rd-pane">
            <h2 className="rd-pane-head">原版 PDF（p{p.page}）{p.focusBbox ? " · 已锚定滚动块" : " · 右栏滚动自动锚定"}</h2>
            <PdfAnchored paperId={p.id} page={p.page}
              bbox={p.focusBbox?.length === 4 ? p.focusBbox : undefined}
              width={480} onMouseUp={p.onTextMouseUp}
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
            <h2 className="rd-pane-head rd-pane-sticky">
              译文（第 {p.page} 页 · 点击块锚定 PDF）
            </h2>
            {p.blocks.map((b) => {
              const t = p.trans[b.id];
              return (
                <div key={b.id} data-bid={b.id}
                  className={`block-item rd-bi-block${p.flashBid === b.id ? " flash" : ""}${t ? "" : " rd-block-dim"}`}
                  role="button" tabIndex={0}
                  onClick={() => { if (b.bbox?.length === 4) p.setFocusBbox(b.bbox); p.flash(b.id); }}
                  onKeyDown={(e) => {
                    if (e.key !== "Enter" && e.key !== " ") return;
                    e.preventDefault();
                    if (b.bbox?.length === 4) p.setFocusBbox(b.bbox);
                    p.flash(b.id);
                  }}>
                  {b.type === "formula" ? (
                    <p className="kv">（公式块不翻译 · 原样见左栏 PDF）</p>
                  ) : t ? (
                    <p className={t.format_ok ? undefined : "rd-tr-warn"}>
                      {t.text}
                      {!t.format_ok && <span className="chip warn rd-tr-chip">占位符校验未过 · 已回退原文</span>}
                      <FidelityBadge entry={t} />
                    </p>
                  ) : (
                    /* Round4 对齐修复：未译块显示原文（dimmed）而非空壳占位——
                       右栏空壳使两侧块高结构悬殊（实测 22px vs 202px），块级
                       滚动同步的量化误差被放大；渲染原文后两侧逐块等高对齐 */
                    <p className="kv" title="未翻译（点上方「翻译本页」）——暂显原文">
                      {b.text}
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
            {p.blocks.map((b) => (
              <div key={b.id} data-bid={b.id}
                className={`block-item${p.flashBid === b.id ? " flash" : ""}`}
                onMouseEnter={(e) => p.onBlockEnter(e, b.id)}
                onMouseLeave={p.onBlockLeave}>
                {p.renderBlockBody(b, false)}
              </div>
            ))}
            {p.blocks.length === 0 && <p className="kv">本页无内容。</p>}
          </div>
          <div className="card rd-pane" ref={p.zhPaneRef}>
            <h2 className="rd-pane-head rd-pane-sticky">译文（block 级对齐）</h2>
            {p.blocks.map((b) => {
              const t = p.trans[b.id];
              return (
                <div key={b.id} data-bid={b.id}
                  className={`block-item${t ? "" : " rd-block-pending"}`}>
                  {b.type === "formula" ? (
                    <p className="kv">（公式块不翻译 · KaTeX 见左栏）</p>
                  ) : t ? (
                    <p className={t.format_ok ? undefined : "rd-tr-warn"}>
                      {t.text}
                      {!t.format_ok && <span className="chip warn rd-tr-chip">占位符校验未过 · 已回退原文</span>}
                      <FidelityBadge entry={t} />
                    </p>
                  ) : (
                    /* Round4 对齐修复：未译块显示原文（dimmed）而非空壳占位——
                       右栏空壳使两侧块高结构悬殊（实测 22px vs 202px），块级
                       滚动同步的量化误差被放大；渲染原文后两侧逐块等高对齐 */
                    <p className="kv" title="未翻译（点上方「翻译本页」）——暂显原文">
                      {b.text}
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
