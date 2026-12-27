"use client";

/**
 * 回答附属部件（自 ChatScreen 拆出的纯展示组件，逻辑零改动）：
 * Pipeline 执行管线 / FinalMeta 元信息徽章 / OutlineView 写作大纲 / GraphView 图谱速览 /
 * CompareTableView 维度对齐表 / Claims 逐论断溯源 / EvidenceModal 原文溯源浮层 /
 * MemoryBriefCard 研究简报卡 / MemoryLocModal 会话轮次回放浮层。
 */
import type { ReactNode } from "react";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Anchor, API, BriefItem, Claim, CompareCell, CompareTable, FinalEvent, GraphData, Hit, MemoryAnchor,
  MemoryBriefEvent, Outline, TraceCard,
} from "@/lib/api";
import PdfAnchored from "@/components/PdfAnchored";
import GraphConstellation from "@/components/chat/GraphConstellation";
import { AlertCircle, Check, ChevronRight, X } from "@/components/icons";
import { cellLocText, cellLocTip, READOUT_TIP, sourceLabelOf } from "@/features/chat/anchor-labels";
import { guardLabel, secName } from "./chat-shared";

type EvidenceHandler = (eid?: string, anchor?: Anchor, quote?: string) => void;

/** span/div chip 的键盘可达（role+tabIndex+Enter/Space 的最小公共片段）。 */
const keyActivate = (fn: () => void) => (e: React.KeyboardEvent) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  e.preventDefault();
  e.stopPropagation();
  fn();
};

/** 证据浮层定位：anchor（paper/page/bbox）+ 可选引文与编号。 */
export interface EvidenceLoc {
  eid?: string;
  anchor: Anchor;
  quote?: string;
}

/** 节点即卡片：内嵌可展开执行管线（面包屑行 + 展开后的节点卡）。 */
export function Pipeline({ cards }: { cards: TraceCard[] }) {
  const [open, setOpen] = useState(false);
  const retrieveCount = cards.filter((c) => c.node === "retrieve_task").length;
  const chips: string[] = [];
  for (const c of cards) {
    if (c.node === "retrieve_task") {
      if (!chips.includes("__rt__")) chips.push("__rt__");
    } else chips.push(c.title);
  }
  return (
    <div className={`pipeline acc${open ? " open" : ""}`} role="button" tabIndex={0}
      aria-expanded={open}
      onClick={() => setOpen((o) => !o)}
      onKeyDown={keyActivate(() => setOpen((o) => !o))}>
      <div className="pipe-row">
        {chips.map((t, i) => (
          <span key={i} className="pipe-step">
            {i > 0 && <ChevronRight size={12} className="pipe-arrow" />}
            <span className="chip">
              {t === "__rt__" ? `并行检索 ×${retrieveCount}` : t}
            </span>
          </span>
        ))}
        <ChevronRight size={12} className="pipe-caret" />
      </div>
      <div className="acc-body"><div className="acc-inner">
        <div className="pipe-cards">
          {cards.map((c, i) => (
            <div key={i} className="pipe-card">
              <b>{c.title}</b>
              <span className="kv"> · {c.summary}</span>
              {Object.keys(c.payload).length > 0 && (
                <pre className="pipe-payload">{JSON.stringify(c.payload, null, 1).slice(0, 420)}</pre>
              )}
            </div>
          ))}
        </div>
      </div></div>
    </div>
  );
}

