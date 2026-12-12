"use client";

/** 阅读器面板组（R13 自 reader 页逐字迁出）：状态条（页码/章节/元信息 chips/进度）、
 *  标题树（常规面板与沉浸态抽屉共用）、全文搜索结果面板。 */
import { markSnippet } from "./blocks";
import type { SearchHit } from "@/lib/api";
import { Alert } from "@/components/icons";
import type { DocIRMeta, OutlinePayload, TocEntry } from "@/features/reader/docir-types";

/** 元信息 chips + 阅读进度（按页计——正文按需加载，页级即诚实口径）。 */
export function StatusStrip({ page, pageLoading, activeToc, meta, outline, translating }: {
  page: number; pageLoading: boolean; activeToc: TocEntry | null;
  meta: DocIRMeta; outline: OutlinePayload;
  translating: { done: number; total: number } | null;
}) {
  return (
    <div className="rd-status">
      <span className="kv rd-status-page">第 {page} 页{pageLoading ? " · 加载中…" : ""}</span>
      {activeToc && (
        <span className="chip" title="当前章节（随滚动/翻页更新）">
          §{activeToc.title.length > 26 ? `${activeToc.title.slice(0, 26)}…` : activeToc.title}
        </span>
      )}
      <span className="chip">{meta.page_count} 页</span>
      <span className="chip num">{outline.block_count} blocks</span>
      <span className="chip">{outline.tables_count} 表 · {outline.figures.length} 图
        {meta.quality?.formula_count ? ` · ${meta.quality.formula_count} 公式` : ""}</span>
      {meta.scanned && (
        <span className="chip warn" title="含扫描/OCR 识别页，识别结果可能不准确">
          <Alert size={12} />扫描件 · OCR/VLM
        </span>
      )}
      {meta.long_doc && (
        <span className="chip" title="超长文档：按需加载已启用，标题树秒开，正文按页拉取">
          长文档 · 按需加载
        </span>
      )}
      <span className="rd-status-bars">
        <div className="progress rd-progress-read"
          title={`阅读进度：第 ${page}/${meta.page_count} 页`}>
          <div style={{
            width: `${Math.min(100, Math.round((page / Math.max(1, meta.page_count)) * 100))}%`,
          }} />
        </div>
        {translating && (
          <div className="progress">
            <div style={{
              width: `${translating.total ? Math.round((translating.done / translating.total) * 100) : 5}%`,
            }} />
          </div>
        )}
      </span>
    </div>
  );
}

/** 标题树:常规 TOC 面板与沉浸态浮动抽屉共用同一元素描述(元素可复用,无组件重挂载)。 */
export function TocTree({ outline, activeToc, gotoSection, closeDrawer }: {
  outline: OutlinePayload;
  activeToc: TocEntry | null;
  gotoSection: (t: TocEntry) => void;
  closeDrawer: () => void;
}) {
  const tocKey = (t: TocEntry) => t.id ?? `${t.page}:${t.title}`;
  return (
    <>
      <h2>标题树（{outline.meta.parse_engine === "mineru" ? "MinerU" : "DocIR"} 解析）</h2>
      {outline.toc.map((t, i) => (
        <div key={i} style={{ paddingLeft: (t.level - 1) * 14 }}>
          <span
            className={`toc-item${activeToc && tocKey(t) === tocKey(activeToc) ? " active" : ""}`}
            role="button" tabIndex={0}
            onClick={() => { gotoSection(t); closeDrawer(); }}
            onKeyDown={(e) => {
              if (e.key !== "Enter" && e.key !== " ") return;
              e.preventDefault();
              gotoSection(t); closeDrawer();
            }}
            title="块级跳转：定位到本章首个标题块并高亮">
            {t.level === 1 ? <b>{t.title}</b> : t.title}
            {t.appendix && <span className="chip rd-toc-appendix"
              title="附录章节（结构化标记）">附录</span>}
            <span className="toc-page">p{t.page + 1}</span>
          </span>
        </div>
      ))}
      {outline.toc.length === 0 && <p className="kv">未识别出标题结构。</p>}
    </>
  );
}

/** D：全文搜索结果（跨页命中点击 → 换页 + pendingBid 块级定位）。 */
export function SearchPanel({ searching, searchHits, query, onJump }: {
  searching: boolean;
  searchHits: SearchHit[] | null;
  query: string;
  onJump: (h: SearchHit) => void;
}) {
  return (
    <div className="card rd-search-panel">
      <h2>全文搜索{searching ? "中…" : `（${searchHits?.length ?? 0} 条 · FTS）`}</h2>
      {(searchHits ?? []).map((h) => (
        <div key={h.chunk_id} className="rd-hit" role="button" tabIndex={0}
          onClick={() => onJump(h)}
          onKeyDown={(e) => {
            if (e.key !== "Enter" && e.key !== " ") return;
            e.preventDefault();
            onJump(h);
          }}>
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
      {!searching && searchHits?.length === 0 && <p className="kv">无命中。</p>}
    </div>
  );
}
