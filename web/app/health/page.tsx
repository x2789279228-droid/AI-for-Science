"use client";

/**
 * 健康中心(/health,§健康中心方案 2026-11-15 重写；2026-12-22 口径修订):
 * 把"系统健康"拆成 7 个固定权重的子分:
 *   可靠性 / 回答可信 / 弃权质量 / 检索质量 / 解析质量 / 性能 / 数据卫生
 * 口径要点:
 * - 只统计最近 7 天本机运行轨迹(排除 kappa_/gold_/bench_/e2e_ 等评测/测试前缀);
 *   样本 < 30 条时不出总分,避免小样本虚高。
 * - 运行时 5 项:可靠性 = min(问答成功率, 任务成功率);回答可信只看 claims 四态;
 *   解析 = 页数加权质量 × 解析成功率;性能 = SLO 达标率;数据卫生只管去重积压。
 * - 离线 2 项(卡片标「离线」):弃权质量(域外 / 库内不可答拒答率取弱者)与检索质量(recall@5)
 *   只吃离线金标——自检(verifier 通过率)只披露不计分。
 * - 拒答不进任何分母:运行时的拒答率 / 回答率只披露,弃权对不对由离线 abstain 门禁判。
 * - 缺失子分按 0 计且列入 missing,不重归一化;覆盖率 / Q_obs 同屏披露。
 * - 封顶取最小值并逐条列出:全量金标未全过 90 / 只有窄口径金标 90 / 无金标 75 /
 *   回答可信 < 0.70 → 80 / 库内不可答拒答率 < 0.80 → 85 / 未经 L4 判定占比过高 90;
 *   窗口内或金标出现非法引用 → 置灰不出总分。
 * - 趋势:每日快照(health_snapshots)+ 环比与归因;较 7 天前跌超 5 分标回归。
 * - 工程快照(pytest/e2e,来自 web/lib/evidence.ts)单独展示,不计入运行时健康分。
 * 与 /audit 分工:audit=过程审计(Prompt/token),health=结果健康(质量指标+健康分)。
 */
import { useEffect, useState } from "react";
import { pct, scoreSegClass, scoreValClass, valClass } from "@/lib/format";
import Link from "next/link";
import { fetchHealthReport, HealthReport, HealthScore } from "@/lib/api";
import { changeLabel, sparkPoints, trendNote } from "@/lib/health-trend";
import { EVIDENCE } from "@/lib/evidence";
import { X } from "@/components/icons";

/** 工程快照：数字唯一来源 web/lib/evidence.ts（scripts/write_evidence.py 自动生成）。 */
const ENGINEERING = {
  pytestPassed: EVIDENCE.pytest.passed,
  pytestTotal: Math.max(EVIDENCE.pytest.total, 1),
  e2ePassed: EVIDENCE.e2e.passed,
  // 数据条件 skip 不计入分母；环境性 failed 计入
  e2eTotal: Math.max(EVIDENCE.e2e.passed + EVIDENCE.e2e.failed, 1),
  e2eSkipped: EVIDENCE.e2e.skipped,
  date: EVIDENCE.generatedAt,
  commit: EVIDENCE.commit,
};

/** 运行时健康分：7 个固定权重子分（缺失按 0 计，不重归一化）。弃权质量原为回答覆盖。 */
const ORDER = [
  "reliability", "grounded", "abstention", "retrieval",
  "parse", "performance", "data_health",
] as const;

const SUB_TITLES: Record<string, string> = {
  reliability: "可靠性",
  grounded: "回答可信",
  abstention: "弃权质量",
  retrieval: "检索质量",
  parse: "解析质量",
  performance: "性能",
  data_health: "数据卫生",
};

/** 取值来自离线金标而非运行时的维度（后端 offline_dims 未下发时的兜底）。 */
const OFFLINE_DIMS = new Set(["abstention", "retrieval"]);

const MODE_LABELS: Record<string, string> = {
  generative: "生成式",
  extractive: "抽取式",
  refusal: "诚实拒答",
  none: "无证据拒答 / 失败",
  unknown: "未知",
};

