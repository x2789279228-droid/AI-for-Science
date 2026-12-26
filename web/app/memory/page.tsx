"use client";

/**
 * 模块七 /memory 研究时间线页（第 11 个导航页，学术专属）：
 * 左列记忆事件流（kind 徽章 + 会话轮次溯源）｜右列 G6 因果边图 + 假设 FSM 状态板。
 * 筛选框接后端 timeparse：自然语言时间表达式（上季度/最近两周/last month）直接作为查询参数。
 * 数据源：GET /api/memory/timeline + GET /api/memory/hypotheses（只读）。
 */
import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  fetchMemoryHypotheses, fetchMemoryTimeline,
  HypothesisItem, MemoryEvent, TimelineResp,
} from "@/lib/api";
import MemoryGraph, { KIND_LABEL, kindBadge } from "@/components/memory/MemoryGraph";
import StarTrail from "@/components/memory/StarTrail";
import { AlertCircle } from "@/components/icons";

const STATUS_LABEL: Record<string, string> = {
  proposed: "提出", active: "验证中", supported: "已支持",
  refuted: "已推翻", superseded: "已被取代",
};

/** FSM 状态徽章（ClaimTrace 四态语义）：提出/取代=中性灰，验证中=琥珀，已支持=绿，已推翻=红。 */
const STATUS_BADGE: Record<string, string> = {
  proposed: "badge gray", active: "badge warn", supported: "badge ok",
  refuted: "badge danger", superseded: "badge gray",
};

/** 来源徽章（来源纪律）：假设/决定/偏好只来自用户本人的话；文献里的结论是「文献摘录」。
 *  两类事件此前在时间线上长得一模一样——论文结论被当成「用户提出」。 */
const OWN_KINDS = new Set(["hypothesis", "decision", "preference"]);

/** ts_iso（UTC ISO 串）→ 本地时间文字：与 chat 的 toLocaleString 同一口径
 *  （此前直接 slice UTC 串，展示时间比本地早 8 小时）。lib/format 无日期助手且不属本页写域，就地小工具。 */
const fmtTs = (tsIso: string): string => {
  const d = new Date(tsIso);
  return Number.isNaN(d.getTime()) ? tsIso : d.toLocaleString();
};

function OriginBadge({ e }: { e: MemoryEvent }) {
  if (e.origin === "literature") {
    return <span className="badge gray mm-origin" title="来自所引论文的摘录，不是你本人的陈述">文献摘录</span>;
  }
  if (OWN_KINDS.has(e.kind)) {
    return <span className="badge gray mm-origin" title="来自你在对话里亲口说的话">本人陈述</span>;
  }
  return null;
}

export default function MemoryPage() {
  return (
    // ?event= 深链读取 useSearchParams，需在客户端 Suspense 内（同 reader 页薄壳口径）
    <Suspense fallback={<div className="page"><div className="page-inner"><p className="kv">加载中…</p></div></div>}>
      <MemoryTimeline />
    </Suspense>
  );
}

