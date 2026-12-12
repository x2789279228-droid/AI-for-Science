"use client";

/** 阅读器顶栏（R13 自 reader 页逐字迁出）：返回/标题/视图 seg/页码/章节导航/
 *  翻译动作（方向/本页/全文/悬停即译/停止）/搜索（页内|全文）/沉浸/⋯菜单。 */
import Link from "next/link";
import { useEffect, useRef } from "react";
import {
  ArrowLeft, ArrowRight, Columns, FileText, Languages, Maximize, More, PanelRight,
  Search, Stop,
} from "@/components/icons";
import type { TocEntry, ViewMode } from "@/features/reader/docir-types";

export interface ReaderToolbarProps {
  title: string;
  view: ViewMode;
  setView: (v: ViewMode) => void;
  sideOpen: boolean;
  setSideOpen: React.Dispatch<React.SetStateAction<boolean>>;
  page: number;
  setPage: React.Dispatch<React.SetStateAction<number>>;
  pages: number[];
  toc: TocEntry[];
  activeToc: TocEntry | null;
  tocKey: (t: TocEntry) => string;
  gotoSection: (t: TocEntry) => void;
  transLang: "zh" | "en";
  onSwitchLang: (l: "zh" | "en") => void;
  translating: { done: number; total: number } | null;
  translatingAll: boolean;
  autoHover: boolean;
  onTranslatePage: () => void;
  onTranslateAll: () => void;
  onStopTranslateAll: () => void;
  onToggleAutoHover: () => void;
  searchMode: "page" | "full";
  onToggleSearchMode: () => void;
  query: string;
  setQuery: (q: string) => void;
  searchInputRef: React.MutableRefObject<HTMLInputElement | null>;
  immersive: boolean;
  setImmersive: (v: boolean) => void;
  moreOpen: boolean;
  setMoreOpen: React.Dispatch<React.SetStateAction<boolean>>;
  exporting: boolean;
  onExportDoc: (fmt: "md" | "html") => void;
  onExportServerPdf: (layout: "overlay" | "bilingual") => void;
  onToggleMeta: () => void;
  onToggleReport: () => void;
  isPaperDoc: boolean;
  parseEngine?: string;
}

