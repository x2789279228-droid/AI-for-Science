"use client";

/** 阅读器浮层组（R13 自 reader 页逐字迁出）：沉浸态目录抽屉 / 悬停翻译浮窗 /
 *  受控确认对话框宿主 / toast。 */
import { X, List } from "@/components/icons";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import type { PagePayload } from "@/features/reader/docir-types";
import type { TranslationEntry } from "@/lib/api";
import { fidelityTip, needsFidelityCheck } from "@/features/reader/fidelity";
import { FormulaBlock, InlineMathText } from "@/components/reader/blocks";

/** 沉浸态:左侧浮动目录按钮 + 抽屉(隐藏侧边栏后的导航补偿)。 */
export function ImmersiveToc({ open, onToggle, children }: {
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  return (
    <>
      <button type="button" className="icon-btn outline toc-float" data-testid="toc-float"
        title="目录（章节树）" aria-label="目录（章节树）"
        aria-expanded={open} aria-controls="toc-drawer"
        onClick={onToggle}>
        <List size={16} />
      </button>
      {open && (
        <div className="toc-drawer-mask" onClick={onToggle} />
      )}
      <div className={`toc-drawer${open ? " open" : ""}`} data-testid="toc-drawer" id="toc-drawer">
        {children}
      </div>
    </>
  );
}

/** F：悬停翻译浮窗——只读缓存（hover 不调 LLM），未译块点按才触发单块翻译。 */
export function HoverPop({ hover, blocks, trans, translating, onTranslateOne, onClose }: {
  hover: { x: number; y: number; bid: string };
  blocks: PagePayload["blocks"];
  trans: Record<string, TranslationEntry>;
  translating: { done: number; total: number } | null;
  onTranslateOne: (bid: string) => void;
  onClose: () => void;
}) {
  const blk = (blocks ?? []).find((b) => b.id === hover.bid);
  const t = blk ? trans[blk.id] : undefined;
  return (
    <div className="card rd-toast rd-hover-pop"
      style={{ top: Math.min(hover.y + 14, window.innerHeight - 220) }}
      onMouseLeave={onClose}>
      <div className="rd-pop-head">
        <b>悬停翻译（{hover.bid}）</b>
        <button type="button" className="icon-btn xs" aria-label="关闭悬停翻译"
          onClick={onClose}><X size={14} /></button>
      </div>
      {!blk && <p className="kv">块不在当前页。</p>}
      {blk?.type === "formula" && (blk.latex
        ? <FormulaBlock latex={blk.latex} />
        : <p className="kv">公式块不翻译（LaTeX 原样保留）。</p>)}
      {blk && blk.type !== "formula" && (
        <>
          {t ? (
            <>
              <p className={`rd-hover-tr${t.format_ok ? "" : " kv"}`}
                title={t.format_ok ? undefined : "占位符校验未过 · 已回退原文"}>
                <InlineMathText text={t.text} />
              </p>
              {needsFidelityCheck(t) && (
                <span className="chip warn rd-tr-chip rd-fidelity-badge" data-testid="fidelity-check"
                  title={fidelityTip(t)}>
                  待核对
                </span>
              )}
            </>
          ) : (
            <>
              <p className="kv rd-hover-hint">未翻译（悬停不调用 LLM）。</p>
              <button type="button" className="mini-btn"
                disabled={!!translating}
                onClick={() => onTranslateOne(blk.id)}>
                {translating ? "翻译中…" : "翻译本块"}
              </button>
            </>
          )}
        </>
      )}
    </div>
  );
}

/** v4：window.confirm → ConfirmDialog（受控式；确认后逻辑与原 confirm 一致）。 */
export function ConfirmHost({ state, onSettle }: {
  state: { title: string; desc: string; confirmLabel?: string; danger?: boolean } | null;
  onSettle: (ok: boolean) => void;
}) {
  return (
    <ConfirmDialog
      open={state !== null}
      onOpenChange={(o) => { if (!o) onSettle(false); }}
      title={state?.title ?? ""}
      desc={state?.desc}
      confirmLabel={state?.confirmLabel ?? "确认"}
      danger={state?.danger}
      onConfirm={() => onSettle(true)} />
  );
}