function MemoryTimeline() {
  const [tl, setTl] = useState<TimelineResp | null>(null);
  const [hyps, setHyps] = useState<HypothesisItem[]>([]);
  const [expr, setExpr] = useState("");
  const [applied, setApplied] = useState<{ expr: string; kind: string }>({ expr: "", kind: "" });
  const [failed, setFailed] = useState(false);
  // V8 方针：记忆冲突徽标深链（/memory?event=<memory_id>）→ 滚动定位 + 约 2s 高亮
  const search = useSearchParams();
  const eventParam = search.get("event");
  const [flashId, setFlashId] = useState<string | null>(null);

  const load = useCallback((f: { expr: string; kind: string }) => {
    setFailed(false);
    fetchMemoryTimeline({ expr: f.expr || undefined, kind: f.kind || undefined, limit: 200 })
      .then(setTl).catch(() => setFailed(true));
    fetchMemoryHypotheses().then((r) => setHyps(r.hypotheses)).catch(() => { /* 状态板非关键 */ });
  }, []);

  useEffect(() => { load({ expr: "", kind: "" }); }, [load]);

  // V8 深链消费：事件流到达后定位目标记忆（无参数/查无此 id 时静默，默认行为不变）
  useEffect(() => {
    if (!tl || !eventParam) return;
    const el = document.querySelector(`[data-event-id="${CSS.escape(eventParam)}"]`);
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    setFlashId(eventParam);
    const timer = window.setTimeout(() => setFlashId(null), 2000);
    return () => { window.clearTimeout(timer); };
  }, [tl, eventParam]);

  const apply = () => {
    setApplied({ expr: expr.trim(), kind: applied.kind });
    load({ expr: expr.trim(), kind: applied.kind });
  };

  return (
    <div className="page">
      <div className="page-inner mm-inner" data-testid="memory-page">
        <div className="page-head">
          <div className="page-head-main">
            <h1>记忆与研究状态</h1>
            <span className="page-sub">模块七 · 时间感知记忆 · 事件流/图谱/FSM 三层分离</span>
          </div>
        </div>

        {/* 筛选行：自然语言时间表达式 → 后端 timeparse 解析（清单 §三#3） */}
        <div className="toolbar">
          <input className="input mm-expr" data-testid="memory-expr-input"
            aria-label="时间表达式筛选"
            placeholder="时间表达式：上季度 / 最近两周 / last month…"
            value={expr}
            onChange={(e) => setExpr(e.target.value)}
            onKeyDown={(e) => {
              // IME 组合中的 Enter 是选字确认，不得触发筛选
              if (e.key === "Enter" && !e.nativeEvent.isComposing) apply();
            }} />
          <button className="btn" data-testid="memory-apply" onClick={apply}>应用筛选</button>
          <button className="mini-btn" onClick={() => {
            setExpr(""); setApplied({ expr: "", kind: "" }); load({ expr: "", kind: "" });
          }}>重置</button>
          {tl?.meta.time_range && (
            <span className="chip" data-testid="memory-time-range">
              {tl.meta.time_range.expr}：{tl.meta.time_range.start_iso.slice(0, 10)}
              ~ {tl.meta.time_range.end_iso.slice(0, 10)}
            </span>
          )}
        </div>

        {failed && (
          <div className="kv mm-error">
            <AlertCircle size={14} />
            记忆端点不可用——请确认 API 已启动后刷新。
          </div>
        )}

        {/* 星轨纪年（子午星图 P4）：事件按时间横向排布，泳道=kind */}
        {tl && tl.events.length > 0 && (
          <section className="card card-in mm-trail-card">
            <div className="mm-card-head">
              <h2>星轨纪年 · {tl.events.length} 条事件的时间排布</h2>
              <span className="kv">（泳道=类型，悬停看明细）</span>
            </div>
            <StarTrail events={tl.events} />
          </section>
        )}

        <div className="grid grid-2 mm-cols">
          {/* 左列：记忆事件流 */}
          <section className="card card-in" data-testid="memory-timeline-list">
            <h2>记忆事件流 · {tl?.meta.n_events ?? "—"} 条（append-only）</h2>
            {!tl && <div className="kv muted">加载中…</div>}
            {tl && tl.events.length === 0 && (
              <div className="kv muted" data-testid="memory-timeline-empty">
                没有匹配的记忆事件——去 /chat 问几轮，轮末抽取会自动写入。
              </div>
            )}
            <div className="mm-list">
              {tl?.events.map((e: MemoryEvent) => {
                const meta = [
                  fmtTs(e.ts_iso),
                  e.conversation_id ? `会话 ${e.conversation_id.slice(0, 8)} · 第 ${e.turn} 轮` : "",
                  e.source === "llm" ? "抽取" : e.source === "rule" ? "规则" : e.source,
                ].filter(Boolean).join(" · ");
                return (
                  <div key={e.id} className={`row-item${flashId === e.id ? " mm-event-flash" : ""}`}
                    data-testid="memory-event-item" data-event-id={e.id}
                    title={`source=${e.source} · importance=${e.importance} · strength=${e.strength}`}>
                    <div className="row-main">
                      <div className="row-title mm-row-title">
                        <span className={kindBadge(e.kind)}>{KIND_LABEL[e.kind] ?? e.kind}</span>
                        <OriginBadge e={e} />
                        <span className="mm-row-content">{e.content}</span>
                      </div>
                      <div className="row-meta">{meta}</div>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          <div className="grid">
            {/* 右上：因果边图 */}
            <section className="card card-in">
              <h2>因果边图 · {tl?.meta.n_edges ?? "—"} 条（THEANINE 时间图谱 · 过期标 superseded 不删除）</h2>
              <MemoryGraph events={tl?.events ?? []} edges={tl?.edges ?? []} />
            </section>

            {/* 右下：假设 FSM 状态板（ClaimTrace 四态色 tokens） */}
            <section className="card card-in" data-testid="memory-fsm-board">
              <h2>假设生命周期 FSM · {hyps.length} 条活跃</h2>
              {hyps.length === 0 && (
                <div className="kv muted">暂无活跃假设——说「我假设…」即可开启一条研究假设。</div>
              )}
              <div className="mm-list">
                {hyps.map((h) => (
                  <div key={h.id} className="row-item" data-testid="memory-hypothesis-item">
                    <div className="row-main">
                      <div className="row-title">{h.content}</div>
                      <div className="row-meta mm-meta">
                        <span className={STATUS_BADGE[h.status] ?? "badge gray"}
                          data-testid="memory-hyp-status">
                          {STATUS_LABEL[h.status] ?? h.status}
                        </span>
                        {h.legal_next.length > 0 && (
                          <span title="FSM 合法转移表（非法转移被拒绝并审计）">
                            可转移 → {h.legal_next.map((s) => STATUS_LABEL[s] ?? s).join(" / ")}
                          </span>
                        )}
                        {h.transitions.length > 0 && (
                          <span>
                            转移 {h.transitions.length} 次 · 最近：{h.transitions[h.transitions.length - 1]?.from}
                            →{h.transitions[h.transitions.length - 1]?.to}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}
