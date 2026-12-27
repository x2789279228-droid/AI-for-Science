"use client";

/** 右栏与正文附卡（R13 自 reader 页逐字迁出，子午星图 P5）：
 *  批注与划线侧栏 / 图表索引侧栏 / 本页图与表 AccCard。 */
import { API } from "@/lib/api";
import { X } from "@/components/icons";
import { AccCard, InlineMathText } from "./blocks";
import { truncateInlineMathSafe } from "@/features/reader/inline-math";
import type { Annotation } from "@/lib/annotations";
import type { Figure, PagePayload } from "@/features/reader/docir-types";

export function AnnoSidePanel({ annos, page, setPage, onJumpBlock, onRemove }: {
  annos: Annotation[];
  page: number;
  setPage: (p: number) => void;
  onJumpBlock: (bid: string | null) => void;
  onRemove: (aid: string) => void;
}) {
  return (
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
        /* 原 span 删除钮嵌在跳转 <button> 里（button 不可嵌套，键盘用户删不了划线）：
           行改为 div.anno-item-row（盒模型同 .anno-item），跳转与删除各是真 <button> */
        <div key={a.id} className="anno-item-row">
          <button type="button" className="anno-item-jump"
            onClick={() => {
              if (a.page !== page) { setPage(a.page); }
              onJumpBlock(a.block_id || null);
            }}
            title={(a.quote || a.note || "").slice(0, 80)}>
            <b className="kv rd-side-idx">[p{a.page}]</b>
            <span className="rd-side-item-main">
              {a.note || a.quote || "(无文本)"}
            </span>
          </button>
          <button type="button" className="anno-del" aria-label="删除这条划线"
            onClick={() => onRemove(a.id)}><X size={12} /></button>
        </div>
      ))}
    </div>
  );
}

export function FigureIndexPanel({ figures, page, setPage }: {
  figures: Figure[]; page: number; setPage: (p: number) => void;
}) {
  return (
    <div className="card">
      <h2>图表索引（{figures.length}）</h2>
      {figures.length === 0 && <p className="kv muted">本文档未解析出图表。</p>}
      <div className="rd-side-list">
        {figures.map((f) => (
          <button key={f.id} type="button" className="anno-item"
            onClick={() => { if (f.page + 1 !== page) setPage(f.page + 1); }}
            title={f.caption || f.id}>
            <b className="kv rd-side-idx">[p{f.page + 1}]</b>
            <span className="rd-side-item-main">
              {f.caption ? <InlineMathText text={f.caption} /> : f.id}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** 本页图（带 image_path 才渲染缩略图卡）与表（三线表/原始 markdown）。 */
export function PageFiguresTables({ id, figures, tables, page }: {
  id: string;
  figures: Figure[];
  tables: NonNullable<PagePayload["tables"]>;
  page: number;
}) {
  return (
    <>
      {figures.filter((f) => f.image_path).map((f) => (
        <AccCard key={f.id} defaultOpen
          title={<span>图 {f.id}（第 {f.page + 1} 页）{f.caption ? <>· <InlineMathText text={truncateInlineMathSafe(f.caption, 60)} /></> : null}</span>}>
          <img src={`${API}/api/papers/${id}/figure/${f.id}`} alt={f.caption || f.id}
            className="rd-fig-img"
            onError={(e) => { (e.target as HTMLImageElement).style.display = "none"; }} />
        </AccCard>
      ))}

      {tables.filter((t) => t.page === page - 1).map((t) => (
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
    </>
  );
}
