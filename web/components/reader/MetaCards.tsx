"use client";

/** 阅读器信息卡（R13 自 reader 页逐字迁出）：解析报告 / 文献信息 / 划词浮窗。
 *  三者均自带局部状态，仅以 props 承载数据与回调。 */
import { useEffect, useRef, useState } from "react";
import { addTerm, copyText, translateSelection } from "@/lib/api";
import { useIsland } from "@/lib/island";
import { Alert, Check, ChevronDown, ChevronRight, X } from "@/components/icons";
import { InlineMathText } from "@/components/reader/blocks";
import type { DocIRMeta } from "@/features/reader/docir-types";

/** 解析报告面板：六指标 + 解析引擎 + 峰值内存（4.3）。普通文档不渲染参考文献解析率。 */
export function QualityPanel({ meta, paperId, showRefs = true }:
  { meta: DocIRMeta; paperId?: string; showRefs?: boolean }) {
  const [reparsing, setReparsing] = useState(false);
  const island = useIsland();
  const q = meta.quality ?? {};
  const row = (k: string, v: React.ReactNode) => (
    <div key={k} className="rd-q-row">
      <span className="kv">{k}</span><span className="kv rd-q-val">{v}</span>
    </div>
  );
  return (
    <div className="card paper-meta-card rd-q-card">
      <h2>解析报告</h2>
      {row("解析引擎", meta.parse_engine ?? "pymupdf")}
      {row("路由模式", meta.route_mode ?? "-")}
      {row("综合质量分", meta.parse_quality != null ? `${Math.round(meta.parse_quality * 100)}%` : "-")}
      {row("文本覆盖率", q.text_coverage != null ? `${Math.round(q.text_coverage * 100)}%` : "-")}
      {row("标题层级深度", q.toc_depth ?? "-")}
      {row("公式识别数", q.formula_count ?? 0)}
      {row("表格数", q.table_count ?? 0)}
      {showRefs && row("参考文献解析率",
        q.reference_parse_rate != null ? `${Math.round(q.reference_parse_rate * 100)}%` : "无参考文献")}
      {row("扫描页占比", q.scanned_ratio ? `${Math.round(q.scanned_ratio * 100)}%` : "0%")}
      {meta.parse_memory && (
        <div>
          {row("解析峰值内存", `${Math.round(meta.parse_memory.peak_mb)} MB（${meta.parse_memory.samples} 采样点）`)}
          <div className="progress rd-mem-bar">
            <div className={meta.parse_memory.peak_mb < 2048 ? "rd-fill-ok" : "rd-fill-warn"}
              style={{ width: `${Math.min(100, Math.round((meta.parse_memory.peak_mb / 2048) * 100))}%` }} />
          </div>
          <p className="kv rd-mem-note">
            相对 2GB 预算占用（长文档约束 &lt;2GB，{meta.parse_memory.peak_mb < 2048 ? "达标" : "已超预算"}）
          </p>
        </div>
      )}
      {meta.scanned && (
        <p className="kv rd-warn-note">
          <Alert size={14} />本文档含扫描/OCR 识别页，识别结果可能不准确，请人工核对。
        </p>
      )}
      {meta.fallback_segments?.length ? (
        <p className="kv rd-warn-note">
          <Alert size={14} />批切页解析中 {meta.fallback_segments.length} 段走 PyMuPDF 兜底
          （{meta.fallback_segments.map((f) => `p${f.start + 1}-${f.end}`).join("、")}
          ），该段无公式 LaTeX，如实标注。
        </p>
      ) : null}
      {meta.appendix && (
        <p className="kv rd-note-row">
          附录：{meta.appendix.sections.length} 节（起 p{(meta.appendix.start_page ?? 0) + 1}）
        </p>
      )}
      {paperId && (
        <button type="button" className="mini-btn rd-q-reparse"
          disabled={reparsing}
          onClick={async () => {
            setReparsing(true);
            try {
              const { reparsePaper } = await import("@/lib/api");
              await reparsePaper(paperId);
              window.location.reload();
            } catch (e) {
              // 此前无 catch：提交失败静默回到可点状态，用户不知道失败
              island.emit({ key: "rd-reparse", kind: "error", title: "重新解析提交失败",
                detail: e instanceof Error ? e.message : String(e) });
            } finally { setReparsing(false); }
          }}>
          {reparsing ? "已提交…" : "重新解析"}
        </button>
      )}
    </div>
  );
}

