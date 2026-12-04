"use client";

/**
 * 阅读器：PDF 原文 / DocIR 文本 / 双语对照 / 原版对照 四视图。
 * - 按需加载（4.3）：首屏只拉 outline（meta+toc+references，几 KB）→ 秒开标题树；
 *   正文按页 ?page=N 拉取（541 页书不再一次拖数 MB）
 * - 对照模式（4.3）：左原版 PDF + 右 DocIR 文本，页码联动；公式点击 → 左栏 bbox 红框联动
 * - 阅读顺序红绿开关（4.3 + 模块三 E 泛化）：demo 素材 / meta.raw_orders 解析记录（真实，红）
 *   / x0 启发（模拟，黄）三级还原，text/compare 视图常驻，如实标注
 * - 双语对照（4.7）：block 级原文/译文两栏 + IntersectionObserver 滚动同步（防回环 +
 *   F 比例对齐微调；流式翻译期间不再重建 observer）
 * - 划词翻译浮窗 + 术语表 / [n] ↔ References 双向跳转（4.7）；PDF 视图 TextLayer 取词（B0）
 * - 模块三 A：标题树块级跳转（section_id）+ 当前章节高亮/面包屑 + 跳转 flash
 * - 模块三 C：阅读进度条 + 前后章按钮 + localStorage 续读恢复（?page= 深链优先）
 * - 模块三 D：页内/全文双模式搜索（FTS 端点跨页命中 → 块级定位）
 * - 模块三 F：悬停翻译（只读缓存，点按才译单块）+ 快捷键 ←/→ j/k t / Esc
 * - 模块三 G：整篇翻译（缓存续译 + AbortController 中断）+ 中英对照 MD/HTML 导出
 * - 公式 KaTeX + 扫描件徽章 + 解析报告（含解析峰值内存曲线，4.3）
 *
 * v4 展示层：顶部 .toolbar（返回/标题/视图 seg/页码/操作）+ .rd-layout 三栏（目录树/
 * 主体/批注侧栏，全部 .card）；内联视觉样式迁 reader.css；window.confirm → ConfirmDialog；
 * 文字符号图标 → @/components/icons SVG。业务逻辑、数据请求与事件语义保持不变。
 * R12 逻辑层：域逻辑外迁 features/reader/（useDocir/useReaderTranslate/usePaneSync/
 * useReadingPos/useSelectionAnnotate/useRefNav/useBlockJump/useFullTextSearch/
 * useReaderShortcuts/useConfirmDialog + 纯函数 order-restore/refs-index/export-doc），
 * 本文件保留编排、视图派生与 JSX（行为逐字保留）。
 */
import { Fragment, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import katex from "katex";
import "katex/dist/katex.min.css";
import { API, Paper, copyText, SearchHit, translateSelection, addTerm } from "@/lib/api";
import { useIsland } from "@/lib/island";
import { useShell } from "@/components/ShellContext";
import {
  ArrowLeft, ArrowRight, Check, ChevronDown, ChevronRight, Columns, FileText, Languages,
  List, Maximize, More, PanelRight, Search, Stop, X,
} from "@/components/icons";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import EmptyState from "@/components/EmptyState";
import PdfAnchored from "@/components/PdfAnchored";
import type { Block, DocIRMeta, OutlinePayload, PagePayload, TocEntry, ViewMode } from "@/features/reader/docir-types";
import { computeDisplayBlocks, computeOrderOffMode } from "@/features/reader/order-restore";
import { buildBilingualDoc, downloadName } from "@/features/reader/export-doc";
import { buildRefsIndex } from "@/features/reader/refs-index";
import { useDocir } from "@/features/reader/useDocir";
import { useReaderTranslate } from "@/features/reader/useReaderTranslate";
import { usePaneSync } from "@/features/reader/usePaneSync";
import { useReadingPos } from "@/features/reader/useReadingPos";
import { useSelectionAnnotate } from "@/features/reader/useSelectionAnnotate";
import { useRefNav } from "@/features/reader/useRefNav";
import { useBlockJump } from "@/features/reader/useBlockJump";
import { useFullTextSearch } from "@/features/reader/useFullTextSearch";
import { useReaderShortcuts } from "@/features/reader/useReaderShortcuts";
import { useConfirmDialog } from "@/features/reader/useConfirmDialog";

function katexHtml(tex: string, display: boolean): string {
  try {
    return katex.renderToString(tex, { displayMode: display, throwOnError: false });
  } catch {
    return `<code>${tex.replace(/</g, "&lt;")}</code>`;
  }
}

/** [n] / [n, m] 引用标记 chip（正向跳 References，反向由 refsIndex 高亮）。 */
function CitationChips({ text, onCite, highlightRef }: {
  text: string; onCite?: (n: number) => void; highlightRef?: number | null;
}) {
  const parts = useMemo(
    () => text.split(/(\$[^$\n]+\$|\[\d{1,3}(?:[,，]\s*\d{1,3})*\])/g), [text]);
  return (
    <>
      {parts.map((p, i) => {
        if (p.startsWith("$") && p.endsWith("$") && p.length > 2) {
          return <span key={i} dangerouslySetInnerHTML={{ __html: katexHtml(p.slice(1, -1), false) }} />;
        }
        // 分组引用 [13, 14]：逐号渲染独立可点 chip（旧实现只取首个编号，14 既不可点、
        // 反向索引也查不到）；逗号保留为普通文本，单个 [n] 的样式/highlight 语义不变
        const m = p.match(/^\[(\d{1,3}(?:[,，]\s*\d{1,3})*)\]$/);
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
                    title={`跳转到参考文献 [${n}]`}
                    onClick={() => onCite(n)}>[{n}]</span>
                </Fragment>
              ))}
            </span>
          );
        }
        return <span key={i}>{p}</span>;
      })}
    </>
  );
}

/** 公式块：KaTeX 渲染 + LaTeX 复制 + （对照模式）点击联动原文 bbox。 */
function FormulaBlock({ latex, onLocate }: { latex: string; onLocate?: () => void }) {
  const [copied, setCopied] = useState(false);
  const html = useMemo(() => katexHtml(latex, true), [latex]);
  return (
    <div className="formula-block">
      <div dangerouslySetInnerHTML={{ __html: html }} />
      <div className="rd-formula-acts">
        <button type="button" className="mini-btn"
          onClick={() => {
            copyText(latex).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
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

/** 解析报告面板：六指标 + 解析引擎 + 峰值内存（4.3）。普通文档不渲染参考文献解析率。 */
function QualityPanel({ meta, paperId, showRefs = true }:
  { meta: DocIRMeta; paperId?: string; showRefs?: boolean }) {
  const [reparsing, setReparsing] = useState(false);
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
          ⚠ 本文档含扫描/OCR 识别页，识别结果可能不准确，请人工核对。
        </p>
      )}
      {meta.fallback_segments?.length ? (
        <p className="kv rd-warn-note">
          ⚠ 批切页解析中 {meta.fallback_segments.length} 段走 PyMuPDF 兜底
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
            } finally { setReparsing(false); }
          }}>
          {reparsing ? "已提交…" : "重新解析"}
        </button>
      )}
    </div>
  );
}

