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
 *
 * 编排（R13 自 app/reader/[id]/page.tsx 迁入）：域逻辑在 features/reader/*（十 hooks +
 * 纯函数），视图拆分至 components/reader/*（Toolbar/Panels/Panes/ReferencesPanel/
 * SidePanels/Overlays/MetaCards/blocks）。本文件承载：状态编排、视图派生（displayBlocks/
 * activeToc/blocks 过滤）、块渲染闭包、导出/跳转动作与页面组合。
 * 所有行为语义与拆分前一致（JSX 逐字，回调经 props 直传）。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { API, Paper, SearchHit } from "@/lib/api";
import { useIsland } from "@/lib/island";
import { lsGet, lsSet } from "@/lib/storage";
import { useShell } from "@/components/ShellContext";
import { Check, X } from "@/components/icons";
import EmptyState from "@/components/EmptyState";
import ReaderToolbar from "@/components/reader/Toolbar";
import ReaderPanes from "@/components/reader/Panes";
import type { PdfScrollerHandle } from "@/components/reader/PdfScroller";
import ReferencesPanel from "@/components/reader/ReferencesPanel";
import { StatusStrip, TocTree, SearchPanel } from "@/components/reader/Panels";
import { AnnoSidePanel, FigureIndexPanel, PageFiguresTables } from "@/components/reader/SidePanels";
import { ConfirmHost, HoverPop, ImmersiveToc } from "@/components/reader/Overlays";
import { QualityPanel, PaperMetaCard, SelectionPopup } from "@/components/reader/MetaCards";
import { CitationChips, FormulaBlock, InlineMathText } from "@/components/reader/blocks";
import type { Block, TocEntry, ViewMode } from "@/features/reader/docir-types";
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

export default function ReaderView() {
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
  const pdfScrollerRef = useRef<PdfScrollerHandle | null>(null);
  const [anchorPage, setAnchorPage] = useState<number | null>(null);
  const totalPages = useMemo(() => {
    const pages = docir.outline?.pages ?? [];
    const pc = docir.outline?.meta?.page_count ?? 0;
    return Math.max(1, pc, (pages.at(-1) ?? -1) + 1);
  }, [docir.outline]);
  const handlePdfPageChange = (pg: number) => {
    docir.setPage(pg);
  };

  // ---- 翻译域（方向/本页/单块/整篇/悬停） ----
  const tr = useReaderTranslate({
    id, page: docir.page, blockCount: docir.outline?.block_count ?? 0, askConfirm,
  });

  /** 详情到达：中文论文（标题 CJK≥2）默认中→英方向；英文默认英→中
   *  （手动切换标记 trans_lang_manual 优先）。hoisted——onPaperLoaded 经
   *  useDocir 的 latest-ref 在详情 resolve 时调用（晚于 tr 初始化，无 TDZ）。 */
  function onPaperLoaded(p: Paper) {
    const cjk = ((p.title ?? "").match(/[\u4e00-\u9fff]/g) ?? []).length;
    tr.setTransLang((cur) => (cjk >= 2 && !lsGet("trans_lang_manual") ? "en" : cur));
  }

  // ---- 双栏联动（pane refs + observer 同步 + 章节推导） ----
  const ps = usePaneSync(view, docir.page, docir.pageData, setFocusBbox);

  // ---- 续读恢复与位置持久化 ----
  useReadingPos(id, docir.outline, urlPage, docir.page, view, docir.setPage, setView, showToast);

  // ---- 划词浮窗 + 批注层 ----
  const { sel, setSel, onTextMouseUp, annos, annoBusy, addHighlight, removeHighlight } =
    useSelectionAnnotate(id, docir.page, docir.pageData);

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

  // ---- P2-2：连续滚动 / 跨页联动 ----
  // 页码 → URL ?page= 同步（深链 / 刷新可回到当前页；history.replaceState 不触发路由跳转）
  useEffect(() => {
    if (!docir.outline) return;
    try {
      const sp = new URLSearchParams(window.location.search);
      if (sp.get("page") === String(docir.page)) return;
      sp.set("page", String(docir.page));
      const qs = sp.toString();
      window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
    } catch { /* history 不可用（隐私模式等）忽略 */ }
  }, [docir.outline, docir.page]);

  // 定位块（TOC / 引用 / 全文搜索 / 右栏点击）设了 focusBbox 时，把 PDF 连续滚动容器带到该 bbox
  useEffect(() => {
    if (!focusBbox || (view !== "pdf" && view !== "pdf-bilingual")) return;
    pdfScrollerRef.current?.scrollToPage(docir.page, { bbox: focusBbox });
  }, [focusBbox, view, docir.page]);

  // 右栏「上一页/下一页」：等目标页数据就绪后，锚定该页首个可定位块（bbox + 闪高亮）
  useEffect(() => {
    if (anchorPage == null || docir.page !== anchorPage || docir.loadedPage !== anchorPage) return;
    const first = (docir.pageData?.blocks ?? []).find((b) => b.bbox?.length === 4);
    if (first) {
      setFocusBbox(first.bbox);
      flash(first.id);
    }
    setAnchorPage(null);
  }, [anchorPage, docir.page, docir.loadedPage, docir.pageData, flash, setFocusBbox]);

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

  // ---- P2-2：右栏译文翻页（左栏 PDF 连续滚动同步滚到目标页） ----
  const stepPdfPage = (dir: 1 | -1) => {
    const target = Math.min(totalPages, Math.max(1, docir.page + dir));
    if (target === docir.page) return;
    docir.setPage(target);
    setAnchorPage(target);
  };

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
      <b><InlineMathText text={b.text} /></b>
    ) : (
      <p>{cite ? <CitationChips text={b.text} onCite={isPaperDoc ? rn.gotoRef : undefined}
        highlightRef={rn.highlightRef} /> : <InlineMathText text={b.text} />}</p>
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
              {" · "}bbox {b.bbox
                ? `[${b.bbox.map((x) => Number(x).toFixed(2)).join(", ")}]`
                : "—"}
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
        <div className="page-inner rd-page-inner">
          {/* 顶部工具栏：返回 / 标题 / 视图切换 / 页码 / 操作 */}
          <ReaderToolbar
            title={meta.title || docir.paper?.title || "阅读器"}
            view={view} setView={setView}
            sideOpen={sideOpen} setSideOpen={setSideOpen}
            page={docir.page} setPage={docir.setPage} pages={pages}
            toc={docir.outline.toc} activeToc={activeToc} tocKey={tocKey}
            gotoSection={bj.gotoSection}
            transLang={tr.transLang}
            onSwitchLang={(l) => {
              lsSet("trans_lang_manual", "1");
              tr.setTransLang(l);
            }}
            translating={tr.translating} translatingAll={tr.translatingAll}
            autoHover={tr.autoHover}
            onTranslatePage={tr.translatePage} onTranslateAll={tr.translateAll}
            onStopTranslateAll={tr.stopTranslateAll} onToggleAutoHover={tr.toggleAutoHover}
            searchMode={searchMode}
            onToggleSearchMode={() => { setSearchMode((m) => (m === "page" ? "full" : "page")); fts.clearHits(); }}
            query={query} setQuery={setQuery} searchInputRef={searchInputRef}
            immersive={immersive} setImmersive={setImmersive}
            moreOpen={moreOpen} setMoreOpen={setMoreOpen}
            exporting={exporting}
            onExportDoc={exportDoc} onExportServerPdf={exportServerPdf}
            onToggleMeta={() => setShowMeta((v) => !v)}
            onToggleReport={() => setShowReport((s) => !s)}
            isPaperDoc={isPaperDoc} parseEngine={meta.parse_engine}
          />

          {/* 元信息 chips + 阅读进度 */}
          <StatusStrip page={docir.page} pageLoading={docir.pageLoading}
            activeToc={activeToc} meta={meta} outline={docir.outline}
            translating={tr.translating} />

          {/* 三栏：标题树 / 主体 / 批注·图表侧栏 */}
          <div className={`rd-layout${sideOpen ? " with-side" : ""}`}>
            <div className="card toc-panel rd-toc">
              <TocTree outline={docir.outline} activeToc={activeToc}
                gotoSection={bj.gotoSection} closeDrawer={() => setTocDrawer(false)} />
            </div>

            <div className="rd-main">
              {/* D：全文搜索结果（跨页命中点击 → 换页 + pendingBid 块级定位） */}
              {searchMode === "full" && query.trim().length >= 2 && (fts.searching || fts.searchHits) && (
                <SearchPanel searching={fts.searching} searchHits={fts.searchHits}
                  query={query} onJump={jumpToHit} />
              )}

              {showMeta && <PaperMetaCard meta={meta} arxivId={meta.arxiv_id} />}
              {showReport && <QualityPanel meta={meta} paperId={id as string} showRefs={isPaperDoc} />}

              <ReaderPanes
                id={id as string} view={view} page={docir.page} blocks={blocks}
                pageCount={totalPages}
                immersive={immersive} annos={annos}
                bbox={urlBbox ?? focusBbox} focusBbox={focusBbox} setFocusBbox={setFocusBbox}
                onTextMouseUp={onTextMouseUp}
                textPaneRef={ps.textPaneRef} origPaneRef={ps.origPaneRef}
                zhPaneRef={ps.zhPaneRef} pdfBiPaneRef={ps.pdfBiPaneRef}
                pdfScrollerRef={pdfScrollerRef}
                onPageChange={handlePdfPageChange} onPageStep={stepPdfPage}
                onScrollTrack={ps.trackSection}
                flashBid={flashBid} flash={flash}
                trans={tr.trans}
                onBlockEnter={tr.onBlockEnter} onBlockLeave={tr.onBlockLeave}
                renderBlockBody={renderBlockBody} renderTextBlocks={renderTextBlocks}
              />

              <ReferencesPanel
                visible={view !== "pdf" && isPaperDoc && refs.length > 0}
                refs={refs}
                open={rn.refsOpen} onToggle={() => rn.setRefsOpen((v) => !v)}
                panelRef={rn.refsPanelRef}
                highlightRef={rn.highlightRef} onJump={rn.jumpFromRef}
                libraryArxivIds={rn.libraryArxivIds} fullRefsIndex={fullRefsIndex}
                refQuality={refQuality} hideCheapRefs={hideCheapRefs}
                onHideCheapRefs={() => setHideCheapRefs((v) => !v)}
              />

              <PageFiguresTables id={id as string} figures={pageFigures}
                tables={docir.pageData?.tables ?? []} page={docir.page} />
            </div>

            {/* 子午星图 P5：右栏（批注 / 图表索引，可收起） */}
            <aside className={`rd-side${sideOpen ? "" : " closed"}`}
              aria-label="批注与图表索引">
              <AnnoSidePanel annos={annos} page={docir.page} setPage={docir.setPage}
                onJumpBlock={bj.setPendingBid} onRemove={removeHighlight} />
              <FigureIndexPanel figures={docir.outline.figures}
                page={docir.page} setPage={docir.setPage} />
            </aside>
          </div>
        </div>
      </div>

      {/* 沉浸态:左侧浮动目录按钮 + 抽屉(隐藏侧边栏后的导航补偿) */}
      {immersive && (
        <ImmersiveToc open={tocDrawer} onToggle={() => setTocDrawer((v) => !v)}>
          <TocTree outline={docir.outline} activeToc={activeToc}
            gotoSection={bj.gotoSection} closeDrawer={() => setTocDrawer(false)} />
        </ImmersiveToc>
      )}
      <SelectionPopup sel={sel} targetLang={tr.transLang} onClose={() => setSel(null)}
        onHighlight={sel?.blockId ? addHighlight : undefined} highlightBusy={annoBusy} />

      {/* F：悬停翻译浮窗——只读缓存（hover 不调 LLM），未译块点按才触发单块翻译 */}
      {tr.hoverTrans && (
        <HoverPop hover={tr.hoverTrans} blocks={docir.pageData?.blocks ?? []}
          trans={tr.trans} translating={tr.translating}
          onTranslateOne={tr.translateOneBlock} onClose={() => tr.setHoverTrans(null)} />
      )}

      {/* v4：window.confirm → ConfirmDialog（受控式；确认后逻辑与原 confirm 一致） */}
      <ConfirmHost state={confirmState} onSettle={settleConfirm} />

      {toast && <div className="rd-toast">{toast}</div>}
    </>
  );
}

export function ReaderPageFallback() {
  return <div className="page"><div className="page-inner"><p className="kv">加载中…</p></div></div>;
}
