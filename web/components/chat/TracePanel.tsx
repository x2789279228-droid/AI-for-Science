"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  Anchor, Claim, EvidenceEvent, FinalEvent, PlanEvent, ToolCallEvent, ToolResultEvent,
  TraceCard, TLEvent, VerifierEvent,
} from "@/lib/api";
import { ChevronDown, ChevronRight, Clock } from "@/components/icons";

/**
 * 右侧 Trace 时间线（docs/00 §4.1「Agent 思考可视化」承载组件）：
 * - 计划拆成 3–5 步，每步按 tool_call/tool_result 实时点亮（pending→running→done/failed）
 * - 步骤可展开：工具参数（args）与返回值（refs/通道/耗时）
 * - Verifier「证据不足→补检索」与 recover 恢复事件高亮
 * 输入为有序 TLEvent 流（live 与 /api/qa 回放同构），trace 卡片作为 router/fuse/recover/
 * responder 行的兜底数据源；planner/verifier/retrieve_task 卡片由结构化事件承载。
 */

type StepStatus = "pending" | "running" | "done" | "degraded" | "failed";

interface StepRow {
  step_id: string;
  title: string;
  query: string;
  status: StepStatus;
  call?: ToolCallEvent;
  result?: ToolResultEvent;
}

type Row =
  | { kind: "router"; card: TraceCard }
  | { kind: "round"; plan: PlanEvent; steps: StepRow[] }
  | { kind: "tool"; step: StepRow }
  | { kind: "fuse"; card: TraceCard; evidence?: EvidenceEvent }
  | { kind: "verifier"; ev: VerifierEvent }
  | { kind: "recover"; card: TraceCard }
  | { kind: "responder"; card: TraceCard };

/** 有序事件流 → 渲染行（保持真实到达顺序，结构化事件优先、卡片兜底）。 */
function buildRows(tl: TLEvent[]): Row[] {
  const rows: Row[] = [];
  const stepIndex = new Map<string, StepRow>();
  for (const { kind, data } of tl) {
    if (kind === "trace") {
      const card = data as TraceCard;
      if (card.node === "router") rows.push({ kind: "router", card });
      else if (card.node === "executor_fuse") rows.push({ kind: "fuse", card });
      else if (card.node === "recover") rows.push({ kind: "recover", card });
      else if (card.node === "responder") rows.push({ kind: "responder", card });
      // planner / verifier / retrieve_task 卡片分别由 plan / verifier / tool_* 事件承载
    } else if (kind === "plan") {
      const plan = data as PlanEvent;
      const steps: StepRow[] = plan.steps.map((s) => ({
        step_id: s.step_id, title: s.title, query: s.query, status: "pending",
      }));
      rows.push({ kind: "round", plan, steps });
      for (const s of steps) stepIndex.set(s.step_id, s);
    } else if (kind === "tool_call") {
      const d = data as ToolCallEvent;
      const s = d.step_id ? stepIndex.get(d.step_id) : undefined;
      if (s) { s.status = "running"; s.call = d; }
      else {
        // 计划外工具（注册表直调，如 get_meta/align_dimension）：独立工具行，同样可点亮/展开
        const id = d.step_id || `tool-${rows.length}`;
        const step: StepRow = {
          step_id: id, title: d.tool, query: "", status: "running", call: d,
        };
        rows.push({ kind: "tool", step });
        stepIndex.set(id, step);
      }
    } else if (kind === "tool_result") {
      const d = data as ToolResultEvent;
      const s = d.step_id ? stepIndex.get(d.step_id) : undefined;
      if (s) { s.status = d.ok ? (d.degraded ? "degraded" : "done") : "failed"; s.result = d; }
    } else if (kind === "evidence") {
      // evidence 事件紧跟其 fuse 卡片：回填到最近的融合行
      for (let i = rows.length - 1; i >= 0; i--) {
        const r = rows[i];
        if (r.kind === "fuse") { r.evidence = data as EvidenceEvent; break; }
      }
    } else if (kind === "verifier") {
      rows.push({ kind: "verifier", ev: data as VerifierEvent });
    }
  }
  return rows;
}

const DOT_CLS: Record<StepStatus, string> = {
  pending: "", running: "tl-running", done: "tl-done",
  degraded: "tl-warn", failed: "tl-fail",
};