/** 文献信息卡（模块一 P0：作者+机构 / 摘要 / venue·DOI·年份，meta_source 如实标注）。 */
function PaperMetaCard({ meta, arxivId }: { meta: DocIRMeta; arxivId?: string }) {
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
              href={`https://arxiv.org/abs/${arxivId.split("v")[0]}`} target="_blank">
              arXiv:{arxivId.split("v")[0]}
            </a>
          )}
          {meta.doi && (
            <a className="chip" href={`https://doi.org/${meta.doi}`}
              target="_blank">DOI</a>
          )}
        </div>
      )}
      {meta.abstract && (
        <div className="rd-meta-abs-wrap">
          <b className="kv rd-meta-abs-toggle"
            onClick={() => setShowAbstract((v) => !v)}>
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
function SelectionPopup({ sel, targetLang, onClose, onHighlight, highlightBusy }: {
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

  useEffect(() => {
    if (!sel) { setResult(null); setAdded(false); return; }
    setLoading(true);
    translateSelection(sel.text, sel.context, targetLang)
      .then(setResult)
      .finally(() => setLoading(false));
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
          <p className="rd-pop-tr">{result.translation || "（翻译不可用）"}</p>
          {term && (
            <p className="kv rd-pop-term">
              术语表命中：{term.term} → {term.translation}
            </p>
          )}
          <div className="rd-pop-acts">
            <button type="button" className="mini-btn"
              onClick={() => {
                const t = term?.term ?? sel.text.slice(0, 60);
                const tr = term?.translation ?? result.translation;
                if (t && tr) addTerm(t, tr).then(() => setAdded(true));
              }}>
              {added ? <>已加入 <Check size={12} /></> : "加入术语表"}
            </button>
            <button type="button" className="mini-btn"
              onClick={() => {
                copyText(sel.text).then(() => {
                  setCopied(true);
                  setTimeout(() => setCopied(false), 1500);
                });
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

/** 通用手风琴卡:标题行+计数即触发器,grid-rows 无缝展开(reader 工具页克制档)。 */
function AccCard({ title, children, defaultOpen = false }: {
  title: React.ReactNode; children: React.ReactNode;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className={`card acc${open ? " open" : ""}`}>
      <h2 className="acc-trigger" onClick={() => setOpen((v) => !v)}>
        {title}<span className="acc-caret"><ChevronRight size={12} /></span>
      </h2>
      <div className="acc-body"><div className="acc-inner">{children}</div></div>
    </div>
  );
}

function ReaderInner() {
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const { immersive, setImmersive } = useShell();
  const island = useIsland();
  // ---- 页面级 UI 状态（域状态在各 hook） ----
  const [view, setView] = useState<ViewMode>("pdf");
  const [showReport, setShowReport] = useState(false);
  const [showMeta, setShowMeta] = useState(false);
  const [orderOn, setOrderOn] = useState(true);              // 阅读顺序开关（4.3）
  const [focusBbox, setFocusBbox] = useState<number[] | undefined>(undefined); // 公式联动
  const [query, setQuery] = useState("");
  const [searchMode, setSearchMode] = useState<"page" | "full">("page");  // D：页内过滤 / 全文 FTS
  const [tocDrawer, setTocDrawer] = useState(false);                      // 沉浸态浮动目录抽屉
  const [moreOpen, setMoreOpen] = useState(false);                        // §6.1 ⋯ 菜单
  const [sideOpen, setSideOpen] = useState(true);                         // 子午星图 P5：右栏（批注/图表）
  const [exporting, setExporting] = useState(false);                      // G：MD/HTML 导出
  const [flashBid, setFlashBid] = useState<string | null>(null);          // A：跳转闪高亮（2.5s 自清，与 highlightRef 分离）
  const [toast, setToast] = useState<string | null>(null);                // C：续读恢复提示
  const searchInputRef = useRef<HTMLInputElement | null>(null);           // F：/ 聚焦搜索框
  const flashTimer = useRef<number | null>(null);
  const toastTimer = useRef<number | null>(null);

  const urlPage = Number(search.get("page")) || 0;
  const urlBbox = useMemo(() => {
    const raw = search.get("bbox") || "";
    const nums = raw.split(",").map((x) => Number(x));
    return nums.length === 4 && nums.every((n) => Number.isFinite(n)) ? nums : undefined;
  }, [search]);

  /** A：跳转闪高亮（2.5s 自动清除；与 highlightRef 分离——后者无超时是既有语义）。 */
  const flash = useCallback((bid: string) => {
    setFlashBid(bid);
    if (flashTimer.current) window.clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => setFlashBid(null), 2500);
  }, []);

  /** C：简易 toast（3s 自消）。 */
  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 3000);
  }, []);

  // ---- 受控确认（window.confirm 的 Promise 化替代） ----
  const { confirmState, askConfirm, settleConfirm } = useConfirmDialog();

  // ---- DocIR 按需加载（outline/页数据/页码） ----
  const docir = useDocir(id, urlPage, onPaperLoaded);

  // ---- 翻译域（方向/本页/单块/整篇/悬停） ----
  const tr = useReaderTranslate({
    id, page: docir.page, blockCount: docir.outline?.block_count ?? 0, askConfirm,
  });

  /** 详情到达：中文论文（标题 CJK≥2）默认中→英方向；英文默认英→中
   *  （手动切换标记 trans_lang_manual 优先）。hoisted——onPaperLoaded 经
   *  useDocir 的 latest-ref 在详情 resolve 时调用（晚于 tr 初始化，无 TDZ）。 */
  function onPaperLoaded(p: Paper) {
    const cjk = ((p.title ?? "").match(/[\u4e00-\u9fff]/g) ?? []).length;
    tr.setTransLang((cur) => (cjk >= 2 && !localStorage.getItem("trans_lang_manual") ? "en" : cur));
  }

  // ---- 双栏联动（pane refs + observer 同步 + 章节推导） ----
  const ps = usePaneSync(view, docir.page, docir.pageData, setFocusBbox);

  // ---- 续读恢复与位置持久化 ----
  useReadingPos(id, docir.outline, urlPage, docir.page, view, docir.setPage, setView, showToast);

  // ---- 划词浮窗 + 批注层 ----
  const selHook = useSelectionAnnotate(id, docir.page, docir.pageData);
  const { sel, setSel, onTextMouseUp } = selHook;
  const { annos, annoBusy, addHighlight, removeHighlight } = selHook;

  // ---- 块级跳转意图（TOC / 跨页 pendingBid 消费） ----
  const bj = useBlockJump({
    view, page: docir.page, loadedPage: docir.loadedPage, pageData: docir.pageData,
    origPaneRef: ps.origPaneRef, textPaneRef: ps.textPaneRef,
    setFocusBbox, flash, setPage: docir.setPage,
  });

  // refsIndex：[n] → 出现的 block id 列表（一次遍历建好，反向跳转数据源）。
  // 支持分组引用 [13, 14]（逐号映射；逗号/中文逗号）——旧正则只认单个 [n]，
  // 「正文 ×N」计数与 References 反向定位对分组引用全部漏配。
  const fullRefsIndex = useMemo(
    () => buildRefsIndex(docir.pageData?.blocks ?? []), [docir.pageData]);

  // ---- References 双向跳转 + 库内标记 ----
  const rn = useRefNav({
    id, view, page: docir.page, fullRefsIndex,
    origPaneRef: ps.origPaneRef, textPaneRef: ps.textPaneRef,
    setPage: docir.setPage, setPendingBid: bj.setPendingBid, setView,
    showToast, flash,
  });

  // ---- 全文搜索（FTS 防抖） ----
  const fts = useFullTextSearch(id, searchMode, query);

  // ---- 键盘快捷键（无依赖数组：每渲染重挂引用最新闭包） ----
  useReaderShortcuts({
    outline: docir.outline, view,
    stepBlock, translatePage: tr.translatePage, searchInputRef,
    setSel, setHoverTrans: tr.setHoverTrans, setShowMeta, setShowReport,
    setPage: docir.setPage,
  });

  // 模块四 P0-2：参考文献含金量（懒加载；无引用句条目不在其中=中性态，不假装判断）
  const [refQuality, setRefQuality] = useState<Record<number, {
    cls: string; intent?: string; weight: number; mention_count: number; examples: string[] }> | null>(null);
  const [hideCheapRefs, setHideCheapRefs] = useState(false);
  useEffect(() => {
    if (view === "pdf" || !docir.outline?.references?.length) return;
    let alive = true;
    fetch(`${API}/api/papers/${id}/ref-quality`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (alive && d?.qualities) setRefQuality(d.qualities); })
      .catch(() => { /* 含金量不可用时保持中性态 */ });
    return () => { alive = false; };
  }, [id, view, docir.outline]);

  // 双模式：普通文档（doc_type=general）隐藏学术面板——References/引用跳转/阅读顺序演示
  const isPaperDoc = (docir.paper?.doc_type ?? "paper") !== "general";

  // 阅读顺序红绿开关素材 + 重排逻辑（纯函数：order-restore.ts）
  const rawOrder = docir.outline?.meta?.demo_raw_order;
  const rawOrders = docir.outline?.meta?.raw_orders;
  // E：text/compare 视图常驻开关；off 时三级还原——demo 素材 → 解析记录（真实）→ x0 模拟
  // 普通文档不展示（双栏乱序重排是论文版式的演示功能）
  const showOrderToggle = (view === "text" || view === "compare") && isPaperDoc;
  const orderOffMode = computeOrderOffMode(orderOn, showOrderToggle, rawOrder, rawOrders, docir.page);

  const displayBlocks = useMemo(
    () => computeDisplayBlocks(docir.pageData?.blocks ?? [], orderOffMode, rawOrder, rawOrders, docir.page),
    [docir.pageData, orderOffMode, rawOrder, rawOrders, docir.page]);

  // A：当前章节 toc 条目（滚动推导优先；pdf/compare 视图按当前页反推兜底）
  const activeToc = useMemo<TocEntry | null>(() => {
    if (!docir.outline?.toc?.length) return null;
    if ((view === "text" || view === "bilingual") && ps.activeSectionId) {
      const hit = docir.outline.toc.find((t) => t.id && t.id === ps.activeSectionId);
      if (hit) return hit;
    }
    return [...docir.outline.toc].filter((t) => t.page <= docir.page - 1).at(-1) ?? null;
  }, [docir.outline, view, ps.activeSectionId, docir.page]);
  const tocKey = (t: TocEntry) => t.id ?? `${t.page}:${t.title}`;

  const refs = useMemo(
    () => [...(docir.outline?.references ?? [])].sort((a, b) => a.index - b.index),
    [docir.outline]);

  // 大纲失败态：outline 是标题树/页码/正文渲染的共同数据源（无 outline 时无法安全渲染正文），
  // 故错误态取代骨架屏显式暴露 + 重试，不再永久停在「加载大纲中…」，也不静默空转。
  if (!docir.outline) {
    if (docir.outlineErr) {
      return (
        <div className="page"><div className="page-inner">
          <div data-testid="outline-error">
            <EmptyState
              title="大纲加载失败"
              desc={`标题树与正文页码读取失败：${docir.outlineErr}。若论文刚上传，请等解析完成后再重试。`}
              action={<button type="button" className="btn" data-testid="outline-retry"
                onClick={() => docir.setOutlineRetry((n) => n + 1)}>重试</button>}
            />
          </div>
        </div></div>
      );
    }
    return (
      <div className="page"><div className="page-inner">
        <p className="kv">加载大纲中…（若刚上传请等解析完成）</p>
      </div></div>
    );
  }

  const meta = docir.outline.meta;
  const pages = docir.outline.pages;
  // D：query 过滤仅页内模式生效（全文模式命中由结果面板承载，当前页块不被隐藏）
  const blocks = displayBlocks
    .filter((b) => searchMode !== "page" || !query
      || b.text.toLowerCase().includes(query.toLowerCase()));
  const pageFigures = (docir.pageData?.figures ?? docir.outline.figures).filter((f) => f.page === docir.page - 1);

  // 标题树:常规 TOC 面板与沉浸态浮动抽屉共用同一元素描述(元素可复用,无组件重挂载)
  const tocBody = (
    <>
      <h2>标题树（{meta.parse_engine === "mineru" ? "MinerU" : "DocIR"} 解析）</h2>
      {docir.outline.toc.map((t, i) => (
        <div key={i} style={{ paddingLeft: (t.level - 1) * 14 }}>
          <span
            className={`toc-item${activeToc && tocKey(t) === tocKey(activeToc) ? " active" : ""}`}
            onClick={() => { bj.gotoSection(t); setTocDrawer(false); }}
            title="块级跳转：定位到本章首个标题块并高亮">
            {t.level === 1 ? <b>{t.title}</b> : t.title}
            {t.appendix && <span className="chip rd-toc-appendix"
              title="附录章节（结构化标记）">附录</span>}
            <span className="toc-page">p{t.page + 1}</span>
          </span>
        </div>
      ))}
      {docir.outline.toc.length === 0 && <p className="kv">未识别出标题结构。</p>}
    </>
  );

  const jumpToHit = (h: SearchHit) => {
    const bid = h.block_ids?.[0];
    if (h.page + 1 !== docir.page) docir.setPage(h.page + 1);
    if (view === "pdf" || view === "bilingual") setView("text");
    if (bid) {
      if (h.page + 1 === docir.page && (docir.pageData?.blocks ?? []).some((b) => b.id === bid)) {
        window.setTimeout(() => {
          ps.textPaneRef.current?.querySelector(`[data-bid="${bid}"]`)
            ?.scrollIntoView({ block: "center", behavior: "smooth" });
          flash(bid);
        }, 60);
      } else {
        bj.setPendingBid(bid);
      }
    }
  };
  const markSnippet = (snippet: string, q: string) => {
    const terms = [...new Set(q.trim().split(/\s+/).filter(Boolean))];
    if (!terms.length) return snippet;
    const escRe = (s: string) => s.replace(/[.*+?${}()|[\]\\]/g, "\\$&");
    const re = new RegExp(`(${terms.map(escRe).join("|")})`, "gi");
    const lower = new Set(terms.map((t) => t.toLowerCase()));
    return snippet.split(re).map((part, i) =>
      lower.has(part.toLowerCase())
        ? <mark key={i} className="rd-hit-mark">{part}</mark>
        : <span key={i}>{part}</span>);
  };

  // ---- 模块三 F：j/k 块导航（当前视口中心块 ±1；hoisted：快捷键 opts 引用） ----
  function stepBlock(dir: 1 | -1) {
    const pane = view === "bilingual" ? ps.origPaneRef.current : ps.textPaneRef.current;
    if (!pane) return;
    const els = Array.from(pane.querySelectorAll<HTMLElement>("[data-bid]"));
    if (!els.length) return;
    const mid = pane.getBoundingClientRect().top + pane.clientHeight / 2;
    let cur = 0;
    let best = Infinity;
    els.forEach((el, i) => {
      const r = el.getBoundingClientRect();
      const dist = Math.abs((r.top + r.bottom) / 2 - mid);
      if (dist < best) { best = dist; cur = i; }
    });
    const next = Math.max(0, Math.min(els.length - 1, cur + dir));
    els[next].scrollIntoView({ block: "center", behavior: "smooth" });
    if (els[next].dataset.bid) flash(els[next].dataset.bid!);
  }

  // ---- 模块三 P0-2：服务端导出译文 PDF（overlay 原位 / bilingual 双页） ----
  const exportServerPdf = async (layout: "overlay" | "bilingual") => {
    setExporting(true);
    island.emit({ key: "export", kind: "progress", title: "服务端导出 PDF 中",
      detail: layout === "overlay" ? "原位替换" : "双语对照", indeterminate: true });
    try {
      const r = await fetch(`${API}/api/papers/${id}/export?fmt=pdf&target_lang=${tr.transLang}&mode=academic&layout=${layout}`);
      if (!r.ok) {
        const msg = await r.json().catch(() => ({ detail: r.statusText }));
        island.emit({ key: "export", kind: "error", title: "PDF 导出失败",
          detail: (msg as { detail?: string }).detail ?? String(r.status) });
        return;
      }
      const blob = await r.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${id}.${tr.transLang}.${layout}.pdf`;
      a.click();
      URL.revokeObjectURL(a.href);
      const overflow = Number(r.headers.get("X-Export-Overflow") ?? "0");
      island.emit({ key: "export", kind: "success",
        title: `已导出 PDF（${layout === "overlay" ? "原位替换" : "双语对照"}）`,
        detail: overflow ? `${overflow} 块进补遗页` : undefined });
    } catch (e) {
      island.emit({ key: "export", kind: "error", title: "PDF 导出失败",
        detail: e instanceof Error ? e.message : String(e) });
    } finally {
      setExporting(false);
    }
  };

  // ---- 模块三 G：导出 Markdown / HTML（客户端 Blob 下载；拼装迁 export-doc.ts） ----
  const exportDoc = async (fmt: "md" | "html") => {
    if (exporting) return;
    setExporting(true);
    island.emit({ key: "export", kind: "progress", title: `导出 ${fmt.toUpperCase()} 中`,
      detail: "全文拉取+逐块拼装", indeterminate: true });
    try {
      const r = await fetch(`${API}/api/papers/${id}/docir`, { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      const allBlocks: Block[] = d.blocks ?? [];
      const allTables: { id: string; page: number; markdown: string }[] = d.tables ?? [];
      const textBlocks = allBlocks.filter((b) => b.type === "paragraph" || b.type === "heading");
      const translated = textBlocks.filter((b) => tr.trans[b.id]).length;
      if (translated < textBlocks.length
        && !(await askConfirm({
          title: "导出中英对照",
          desc: `已译 ${translated}/${textBlocks.length} 块——未译块将仅导出原文。继续？`,
          confirmLabel: "继续",
        }))) return;
      const title = meta.title || docir.paper?.title || String(id);
      const stamp = new Date().toLocaleString();
      const { content, mime, ext } = buildBilingualDoc(fmt, {
        title, blocks: allBlocks, tables: allTables,
        trans: tr.trans, transLang: tr.transLang, stamp,
      });
      const url = URL.createObjectURL(new Blob([content], { type: mime }));
      const a = document.createElement("a");
      a.href = url;
      a.download = downloadName(title, ext);
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 5000);
      island.emit({ key: "export", kind: "success",
        title: `已导出 ${fmt === "md" ? "Markdown" : "HTML"}`,
        detail: `已译 ${translated}/${textBlocks.length} 块` });
    } catch (e) {
      island.emit({ key: "export", kind: "error", title: "导出失败",
        detail: e instanceof Error ? e.message : String(e) });
    } finally {
      setExporting(false);
    }
  };

  const renderBlockBody = (b: Block, cite: boolean) =>
    b.type === "formula" && b.latex ? (
      <FormulaBlock latex={b.latex}
        onLocate={view === "compare" && b.bbox?.length === 4
          ? () => setFocusBbox(b.bbox) : undefined} />
    ) : b.type === "heading" ? (
      <b>{b.text}</b>
    ) : (
      <p>{cite ? <CitationChips text={b.text} onCite={isPaperDoc ? rn.gotoRef : undefined}
        highlightRef={rn.highlightRef} /> : b.text}</p>
    );

  const renderTextBlocks = (cite: boolean) => (
    <>
      {showOrderToggle && (
        <button type="button" className="mini-btn rd-order-toggle"
          onClick={() => setOrderOn((v) => !v)}
          title="阅读顺序可视化：重排后（正确序，绿）vs 原始序——demo 素材/解析记录为真实数据（红），无记录页为 x0 启发模拟（黄，如实标注）">
          阅读顺序：
          {orderOn ? <Check size={12} /> : (
            <span className={`dot ${orderOffMode === "simulated" ? "warn" : "danger"}`} aria-hidden />
          )}
          {orderOn ? "重排后（正确序）"
            : orderOffMode === "demo" ? "原始序（乱序演示）"
            : orderOffMode === "recorded" ? "原始序（解析记录）"
            : "模拟序（x0 启发）"}
        </button>
      )}
      {blocks.map((b) => {
        const focusHit = !!(b.bbox?.length === 4 && (urlBbox ?? focusBbox) &&
          Math.abs(b.bbox[1] - (urlBbox ?? focusBbox)![1]) < 0.02);
        const orderCls = b.rawIdx != null
          ? ` rd-order rd-order-${b.orderMode === "simulated" ? "warn" : "danger"}`
          : showOrderToggle ? " rd-order rd-order-ok" : "";
        return (
          <div key={b.id} data-bid={b.id}
            className={`block-item${flashBid === b.id ? " flash" : ""}${focusHit ? " rd-focus" : ""}${orderCls}`}
            onMouseEnter={(e) => tr.onBlockEnter(e, b.id)}
            onMouseLeave={tr.onBlockLeave}>
            {renderBlockBody(b, cite)}
            {annos.filter((a) => a.block_id === b.id).map((a) => (
              <button key={a.id} type="button" className="anno-badge"
                title={`删除划线：${(a.quote || a.note || "").slice(0, 40)}`}
                onClick={(e) => { e.stopPropagation(); removeHighlight(a.id); }}>
                划线 <X size={12} />
              </button>
            ))}
            <span className="block-anchor">
              {b.id}{b.rawIdx != null ? ` · ${b.orderMode === "simulated" ? "模拟序" : "原始序"} #${b.rawIdx}` : ""}
              {" · "}§{b.section_path === "_front" || !b.section_path ? "前言" : b.section_path}
              {b.type === "formula" ? " · formula" : ""}
              {" · "}bbox [{b.bbox.map((x) => Number(x).toFixed(2)).join(", ")}]
            </span>
          </div>
        );
      })}
      {blocks.length === 0 && <p className="kv">本页无匹配内容。</p>}
    </>
  );

  return (
    <>
      <div className="page">
        <div className="page-inner">
          {/* 顶部工具栏：返回 / 标题 / 视图切换 / 页码 / 操作 */}
          <div className="toolbar rd-toolbar">
            <Link href="/reader" className="icon-btn" aria-label="返回书架" title="返回书架">
              <ArrowLeft size={16} />
            </Link>
            <span className="rd-toolbar-title" title={meta.title || docir.paper?.title || "阅读器"}>
              {meta.title || docir.paper?.title || "阅读器"}
            </span>
            <span className="toolbar-spacer" />
            {/* §6.1 视图分段控件（三视图）+ 画布视图入口 */}
            <span className="seg" role="group" aria-label="视图切换">
              {([["bilingual", "双语"], ["text", "DocIR"], ["pdf-bilingual", "PDF↔译文"]] as [ViewMode, string][]).map(([m, label]) => (
                <button key={m} type="button" className={view === m ? "on" : ""}
                  data-testid={`view-${m}`} aria-pressed={view === m}
                  onClick={() => setView(m)}>{label}</button>
              ))}
            </span>
            <button type="button" className={`icon-btn${view === "pdf" ? " on" : ""}`}
              data-testid="view-pdf" aria-label="PDF 原文" aria-pressed={view === "pdf"}
              title="PDF 原文" onClick={() => setView("pdf")}><FileText size={16} /></button>
            <button type="button" className={`icon-btn${view === "compare" ? " on" : ""}`}
              data-testid="view-compare" aria-label="原版对照" aria-pressed={view === "compare"}
              title="原版对照" onClick={() => setView("compare")}><Columns size={16} /></button>
            {/* 右栏（批注 / 图表索引）开关：栏收起后栏内按钮不可达，开关必须留在工具条。
                不走 .on 态（蓝色留给三视图的选中态），只用 aria-pressed 表达 */}
            <button type="button" className="icon-btn"
              data-testid="side-toggle" aria-label={sideOpen ? "收起右栏" : "展开右栏"} aria-pressed={sideOpen}
              title={sideOpen ? "收起右栏" : "展开右栏"}
              onClick={() => setSideOpen((v) => !v)}><PanelRight size={16} /></button>
            {/* 页码 */}
            <span className="rd-pager">
              <button type="button" className="icon-btn sm" aria-label="上一页" title="上一页（←）"
                onClick={() => docir.setPage(Math.max(1, docir.page - 1))}><ArrowLeft size={14} /></button>
              <select className="input input-sm rd-page-select" value={docir.page} aria-label="页码"
                onChange={(e) => docir.setPage(Number(e.target.value))}>
                {pages.map((p) => <option key={p} value={p + 1}>p{p + 1}</option>)}
              </select>
              <button type="button" className="icon-btn sm" aria-label="下一页" title="下一页（→）"
                onClick={() => docir.setPage(Math.min((pages.at(-1) ?? 0) + 1, docir.page + 1))}><ArrowRight size={14} /></button>
            </span>
            {docir.outline.toc.length > 0 && (() => {
              const idx = activeToc ? docir.outline.toc.findIndex((t) => tocKey(t) === tocKey(activeToc)) : -1;
              const prev = idx > 0 ? docir.outline.toc[idx - 1] : null;
              const next = idx >= 0 && idx < docir.outline.toc.length - 1 ? docir.outline.toc[idx + 1] : null;
              return (
                <span className="rd-chapter-nav">
                  <button type="button" className="mini-btn" disabled={!prev}
                    onClick={() => prev && bj.gotoSection(prev)}
                    title={prev ? `上一章：${prev.title}` : "已在最早章节"}>
                    <ArrowLeft size={12} /> 上一章
                  </button>
                  <button type="button" className="mini-btn" disabled={!next}
                    onClick={() => next && bj.gotoSection(next)}
                    title={next ? `下一章：${next.title}` : "已在最后章节"}>
                    下一章 <ArrowRight size={12} />
                  </button>
                </span>
              );
            })()}
            <span className="seg" role="group" aria-label="翻译方向">
              {([["zh", "英→中"], ["en", "中→英"]] as ["zh" | "en", string][]).map(([l, label]) => (
                <button key={l} type="button" data-testid={`trans-lang-${l}`}
                  className={tr.transLang === l ? "on" : ""} aria-pressed={tr.transLang === l}
                  title="翻译方向（切换后拉取对应方向缓存；中文论文自动默认中→英）"
                  onClick={() => {
                    localStorage.setItem("trans_lang_manual", "1");
                    tr.setTransLang(l);
                  }}>{label}</button>
              ))}
            </span>
            {view !== "pdf" && (
              <button type="button" className="mini-btn" onClick={tr.translatePage}
                title="翻译本页（block 级，公式/代码/引用标记占位符保护，缓存续译）— 快捷键 t">
                <Languages size={12} /> {tr.translating ? `翻译中 ${tr.translating.done}/${tr.translating.total}…` : "翻译本页"}
              </button>
            )}
            {view !== "pdf" && !tr.translatingAll && (
              <button type="button" className="mini-btn" onClick={tr.translateAll}
                title="整篇翻译：已译块自动跳过（缓存续译），公式块不译，可中断续跑；含表格与图注">
                翻译全文
              </button>
            )}
            {view !== "pdf" && (
              <button type="button" className={`mini-btn${tr.autoHover ? " rd-mini-on" : ""}`}
                onClick={tr.toggleAutoHover}
                title="悬停即译：开启后悬停未译块自动触发单块翻译（默认关闭=只读缓存，点击才译，省 token）">
                悬停即译{tr.autoHover ? "·开" : "·关"}
              </button>
            )}
            {tr.translatingAll && (
              <button type="button" className="mini-btn danger" onClick={tr.stopTranslateAll}
                title="中断整篇翻译——已完成块已落缓存，重试即续译">
                <Stop size={12} /> 停止整篇（{tr.translating?.done ?? 0}/{tr.translating?.total ?? 0}）
              </button>
            )}
            <button type="button" className={`mini-btn${searchMode === "full" ? " rd-mini-on" : ""}`}
              onClick={() => { setSearchMode((m) => (m === "page" ? "full" : "page")); fts.clearHits(); }}
              title="页内：过滤当前页块；全文：FTS 检索全篇 chunk（跨页跳转）— 快捷键 / 聚焦">
              <Search size={12} /> {searchMode === "page" ? "页内" : "全文"}
            </button>
            <input ref={searchInputRef} className="input input-sm rd-search"
              placeholder={searchMode === "page" ? "页内搜索…" : "全文搜索…（≥2 字符，FTS）"}
              value={query} onChange={(e) => setQuery(e.target.value)} />
            <button type="button" className="mini-btn" data-testid="reader-immersive"
              title="沉浸阅读：隐藏侧边栏与标题树，正文占满视口（目录收为左侧浮动按钮 · Esc 退出）"
              onClick={() => setImmersive(!immersive)}>
              <Maximize size={12} /> {immersive ? "退出沉浸" : "沉浸阅读"}
            </button>
            <span className="more-menu-wrap">
              <button type="button" className="icon-btn" data-testid="reader-more"
                aria-label="更多操作" title="更多操作"
                onClick={() => setMoreOpen((v) => !v)}><More size={16} /></button>
              {moreOpen && (
                <div className="more-pop" data-testid="reader-more-pop">
                  <button type="button" disabled={exporting} onClick={() => { exportDoc("md"); setMoreOpen(false); }}
                    title="导出中英对照 Markdown（公式/代码保留英文 LaTeX；未译块仅原文）">
                    {exporting ? "导出中…" : "导出 MD"}
                  </button>
                  <button type="button" disabled={exporting} onClick={() => { exportDoc("html"); setMoreOpen(false); }}
                    title="导出中英对照 HTML（内联样式，离线可看）">导出 HTML</button>
                  <button type="button" disabled={exporting} onClick={() => { exportServerPdf("overlay"); setMoreOpen(false); }}
                    title="服务端导出：原 PDF 原位替换译文（公式/表格/图片不动；放不下的块进文末补遗页）">导出 PDF（原位）</button>
                  <button type="button" disabled={exporting} onClick={() => { exportServerPdf("bilingual"); setMoreOpen(false); }}
                    title="服务端导出：原页+译文页交替的双语 PDF">导出 PDF（双语）</button>
                  <hr />
                  <button type="button" onClick={() => { setShowMeta((v) => !v); setMoreOpen(false); }}
                    title={isPaperDoc ? "作者+机构/摘要/venue·DOI" : "作者/摘要等文档信息"}>
                    {isPaperDoc ? "文献信息" : "文档信息"}</button>
                  <button type="button" onClick={() => { setShowReport((s) => !s); setMoreOpen(false); }}
                    title="六指标+解析引擎+峰值内存">解析报告 {meta.parse_engine ?? ""}</button>
                </div>
              )}
            </span>
          </div>

          {/* 元信息 chips + 阅读进度（按页计——正文按需加载，页级即诚实口径） */}
          <div className="rd-status">
            <span className="kv rd-status-page">第 {docir.page} 页{docir.pageLoading ? " · 加载中…" : ""}</span>
            {activeToc && (
              <span className="chip" title="当前章节（随滚动/翻页更新）">
                §{activeToc.title.length > 26 ? `${activeToc.title.slice(0, 26)}…` : activeToc.title}
              </span>
            )}
            <span className="chip">{meta.page_count} 页</span>
            <span className="chip num">{docir.outline.block_count} blocks</span>
            <span className="chip">{docir.outline.tables_count} 表 · {docir.outline.figures.length} 图
              {meta.quality?.formula_count ? ` · ${meta.quality.formula_count} 公式` : ""}</span>
            {meta.scanned && (
              <span className="chip warn" title="含扫描/OCR 识别页，识别结果可能不准确">
                ⚠ 扫描件 · OCR/VLM
              </span>
            )}
            {meta.long_doc && (
              <span className="chip" title="超长文档：按需加载已启用，标题树秒开，正文按页拉取">
                长文档 · 按需加载
              </span>
            )}
            <span className="rd-status-bars">
              <div className="progress rd-progress-read"
                title={`阅读进度：第 ${docir.page}/${meta.page_count} 页`}>
                <div style={{
                  width: `${Math.min(100, Math.round((docir.page / Math.max(1, meta.page_count)) * 100))}%`,
                }} />
              </div>
              {tr.translating && (
                <div className="progress">
                  <div style={{
                    width: `${tr.translating.total ? Math.round((tr.translating.done / tr.translating.total) * 100) : 5}%`,
                  }} />
                </div>
              )}
            </span>
          </div>

          {/* 三栏：标题树 / 主体 / 批注·图表侧栏 */}
          <div className={`rd-layout${sideOpen ? " with-side" : ""}`}>
            <div className="card toc-panel rd-toc">
              {tocBody}
            </div>

            <div className="rd-main">
              {/* D：全文搜索结果（跨页命中点击 → 换页 + pendingBid 块级定位） */}
              {searchMode === "full" && query.trim().length >= 2 && (fts.searching || fts.searchHits) && (
                <div className="card rd-search-panel">
                  <h2>全文搜索{fts.searching ? "中…" : `（${fts.searchHits?.length ?? 0} 条 · FTS）`}</h2>
                  {(fts.searchHits ?? []).map((h) => (
                    <div key={h.chunk_id} className="rd-hit" onClick={() => jumpToHit(h)}>
                      <span className="chip">p{h.page + 1}</span>
                      {h.section_path && (
                        <span className="chip">
                          §{h.section_path === "_front" ? "前言" : h.section_path}
                        </span>
                      )}
                      <p className="rd-hit-snippet">
                        {markSnippet(h.snippet, query)}
                      </p>
                    </div>
                  ))}
                  {!fts.searching && fts.searchHits?.length === 0 && <p className="kv">无命中。</p>}
                </div>
              )}

              {showMeta && <PaperMetaCard meta={meta} arxivId={meta.arxiv_id} />}
              {showReport && <QualityPanel meta={meta} paperId={id as string} showRefs={isPaperDoc} />}

              {view === "pdf" ? (
                <div className="card rd-pane rd-pane-pdf">
                  <PdfAnchored paperId={id as string} page={docir.page}
                    highlights={annos.filter((a) => a.page === docir.page)}
                    bbox={(urlBbox ?? focusBbox)?.length === 4 ? (urlBbox ?? focusBbox) : undefined}
                    width={immersive ? 880 : 680} onMouseUp={onTextMouseUp} />
                </div>
              ) : view === "compare" ? (
                <div className="grid rd-grid">
                  <div className="card rd-pane">
                    <h2 className="rd-pane-head">原版 PDF（p{docir.page}）</h2>
                    <PdfAnchored paperId={id as string} page={docir.page}
                      highlights={annos.filter((a) => a.page === docir.page)}
                      bbox={(urlBbox ?? focusBbox)?.length === 4 ? (urlBbox ?? focusBbox) : undefined}
                      width={480} onMouseUp={onTextMouseUp} />
                  </div>
                  <div className="card rd-pane" ref={ps.textPaneRef} onMouseUp={onTextMouseUp}
                    onScroll={ps.trackSection}>
                    <h2 className="rd-pane-head">结构化文本（DocIR）{focusBbox ? " · 公式已联动定位" : ""}</h2>
                    {renderTextBlocks(true)}
                  </div>
                </div>
              ) : view === "pdf-bilingual" ? (
                <div className="grid rd-grid">
                  <div className="card rd-pane">
                    <h2 className="rd-pane-head">原版 PDF（p{docir.page}）{focusBbox ? " · 已锚定滚动块" : " · 右栏滚动自动锚定"}</h2>
                    <PdfAnchored paperId={id as string} page={docir.page}
                      bbox={focusBbox?.length === 4 ? focusBbox : undefined}
                      width={480} onMouseUp={onTextMouseUp}
                      blocks={blocks.map((b) => ({ id: b.id, bbox: b.bbox ?? [] }))}
                      onBlockClick={(bid) => {
                        // Round4 反向联动：点 PDF 块热点 → 右栏译文滚动定位 + 闪高亮
                        ps.pdfBiPaneRef.current?.querySelector(`[data-bid="${bid}"]`)
                          ?.scrollIntoView({ block: "center", behavior: "smooth" });
                        flash(bid);
                      }} />
                  </div>
                  <div className="card rd-pane" ref={ps.pdfBiPaneRef} onMouseUp={onTextMouseUp}
                    onScroll={ps.trackSection}>
                    <h2 className="rd-pane-head rd-pane-sticky">
                      译文（第 {docir.page} 页 · 点击块锚定 PDF）
                    </h2>
                    {blocks.map((b) => {
                      const t = tr.trans[b.id];
                      return (
                        <div key={b.id} data-bid={b.id}
                          className={`block-item rd-bi-block${flashBid === b.id ? " flash" : ""}${t ? "" : " rd-block-dim"}`}
                          onClick={() => { if (b.bbox?.length === 4) setFocusBbox(b.bbox); flash(b.id); }}>
                          {b.type === "formula" ? (
                            <p className="kv">（公式块不翻译 · 原样见左栏 PDF）</p>
                          ) : t ? (
                            <p className={t.format_ok ? undefined : "rd-tr-warn"}>
                              {t.text}
                              {!t.format_ok && <span className="chip warn rd-tr-chip">占位符校验未过 · 已回退原文</span>}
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
                    {blocks.length === 0 && <p className="kv">本页无内容。</p>}
                  </div>
                </div>
              ) : view === "text" ? (
                <div className="card rd-pane" ref={ps.textPaneRef} onMouseUp={onTextMouseUp}
                  onScroll={ps.trackSection}>
                  {renderTextBlocks(true)}
                </div>
              ) : (
                <div className="grid rd-grid">
                  <div className="card rd-pane" ref={ps.origPaneRef} onMouseUp={onTextMouseUp}
                    onScroll={ps.trackSection}>
                    <h2 className="rd-pane-head rd-pane-sticky">原文</h2>
                    {blocks.map((b) => (
                      <div key={b.id} data-bid={b.id}
                        className={`block-item${flashBid === b.id ? " flash" : ""}`}
                        onMouseEnter={(e) => tr.onBlockEnter(e, b.id)}
                        onMouseLeave={tr.onBlockLeave}>
                        {renderBlockBody(b, false)}
                      </div>
                    ))}
                    {blocks.length === 0 && <p className="kv">本页无内容。</p>}
                  </div>
                  <div className="card rd-pane" ref={ps.zhPaneRef}>
                    <h2 className="rd-pane-head rd-pane-sticky">译文（block 级对齐）</h2>
                    {blocks.map((b) => {
                      const t = tr.trans[b.id];
                      return (
                        <div key={b.id} data-bid={b.id}
                          className={`block-item${t ? "" : " rd-block-pending"}`}>
                          {b.type === "formula" ? (
                            <p className="kv">（公式块不翻译 · KaTeX 见左栏）</p>
                          ) : t ? (
                            <p className={t.format_ok ? undefined : "rd-tr-warn"}>
                              {t.text}
                              {!t.format_ok && <span className="chip warn rd-tr-chip">占位符校验未过 · 已回退原文</span>}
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

              {(view !== "pdf" && isPaperDoc && refs.length > 0) && (
                <div className={`card acc rd-refs${rn.refsOpen ? " open" : ""}`} ref={rn.refsPanelRef}>
                  <h2 className="acc-trigger rd-acc-head"
                    onClick={() => rn.setRefsOpen((v) => !v)}
                    title={rn.refsOpen ? "收起参考文献" : "展开参考文献"}>
                    References（{refs.length} 条 · 点击条目跳到正文首个引用处）
                    <span className="acc-caret"><ChevronRight size={12} /></span>
                    {refQuality && (
                      <span className={`chip rd-chip-btn${hideCheapRefs ? " accent" : ""}`}
                        onClick={(e) => { e.stopPropagation(); setHideCheapRefs((v) => !v); }}
                        title="可逆过滤：只隐藏「凑数引用」（权重 0.1）；无引用句的条目保持显示为中性态；再次点击恢复">
                        {hideCheapRefs ? "已隐藏凑数（点击恢复）" : "隐藏凑数引用"}
                      </span>
                    )}
                    {refQuality && (
                      <span className="rd-ref-sum">
                        实质 {Object.values(refQuality).filter((q) => q.cls === "substantive").length}
                        · 背景 {Object.values(refQuality).filter((q) => q.cls === "background").length}
                        · 凑数 {Object.values(refQuality).filter((q) => q.cls === "perfunctory").length}
                      </span>
                    )}
                  </h2>
                  <div className="acc-body"><div className="acc-inner rd-refs-list">
                    {refs
                      .filter((r) => !hideCheapRefs || refQuality?.[r.index]?.cls !== "perfunctory")
                      .map((r) => {
                        const inLib = r.arxiv_id && rn.libraryArxivIds.has(r.arxiv_id.replace(/v\d+$/, ""));
                        const cited = fullRefsIndex.get(r.index) ?? [];
                        const q = refQuality?.[r.index];
                        return (
                          <div key={r.index} data-refidx={r.index}
                            onClick={() => rn.jumpFromRef(r.index)}
                            title={q ? q.examples.join("\n——\n") : undefined}
                            className={`rd-ref-row${rn.highlightRef === r.index ? " on" : ""}`}>
                            <b className="kv rd-ref-idx">[{r.index}]</b>
                            <span className="rd-ref-title">
                              {r.title || r.raw || "（未解析出标题）"}
                            </span>
                            {q && (
                              <span className={`chip ${q.cls === "substantive" ? "ok" : q.cls === "perfunctory" ? "warn" : ""}`}
                                title={`含金量 ${q.weight}（${q.mention_count} 处引用句）`}>
                                {q.cls === "substantive" ? "实质" : q.cls === "background" ? "背景" : "凑数"}
                              </span>
                            )}
                            {q?.intent && (
                              <span className="chip"
                                title="出向引用意图（深挖工程 1b.1）">
                                {{ uses: "沿用", compares: "对比", critiques: "质疑",
                                   background: "背景", perfunctory: "凑数" }[q.intent] ?? q.intent}
                              </span>
                            )}
                            {!q && refQuality && <span className="kv rd-ref-sum">无引用句</span>}
                            {r.arxiv_id && <span className="chip">{r.arxiv_id}</span>}
                            {inLib && <span className="chip ok">库内</span>}
                            {cited.length > 0 && (
                              <span className="chip" title="正文出现次数（当前页）">
                                正文 ×{cited.length}
                              </span>
                            )}
                          </div>
                        );
                      })}
                  </div></div>
                </div>
              )}

              {pageFigures.filter((f) => f.image_path).map((f) => (
                <AccCard key={f.id} defaultOpen
                  title={<span>图 {f.id}（第 {f.page + 1} 页）{f.caption ? `· ${f.caption.slice(0, 60)}` : ""}</span>}>
                  <img src={`${API}/api/papers/${id}/figure/${f.id}`} alt={f.caption || f.id}
                    className="rd-fig-img"
                    onError={(e) => { (e.target as HTMLImageElement).style.display = "none"; }} />
                </AccCard>
              ))}

              {(docir.pageData?.tables ?? []).filter((t) => t.page === docir.page - 1).map((t) => (
                <AccCard key={t.id}
                  title={<span>表格 {t.id}（第 {t.page + 1} 页）</span>}>
                  {t.headers?.length ? (
                    <div className="rd-table-wrap">
                      <table className="three-line">
                        <thead>
                          <tr>{t.headers.map((h, i2) => <th key={i2}>{h}</th>)}</tr>
                        </thead>
                        <tbody>
                          {(t.rows ?? []).map((row, ri) => (
                            <tr key={ri}>{row.map((c, ci) => <td key={ci}>{c}</td>)}</tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <pre className="rd-table-pre">{t.markdown}</pre>
                  )}
                </AccCard>
              ))}
            </div>

            {/* 子午星图 P5：右栏（批注 / 图表索引，可收起） */}
            <aside className={`rd-side${sideOpen ? "" : " closed"}`}
              aria-label="批注与图表索引">
              <div className="card">
                <h2 className="rd-side-head">
                  批注与划线
                  <span className="chip num rd-side-count">
                    {annos.length}
                  </span>
                </h2>
                {annos.length === 0 && (
                  <p className="kv muted">选中文本 → 划词浮窗「划线」，即可收藏到此（点条目跳块，点 × 删除）。</p>
                )}
                {[...annos].reverse().map((a) => (
                  <button key={a.id} type="button" className="anno-item"
                    onClick={() => {
                      if (a.page !== docir.page) { docir.setPage(a.page); }
                      bj.setPendingBid(a.block_id || null);
                    }}
                    title={(a.quote || a.note || "").slice(0, 80)}>
                    <b className="kv rd-side-idx">[p{a.page}]</b>
                    <span className="rd-side-item-main">
                      {a.note || a.quote || "(无文本)"}
                    </span>
                    <span className="anno-del"
                      onClick={(e) => { e.stopPropagation(); removeHighlight(a.id); }}><X size={12} /></span>
                  </button>
                ))}
              </div>
              <div className="card">
                <h2>图表索引（{docir.outline.figures.length}）</h2>
                {docir.outline.figures.length === 0 && <p className="kv muted">本文档未解析出图表。</p>}
                <div className="rd-side-list">
                  {docir.outline.figures.map((f) => (
                    <button key={f.id} type="button" className="anno-item"
                      onClick={() => { if (f.page + 1 !== docir.page) docir.setPage(f.page + 1); }}
                      title={f.caption || f.id}>
                      <b className="kv rd-side-idx">[p{f.page + 1}]</b>
                      <span className="rd-side-item-main">
                        {f.caption || f.id}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            </aside>
          </div>
        </div>
      </div>

      {/* 沉浸态:左侧浮动目录按钮 + 抽屉(隐藏侧边栏后的导航补偿) */}
      {immersive && (
        <>
          <button type="button" className="icon-btn outline toc-float" data-testid="toc-float"
            title="目录（章节树）" aria-label="目录（章节树）"
            onClick={() => setTocDrawer((v) => !v)}>
            <List size={16} />
          </button>
          {tocDrawer && (
            <div className="toc-drawer-mask" onClick={() => setTocDrawer(false)} />
          )}
          <div className={`toc-drawer${tocDrawer ? " open" : ""}`} data-testid="toc-drawer">
            {tocBody}
          </div>
        </>
      )}
      <SelectionPopup sel={sel} targetLang={tr.transLang} onClose={() => setSel(null)}
        onHighlight={sel?.blockId ? addHighlight : undefined} highlightBusy={annoBusy} />

      {/* F：悬停翻译浮窗——只读缓存（hover 不调 LLM），未译块点按才触发单块翻译 */}
      {(() => {
        const ht = tr.hoverTrans;
        if (!ht) return null;
        const blk = (docir.pageData?.blocks ?? []).find((b) => b.id === ht.bid);
        const t = blk ? tr.trans[blk.id] : undefined;
        return (
          <div className="card rd-toast rd-hover-pop"
            style={{ top: Math.min(ht.y + 14, window.innerHeight - 220) }}
            onMouseLeave={() => tr.setHoverTrans(null)}>
            <div className="rd-pop-head">
              <b>悬停翻译（{ht.bid}）</b>
              <button type="button" className="icon-btn xs" aria-label="关闭悬停翻译"
                onClick={() => tr.setHoverTrans(null)}><X size={14} /></button>
            </div>
            {!blk && <p className="kv">块不在当前页。</p>}
            {blk?.type === "formula" && <p className="kv">公式块不翻译（LaTeX 原样保留）。</p>}
            {blk && blk.type !== "formula" && (
              <>
                {t ? (
                  <p className={`rd-hover-tr${t.format_ok ? "" : " kv"}`}
                    title={t.format_ok ? undefined : "占位符校验未过 · 已回退原文"}>
                    {t.text}
                  </p>
                ) : (
                  <>
                    <p className="kv rd-hover-hint">未翻译（悬停不调用 LLM）。</p>
                    <button type="button" className="mini-btn"
                      disabled={!!tr.translating}
                      onClick={() => tr.translateOneBlock(blk.id)}>
                      {tr.translating ? "翻译中…" : "翻译本块"}
                    </button>
                  </>
                )}
              </>
            )}
          </div>
        );
      })()}

      {/* v4：window.confirm → ConfirmDialog（受控式；确认后逻辑与原 confirm 一致） */}
      <ConfirmDialog
        open={confirmState !== null}
        onOpenChange={(o) => { if (!o) settleConfirm(false); }}
        title={confirmState?.title ?? ""}
        desc={confirmState?.desc}
        confirmLabel={confirmState?.confirmLabel ?? "确认"}
        danger={confirmState?.danger}
        onConfirm={() => settleConfirm(true)} />

      {toast && <div className="rd-toast">{toast}</div>}
    </>
  );
}

export default function ReaderPage() {
  return (
    <Suspense fallback={<div className="page"><div className="page-inner"><p className="kv">加载中…</p></div></div>}>
      <ReaderInner />
    </Suspense>
  );
}
