"use client";

/**
 * 证据时效条（时序生态第 5 步）：回答下方的一行摘要 + （≥2 个不同年份才画的）时间带。
 * - 有窗：「时间窗 2019 年起 · 库内命中 12 篇 · 窗外 7 篇」（final.time_window）
 * - 锚点带年份（评审 D1：≥1 条带年份即显示——单篇问答不再静默）：
 *   全部锚点带年份且同年 → 「证据均来自 2017 年的论文（N 条）」；多年份 → 「证据年份 2017–2022 · …」；
 *   部分锚点无年份 → 「证据年份 2017 年（带年份 N/M 条，其余年份未知）」（不说「均」）
 * - 被库内更晚论文引用（cited_by_newer 最大值 > 0）→ 追加「其中 K 篇被库内更晚的论文引用」
 * - 时间带：按年聚合锚点（≥2 个不同年份才画，单篇问答全部同年不画——清单 §二#9）
 * - 悬停显示「E3 · 2021 · 标题」；点击走 showEvidence（与正文 [E#] 同一链路）
 * 旧会话/无窗回放（anchors 无 year、无 time_window）自动隐藏——零影响约束。
 */
import { useMemo } from "react";
import type { Anchor, FinalEvent, Paper } from "@/lib/api";

export default function EvidenceTimeBand({ final, papers, onEvidence }: {
  final: FinalEvent;
  papers: Paper[];
  onEvidence: (eid?: string, anchor?: Anchor, quote?: string) => void;
}) {
  const data = useMemo(() => {
    const anchors = final.anchors ?? {};
    const entries = Object.entries(anchors) as [string, Anchor][];
    const titleOf = new Map(papers.map((p) => [p.id, (p.title || p.id).replace(/\n/g, " ")]));
    const dated = entries
      .filter(([, a]) => a.year != null)
      .map(([eid, a]) => ({ eid, year: a.year as number, a }));
    const years = [...new Set(dated.map((d) => d.year))].sort((x, y) => x - y);
    const byYear = new Map<number, { eid: string; a: Anchor }[]>();
    for (const d of dated) {
      const arr = byYear.get(d.year) ?? [];
      arr.push({ eid: d.eid, a: d.a });
      byYear.set(d.year, arr);
    }
    const outOfWindow = entries.filter(([, a]) => a.in_window === false);
    // 评审 D4：「有新版」按论文去重计数（同一论文多个锚点算 1 篇）
    const superseded = [...new Set(entries.filter(([, a]) => !!a.superseded_by)
      .map(([, a]) => a.paper_id))];
    // 评审 D1：被库内更晚论文引用的论文数（按论文去重）与锚点条数
    const newerPapers = [...new Set(entries.filter(([, a]) => (a.cited_by_newer ?? 0) > 0)
      .map(([, a]) => a.paper_id))];
    return { datedCount: dated.length, totalCount: entries.length, years, byYear,
             outOfWindow, superseded, newerPapers, titleOf, tw: final.time_window };
  }, [final, papers]);

  const hasBand = data.years.length >= 2;
  const hasWindowLine = !!data.tw;
  const hasEvidenceLine = data.years.length > 0;   // 评审 D1：1 条带年份即显示
  if (!hasWindowLine && !hasEvidenceLine) return null;

  const twPapers = data.tw?.papers;
  return (
    <div className="evidence-time-band" data-testid="evidence-time-band"
      style={{ marginTop: "var(--space-2)", fontSize: 12, color: "var(--ink-2)" }}>
      {hasWindowLine && (
        <div className="kv" style={{ margin: 0 }}>
          🕘 时间窗 {data.tw!.label || data.tw!.mode}
          {twPapers && ` · 库内命中 ${twPapers.in.length} 篇 · 窗外 ${twPapers.outside.length} 篇`}
          {twPapers?.undated.length ? ` · 未标年份 ${twPapers.undated.length} 篇` : ""}
        </div>
      )}
      {hasEvidenceLine && (
        <div className="kv" style={{ margin: "2px 0 0" }}>
          {data.years.length === 1
            ? (data.datedCount === data.totalCount
              ? <>证据均来自 {data.years[0]} 年的论文（{data.datedCount} 条）</>
              // 复检低11：部分锚点无年份时「均来自」说过头了——如实标注覆盖面
              : <>证据年份 {data.years[0]} 年（带年份 {data.datedCount}/{data.totalCount} 条，其余年份未知）</>)
            : (data.datedCount === data.totalCount
              ? <>证据年份 {data.years[0]}–{data.years[data.years.length - 1]}</>
              : <>证据年份 {data.years[0]}–{data.years[data.years.length - 1]}
                （带年份 {data.datedCount}/{data.totalCount} 条）</>)}
          {data.outOfWindow.length > 0 && ` · ${data.outOfWindow.length} 条超窗`}
          {data.superseded.length > 0 && ` · ${data.superseded.length} 篇有新版`}
          {data.newerPapers.length > 0
            && `，其中 ${data.newerPapers.length} 篇被库内更晚的论文引用`}
        </div>
      )}
      {hasBand && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 4 }}>
          {data.years.map((y) => {
            const items = data.byYear.get(y) ?? [];
            const first = items[0];
            const titles = [...new Set(items.map((i) => data.titleOf.get(i.a.paper_id) ?? ""))]
              .filter(Boolean).slice(0, 2).join(" · ");
            return (
              <button key={y} type="button" className="chip num clickable"
                style={{ cursor: "pointer", fontSize: 11 }}
                title={`${first.eid} · ${y}${titles ? ` · ${titles}` : ""}`}
                onClick={() => onEvidence(first.eid, first.a)}>
                {y} ×{items.length}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