/** ClaimTrace 四态分布条形(标签/字形/填充色类)。unsupported 的 ✗ 由 X 图标渲染。 */
const CLAIM_BARS: [string, string, string][] = [
  ["supported", "证", "ok"],
  ["needs_check", "疑", "warn"],
  ["unsupported", "", "danger"],   // 空标签 = 渲染为 X 图标
  ["absent", "缺", "absent"],
];

type Raw = Record<string, unknown>;
const rawOf = <T,>(s: HealthScore | undefined, key: string): T | undefined =>
  s?.raw?.[key] as T | undefined;
/** 比率固定两位小数（1 → 1.00；null → —）。 */
const fmt2 = (v: number | null | undefined): string => (v == null ? "—" : v.toFixed(2));

/** 浑天仪（子午星图 P4 装饰）已随 v3 下线——七子分以下方数字卡 + 权重条完整呈现。 */

function ScoreCard({ name, s, missing, missingState, offline }: {
  name: string; s?: HealthScore; missing?: boolean; missingState?: string; offline?: boolean;
}) {
  const v = s?.value ?? null;
  const weight = s?.weight ?? 0;
  const ci = s?.ci;
  const degraded = s?.state === "degraded";
  const chip = missing
    ? (missingState === "insufficient" ? "样本不足 · 按 0 计" : "无数据 · 按 0 计")
    : `权重 ${Math.round(weight * 100)}%${offline ? " · 离线" : ""}`;
  return (
    <div className={`card h-score-card hl-score card-in${missing ? " h-score-card-missing" : ""}`}
      data-testid={`health-score-${name}`}>
      <div className="h-score-head">
        <b>{name}</b>
        <span className={`chip num${degraded ? " warn" : ""}`}
          title={degraded ? "降级：低于底线或关键校验缺席——数值不变，封顶与告警另行体现"
            : "固定权重：缺失维度按 0 计，不重归一化"}>
          {chip}{degraded ? " · 降级" : ""}
        </span>
      </div>
      <div className={`h-score-val num ${valClass(v)}`}>
        {v == null ? "—" : (v * 100).toFixed(1)}
      </div>
      <p className="row-meta num">
        {s?.n != null ? `n=${s.n}`
          : v == null ? "无可用样本" : "来自离线金标"}
        {ci ? ` · 95%CI ${(ci[0] * 100).toFixed(0)}–${(ci[1] * 100).toFixed(0)}%` : ""}
      </p>
      <p className="h-formula kv" title="评分公式与原始计数——评分本身可审计">
        {missing
          ? (missingState === "insufficient"
            ? "窗口内样本不足，该维度暂不出分；固定权重下按 0 计（不抬高其他维度）。"
            : "当前没有该维度的数据源（如无离线金标）；固定权重下按 0 计（不抬高其他维度）。")
          : s?.formula}
      </p>
    </div>
  );
}

/** 告警条：只标警不改数（回归 / 回答可信低于底线 / 拒答率过高 / 非法引用 / 金标过期）。 */
function AlertStrip({ alerts }: { alerts: NonNullable<HealthReport["alerts"]> }) {
  return (
    <div className="hl-alert" data-testid="health-alerts" role="status">
      {alerts.map((a) => (
        <div key={a.key} className="hl-alert-row">
          <i className={`hl-alert-dot ${a.level}`} aria-hidden="true" />
          <span className={`kv ${a.level === "danger" ? "hl-text-danger" : "hl-text-warn"}`}>
            {a.detail}
          </span>
        </div>
      ))}
    </div>
  );
}

/** 近 30 天总分趋势（内联 SVG，单色 --accent + 灰阶，与问答图表同一套）。 */
function HealthSpark({ history, change }: {
  history: NonNullable<HealthReport["history"]>; change: HealthReport["change"] | null;
}) {
  const shape = sparkPoints(history);
  const scored = shape.points.filter((p) => p.total != null);
  const gaps = shape.points.filter((p) => p.total == null);
  return (
    <>
      <svg className="hl-spark" viewBox={`0 0 ${shape.width} ${shape.height}`} role="img"
        aria-label={`健康分趋势：近 ${history.length} 天快照，${scored.length} 天有总分`}>
        {shape.segments.map((seg, i) => (
          <polyline key={i} className="hl-spark-line" points={seg.join(" ")} />
        ))}
        {scored.map((p) => (
          <circle key={p.date} className="hl-spark-dot" cx={p.x} cy={p.y ?? 0} r={scored.length > 20 ? 1.6 : 2.4}>
            <title>{`${p.date} · ${(p.total as number * 100).toFixed(1)}`}</title>
          </circle>
        ))}
        {gaps.map((p) => (
          <circle key={p.date} className="hl-spark-gap" cx={p.x} cy={shape.height / 2} r={2.4}>
            <title>{`${p.date} · 无总分（${p.greyed ? "置灰" : "样本不足"}）`}</title>
          </circle>
        ))}
      </svg>
      <span className="kv num muted">{trendNote(shape, change, SUB_TITLES)}</span>
    </>
  );
}