/** V4 每轮工具统计：tool_call/tool_result/failure/recover 流的顶部摘要条。 */
function toolStats(tl: TLEvent[]): { calls: number; failed: number; failures: number; recovers: number } {
  let calls = 0, failed = 0, failures = 0, recovers = 0;
  for (const { kind, data } of tl) {
    if (kind === "tool_call") calls += 1;
    else if (kind === "tool_result" && !(data as { ok?: boolean }).ok) failed += 1;
    else if (kind === "failure") failures += 1;
    else if (kind === "recover") recovers += 1;
  }
  return { calls, failed, failures, recovers };
}

export default function TracePanel({ tl, busy, final, onEvidence }: {
  tl: TLEvent[];
  busy: boolean;
  final: FinalEvent | null;
  /** 子午星图 P3-lite：证据包行点击 → 原文浮层（与正文 [E#] 同一链路） */
  onEvidence?: (eid: string, a: Anchor) => void;
}) {
  const rows = useMemo(() => buildRows(tl), [tl]);
  const stats = useMemo(() => toolStats(tl), [tl]);
  const [openSteps, setOpenSteps] = useState<Set<string>>(new Set());
  const bodyRef = useRef<HTMLDivElement>(null);
  const [tab, setTab] = useState<"run" | "ev" | "claims">("run");
  // 证据包数据源：final.anchors（E# → 块级锚点）；自然序（E2 先于 E10）
  const anchorEntries = useMemo(() => {
    const es = Object.entries(final?.anchors ?? {});
    es.sort((a, b) => (parseInt(a[0].slice(1), 10) || 0) - (parseInt(b[0].slice(1), 10) || 0));
    return es as [string, Anchor][];
  }, [final]);

  useEffect(() => {
    bodyRef.current?.scrollTo({ top: bodyRef.current.scrollHeight });
  }, [tl.length]);

  const toggleStep = (id: string) => setOpenSteps((s) => {
    const n = new Set(s);
    if (n.has(id)) n.delete(id); else n.add(id);
    return n;
  });

  return (
    <aside className="trace-panel">
      {/* 分段按钮（aria-pressed，与全站分段控件同款）而非 role=tab——后者需
          aria-controls/tabpanel/方向键导航才合规，这里的改动面更小 */}
      <div className="trace-tabs" role="group" aria-label="溯源面板分页">
        <button type="button" aria-pressed={tab === "run"}
          className={`trace-tab-btn${tab === "run" ? " on" : ""}`}
          onClick={() => setTab("run")}>执行</button>
        <button type="button" aria-pressed={tab === "ev"}
          className={`trace-tab-btn${tab === "ev" ? " on" : ""}`}
          onClick={() => setTab("ev")}>
          证据包{anchorEntries.length > 0 ? ` ${anchorEntries.length}` : ""}
        </button>
        <button type="button" aria-pressed={tab === "claims"}
          className={`trace-tab-btn${tab === "claims" ? " on" : ""}`}
          onClick={() => setTab("claims")}>
          论断{final?.claims?.length ? ` ${final.claims.length}` : ""}
        </button>
      </div>
      <div className="trace-body" ref={bodyRef} style={{ display: tab === "run" ? undefined : "none" }}>
        {stats.calls > 0 && (
          <p className="kv tl-stats" title="本轮工具调用统计（V4 轨迹评测口径）">
            工具调用 <span className="num">{stats.calls}</span>
            {stats.failed > 0 && <> · 失败 <span className="num">{stats.failed}</span></>}
            {stats.failures > 0 && <> · 失败分类 <span className="num">{stats.failures}</span></>}
            {stats.recovers > 0 && <> · 恢复 <span className="num">{stats.recovers}</span></>}
          </p>
        )}
        {rows.length === 0 && (
          <p className="kv">等待首次提问 · 提问后这里逐步点亮</p>
        )}
        {rows.map((row, i) => (
          <RowView key={i} row={row} open={openSteps} toggle={toggleStep} />
        ))}
        {busy && !final && (
          <div className="tl-row">
            <span className="tl-dot tl-running" />
            <span className="kv">Agent 执行中…</span>
          </div>
        )}
        {final && (
          <div className="tl-row">
            <span className="tl-dot tl-done" />
            <span className="kv">
              图执行完成{final.elapsed != null ? <> · <span className="num">{final.elapsed}s</span></> : ""}
              {final.thread_id ? <> · trace <span className="num">{final.thread_id.slice(-6)}</span></> : ""}
            </span>
          </div>
        )}
      </div>
      {tab === "claims" && (
        <div className="trace-body ev-pane">
          {(final?.claims?.length ?? 0) === 0 && (
            <p className="kv">回答完成后，这里逐条列出 ClaimTrace 校验的论断与结论。</p>
          )}
          {(final?.claims ?? []).map((c: Claim, i: number) => (
            <div key={i} className="claim-mini-row">
              {c.status === "supported" && <span className="badge ok">已验证</span>}
              {c.status === "needs_check" && <span className="badge warn">需核对</span>}
              {c.status === "absent" && <span className="badge">未涉及</span>}
              {c.status === "unsupported" && <span className="badge warn">未验证</span>}
              <span className="claim-mini-text">{c.text.length > 96 ? `${c.text.slice(0, 96)}…` : c.text}</span>
              <span className="kv">{c.support.length > 0 ? `${c.support.length} 条支撑` : ""}</span>
            </div>
          ))}
          {(final?.claims?.length ?? 0) > 0 && (
            <p className="kv trace-note">
              L1-L4 逐条校验口径见回答内「逐论断溯源」展开块。
            </p>
          )}
        </div>
      )}
      {tab === "ev" && (
        <div className="trace-body ev-pane">
          {anchorEntries.length === 0 && (
            <p className="kv">回答完成后，这里列出全部 [E#] 证据锚点——点击直达原文。</p>
          )}
          {anchorEntries.map(([eid, a]) => (
            <button key={eid} type="button" className="ev-row"
              onClick={() => onEvidence?.(eid, a)}
              disabled={!onEvidence}
              title={`第 ${a.page} 页 · §${a.section_path}`}>
              <span className="chip anchor-chip num">{eid}</span>
              <span className="ev-meta">
                <b>{a.paper_label}</b>
                <span className="kv">第 {a.page} 页 · §{a.section_path}</span>
              </span>
              {/* 时序生态（第 5 步）：年份芯片 + 超窗/有新版标记（旧锚点无字段自动隐藏） */}
              {a.year != null && <span className="chip num">{a.year}</span>}
              {a.in_window === false && (
                <span className="chip warn" title="发表年份超出所问时间窗">超窗</span>
              )}
              {a.superseded_by ? (
                <span className="chip warn" title={`有新版本 ${a.superseded_by}`}>有新版</span>
              ) : (a.cited_by_newer ?? 0) > 0 ? (
                <span className="chip" title="库内更晚论文引用了它">+{a.cited_by_newer}</span>
              ) : null}
              <ChevronRight size={12} className="ev-caret" />
            </button>
          ))}
        </div>
      )}
    </aside>
  );
}

function RowView({ row, open, toggle }: {
  row: Row;
  open: Set<string>;
  toggle: (id: string) => void;
}) {
  switch (row.kind) {
    case "router":
      return (
        <div className="tl-row">
          <span className="tl-dot tl-done" />
          <div><b>意图识别</b><span className="kv"> · {row.card.summary}</span></div>
        </div>
      );
    case "round": {
      // Agent 编排：模型经 Function Calling 自主规划（source=model）或查看工具结果后自主追加
      // （source=react）；不带 source 的是规则规划与旧回放，渲染与此前一致
      const react = row.plan.source === "react";
      const laterRound = row.plan.round > 1;
      return (
        <div className="tl-round">
          <div className="tl-round-head">
            <span className="tl-dot tl-done" />
            <b>{laterRound ? `${react ? "模型复盘" : "补检索"} · 第 ${row.plan.round} 轮计划` : "检索计划"}</b>
            {laterRound && (react
              ? <span className="badge ok">模型自主追加</span>
              : <span className="badge warn">Verifier 打回</span>)}
            {/* 复盘轮不再加「模型规划」芯片：抽屉仅 380px 宽，两枚标记会把标题行挤成两行 */}
            {row.plan.source === "model" && <span className="chip accent">模型规划</span>}
            {/* 时序生态（第 2 步）：规划卡时间窗（无窗问题不下发，行自动隐藏） */}
            {row.plan.time_window?.label && (
              <span className="badge time-chip">
                <Clock size={12} /> 时间窗 {row.plan.time_window.label}
              </span>
            )}
            <span className="kv">{row.plan.steps.length} 步</span>
          </div>
          {row.plan.thought && (
            <div className="kv" title={row.plan.thought}>模型：{row.plan.thought}</div>
          )}
          {row.steps.map((s) => (
            <StepView key={s.step_id} s={s} open={open} toggle={toggle} />
          ))}
        </div>
      );
    }
    case "tool":
      return <StepView s={row.step} open={open} toggle={toggle} />;
    case "fuse":
      return (
        <div className="tl-row">
          <span className="tl-dot tl-done" />
          <div>
            <b>证据融合</b><span className="kv"> · {row.card.summary}</span>
            {row.evidence && (
              <div className="kv">
                命中 {row.evidence.hits?.length ?? 0} 块 · 通道 {row.evidence.channels.join("+") || "bm25"}
              </div>
            )}
          </div>
        </div>
      );
    case "verifier":
      if (row.ev.verdict === "pass") {
        return (
          <div className="tl-row">
            <span className="tl-dot tl-done" />
            <div>
              <b>证据校验</b>
              <span className="kv"> · 通过 · {row.ev.evidence_count} 块覆盖全部检索面</span>
            </div>
          </div>
        );
      }
      if (row.ev.verdict === "partial") {
        // v2.3.0 部分覆盖：已覆盖面正常作答，缺面补检索/如实标注（不再整题拒答）
        return (
          <div className="verifier-alert recover">
            <div className="verifier-alert-head">
              <span className="tl-dot tl-warn" />
              <b>部分覆盖</b>
              <span className="badge warn">缺面补检索 · 已覆盖面照常作答</span>
            </div>
            <div className="kv">
              {row.ev.missing.length} 个检索面暂缺证据：{row.ev.missing.join("、") || "—"}
              （补检索无果将如实标注「文档未明确说明」）
            </div>
          </div>
        );
      }
      return (
        <div className="verifier-alert">
          <div className="verifier-alert-head">
            <span className="tl-dot tl-fail" />
            <b>证据不足</b>
            <span className="badge warn">触发补检索</span>
          </div>
          <div className="kv">
            缺少 {row.ev.missing.length} 个检索面：{row.ev.missing.join("、") || "—"}
          </div>
        </div>
      );
    case "recover": {
      const rewrites = row.card.payload?.rewrites as Record<string, string> | undefined;
      return (
        <div className="verifier-alert recover">
          <div className="verifier-alert-head">
            <span className="tl-dot tl-warn" />
            <b>{row.card.title}</b>
          </div>
          <div className="kv">{row.card.summary}</div>
          {rewrites && (
            <div className="kv">
              改写：{Object.entries(rewrites).map(([k, v]) => `${k} → ${v}`).join("；")}
            </div>
          )}
        </div>
      );
    }
    case "responder":
      return (
        <div className="tl-row">
          <span className="tl-dot tl-done" />
          <div><b>生成回答</b><span className="kv"> · {row.card.summary}</span></div>
        </div>
      );
  }
}

const STATUS_TEXT: Record<StepStatus, string> = {
  pending: "待执行", running: "执行中", done: "完成",
  degraded: "BM25 降级", failed: "失败",
};

function StepView({ s, open, toggle }: {
  s: StepRow;
  open: Set<string>;
  toggle: (id: string) => void;
}) {
  // 运行中步骤自动展开（点亮），完成后收起，除非用户手动固定
  const isOpen = open.has(s.step_id) || s.status === "running";
  return (
    <div className="tl-step">
      <div className="tl-step-head" role="button" tabIndex={0}
        onClick={() => toggle(s.step_id)}
        onKeyDown={(e) => {
          if (e.key !== "Enter" && e.key !== " ") return;
          e.preventDefault();
          toggle(s.step_id);
        }}
        aria-expanded={isOpen}
        title={`${s.title} — ${s.query}`}>
        <span className={`tl-dot ${DOT_CLS[s.status]}`} />
        <span className="tl-step-title">{s.title}</span>
        {/* 模型经 Function Calling 亲选的调用用强调色芯片（decision=model）；规则步骤维持原样 */}
        <span className={`chip${s.call?.decision === "model" ? " accent" : ""}`}>
          {s.call?.tool ?? "kb_search"}
        </span>
        <span className="kv">{STATUS_TEXT[s.status]}{s.result ? <> · <span className="num">{s.result.elapsed_ms}ms</span></> : ""}</span>
        <ChevronDown size={12} className="tl-step-caret"
          style={{ transform: isOpen ? "rotate(180deg)" : "none" }} />
      </div>
      {isOpen && (
        <div className="tl-step-detail">
          {s.call && (
            <>
              <div className="tl-detail-label">工具参数</div>
              <pre className="pipe-payload">{JSON.stringify(s.call.args, null, 1)}</pre>
            </>
          )}
          {s.result && (
            <>
              <div className="tl-detail-label">返回结果</div>
              <pre className="pipe-payload">{JSON.stringify({
                ok: s.result.ok,
                ...(s.result.degraded ? { degraded: s.result.degraded } : {}),
                summary: s.result.summary,
                refs: s.result.refs?.length ?? 0,
                ...s.result.payload,
              }, null, 1)}</pre>
            </>
          )}
        </div>
      )}
    </div>
  );
}