export default function ReaderToolbar(p: ReaderToolbarProps) {
  const moreWrapRef = useRef<HTMLSpanElement>(null);
  const { moreOpen, setMoreOpen } = p;

  // ⋯ 菜单：Esc / 点击触发器与弹层之外关闭（此前只能再点一次触发器）
  useEffect(() => {
    if (!moreOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMoreOpen(false);
    };
    const onDown = (e: MouseEvent) => {
      const wrap = moreWrapRef.current;
      if (wrap && !wrap.contains(e.target as Node)) setMoreOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [moreOpen, setMoreOpen]);

  return (
    <div className="toolbar rd-toolbar">
      <Link href="/reader" className="icon-btn" aria-label="返回书架" title="返回书架">
        <ArrowLeft size={16} />
      </Link>
      {/* 页面级 h1（原为 span，/reader/[id] 缺一级标题）：外观由 .rd-toolbar h1.rd-toolbar-title 保持不变 */}
      <h1 className="rd-toolbar-title" title={p.title}>{p.title}</h1>
      <span className="toolbar-spacer" />
      {/* §6.1 视图分段控件（三视图）+ 画布视图入口 */}
      <span className="seg" role="group" aria-label="视图切换">
        {([["bilingual", "双语"], ["text", "DocIR"], ["pdf-bilingual", "PDF↔译文"]] as [ViewMode, string][]).map(([m, label]) => (
          <button key={m} type="button" className={p.view === m ? "on" : ""}
            data-testid={`view-${m}`} aria-pressed={p.view === m}
            onClick={() => p.setView(m)}>{label}</button>
        ))}
      </span>
      <button type="button" className={`icon-btn${p.view === "pdf" ? " on" : ""}`}
        data-testid="view-pdf" aria-label="PDF 原文" aria-pressed={p.view === "pdf"}
        title="PDF 原文" onClick={() => p.setView("pdf")}><FileText size={16} /></button>
      <button type="button" className={`icon-btn${p.view === "compare" ? " on" : ""}`}
        data-testid="view-compare" aria-label="原版对照" aria-pressed={p.view === "compare"}
        title="原版对照" onClick={() => p.setView("compare")}><Columns size={16} /></button>
      {/* 右栏（批注 / 图表索引）开关：栏收起后栏内按钮不可达，开关必须留在工具条。
          不走 .on 态（蓝色留给三视图的选中态），只用 aria-pressed 表达 */}
      <button type="button" className="icon-btn"
        data-testid="side-toggle" aria-label={p.sideOpen ? "收起右栏" : "展开右栏"} aria-pressed={p.sideOpen}
        title={p.sideOpen ? "收起右栏" : "展开右栏"}
        onClick={() => p.setSideOpen((v) => !v)}><PanelRight size={16} /></button>
      {/* 页码 */}
      <span className="rd-pager">
        <button type="button" className="icon-btn sm" aria-label="上一页" title="上一页（←）"
          onClick={() => p.setPage(Math.max(1, p.page - 1))}><ArrowLeft size={14} /></button>
        <select className="input input-sm rd-page-select" value={p.page} aria-label="页码"
          onChange={(e) => p.setPage(Number(e.target.value))}>
          {p.pages.map((pg) => <option key={pg} value={pg + 1}>p{pg + 1}</option>)}
        </select>
        <button type="button" className="icon-btn sm" aria-label="下一页" title="下一页（→）"
          onClick={() => p.setPage(Math.min((p.pages.at(-1) ?? 0) + 1, p.page + 1))}><ArrowRight size={14} /></button>
      </span>
      {p.toc.length > 0 && (() => {
        const idx = p.activeToc ? p.toc.findIndex((t) => p.tocKey(t) === p.tocKey(p.activeToc!)) : -1;
        const prev = idx > 0 ? p.toc[idx - 1] : null;
        const next = idx >= 0 && idx < p.toc.length - 1 ? p.toc[idx + 1] : null;
        return (
          <span className="rd-chapter-nav">
            <button type="button" className="mini-btn" disabled={!prev}
              onClick={() => prev && p.gotoSection(prev)}
              title={prev ? `上一章：${prev.title}` : "已在最早章节"}>
              <ArrowLeft size={12} /> 上一章
            </button>
            <button type="button" className="mini-btn" disabled={!next}
              onClick={() => next && p.gotoSection(next)}
              title={next ? `下一章：${next.title}` : "已在最后章节"}>
              下一章 <ArrowRight size={12} />
            </button>
          </span>
        );
      })()}
      <span className="seg" role="group" aria-label="翻译方向">
        {([["zh", "英→中"], ["en", "中→英"]] as ["zh" | "en", string][]).map(([l, label]) => (
          <button key={l} type="button" data-testid={`trans-lang-${l}`}
            className={p.transLang === l ? "on" : ""} aria-pressed={p.transLang === l}
            title="翻译方向（切换后拉取对应方向缓存；中文论文自动默认中→英）"
            onClick={() => p.onSwitchLang(l)}>{label}</button>
        ))}
      </span>
      {p.view !== "pdf" && (
        <button type="button" className="mini-btn" onClick={p.onTranslatePage}
          title="翻译本页（block 级，公式/代码/引用标记占位符保护，缓存续译）— 快捷键 t">
          <Languages size={12} /> {p.translating ? `翻译中 ${p.translating.done}/${p.translating.total}…` : "翻译本页"}
        </button>
      )}
      {p.view !== "pdf" && !p.translatingAll && (
        <button type="button" className="mini-btn" onClick={p.onTranslateAll}
          title="整篇翻译：已译块自动跳过（缓存续译），公式块不译，可中断续跑；含表格与图注">
          翻译全文
        </button>
      )}
      {p.view !== "pdf" && (
        <button type="button" className={`mini-btn${p.autoHover ? " rd-mini-on" : ""}`}
          onClick={p.onToggleAutoHover}
          title="悬停即译：开启后悬停未译块自动触发单块翻译（默认关闭=只读缓存，点击才译，省 token）">
          悬停即译{p.autoHover ? "·开" : "·关"}
        </button>
      )}
      {p.translatingAll && (
        <button type="button" className="mini-btn danger" onClick={p.onStopTranslateAll}
          title="中断整篇翻译——已完成块已落缓存，重试即续译">
          <Stop size={12} /> 停止整篇（{p.translating?.done ?? 0}/{p.translating?.total ?? 0}）
        </button>
      )}
      <button type="button" className={`mini-btn${p.searchMode === "full" ? " rd-mini-on" : ""}`}
        onClick={p.onToggleSearchMode}
        title="页内：过滤当前页块；全文：FTS 检索全篇 chunk（跨页跳转）— 快捷键 / 聚焦">
        <Search size={12} /> {p.searchMode === "page" ? "页内" : "全文"}
      </button>
      <input ref={p.searchInputRef} className="input input-sm rd-search"
        aria-label={p.searchMode === "page" ? "页内搜索" : "全文搜索"}
        placeholder={p.searchMode === "page" ? "页内搜索…" : "全文搜索…（≥2 字符，FTS）"}
        value={p.query} onChange={(e) => p.setQuery(e.target.value)} />
      <button type="button" className="mini-btn" data-testid="reader-immersive"
        title="沉浸阅读：隐藏侧边栏与标题树，正文占满视口（目录收为左侧浮动按钮 · Esc 退出）"
        onClick={() => p.setImmersive(!p.immersive)}>
        <Maximize size={12} /> {p.immersive ? "退出沉浸" : "沉浸阅读"}
      </button>
      <span className="more-menu-wrap" ref={moreWrapRef}>
        <button type="button" className="icon-btn" data-testid="reader-more"
          aria-label="更多操作" title="更多操作"
          aria-haspopup="menu" aria-expanded={p.moreOpen}
          onClick={() => p.setMoreOpen((v) => !v)}><More size={16} /></button>
        {p.moreOpen && (
          <div className="more-pop" data-testid="reader-more-pop" role="menu"
            aria-label="更多操作">
            <button type="button" role="menuitem" disabled={p.exporting} onClick={() => { p.onExportDoc("md"); p.setMoreOpen(false); }}
              title="导出中英对照 Markdown（公式/代码保留英文 LaTeX；未译块仅原文）">
              {p.exporting ? "导出中…" : "导出 MD"}
            </button>
            <button type="button" role="menuitem" disabled={p.exporting} onClick={() => { p.onExportDoc("html"); p.setMoreOpen(false); }}
              title="导出中英对照 HTML（内联样式，离线可看）">导出 HTML</button>
            <button type="button" role="menuitem" disabled={p.exporting} onClick={() => { p.onExportServerPdf("overlay"); p.setMoreOpen(false); }}
              title="服务端导出：原 PDF 原位替换译文（公式/表格/图片不动；放不下的块进文末补遗页）">导出 PDF（原位）</button>
            <button type="button" role="menuitem" disabled={p.exporting} onClick={() => { p.onExportServerPdf("bilingual"); p.setMoreOpen(false); }}
              title="服务端导出：原页+译文页交替的双语 PDF">导出 PDF（双语）</button>
            <hr />
            <button type="button" role="menuitem" onClick={() => { p.onToggleMeta(); p.setMoreOpen(false); }}
              title={p.isPaperDoc ? "作者+机构/摘要/venue·DOI" : "作者/摘要等文档信息"}>
              {p.isPaperDoc ? "文献信息" : "文档信息"}</button>
            <button type="button" role="menuitem" onClick={() => { p.onToggleReport(); p.setMoreOpen(false); }}
              title="六指标+解析引擎+峰值内存">解析报告 {p.parseEngine ?? ""}</button>
          </div>
        )}
      </span>
    </div>
  );
}