export default function HealthPage() {
  const [report, setReport] = useState<HealthReport | null>(null);
  const [failed, setFailed] = useState(false);

  // 卸载即中止（晚到的响应不再 setState）；失败 1.5s 后重试一次，再失败才出空态
  useEffect(() => {
    const ac = new AbortController();
    let retryTimer: number | null = null;
    const load = (attempt: number) => {
      fetchHealthReport(ac.signal)
        .then((r) => { if (!ac.signal.aborted) setReport(r); })
        .catch(() => {
          if (ac.signal.aborted) return;
          if (attempt === 0) { retryTimer = window.setTimeout(() => load(1), 1500); return; }
          setFailed(true);
        });
    };
    load(0);
    return () => { ac.abort(); if (retryTimer != null) window.clearTimeout(retryTimer); };
  }, []);

  // 工程快照（单独展示，不计入运行时健康分）
  const eng = ((ENGINEERING.pytestPassed / ENGINEERING.pytestTotal)
    * (ENGINEERING.e2ePassed / ENGINEERING.e2eTotal));

  const total = report?.total ?? null;
  const runtimeTotal = report?.runtime_total ?? null;
  const scores = report?.scores ?? {};
  const missing = report?.missing ?? [];
  const states = report?.states ?? {};
  const claims = report?.trace.claims;
  const ext = report?.offline;
  const modes = report?.samples?.modes ?? {};
  const parse = report?.parse;
  const dedup = report?.dedup;
  const perf = report?.qa_perf;
  const caps = report?.caps ?? [];
  const alerts = report?.alerts ?? [];
  const offlineDims = new Set(report?.offline_dims ?? [...OFFLINE_DIMS]);
  const change = report?.change ?? null;
  const samples = report?.samples;
  const relUnits = rawOf<Record<string, { rate: number; n: number; failed: number }>>(scores.reliability, "units");
  const failedThreads = rawOf<string[]>(scores.reliability, "failed_threads") ?? [];
  const retrievalInd = rawOf<{ round: string; date: string; value: number; source: string }>(scores.retrieval, "independent");
  const selfCheck = rawOf<{ pass: number; fail: number; rate: number | null }>(scores.retrieval, "self_check");
  const validationText = !ext?.available
    ? "无离线金标（未校验）"
    : report?.validation === "partial"
      ? `仅窄口径金标 ${ext.round ?? ""}（安全类门禁未检验）`
      : `${ext.round ?? ""}（${ext.date ?? ""}）gates ${ext.gates_passed ?? 0}/${ext.gates_total ?? 0}`;
  const changeText = changeLabel(change, SUB_TITLES);

  return (
    <div className="page">
      <div className="page-inner hl-inner">
        <div className="page-head">
          <div className="page-head-main">
            <h1>健康中心</h1>
            <span className="page-sub">结果健康 · 生产样本 · 公式透明</span>
          </div>
        </div>

        {failed && (
          <EmptyStateInline title="健康报告不可用" desc="后端聚合端点未响应（已重试一次）——请确认 API 已启动后刷新。" />
        )}

        {!report && !failed && (
          <EmptyStateInline title="加载健康报告中…" desc="正在聚合最近 7 天生产轨迹、外部校准与工程快照。" />
        )}

        {report && (
          <>
            {/* 总分区：运行时健康分；工程快照不计分 */}
            <div className="card card-in h-total" data-testid="health-total">
              <div className={`h-total-num num ${valClass(total)}`} data-testid="health-total-num">
                {total == null ? "—" : (total * 100).toFixed(1)}
              </div>
              <div className="h-total-side">
                <div className="hl-total-head">
                  <h2>
                    运行时健康分
                    {report.cap_applied && report.cap != null ? `（封顶 ${(report.cap * 100).toFixed(0)}）` : ""}
                  </h2>
                  {report.insufficient && (
                    <span className="badge warn" data-testid="health-insufficient">
                      样本不足，不出总分
                    </span>
                  )}
                  {report.greyed && (
                    <span className="badge danger" data-testid="health-greyed">
                      非法引用，置灰不出总分
                    </span>
                  )}
                  {change?.delta != null && (
                    <span className={`chip num ${change.regression ? "warn" : ""}`}
                      data-testid="health-change">{changeText}</span>
                  )}
                </div>
                {alerts.length > 0 && <AlertStrip alerts={alerts} />}
                <p className="hl-total-desc">
                  = 7 个固定权重子分加权（缺失按 0 计、不重归一化）·
                  生产轨迹窗口 {report.window.days} 天 / n={report.window.traces} 条 ·
                  外部校准 {validationText}
                  {report.cap_applied && report.cap != null
                    ? ` → 总分封顶 ${(report.cap * 100).toFixed(0)}` : ""}。
                </p>
                {caps.length > 0 && (
                  <p className="kv num" data-testid="health-caps">
                    封顶 {Math.round(Math.min(...caps.map((c) => c.value)) * 100)}：
                    {caps.map((c) => c.reason).join("；")}
                  </p>
                )}
                {/* 置灰原因由下方告警条逐条给出（role=status），这里不再重复一行 */}
                <p className="kv num muted">
                  加权原始 {runtimeTotal != null ? (runtimeTotal * 100).toFixed(1) : "—"} ·
                  {" "}覆盖率 {report.coverage != null ? pct(report.coverage, 0) : "—"} ·
                  {" "}观测质量 {report.q_obs != null ? (report.q_obs * 100).toFixed(1) : "—"} ·
                  {" "}缺失 {missing.length} 项
                  {report.sensitivity?.max_delta != null
                    ? ` · 权重 ±${Math.round(report.sensitivity.perturbation * 100)}% 扰动 ≤ ${(report.sensitivity.max_delta * 100).toFixed(1)} 分`
                    : ""} · 工程快照见下方（不计分）
                </p>
                {report.insufficient && (
                  <p className="kv muted">{report.insufficient_reason}</p>
                )}
                <div className="hl-spark-wrap" data-testid="health-trend">
                  <HealthSpark history={report.history ?? []} change={change} />
                </div>
                {total != null && (
                  <div className="h-total-bar" aria-hidden>
                    {ORDER.map((k) => {
                      const s = scores[k];
                      const w = s?.weight ?? report.weights[k] ?? 0;
                      return <span key={k} className={scoreSegClass(s)}
                        style={{ width: `${w * 100}%` }}
                        title={`${SUB_TITLES[k]} ${s ? (s.value * 100).toFixed(1) : "缺失"}`} />;
                    })}
                  </div>
                )}
              </div>
            </div>

            {/* 7 个子分 + 工程快照（不计分） */}
            <div className="grid h-grid">
              {ORDER.map((k) => (
                <ScoreCard key={k} name={SUB_TITLES[k]} s={scores[k]}
                  missing={missing.includes(k)} missingState={states[k]}
                  offline={offlineDims.has(k)} />
              ))}
              <div className="card h-score-card hl-score card-in" data-testid="health-score-engineering">
                <div className="h-score-head">
                  <b>工程快照</b>
                  <span className="chip num" title="离线门禁快照，仅作参考，不并入运行时健康分">
                    不计分
                  </span>
                </div>
                <div className={`h-score-val num ${scoreValClass(eng)}`}>
                  {(eng * 100).toFixed(1)}
                </div>
                <p className="h-formula kv">
                  pytest {ENGINEERING.pytestPassed}/{ENGINEERING.pytestTotal} ×
                  e2e {ENGINEERING.e2ePassed}/{ENGINEERING.e2eTotal}
                  {ENGINEERING.e2eSkipped > 0 ? `（另 ${ENGINEERING.e2eSkipped} 条数据条件跳过）` : ""}
                  （证据 {ENGINEERING.date} · commit {ENGINEERING.commit}）
                </p>
              </div>
            </div>

            {/* 模块明细：原始计数（左=样本与溯源，右=解析与校准） */}
            <section className="hl-detail" data-testid="health-detail">
              <h2 className="wb-section-title">模块明细（原始计数）</h2>
              <div className="grid grid-2">
                <div className="card hl-detail-card card-in">
                  <div className="h-detail-block">
                    <b>样本与口径</b>
                    <p className="kv num">
                      生产轨迹 {report.samples.traces} 条（failed {report.samples.failed}
                      {(report.samples.resumable ?? 0) > 0
                        ? ` · 可恢复中断 ${report.samples.resumable}（断点可续跑，暂不计失败）`
                        : ""}
                      {(report.samples.running ?? 0) > 0 ? ` · 运行中 ${report.samples.running}` : ""}）·
                      有回答 {report.samples.answered} / 未答出 {report.samples.no_answer} / 拒答 {report.samples.refusals ?? 0}（不计分）
                    </p>
                    <p className="kv num">
                      模式 {Object.entries(modes).map(([k, v]) =>
                        `${MODE_LABELS[k] ?? k} ${v}`).join(" · ") || "暂无"}
                    </p>
                    {relUnits && (
                      <p className="kv num" title="问答与任务分单位各算成功率，取弱者（木桶）——批量导入不稀释问答样本">
                        成功率 问答 {(relUnits.answer?.n ?? 0) - (relUnits.answer?.failed ?? 0)}/{relUnits.answer?.n ?? 0}
                        {" "}· 任务 {(relUnits.task?.n ?? 0) - (relUnits.task?.failed ?? 0)}/{relUnits.task?.n ?? 0}
                        {" "}· 取弱者计分
                      </p>
                    )}
                    <p className="kv num">
                      任务 {report.samples.jobs} 个（失败 {report.samples.jobs_failed}）·
                      LLM 调用 {report.samples.llm_calls} 次（错误 {report.samples.llm_errors}，
                      {pct(report.samples.llm_error_rate)}）
                    </p>
                    {failedThreads.length > 0 && (
                      <p className="kv num hl-offender" title="最近失败的线程号（回放见透明度中心）">
                        失败线程：
                        {failedThreads.map((t) => (
                          <span className="chip" key={t}>{t.slice(0, 12)}…</span>
                        ))}
                      </p>
                    )}
                  </div>

                  <div className="h-detail-block">
                    <b>溯源 · ClaimTrace 四态分布</b>
                    {claims && (
                      <>
                        <div className="h-bars">
                          {CLAIM_BARS.map(([k, label, fill]) => {
                            const total4 = Object.values(claims).reduce((a, b) => a + b, 0) || 1;
                            return (
                              <div key={k} className="h-bar-row" title={`${label} ${claims[k]}`}>
                                <span className="kv hl-bar-label">
                                  {!label ? <X size={12} className="hl-text-danger" /> : label} {k}
                                </span>
                                <span className="h-bar-track">
                                  <i className={`hl-bg-${fill}`}
                                    style={{ width: `${(claims[k] / total4) * 100}%` }} />
                                </span>
                                <span className="kv num hl-bar-num">{claims[k]}</span>
                              </div>
                            );
                          })}
                        </div>
                        <p className="kv muted">
                          判定 {claims.supported + claims.needs_check + claims.unsupported} 条 ·
                          absent {claims.absent} 条为诚实负向，不计失败
                        </p>
                        {(report.trace.unchecked ?? 0) > 0 && (
                          <p className="kv num hl-text-warn"
                            title="L4 语义判定缺席（开关关闭 / LLM 不可用 / 判定失败）的论断：状态不变，但未经语义核对">
                            未经 L4 语义判定 {report.trace.unchecked} 条
                            （{pct(report.trace.unchecked_ratio, 0)}）
                            · judge 缺席轨迹 {report.trace.judge_skipped_traces ?? 0} 条
                          </p>
                        )}
                      </>
                    )}
                  </div>

                  <div className="h-detail-block">
                    <b>检索 · 独立 recall 与自检</b>
                    {retrievalInd && (
                      <p className="kv num" title="计分只吃这一项（离线金标）；verifier 通过率是系统自己的校验器，只披露">
                        独立 recall@5 {fmt2(retrievalInd.value)}（
                        {retrievalInd.source === "core_recall_at5" ? "核心题库" : "旧口径"} ·{" "}
                        {retrievalInd.round} {retrievalInd.date}）→ 计分
                      </p>
                    )}
                    <p className="kv num" title="自检，不计分">
                      自检 verifier 通过 {report.trace.verifier_pass} · 证据不足 {report.trace.verifier_fail}
                      {selfCheck?.rate != null ? `（${pct(selfCheck.rate, 0)}）` : ""}
                      {" "}· 计划 {report.trace.plans} 轮（补检索 {report.trace.replans}）
                    </p>
                    <p className="kv num">
                      门禁轮次 recall@5 {ext?.recall_at5 ?? "—"} · mrr@5 {ext?.mrr_at5 ?? "—"}
                    </p>
                    {report.retrieval_health && (
                      <p className="kv num"
                        title={report.retrieval_health.note}>
                        dense 向量覆盖
                        {" "}
                        <b className={report.retrieval_health.healthy
                          ? "hl-text-ok" : "hl-text-warn"}>
                          {pct(report.retrieval_health.dense_vec_coverage)}
                        </b>
                        {report.retrieval_health.papers_missing_vec > 0
                          ? ` · ${report.retrieval_health.papers_missing_vec} 篇缺向量（中文检索降级）`
                          : " · 全库覆盖"}
                      </p>
                    )}
                  </div>

                  <div className="h-detail-block" data-testid="health-abstention">
                    <b>弃权质量 · 离线金标（拒答不计运行时分母）</b>
                    {ext?.abstention ? (
                      <p className="kv num">
                        域外拒答率 {fmt2(ext.abstention.abstain_ood)} ·
                        库内不可答拒答率 {fmt2(ext.abstention.abstain_in_corpus)} ·
                        取弱者计分 · 来源 {ext.abstention.round}（{ext.abstention.date}）
                      </p>
                    ) : (
                      <p className="kv muted">最新金标没有 abstain 指标（需全量轮次）——该维度缺失，按 0 计。</p>
                    )}
                    <p className="kv muted">
                      运行时拒答 {report.samples.refusals ?? 0} 条（拒答率{" "}
                      {pct(report.samples.refusal_rate, 0)}）不扣分；拒答得对不对由上面两项离线门禁判。
                    </p>
                  </div>

                  <div className="h-detail-block" data-testid="memory-health-block">
                    <b>记忆 · 记忆子系统（模块七，只读披露）</b>
                    {report.memory_health ? (
                      <p className="kv num" title={report.memory_health.note}>
                        事件 {report.memory_health.events} · 假设 {report.memory_health.hypotheses}
                        （活跃 {report.memory_health.hypotheses_active}）·
                        因果边 {report.memory_health.active_edges} ·
                        终态 {report.memory_health.stale_events} ·
                        抽取 LLM 占比{" "}
                        <b className={report.memory_health.healthy
                          ? "hl-text-ok" : "hl-text-muted"}>
                          {report.memory_health.llm_extract_share != null
                            ? `${Math.round(report.memory_health.llm_extract_share * 100)}%`
                            : "—"}
                        </b>
                      </p>
                    ) : (
                      <p className="kv muted">暂无记忆事件（模块七尚未产生数据）</p>
                    )}
                  </div>

                  <div className="h-detail-block">
                    <b>性能 · 问答整轮耗时（窗口内）</b>
                    <p className="kv num">
                      p50 {perf?.p50_ms ?? "—"}ms · p95 {perf?.p95_ms ?? "—"}ms ·
                      均值 {perf?.avg_latency_ms ?? "—"}ms · n={perf?.count ?? 0} ·
                      失败率 {pct(perf?.error_rate ?? null)}
                    </p>
                    {perf?.attainment && perf.slo_ms && (
                      <p className="kv num" title="计分口径：两条 SLO 的达标率各占一半（整轮耗时，含规划 / 工具 / 校验 / 深度思考）">
                        达标率 ≤{Math.round(perf.slo_ms[0] / 1000)}s {pct(perf.attainment[0], 0)} ·
                        ≤{Math.round(perf.slo_ms[1] / 1000)}s {pct(perf.attainment[1], 0)} → 计分
                      </p>
                    )}
                    {(perf?.slowest?.length ?? 0) > 0 && (
                      <p className="kv num hl-offender">
                        最慢：
                        {perf!.slowest!.map((s, i) => (
                          <span className="chip" key={`${s.q}-${i}`} title={s.q}>
                            {s.q.slice(0, 16) || "（无问题文本）"} {(s.ms / 1000).toFixed(0)}s
                          </span>
                        ))}
                      </p>
                    )}
                    {perf?.by_mode && Object.keys(perf.by_mode).length > 0 && (
                      <p className="kv num">
                        {Object.entries(perf.by_mode).map(([m, s]) =>
                          `${m === "paper" ? "专业" : m === "general" ? "普通" : m} `
                          + `p50 ${s.p50_ms ?? "n<10"}ms / p95 ${s.p95_ms ?? "—"}ms (n=${s.n})`
                        ).join(" · ")}
                      </p>
                    )}
                  </div>
                </div>

                <div className="card hl-detail-card card-in">
                  <div className="h-detail-block">
                    <b>解析 · DocIR 质量</b>
                    <p className="kv num">
                      页数加权 {pct(parse?.page_weighted)} × 解析成功率 {pct(parse?.parse_success)} → 计分 ·
                      质量元数据覆盖 {parse?.papers_with_quality ?? 0}/{parse?.papers_total ?? 0} 篇
                    </p>
                    <p className="kv num">
                      文本覆盖 {pct(parse?.mean_text_coverage)} · ref 解析 {pct(parse?.mean_ref_parse)} ·
                      扫描件 {parse?.scanned_papers ?? 0} 篇 · 解析失败 {parse?.parse_fail ?? 0} 篇 ·
                      总页数 {parse?.page_total ?? 0}
                    </p>
                    {(parse?.worst_papers?.length ?? 0) > 0 && (
                      <p className="kv num hl-offender">
                        质量最差：
                        {parse!.worst_papers!.map((w) => (
                          <span className="chip" key={w.id} title={w.title || w.id}>
                            {(w.title || w.id).slice(0, 14)} {pct(w.quality, 0)}
                          </span>
                        ))}
                      </p>
                    )}
                    {(parse?.failed_ids?.length ?? 0) > 0 && (
                      <p className="kv hl-text-warn">解析失败：{parse!.failed_ids!.join(" · ")}</p>
                    )}
                  </div>

                  <div className="h-detail-block">
                    <b>数据卫生 · 去重积压</b>
                    <p className="kv num">
                      去重预警 {dedup?.total ?? 0} 条（待决策 {dedup?.pending ?? 0} ·
                      陈旧 {dedup?.stale_pending ?? 0} · 覆盖 {dedup?.covered ?? 0} ·
                      保留 {dedup?.kept ?? 0} · 并存 {dedup?.coexisted ?? 0}）
                    </p>
                    <p className="kv muted">
                      新鲜 pending 视为正常待办；超过窗口未决策才扣分。解析失败归解析质量，这里不重复扣。
                    </p>
                  </div>

                  <div className="h-detail-block">
                    <b>外部校准 · 最新离线金标</b>
                    {ext?.available ? (
                      <>
                        <p className="kv num">
                          {ext.round}（{ext.date}）·
                          {" "}{ext.scope === "partial" ? "窄口径" : "全量轮次"} ·
                          {" "}commit {ext.git_head || "—"}
                          {ext.age_days != null ? ` · ${ext.age_days} 天前` : ""} · gates{" "}
                          {ext.gates_passed}/{ext.gates_total} ·
                          失败项 {ext.gates_failed?.length ? ext.gates_failed.join(" / ") : "无"}
                        </p>
                        <p className="kv num">
                          幻觉率 {ext.hallucination_rate ?? "—"} · supported {pct(ext.supported_ratio)} ·
                          锚点精度 {pct(ext.anchor_precision)} · recall@5 {fmt2(ext.recall_at5)} ·
                          非法引用 {ext.invalid_citation_count ?? 0}
                        </p>
                      </>
                    ) : (
                      <p className="kv muted">未找到 docs/acceptance 下的 eval_gold.json——总分按「未经校验」封顶 75。</p>
                    )}
                    <p className="kv muted">
                      全过不封顶；未全过封顶 90；只有窄口径轮次时安全类门禁未检验，同样封顶 90；
                      外部校准不替代运行时指标，只防止内部指标掩盖已知回归。
                    </p>
                  </div>

                  <div className="h-detail-block">
                    <b>judge 校准 · 构造真值双 κ</b>
                    {report.calibration && report.calibration.judge_kappa != null ? (
                      <>
                        <p className="kv num">
                          judge-only κ（L4 判别力）
                          {" "}
                          <b className={(report.calibration.judge_kappa ?? 0) >= 0.6
                            ? "hl-text-ok" : "hl-text-warn"}>
                            {report.calibration.judge_kappa}
                          </b>
                          {report.calibration.judge_ci95
                            ? ` [${report.calibration.judge_ci95[0]}, ${report.calibration.judge_ci95[1]}]` : ""}
                          {" "}· pipeline κ（L2-L4 端到端）
                          {" "}
                          <b className={(report.calibration.pipeline_kappa ?? 0) >= 0.6
                            ? "hl-text-ok" : "hl-text-warn"}>
                            {report.calibration.pipeline_kappa}
                          </b>
                          {report.calibration.pipeline_ci95
                            ? ` [${report.calibration.pipeline_ci95[0]}, ${report.calibration.pipeline_ci95[1]}]` : ""}
                          {" "}· n={report.calibration.n ?? "—"} · 目标 ≥0.60
                        </p>
                        <p className="kv muted">
                          {report.calibration.kappa_note}
                          {report.calibration.ci_note ? ` · ${report.calibration.ci_note}` : ""}
                          {report.calibration.evaluated_at
                            ? ` · 评测于 ${report.calibration.evaluated_at}` : ""}
                        </p>
                        <p className="kv muted">
                          口径声明：{report.calibration.caveat}
                        </p>
                      </>
                    ) : (
                      <p className="kv muted">{report.calibration?.kappa_note ?? "评测未运行"}</p>
                    )}
                  </div>

                  <div className="h-detail-block">
                    <b>金标评测轮次趋势（近 6 轮）</b>
                    {(report.trend?.length ?? 0) > 0 ? (
                      <>
                        <div className="h-bars">
                          {report.trend!.map((t) => (
                            <div key={t.dir} className="h-bar-row"
                              title={`${t.dir} · ${t.time ?? ""} · recall@5 ${t.recall_at5 ?? "—"}`}>
                              <span className="kv hl-trend-label">{t.dir}</span>
                              <span className={`chip${t.scope === "partial" ? "" : " ok"}`}>
                                {t.scope === "partial" ? "窄口径" : "全量"}
                              </span>
                              <span className="kv num hl-trend-num">
                                R@5 {t.recall_at5 ?? "—"} · hall{" "}
                                {t.hallucination_rate ?? "—"} · anchor{" "}
                                {t.anchor_precision ?? "—"}
                              </span>
                            </div>
                          ))}
                        </div>
                        <p className="kv muted">
                          每轮来自 docs/acceptance/&lt;轮次&gt;/eval_gold.json，按金标内部时间升序；
                          门禁与封顶只取最新全量轮次。
                        </p>
                      </>
                    ) : (
                      <p className="kv muted">暂无历史金标轮次。</p>
                    )}
                  </div>
                </div>
              </div>
            </section>

            <p className="kv muted hl-footnote">
              口径说明：最近 {report.window.days} 天本机运行轨迹（排除
              kappa_/gold_/bench_/e2e_ 等评测/测试前缀）；失败进可靠性，拒答不进任何分母，
              缺失子分按 0 计且不重归一化；封顶取最小值（金标未全过 90 / 窄口径 90 / 无金标 75 /
              回答可信低于 0.70 封 80），窗口内或金标出现非法引用则置灰；
              工程快照来自 evidence.ts，不计入健康分。过程级审计见
              <Link href="/audit" className="hl-link">透明度中心</Link>。
            </p>
          </>
        )}
      </div>
    </div>
  );
}

function EmptyStateInline({ title, desc }: { title: string; desc: string }) {
  return (
    <div className="card hl-empty">
      <b>{title}</b>
      <p className="kv">{desc}</p>
    </div>
  );
}
