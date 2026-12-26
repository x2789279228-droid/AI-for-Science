"use client";

/** 图谱洞察卡组（R14 自 app/graph/page.tsx 逐字迁出）：
 *  领域综述（五节结构）/ 外部进展核查 / 社区综述（论断标注，标注式不回写）/ 研究缝隙。 */
import { Check, X } from "@/components/icons";
import { EvidenceText } from "@/features/graph/labels";
import type { FutureCheckItem, IdeaItem, SurveySection } from "@/lib/api";

export function SurveyCard({ sections, note, cached, activeCount, onExport, onCollapse }: {
  sections: SurveySection[]; note: string; cached: boolean;
  activeCount: number; onExport: () => void;
  onCollapse: () => void;
}) {
  if (sections.length === 0) return null;
  return (
    <div className="card card-in" style={{ ["--i" as string]: 2 }}>
      <div className="gp-card-head">
        <h2>领域综述（整批 {activeCount} 篇 · 五节结构）
          {cached && <span className="chip ok">缓存命中</span>}
        </h2>
        <div className="gp-card-actions">
          <button className="mini-btn" onClick={onExport}>导出 MD</button>
          <button className="mini-btn" onClick={onCollapse}>收起</button>
        </div>
      </div>
      {note && <p className="kv">{note}</p>}
      {sections.map((s) => (
        <div key={s.title} className="gp-section">
          <h3 className="gp-h3">{s.title}</h3>
          <EvidenceText text={s.content} anchors={s.anchors ?? {}} />
        </div>
      ))}
    </div>
  );
}

export function ChecksCard({ checks, msg }: { checks: FutureCheckItem[]; msg: string }) {
  return (
    <div className="card card-in" style={{ ["--i" as string]: 3 }}>
      <h2>外部最新进展核查 <span className="chip">S2 证据 · open_unverified 诚实态</span></h2>
      <p className="kv">{msg}</p>
      {checks.length === 0 && <p className="kv">未抽取到 future work 想法（所选论文尾章无明确未来方向表述）。</p>}
      <div className="gp-checks">
        {checks.map((c, i) => (
          <div key={i} className="row-item gp-check">
            <div className="row-main">
              <div className="row-title">
                <span className={`badge ${c.verdict === "solved" ? "warn" : c.verdict === "partial" ? "gray" : "ok"}`}>
                  {c.verdict}{c.confidence ? ` ${Math.round(c.confidence * 100)}%` : ""}
                </span>
                {c.idea_text}
              </div>
              {c.external.length > 0 ? (
                <div className="gp-check-ext">
                  外部证据：
                  {c.external.map((e, j) => (
                    <div key={j}>· [{e.year}] {e.title}
                      {e.citation_count != null ? `（被引 ${e.citation_count}）` : ""}</div>
                  ))}
                  {c.reason && <div>判定：{c.reason}</div>}
                </div>
              ) : (
                <p className="row-meta gp-meta-gap">{c.reason}</p>
              )}
            </div>
            {c.mention_papers && c.mention_papers.length > 1 && (
              <div className="row-actions">
                <span className="chip">{c.mention_papers.length} 篇共同提及</span>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

export function SummaryCard({ commId, summary, anchors, guardrails, claims }: {
  commId: number; summary: string; anchors: Record<string, unknown>;
  guardrails: string[]; claims: Record<string, unknown>[];
}) {
  return (
    <div className="card card-in" style={{ ["--i" as string]: 2 }}>
      <h2>社区 {commId} 演进综述 <span className="chip">逐论断经 ClaimTrace 标注（不回写）</span></h2>
      <EvidenceText text={summary} anchors={anchors} />
      {guardrails.length > 0 && (
        <p className="kv gp-guardrails">guardrails: {guardrails.join(" · ")}</p>
      )}
      {claims.length > 0 && (
        <div className="gp-claims">
          <b className="kv">论断标注（{claims.length} 条，仅标注不回写）</b>
          {claims.map((c, i) => (
            <p key={i} className="gp-claim">
              <span className={`chip ${c.status === "supported" ? "ok" : c.status === "unsupported" ? "warn" : ""}`}>
                {c.status === "supported" ? <Check size={12} /> : c.status === "unsupported" ? <X size={12} /> : "?"}
                {String(c.status)}
              </span>
              {String(c.text ?? "").slice(0, 80)}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

export function IdeasCard({ ideas, msg }: {
  ideas: { solved: IdeaItem[]; open: IdeaItem[] }; msg: string;
}) {
  return (
    <div id="ideas" className="card card-in" style={{ ["--i" as string]: 3 }}>
      <h2>研究缝隙分析 <span className="chip">Future Work 去重过滤：已失效 vs 值得做</span></h2>
      <p className="kv">{msg}</p>
      <div className="grid grid-2 gp-ideas">
        <div>
          <h3 className="gp-h3">已失效 / 有进展（{ideas.solved.length}）</h3>
          {ideas.solved.map((x) => (
            <div key={x.id} className="row-item gp-idea">
              <div className="row-main">
                <div className="row-title">
                  <span className="chip">{x.status}</span> {x.idea_text}
                </div>
                {x.evidence?.length > 0 && (
                  <p className="row-meta">
                    依据：{x.evidence[0]?.paper_id?.slice(0, 10)} p{x.evidence[0]?.page}
                    「{x.evidence[0]?.text.slice(0, 60)}」
                  </p>
                )}
              </div>
            </div>
          ))}
          {ideas.solved.length === 0 && <p className="kv">暂无。</p>}
        </div>
        <div>
          <h3 className="gp-h3">真正值得做的方向（{ideas.open.length}，按被引数升序）</h3>
          {ideas.open.map((x) => (
            <div key={x.id} className="row-item gp-idea">
              <div className="row-main">
                <div className="row-title">
                  <span className="chip ok">open · 缝隙</span>{" "}
                  {x.idea_text}
                </div>
                {/* 图谱动态化：想法命中的爆发主题（参考文献语料的 Kleinberg 检测，计算结果） */}
                {x.topic_burst && (
                  <p className="row-meta">
                    <span className={`chip ${x.topic_burst.still_active ? "warn" : ""}`}
                      title={`该方向命中的爆发主题「${x.topic_burst.term}」（${x.topic_burst.start}–${x.topic_burst.end}，参考文献语料检测）`}>
                      {x.topic_burst.still_active ? "主题升温" : "曾爆发"} · {x.topic_burst.term}
                    </span>
                  </p>
                )}
                <p className="row-meta">
                  来源 {x.source_paper.slice(0, 10)}
                  {x.anchor?.page ? ` p${x.anchor.page}` : ""} ·
                  库内被引 {x.cited_count} 篇 · {x.reason || "无后续跟进"}
                </p>
              </div>
            </div>
          ))}
          {ideas.open.length === 0 && <p className="kv">暂无。</p>}
        </div>
      </div>
    </div>
  );
}