export function FinalMeta({ final }: { final: FinalEvent }) {
  // V8 方针：记忆冲突徽标可展开，逐条点击 → /memory?event=<memory_id> 深链定位
  const router = useRouter();
  const [mcOpen, setMcOpen] = useState(false);
  const guards = final.guardrails
    .map((g) => [g, guardLabel(g)] as const)
    .filter(([, label]) => label);
  const hasMeta = final.mode !== "generative" || guards.length > 0
    || (final.handoffs?.length ?? 0) > 0
    || (final.partial_missing?.length ?? 0) > 0
    || Boolean(final.artifact_id)
    // V3/V8 徽标自成一列：不能依赖「恰好同时有护栏串或 artifact_id」才渲染
    || (final.conflicts?.length ?? 0) > 0
    || (final.memory_conflicts?.length ?? 0) > 0
    || final.sufficiency?.verdict === "partial";
  if (!hasMeta) return null;
  /** V1 校验总线：导出本轮回答的证据清单（manifest + 指纹，.evidence.json）。 */
  const exportEvidence = async () => {
    if (!final.artifact_id) return;
    try {
      const res = await fetch(`${API}/api/artifacts/${final.artifact_id}/manifest`);
      if (!res.ok) return;
      const blob = new Blob([JSON.stringify(await res.json(), null, 1)],
        { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${final.artifact_id}.evidence.json`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch { /* 导出失败静默（按钮只是便利入口，溯源链路不受影响） */ }
  };
  return (
    <>
    <p className="final-meta">
      {final.handoffs && final.handoffs.length > 0 && (
        <span className="badge" title={final.handoffs.map((h) => `${h.from} → ${h.to}：${h.note}`)
          .join("\n")}>
          协作链 {[...new Set(final.handoffs.map((h) => h.to))].join(" → ")}
        </span>
      )}
      {final.mode === "extractive" && <span className="badge warn">抽取式证据模式（无 LLM）</span>}
      {(final.partial_missing?.length ?? 0) > 0 && (
        <span className="badge warn" title={`以下子问题文档未明确说明：\n${final.partial_missing!.join("\n")}`}>
          部分回答 · {final.partial_missing!.length} 个子问题未在文档中找到明确表述
        </span>
      )}
      {guards.map(([g, label]) => <span key={g} className="badge warn"><AlertCircle size={12} />{label}</span>)}
      {final.artifact_id && (
        <span className="badge" role="button" tabIndex={0} style={{ cursor: "pointer" }}
          title={`导出本轮证据清单（${final.artifact_id}）：论断 hash、引文 hash 与页码定位，可离线复核`}
          onClick={() => void exportEvidence()}
          onKeyDown={keyActivate(() => void exportEvidence())}>
          <Check size={12} />导出证据清单
        </span>
      )}
      {(final.conflicts?.length ?? 0) > 0 && (
        <span className="badge warn" title={`证据间数值/结论不一致（规则口径，非裁决）：\n${
          final.conflicts!.map((c) => `· ${c.text_a} [${c.evidence_a?.eid ?? ""}]\n  vs ${c.text_b} [${c.evidence_b?.eid ?? ""}]`).join("\n")
        }\n规则口径 source=${final.conflicts![0].source ?? "rule"}，不作孰对孰错裁决`}>
          <AlertCircle size={12} />数值不一致 ×{final.conflicts!.length}（并列呈现，待核对）
        </span>
      )}
      {(final.memory_conflicts?.length ?? 0) > 0 && (
        <span className="badge warn" role="button" tabIndex={0} style={{ cursor: "pointer" }}
          aria-expanded={mcOpen}
          data-testid="mc-conflict-badge"
          title={`记忆与论文证据不一致（并列呈现，未取一边，裁决权在用户）：\n${
            final.memory_conflicts!.map((c) => `· [${c.memory_id ?? "M"}] ${c.memory_text ?? ""}（${c.memory_origin ?? "user"}）\n  vs ${c.claim_text ?? ""} [${c.evidence?.eid ?? ""}]`).join("\n")
          }`}
          onClick={() => setMcOpen((v) => !v)}
          onKeyDown={keyActivate(() => setMcOpen((v) => !v))}>
          <AlertCircle size={12} />记忆与论文不一致 ×{final.memory_conflicts!.length}
        </span>
      )}
      {final.sufficiency && final.sufficiency.verdict === "partial" && (
        <span className="badge" title={`子问题覆盖面：\n已覆盖：${final.sufficiency.covered.join("、") || "（无）"}\n缺失：${final.sufficiency.missing.join("、") || "（无）"}`}>
          充分性 partial · 覆盖 {final.sufficiency.covered.length}/
          {final.sufficiency.covered.length + final.sufficiency.missing.length} 面
        </span>
      )}
    </p>
    {/* V8：徽标展开的冲突清单（并列呈现不裁决）；有 memory_id 的条目可点 → 记忆页深链定位 */}
    {mcOpen && (final.memory_conflicts?.length ?? 0) > 0 && (
      <div className="mc-list" data-testid="mc-conflict-list">
        {final.memory_conflicts!.map((c, i) => {
          const mid = c.memory_id ?? "";
          const gotoMemory = () => {
            if (mid) router.push(`/memory?event=${encodeURIComponent(mid)}`);
          };
          return (
            <span key={i} className="mc-row" role={mid ? "button" : undefined}
              tabIndex={mid ? 0 : undefined}
              data-testid="mc-conflict-item" data-memory-id={mid || undefined}
              title={mid ? "点击到记忆页时间线定位这条记忆" : "该冲突缺记忆 id，无法跳转"}
              onClick={gotoMemory}
              onKeyDown={mid ? keyActivate(gotoMemory) : undefined}>
              <span className="chip num">{mid || "M"}</span>
              <span className="mc-row-text">{c.memory_text ?? ""}</span>
              <span className="kv">vs</span>
              <span className="mc-row-text">{c.claim_text ?? ""}</span>
              {c.evidence?.eid && <span className="chip accent">{c.evidence.eid}</span>}
            </span>
          );
        })}
      </div>
    )}
    </>
  );
}

/** Writer Agent 写作大纲（artifact 下发，正文按同一大纲流式生成）。 */
export function OutlineView({ outline }: { outline: Outline }) {
  return (
    <div className="artifact-card">
      <p className="artifact-title">
        <b>写作大纲</b>（Writer Agent · 正文按此结构生成，逐节带引用）
      </p>
      <ol>
        {outline.sections.map((s, i) => <li key={i}>{s}</li>)}
      </ol>
    </div>
  );
}

/** Graph Agent 引用图谱摘要。 */
export function GraphView({ graph }: { graph: GraphData }) {
  return (
    <div className="artifact-card">
      <p className="artifact-title">
        <b>引用图谱</b>
        {`（Graph Agent · 仅由 references 元数据建边 · ${graph.nodes.length} 节点`
          + ` · ${graph.metrics?.edge_count ?? 0} 边`
          + (graph.external_count ? ` · 外部引用 ${graph.external_count} 条` : "")
          + ` · backend ${graph.metrics?.backend ?? ""}）`}
      </p>
      <GraphConstellation graph={graph} />
    </div>
  );
}

/** Compare Agent 维度对齐表：维度行 × 论文列，空格如实标注「未找到」；格子 chip 可点击溯源。 */
export function CompareTableView({ table, anchors, onEvidence }: {
  table: CompareTable;
  anchors?: Record<string, Anchor>;
  onEvidence?: EvidenceHandler;
}) {
  const titleOf = (pid: string, i: number) =>
    table.titles?.[pid] || `P${i + 1}`;
  const anchorForChunk = (cid?: string) =>
    cid ? Object.values(anchors ?? {}).find((a) => a.chunk_id === cid) : undefined;
  return (
    <div className="compare-wrap">
      <table className="compare-table">
        <thead>
          <tr>
            <th>维度</th>
            {table.papers.map((pid, i) => (
              <th key={pid} className="paper">
                P{i + 1} · {titleOf(pid, i).slice(0, 22)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((r) => (
            <tr key={r.dimension}>
              <td className="dim" title={r.dimension}>
                {r.dimension}
                {r.conflict && <span className="badge warn" title="双侧数值集合不相交——请人工核对原文（冲突双侧并列，系统不裁决）">
                  <AlertCircle size={12} />冲突</span>}
              </td>
              {r.cells.map((c: CompareCell) => (
                <td key={c.paper_id}>
                  {c.found ? (
                    <>
                      <span className={`chip accent anchor-chip ${anchorForChunk(c.chunk_id) ? "clickable" : ""}`}
                        role={anchorForChunk(c.chunk_id) ? "button" : undefined}
                        tabIndex={anchorForChunk(c.chunk_id) ? 0 : undefined}
                        onClick={() => {
                          const a = anchorForChunk(c.chunk_id);
                          if (a) onEvidence?.(c.eid, a, c.quote);
                        }}
                        onKeyDown={anchorForChunk(c.chunk_id)
                          ? keyActivate(() => {
                            const a = anchorForChunk(c.chunk_id);
                            if (a) onEvidence?.(c.eid, a, c.quote);
                          })
                          : undefined}
                        title={anchorForChunk(c.chunk_id) ? "点击查看原文页 + 高亮" : undefined}>
                        {c.eid ? `${c.eid} · ` : ""}原文 p{c.page ?? 1} · §{secName(c.section_path ?? "")}
                      </span>
                      <span className="kv">{(c.quote ?? "").slice(0, 90)}
                        {(c.quote ?? "").length > 90 ? "…" : ""}</span>
                    </>
                  ) : (
                    <span className="badge warn">未找到</span>
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** 折叠行：检索明细 / 未能回答的部分（summary 即标题行）。 */
export function Fold({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <details className="fold">
      <summary>{title}</summary>
      <div className="fold-body">{children}</div>
    </details>
  );
}

/** 逐论断溯源：三态徽章（已验证/需核对/未验证），support 可点击跳原文。
 *  整块默认折叠（pill 头 + 校验统计摘要），用户点击展开按条查看。 */
export function Claims({ claims, anchors, hits, onEvidence }: {
  claims: Claim[];
  anchors?: Record<string, Anchor>;
  hits: Hit[];
  onEvidence?: EvidenceHandler;
}) {
  const [open, setOpen] = useState<number | null>(null);
  const [expanded, setExpanded] = useState(false);
  if (!claims.length) return null;
  const supported = claims.filter((c) => c.status === "supported").length;
  const needs = claims.filter((c) => c.status === "needs_check").length;
  const absent = claims.filter((c) => c.status === "absent").length;
  const unverified = claims.length - supported - needs - absent;
  return (
    <div className={`claims-block acc${expanded ? " open" : ""}`}>
      <button className="claims-head" data-testid="claims-toggle"
        onClick={() => setExpanded((v) => !v)} aria-expanded={expanded}
        title="L1-L4 校验 · 展开逐条查看论断与出处">
        <span className="badge ok"><Check size={12} />校验通过</span>
        <span>
          逐论断溯源 · {claims.length} 条
          {supported > 0 && `（已验证 ${supported}` }
          {needs > 0 && `${supported > 0 ? " · " : "（"}需核对 ${needs}` }
          {absent > 0 && `${supported > 0 || needs > 0 ? " · " : "（"}未涉及 ${absent}` }
          {unverified > 0 && `${supported > 0 || needs > 0 || absent > 0 ? " · " : "（"}未验证 ${unverified}` }
          {supported > 0 || needs > 0 || absent > 0 || unverified > 0 ? "）" : ""}
        </span>
        <ChevronRight size={14} className="think-caret" />
      </button>
      <div className="acc-body"><div className="acc-inner">
        <div className="claims-list">
          {claims.map((c, i) => (
            <div key={i}
              className={`claim ${c.status === "unsupported" ? "unverified"
                : c.status === "absent" ? "absent"
                : c.status === "needs_check" ? "needs-check" : ""}`}
              role="button" tabIndex={0} aria-expanded={open === i}
              onClick={() => setOpen(open === i ? null : i)}
              onKeyDown={keyActivate(() => setOpen(open === i ? null : i))}>
              <div className="claim-row">
                {c.status === "supported"
                  ? <span className="badge ok"><Check size={12} />已验证</span>
                  : c.status === "needs_check"
                    ? <span className="badge warn" title="数值/引文未在证据中逐字命中，请人工核对">需核对</span>
                    : c.status === "absent"
                      ? <span className="badge gray" title="系统如实报告「未检索到/未涉及」——诚实负向发现，非编造">未涉及</span>
                      : <span className="badge warn"><AlertCircle size={12} />未验证</span>}
                {c.quote_status === "unverified" && (
                  <span className="badge warn" title="引文与原文比对未达标（L2）">引文待核</span>
                )}
                {c.semantic_status === "partial" && (
                  <span className="badge gray" title="语义 judge：证据部分支撑（L4）">部分支撑</span>
                )}
                {c.semantic_status === "unchecked" && (
                  <span className="badge gray" title="语义 judge 未执行（关闭或 LLM 不可用）——绿色仅代表 L2/L3 通过">语义未核</span>
                )}
                <span>{c.text.slice(0, 160)}{c.text.length > 160 ? "…" : ""}</span>
              </div>
              {c.status === "needs_check" && c.unverified_numbers?.length ? (
                <div className="anchor anchor-warn">
                  以下数值未在证据原文中命中：{c.unverified_numbers.join("、")}（请人工核对）
                </div>
              ) : null}
              {c.support.length > 0 && (
                <div className="anchor">
                  出处：{c.support.map((s, k) => {
                    const a0 = anchors?.[s.eid ?? ""];
                    // 原句块级锚点优先：support.block_bbox 是 quote 定位回的具体 DocIR 块
                    const a = a0 && s.block_bbox?.length === 4 ? { ...a0, bbox: s.block_bbox } : a0;
                    return (
                      <span key={k} className="chip anchor-chip clickable"
                        role="button" tabIndex={0}
                        onClick={(e) => {
                          e.stopPropagation();
                          onEvidence?.(s.eid, a, s.quote);
                        }}
                        onKeyDown={keyActivate(() => onEvidence?.(s.eid, a, s.quote))}
                        title={a ? `点击查看原文 p${s.page}${s.block_bbox ? "（原句块级高亮）" : ""}` : undefined}>
                        {s.eid ? `${s.eid} · ` : ""}p{s.page} §{secName(s.section_path)}
                      </span>
                    );
                  })}
                </div>
              )}
              {open === i && c.support.map((s, k) => {
                const hit = hits.find((h) => h.chunk_id === s.chunk_id);
                return (
                  <div key={k} className="evidence">
                    <i>{s.eid ? `${s.eid} · ` : ""}原文 · 第 {s.page} 页 · {secName(s.section_path)}</i>
                    <br />{s.quote || hit?.text.slice(0, 220) || ""}
                  </div>
                );
              })}
              {open === i && c.status === "absent" && (
                <div className="evidence"><i>系统如实报告该论文未涉及此维度（诚实负向发现，非编造）。</i></div>
              )}
              {open === i && c.status === "unsupported" && (
                <div className="evidence"><i>检索结果中未找到支撑此论断的原文，请人工核对。</i></div>
              )}
            </div>
          ))}
        </div>
      </div></div>
    </div>
  );
}

/** 浮层的最小 dialog 语义：开时聚焦浮层、关时还原焦点、Esc 关闭（在 document 捕获段
 *  截停，不再让全局 Esc 处理器——如退出沉浸——同时触发）。 */
function useDialogA11y(onClose: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      e.preventDefault();
      onClose();
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      prev?.focus?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return ref;
}

/** 原文溯源浮层（证据卡）：PDF 画布渲染对应页 + bbox 红框高亮；无 PDF 数据时回退引文卡片。
 *  V7 方针：头部带来源标签（图注/模型读数/表格/公式/正文）；含模型读数段加醒目标记
 *  （读数不作数值依据）；表格锚点带格子级定位（回退时如实说「格子未精确」）。 */
export function EvidenceModal({ loc, onClose }: { loc: EvidenceLoc; onClose: () => void }) {
  const { anchor: a, quote, eid } = loc;
  const dialogRef = useDialogA11y(onClose);
  const srcLabel = sourceLabelOf(a);   // 显式 source_label 优先，旧锚点按 kind 兜底
  const cellLine = cellLocText(a);
  return (
    <div className="ev-overlay" onClick={onClose}>
      <div className="ev-modal" role="dialog" aria-modal="true"
        aria-label={eid ? `${eid} 原文溯源` : "原文溯源"}
        ref={dialogRef} tabIndex={-1}
        onClick={(e) => e.stopPropagation()}>
        <div className="ev-head">
          <b>{eid ? `${eid} · ` : ""}原文溯源</b>
          <span className="chip accent">p{a.page} · §{secName(a.section_path)}</span>
          {a.paper_label && <span className="chip">{a.paper_label}</span>}
          {srcLabel && (
            <span className="chip" data-testid="ev-source-label" title="证据来源类型（V7 方针：界面标明来源）">
              {srcLabel}
            </span>
          )}
          {a.has_readout && (
            <span className="chip warn" data-testid="ev-readout-mark" title={READOUT_TIP}>
              <AlertCircle size={12} />含模型读数
            </span>
          )}
          <span className="ev-head-spacer" />
          <button type="button" className="icon-btn sm" onClick={onClose} aria-label="关闭" title="关闭">
            <X size={16} />
          </button>
        </div>
        {cellLine && (
          <div className="kv ev-cells" data-testid="ev-cell-loc" title={cellLocTip(a)}>
            {cellLine}
          </div>
        )}
        {a.paper_id && a.page > 0 ? (
          a.kind === "figure" && a.figure_id ? (
            <div>
              {/* 深挖工程 3.5：图块证据卡——缩略图 + 图注来源/模型说明标签 */}
              <img src={`${API}/api/papers/${a.paper_id}/figure/${a.figure_id}`}
                alt="图缩略图" data-testid="figure-thumb"
                className="ev-figure" />
              <div className="final-meta">
                {a.block_ids?.length ? (
                  <span className="chip ok" title="图注在正文块里可逐字核对">图注来源</span>
                ) : null}
                <span className="chip warn"
                  title="图说明为模型生成；其中读数未经人工核对，不得作为数值依据">模型说明</span>
              </div>
              <div className="ev-pdf">
                <PdfAnchored paperId={a.paper_id} page={a.page}
                  bbox={a.bbox?.length === 4 ? a.bbox : undefined} />
              </div>
            </div>
          ) : (
            <PdfAnchored paperId={a.paper_id} page={a.page} bbox={a.bbox?.length === 4 ? a.bbox : undefined} />
          )
        ) : (
          <div className="evidence"><i>该锚点缺少论文/页码信息，无法渲染原文页。</i></div>
        )}
        {quote && (
          <div className="evidence ev-quote">
            <i>引文（校验器逐字比对）</i>
            <br />{quote}
          </div>
        )}
      </div>
    </div>
  );
}

/** 时序生态（第 5 步）：简报时效行文案——只陈述事实（年份范围/更晚引用/有新版）。
 *  复检高3：n_papers 只数有年份的论文（评审 D4 后端口径），年份未知的数量在
 *  n_papers_undated——前端文案必须带上，否则全未知假设显示「0 篇」、混合情况丢数量。 */
export function freshnessText(f: NonNullable<BriefItem["evidence_freshness"]>): string {
  const parts: string[] = [];
  // 旧载荷（无 n_papers_undated 键：新旧前后端错位，或 300s 内的内存简报缓存）当时把
  // 全部论文计入 n_papers——无年份时那 N 篇即「年份未知」，不得显示成 0 篇
  const undated = f.n_papers_undated ?? (f.years ? 0 : f.n_papers);
  if (f.years && f.n_papers > 0) {
    parts.push(`该假设依据的论文发表于 ${f.years[0]}–${f.years[1]} 年（${f.n_papers} 篇`
      + (undated > 0 ? `，另有 ${undated} 篇年份未知）` : `）`));
  } else if (undated > 0) {
    parts.push(`该假设依据 ${undated} 篇年份未知的论文`);
  } else {
    parts.push(`该假设依据 0 篇有年份的论文`);
  }
  if (f.newer_cited.length > 0) {
    parts.push(`库内有更晚论文引用了它们：${f.newer_cited
      .map((x) => `${x.title.slice(0, 18)}（+${x.cited_by_newer}）`).join("、")}`);
  }
  if (f.superseded.length > 0) {
    parts.push(`有新版本：${f.superseded.map((x) => x.title.slice(0, 18)).join("、")}`);
  }
  return parts.join(" · ");
}

const VERDICT: Record<string, { label: string; cls: string }> = {
  refuted: { label: "已推翻", cls: "v-danger" },
  supported: { label: "已支持", cls: "v-ok" },
  neutral: { label: "待复核", cls: "v-warn" },
  unverified: { label: "未验证", cls: "v-neutral" },
};

/** 简报卡是否有可展示内容（items 或漂移提示）；{empty:true}、空 items 的载荷都不出卡——
 *  否则会渲染出一张只有卡头的空卡（后端在无新证据时会返回 items 为空的非 empty 载荷）。 */
export function hasBriefContent(brief: MemoryBriefEvent | null | undefined): boolean {
  if (!brief || brief.empty) return false;
  return (brief.items?.length ?? 0) > 0 || !!brief.drift_hint;
}

/** 模块七：开场研究简报卡（memory_brief SSE / 挂载取数；无可展示内容不渲染）。
 *  头部一行是摘要（研究简报 + 各判定态计数），点击展开/收起；collapsed=true（线程内）
 *  初始折叠成一行，首页默认展开。verdict 徽章如实区分判定源；证据 chip 点击 → M# 会话轮次回放浮层。 */
export function MemoryBriefCard({ brief, onReplay, collapsed = false }: {
  brief: MemoryBriefEvent | null;
  onReplay: (mid: string, a: MemoryAnchor) => void;
  collapsed?: boolean;
}) {
  const [open, setOpen] = useState(!collapsed);
  if (!brief || !hasBriefContent(brief)) return null;
  const items = brief.items ?? [];
  const counts = new Map<string, { label: string; cls: string; n: number }>();
  for (const it of items) {
    const v = VERDICT[it.verdict] ?? { label: it.verdict, cls: "v-neutral" };
    const c = counts.get(it.verdict);
    if (c) c.n += 1;
    else counts.set(it.verdict, { ...v, n: 1 });
  }
  return (
    <div className={`brief-card acc${open ? " open" : ""}`} data-testid="memory-brief-card">
      <button type="button" className="brief-head acc-trigger"
        onClick={() => setOpen((v) => !v)} aria-expanded={open}
        title={open ? "收起研究简报" : "展开研究简报"}>
        <b>研究简报</b>
        {[...counts.values()].map((c) => (
          <span key={c.label} className={`badge ${c.cls}`}>{c.label} {c.n}</span>
        ))}
        {brief.drift_hint && <span className="badge warn">漂移提示</span>}
        <span className="ev-head-spacer" />
        <ChevronRight size={14} className="think-caret" />
      </button>
      <div className="acc-body"><div className="acc-inner">
        <div className="brief-sub">
          <span className="chip accent">开场 · 假设 vs 新证据</span>
          <span className="chip" title="判定引擎：judge=LLM 复核 / rule=规则与图谱边（诚实标注）">
            {brief.engine === "judge" ? "judge 复核" : "规则判定"}
          </span>
        </div>
        {brief.drift_hint && (
          <div className="kv brief-drift" data-testid="memory-drift-hint"
            title="ATLAS 漂移指标降级口径：文字提示（借思想，非隐层干预）">
            {brief.drift_hint}
          </div>
        )}
      {items.map((it) => {
        const v = VERDICT[it.verdict] ?? { label: it.verdict, cls: "v-neutral" };
        return (
          <div key={it.hypothesis.id} className="brief-item">
            <div className="brief-row">
              <span className={`badge ${v.cls}`} data-testid="memory-brief-verdict">{v.label}</span>
              <span>{it.hypothesis.content}</span>
            </div>
            {it.reasoning && <div className="brief-meta">{it.reasoning}</div>}
            {it.evidence_freshness && (
              <div className="brief-meta" data-testid="memory-brief-freshness"
                title="时序生态：依据论文年份与库内引用边陈述事实（不参与假设判定）">
                {freshnessText(it.evidence_freshness)}
              </div>
            )}
            {it.evidence.length > 0 && (
              <div className="brief-chips">
                {it.evidence.slice(0, 4).map((e, i) => (
                  <span key={i} className="chip anchor-chip clickable" data-testid="memory-evidence-chip"
                    data-clickable={e.thread_id ? "1" : "0"}
                    role={e.thread_id ? "button" : undefined}
                    tabIndex={e.thread_id ? 0 : undefined}
                    title={e.thread_id ? "点击回放该轮问答（M# 会话回放）" : "图谱边证据（无会话上下文）"}
                    onClick={() => {
                      if (!e.thread_id) return;
                      onReplay(e.memory_id || `M${i + 1}`, {
                        memory_id: e.memory_id, kind: e.kind, conversation_id: e.conversation_id,
                        turn: e.turn, thread_id: e.thread_id, content: e.content,
                        ts: e.ts_iso ? Date.parse(e.ts_iso) / 1000 : 0,
                      });
                    }}
                    onKeyDown={e.thread_id ? keyActivate(() => {
                      onReplay(e.memory_id || `M${i + 1}`, {
                        memory_id: e.memory_id, kind: e.kind, conversation_id: e.conversation_id,
                        turn: e.turn, thread_id: e.thread_id, content: e.content,
                        ts: e.ts_iso ? Date.parse(e.ts_iso) / 1000 : 0,
                      });
                    }) : undefined}>
                    {e.relation ? `${e.relation} · ` : ""}{e.content.slice(0, 26)}…
                  </span>
                ))}
              </div>
            )}
          </div>
        );
      })}
      </div></div>
    </div>
  );
}

/** 模块七：[M#] 会话轮次回放浮层——"你当时说了什么"（与 E# 原文溯源并列的第二条溯源链）。 */
export function MemoryLocModal({ loc, onOpenConv, onClose }: {
  loc: { mid: string; a: MemoryAnchor };
  onOpenConv: (id: string) => void;
  onClose: () => void;
}) {
  const { mid, a } = loc;
  const when = a.ts ? new Date(a.ts * 1000).toLocaleString() : "";
  const dialogRef = useDialogA11y(onClose);
  return (
    <div className="ev-overlay" onClick={onClose}>
      <div className="ev-modal" role="dialog" aria-modal="true"
        aria-label={`${mid} 会话轮次回放`}
        ref={dialogRef} tabIndex={-1}
        onClick={(e) => e.stopPropagation()}>
        <div className="ev-head">
          <b>{mid} · 会话轮次回放</b>
          <span className="chip accent">{a.kind}</span>
          {a.conversation_id && <span className="chip">会话 {a.conversation_id.slice(0, 8)} · 第 {a.turn} 轮</span>}
          {when && <span className="chip">{when}</span>}
          <span className="ev-head-spacer" />
          <button type="button" className="icon-btn sm" onClick={onClose} aria-label="关闭" title="关闭">
            <X size={16} />
          </button>
        </div>
        <div className="evidence" data-testid="memory-loc-content">
          <i>当时记录</i>
          <br />{a.content}
        </div>
        <div className="ev-foot">
          <span className="kv muted num">{a.thread_id}</span>
          <span className="ev-head-spacer" />
          {a.conversation_id && (
            <button type="button" className="btn sm" data-testid="memory-open-conv"
              onClick={() => onOpenConv(a.conversation_id)}>
              打开该会话回放
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