/** 文献信息卡（模块一 P0：作者+机构 / 摘要 / venue·DOI·年份，meta_source 如实标注）。 */
export function PaperMetaCard({ meta, arxivId }: { meta: DocIRMeta; arxivId?: string }) {
  const [showAbstract, setShowAbstract] = useState(false);
  const authors = meta.authors ?? [];
  const sourceLabel: Record<string, string> = {
    arxiv_api: "arXiv API", llm: "LLM 抽取", heuristic: "启发式",
    "arxiv_api+llm": "arXiv API + LLM", engine: "解析引擎", "": "未抽取",
  };
  return (
    <div className="card paper-meta-card">
      <h2>文献信息 {meta.meta_source != null && (
        <span className="chip rd-meta-source"
          title="元数据抽取来源（诚实标注降级路径）">
          来源：{sourceLabel[meta.meta_source] ?? meta.meta_source}
        </span>
      )}</h2>
      {authors.length > 0 ? (
        <div className="meta-authors">
          {authors.map((a, i) => (
            <span key={i} className="chip"
              title={a.affiliation || undefined}>
              {a.name}{a.affiliation ? ` · ${a.affiliation}` : ""}
            </span>
          ))}
        </div>
      ) : <p className="kv muted">作者信息未抽取到（扫描件或非标准版式可能缺失）。</p>}
      {(meta.venue || meta.year || meta.doi || arxivId) && (
        <div className="meta-authors rd-meta-tags">
          {meta.venue && <span className="chip">{meta.venue}</span>}
          {meta.year ? <span className="chip">{meta.year} 年</span> : null}
          {arxivId && (
            <a className="chip"
              href={`https://arxiv.org/abs/${arxivId.split("v")[0]}`} target="_blank"
              rel="noopener noreferrer">
              arXiv:{arxivId.split("v")[0]}
            </a>
          )}
          {meta.doi && (
            <a className="chip" href={`https://doi.org/${meta.doi}`}
              target="_blank" rel="noopener noreferrer">DOI</a>
          )}
        </div>
      )}
      {meta.abstract && (
        <div className="rd-meta-abs-wrap">
          <b className="kv rd-meta-abs-toggle" role="button" tabIndex={0}
            aria-expanded={showAbstract}
            onClick={() => setShowAbstract((v) => !v)}
            onKeyDown={(e) => {
              if (e.key !== "Enter" && e.key !== " ") return;
              e.preventDefault();
              setShowAbstract((v) => !v);
            }}>
            摘要 {showAbstract ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
          </b>
          {showAbstract && (
            <p className="rd-meta-abs">{meta.abstract}</p>
          )}
        </div>
      )}
    </div>
  );
}

/** 划词翻译浮窗：按当前翻译方向（英→中 / 中→英）短译，选区上方弹出，上下文 + 术语命中 + 加入术语表。 */
export function SelectionPopup({ sel, targetLang, onClose, onHighlight, highlightBusy }: {
  sel: { x: number; y: number; text: string; context: string;
    blockId?: string; bbox?: number[] } | null;
  targetLang: "zh" | "en";
  onClose: () => void;
  onHighlight?: () => void;
  highlightBusy?: boolean;
}) {
  const [result, setResult] = useState<{ translation: string; term_hit?: { term: string; translation: string } | null; ok: boolean } | null>(null);
  const [loading, setLoading] = useState(false);
  const [added, setAdded] = useState(false);
  const [copied, setCopied] = useState(false);
  const selSeqRef = useRef(0);   // 只接受最新一次选择的翻译结果（A 慢于 B 不得回写覆盖）

  useEffect(() => {
    const seq = ++selSeqRef.current;
    setAdded(false);   // 换一次选择就重置操作态（此前残留「已加入/已复制」）
    setCopied(false);
    if (!sel) { setResult(null); setLoading(false); return; }
    setLoading(true);
    translateSelection(sel.text, sel.context, targetLang)
      .then((r) => { if (seq === selSeqRef.current) setResult(r); })
      .catch(() => {
        // 翻译失败不再静默空转：置空结果 → 渲染「（翻译不可用）」
        if (seq === selSeqRef.current) setResult({ translation: "", term_hit: null, ok: false });
      })
      .finally(() => { if (seq === selSeqRef.current) setLoading(false); });
    return () => { selSeqRef.current += 1; };   // 卸载作废在途响应
  }, [sel, targetLang]);

  if (!sel) return null;
  const term = result?.term_hit;
  return (
    <div className="card rd-pop"
      style={{ left: Math.min(sel.x, window.innerWidth - 360), top: sel.y + 12 }}>
      <div className="rd-pop-head">
        <b>划词翻译</b>
        <button type="button" className="icon-btn xs" aria-label="关闭划词翻译"
          onClick={() => { onClose(); }}><X size={14} /></button>
      </div>
      <p className="rd-pop-src">
        原文：{sel.text.slice(0, 80)}{sel.text.length > 80 ? "…" : ""}
      </p>
      {loading && <p className="kv">翻译中…</p>}
      {!loading && result && (
        <>
          <p className="rd-pop-tr"><InlineMathText text={result.translation || "（翻译不可用）"} /></p>
          {term && (
            <p className="kv rd-pop-term">
              术语表命中：{term.term} → {term.translation}
            </p>
          )}
          <div className="rd-pop-acts">
            <button type="button" className="mini-btn"
              disabled={!result.translation}
              onClick={() => {
                const t = term?.term ?? sel.text.slice(0, 60);
                const tr = term?.translation ?? result.translation;
                if (t && tr) addTerm(t, tr).then(() => setAdded(true))
                  .catch(() => setAdded(false));   // 加入失败：不留在「已加入」假成功态
              }}>
              {added ? <>已加入 <Check size={12} /></> : "加入术语表"}
            </button>
            <button type="button" className="mini-btn"
              onClick={() => {
                copyText(sel.text).then((ok) => {
                  if (!ok) throw new Error("clipboard unavailable");
                  setCopied(true);
                  setTimeout(() => setCopied(false), 1500);
                }).catch(() => setCopied(false));   // 复制失败不显示「已复制」
              }}>
              {copied ? <>已复制 <Check size={12} /></> : "复制原文"}
            </button>
            {onHighlight && (
              <button type="button" className="mini-btn"
                disabled={highlightBusy}
                onClick={onHighlight}>
                划线
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
