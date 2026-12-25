"use client";

/**
 * 学术写作与数据可视化 Copilot（模块六）：
 * ① 写作：idea + 选中论文 → 无幻觉论文框架（固定章节 + References 白名单，
 *    正文 [R#] 与 References 由代码双向一致化，白名单外引用自动剔除并记 guardrails）
 * ② 数据可视化：CSV 上传（5MB/10万行护栏）→ table/line/bar/多维 radar（含
 *    3D 透视变体） / 真 3D scatter3d（ECharts + echarts-gl）+ 学术 Figure
 *    Caption（数字全部可回溯数据集；bar 大数据 Top60+其他聚合降采样）
 * ③ 学术翻译：中文摘要/全文 → 英文学术语体（复用模块三双向管线）
 * ④ 拓扑图脚本：DiagramSpec → Mermaid/Graphviz DOT/TikZ 源码 + matplotlib PNG
 *    （LLM 不可用时按规则降级，仍出四格式脚本并如实标注 guardrail）
 * v4 清言式设计系统：页头 page-head + tabs 标签页 + 卡片/行/代码块基元，
 * 样式见 styles/pages/copilot.css。
 */
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import type { EChartsType } from "echarts";
import { ChartOut, copyText } from "@/lib/api";
import { Copy, Upload } from "@/components/icons";
import { useCopilot } from "@/features/copilot/useCopilot";
import { coverageLine, sectionBadge, useWritingV6 } from "@/features/copilot/useWritingV6";
import { canvasTheme, mermaidConfig } from "@/lib/canvas-palette";
import { useShell } from "@/components/ShellContext";
import { useIsland } from "@/lib/island";

type Tab = "write" | "viz" | "translate" | "diagram";

const TABS: [Tab, string][] = [
  ["write", "① 论文框架"], ["viz", "② CSV 可视化"],
  ["translate", "③ 中→英学术翻译"], ["diagram", "④ 拓扑图脚本"],
];

/** 图表类型分段控件（.seg；文案与悬浮说明保持原样）。 */
const CHART_TYPES: { t: "table" | "line" | "bar" | "radar" | "radar3d" | "scatter3d";
  label: string; title?: string }[] = [
  { t: "table", label: "表格" },
  { t: "line", label: "折线" },
  { t: "bar", label: "柱状" },
  { t: "radar", label: "雷达（多维）",
    title: "多维指标雷达：指标 = 选定 y 列，每个 x 类别一个多边形（ECharts radar 平面多维轴）" },
  { t: "radar3d", label: "雷达（3D 透视）",
    title: "3D 透视：底层同一份 2D radar 数据，CSS 三层错位/透视近似（ECharts 无原生 radar3D）" },
  { t: "scatter3d", label: "3D 散点",
    title: "真 3D 散点（echarts-gl grid3D，可拖拽旋转）" },
];

/** 后端静态产物（sandbox PNG 等）返回的是相对路径；<img> 必须拼 API base，
 *  否则会指向 Next 自身源（如 3005）而 404。 */
const API_ORIGIN = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8100";

function mediaUrl(url?: string): string {
  if (!url) return "";
  if (/^(https?:)?\/\//i.test(url) || url.startsWith("data:")) return url;
  return `${API_ORIGIN.replace(/\/+$/, "")}/${url.replace(/^\/+/, "")}`;
}

/** 图表 spec 的扩展字段（web/lib/api.ts 不属本轮写域，局部窄化断言）。 */
type ChartSpecExt = ChartOut["spec"] & {
  variant?: string;
  render_note?: string;
  downsampled?: { total_rows: number; shown_rows: number; method: string };
};

/** ECharts 客户端渲染（dynamic 导入防 SSR；type=table 由表格渲染；scatter3d 走 echarts-gl）。 */
function EChart({ spec }: { spec: ChartOut["spec"] }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const instRef = useRef<EChartsType | null>(null);
  const { theme } = useShell();
  useEffect(() => {
    let alive = true;
    (async () => {
      const mod = await import("echarts");
      const echarts = mod.default ?? mod;
      if (!alive || !ref.current) return;
      instRef.current?.dispose();
      const chart = echarts.init(ref.current);
      instRef.current = chart;
      const pal = canvasTheme(theme);   // 月面色板：亮 / 暗两套，主题变化时重建
      // 提示框随面：默认是白底深字，暗面上会突兀
      const tip = { backgroundColor: pal.fill2, borderColor: pal.edgeMid, textStyle: { color: pal.ink } };
      // v1.6 深色适配四件套：图例/轴文字、轴线、分隔线随肤取色（wuxia 深底下默认深灰文字不可读）
      const axis = {
        axisLabel: { color: pal.text },
        axisLine: { lineStyle: { color: pal.axisLine } },
        splitLine: { lineStyle: { color: pal.splitLine } },
      };
      const common = { tooltip: tip, legend: { top: 4, textStyle: { color: pal.text } }, color: pal.community };
      if (spec.type === "line" || spec.type === "bar") {
        chart.setOption({
          ...common,
          xAxis: { type: "category", name: spec.x?.name, data: spec.x?.data,
            nameTextStyle: { color: pal.textSoft }, ...axis },
          yAxis: { type: "value", ...axis },
          series: (spec.series ?? []).map((s) => ({
            name: s.name, type: spec.type === "line" ? "line" : "bar",
            data: s.data, smooth: true,
          })),
        });
      } else if (spec.type === "radar" || spec.type === "radar3d") {
        const radarSeries = (spec.series ?? []).map((s) => ({ name: s.name, value: s.data }));
        chart.setOption({
          ...common,
          legend: { top: 4, type: "scroll", textStyle: { color: pal.text } },
          radar: { indicator: spec.indicators ?? [], axisName: { color: pal.text },
            axisLine: { lineStyle: { color: pal.axisLine } },
            splitLine: { lineStyle: { color: pal.splitLine } },
            splitArea: { areaStyle: { opacity: 0.12 } } },
          series: [{ type: "radar", data: radarSeries, symbolSize: 4 }],
        });
      } else if (spec.type === "scatter3d") {
        await import("echarts-gl");   // 真 3D：grid3D + scatter3D（注册后全局生效）
        const s3 = spec as unknown as { axes: string[]; visual_dim: string | null;
                                        points: (number | string)[][] };
        chart.setOption({
          tooltip: tip,
          visualMap: s3.visual_dim
            ? { show: true, dimension: 3, inRange: { color: pal.visualMap } }
            : undefined,
          xAxis3D: { type: "value", name: s3.axes[0], nameTextStyle: { color: pal.textSoft },
            axisLabel: { color: pal.text } },
          yAxis3D: { type: "value", name: s3.axes[1], nameTextStyle: { color: pal.textSoft },
            axisLabel: { color: pal.text } },
          zAxis3D: { type: "value", name: s3.axes[2], nameTextStyle: { color: pal.textSoft },
            axisLabel: { color: pal.text } },
          grid3D: { boxWidth: 110, boxDepth: 110, viewControl: { autoRotate: false },
            splitLine: { lineStyle: { color: pal.splitLine } } },
          series: [{ type: "scatter3D", data: s3.points, symbolSize: 6 }],
        });
      }
    })();
    return () => { alive = false; instRef.current?.dispose(); instRef.current = null; };
  }, [spec, theme]);
  return <div ref={ref} className="cp-chart-box" />;
}

/** 「雷达（3D 透视）」呈现层：ECharts 5 无原生 radar3D（真 3D 用 scatter3d）。
 *  底层仍是 2D 多维雷达，这里用 CSS 三层错位 + 透视/阴影近似 3D 观感——
 *  底层两块「轴面」错位后移、顶层雷达轻微 rotateX，兼具可读性与立体感。
 *  错位量/缩放/旋转为每层计算值，经 CSS 变量传入（样式本体在 copilot.css）。 */
function Radar3DLayers({ spec }: { spec: ChartOut["spec"] }) {
  const plates = [
    { mod: "a", top: 26, scale: 0.9, opacity: 0.16, rot: 26 },
    { mod: "b", top: 13, scale: 0.95, opacity: 0.26, rot: 17 },
  ];
  return (
    <div className="cp-radar">
      {plates.map((p) => (
        <div key={p.mod} aria-hidden className={`cp-radar-plate cp-radar-plate-${p.mod}`}
          style={{
            ["--p-top" as string]: `${p.top}px`,
            ["--p-scale" as string]: p.scale,
            ["--p-rot" as string]: `${p.rot}deg`,
            ["--p-op" as string]: p.opacity,
          }} />
      ))}
      <div className="cp-radar-top">
        <EChart spec={spec} />
      </div>
      <div className="cp-radar-note">
        <span className="chip warn"
          title={(spec as ChartSpecExt).render_note
            ?? "ECharts 无原生 radar3D：底层为 2D 多维雷达，CSS 三层错位/透视近似"}>
          3D 透视（ECharts 无原生 radar3D）
        </span>
      </div>
    </div>
  );
}

/** mermaid 源码预览（render 通过才显示，语法校验可视化）。base 主题 + 月面色板，随主题重渲染。 */
function MermaidPreview({ code }: { code: string }) {
  const [svg, setSvg] = useState("");
  const [err, setErr] = useState("");
  const { theme } = useShell();
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize(mermaidConfig(theme));
        const { svg } = await mermaid.render(`mmd-${Date.now()}`, code);
        if (alive) { setSvg(svg); setErr(""); }
      } catch (e) {
        if (alive) { setSvg(""); setErr(String(e)); }
      }
    })();
    return () => { alive = false; };
  }, [code, theme]);
  if (err) return <p className="kv cp-note-warn">mermaid 校验失败：{err.slice(0, 120)}</p>;
  return svg ? <div className="cp-mermaid" dangerouslySetInnerHTML={{ __html: svg }} /> : <p className="kv">渲染中…</p>;
}

export default function CopilotPage() {
  const [tab, setTab] = useState<Tab>("write");
  const cp = useCopilot(tab);
  const v6 = useWritingV6();
  const dg = cp.diagram;   // const 别名：闭包（map 回调）内保持非空收窄
  const chartSpec = cp.chart?.spec as ChartSpecExt | undefined;
  const isRadar3d = chartSpec?.variant === "radar3d";
  const island = useIsland();
  // 动作级 busy（features 层无 pending 态）：双击会并发两次请求、慢的覆盖快的
  const [chartBusy, setChartBusy] = useState(false);
  const [trBusy, setTrBusy] = useState(false);
  const [dgBusy, setDgBusy] = useState(false);

  /** 本地 busy 包一层：进行中禁用按钮 + 换「生成中…」文案，结束后 finally 复位。 */
  const runChart = async () => {
    if (chartBusy) return;
    setChartBusy(true);
    try { await cp.runChart(); } finally { setChartBusy(false); }
  };
  const runTranslate = async () => {
    if (trBusy) return;
    setTrBusy(true);
    try { await cp.runTranslate(); } finally { setTrBusy(false); }
  };
  const runDiagram = async () => {
    if (dgBusy) return;
    setDgBusy(true);
    try { await cp.runDiagram(); } finally { setDgBusy(false); }
  };

  const copySrc = (s: string) => {
    void copyText(s).then((ok) => {
      island.emit(ok
        ? { key: "cp-copy", kind: "success", title: "源码已复制到剪贴板" }
        : { key: "cp-copy", kind: "error", title: "复制失败", detail: "剪贴板不可用" });
    });
  };



  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head">
          <div className="page-head-main">
            <h1>Copilot</h1>
            <span className="page-sub">无幻觉写作 · 数据可视化 · 学术翻译</span>
          </div>
        </div>

        <div className="tabs">
          {TABS.map(([t, label]) => (
            <button key={t} type="button" className={`tab${tab === t ? " on" : ""}`}
              aria-pressed={tab === t} onClick={() => setTab(t)}>{label}</button>
          ))}
        </div>

        {tab === "write" && (
          <>
            <div className="card">
              <h2>无幻觉论文框架</h2>
              <p className="cp-lead">
                固定章节 Abstract → Introduction → Related Work → Method → Experiments → Conclusion → References；
                References 只来自选中论文的真实参考文献与库内条目（DOI/arXiv/标题归一去重），
                正文 [R#] 白名单外引用自动剔除；References 由代码从正文实际引用组装（双向一致，0 编造）。
              </p>
              <input className="input cp-in-block" value={cp.idea} onChange={(e) => cp.setIdea(e.target.value)}
                aria-label="研究主题"
                placeholder="研究主题，如：检索增强生成的证据可信度评测" />
              <div className="cp-picks">
                {cp.papers.map((p) => (
                  <label key={p.id} className="check-chip">
                    <input type="checkbox" checked={cp.picked.includes(p.id)}
                      onChange={() => cp.setPicked((prev) => prev.includes(p.id)
                        ? prev.filter((x) => x !== p.id) : [...prev, p.id])} />
                    <span title={p.title || p.id}>{p.title || p.id}</span>
                  </label>
                ))}
              </div>
              <div className="cp-acts">
                <button className="btn" onClick={cp.runWriting} disabled={cp.busy || !cp.picked.length}>
                  {cp.busy ? "生成中…" : "生成论文框架"}
                </button>
                <span className="kv">已选 {cp.picked.length} 篇证据论文</span>
                {cp.writing && (
                  <>
                    <button className="mini-btn" onClick={() => cp.exportWriting("md")}>导出 MD</button>
                    <button className="mini-btn" onClick={() => cp.exportWriting("html")}>导出 HTML</button>
                  </>
                )}
              </div>
              {cp.writeNote && <p className="row-meta cp-status">{cp.writeNote}</p>}
              {cp.writing?.guardrails?.find((g) => g.startsWith("refs_underused:")) && (
                <p className="kv cp-note-warn">
                  引用不足，已如实标注：正文实际引用{" "}
                  {cp.writing.guardrails.find((g) => g.startsWith("refs_underused:"))?.split(":")[1]} 条
                  （&lt; 3，补引重试后仍不足），未强行编造引用——已在 guardrails 记录 refs_underused。
                </p>
              )}
              {cp.writing?.guardrails?.length ? (
                <p className="kv cp-note-warn">
                  guardrails（自动剔除的白名单外引用/超证据标记）：{cp.writing.guardrails.slice(0, 6).join(" · ")}
                </p>
              ) : null}
            </div>

            {cp.writing?.sections.map((s) => (
              <div className="card" key={s.title}>
                <h2>{s.title}
                  {s.deterministic && <span className="chip ok cp-chip-gap">代码组装 · 0 编造</span>}
                  {s.evidence_count != null && s.evidence_count < 3 && (
                    <span className="chip warn cp-chip-gap">证据不足</span>
                  )}
                </h2>
                <p className="cp-section-body">{s.content}</p>
              </div>
            ))}
            {cp.writing && (
              <div className="card">
                <h2>白名单审计：正文引用 {cp.writing.references.used.length} /
                  白名单 {cp.writing.references.whitelist_size} 条（未引用 {cp.writing.references.unused_count} 条备选）
                </h2>
                <div className="cp-chips">
                  {cp.writing.references.used.map((r) => (
                    <span key={r.ref_id} className="chip ok"
                      title={`${r.authors} ${r.year ? `(${r.year})` : "(年份缺失)"} ${r.venue}${r.arxiv_id ? " · arXiv:" + r.arxiv_id : ""}`}>
                      [R{r.ref_id}] {r.title.slice(0, 40)}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </>
        )}

        {tab === "write" && (
          <>
            <div className="card" data-testid="writing-v6">
              <h2>V6 可验证写作（提纲确认 → 分节起草 → 每节覆盖）
                <span className="chip cp-chip-gap" title="提纲只产出不起草；确认后才走 V1 总线校验起草，逐节落库可续跑">
                  分节校验 · 可续跑
                </span>
              </h2>
              <p className="cp-lead">
                先生成提纲与证据池（每节 ≤8 条证据，只规划不起草）；确认后逐节「带 [E#] 生成 → V1 总线校验 → 未支持句定向改写」，
                每节完成即落库（status=partial），中途中断可续跑（已完成节字节不变）。每节显示状态与论断覆盖。
              </p>
              <input className="input cp-in-block" value={v6.idea} onChange={(e) => v6.setIdea(e.target.value)}
                aria-label="研究主题（V6）"
                placeholder="研究主题，如：检索增强生成的证据可信度评测" />
              <div className="cp-picks">
                {cp.papers.map((p) => (
                  <label key={`v6-${p.id}`} className="check-chip">
                    <input type="checkbox" checked={v6.picked.includes(p.id)}
                      onChange={() => v6.setPicked((prev) => prev.includes(p.id)
                        ? prev.filter((x) => x !== p.id) : [...prev, p.id])} />
                    <span title={p.title || p.id}>{p.title || p.id}</span>
                  </label>
                ))}
              </div>
              <div className="cp-acts">
                <button className="btn" onClick={() => void v6.planWriting()} disabled={v6.busy || !v6.picked.length}>
                  {v6.busy && !v6.plan ? "规划中…" : "生成提纲"}
                </button>
                {v6.plan && !v6.draft && (
                  <button className="btn" onClick={() => void v6.confirmAndDraft()} disabled={v6.busy}
                    data-testid="writing-confirm-draft">
                    {v6.busy ? "起草中…" : "确认提纲并起草"}
                  </button>
                )}
                {v6.draft && (
                  <>
                    <button className="mini-btn" onClick={() => void v6.resumeDraft()} disabled={v6.busy}
                      data-testid="writing-resume">
                      {v6.busy ? "续跑中…" : "续跑（只补未完成节）"}
                    </button>
                    <button className="mini-btn" onClick={() => v6.exportMd("md")}>导出 MD</button>
                    <button className="mini-btn" onClick={() => v6.exportMd("html")}>导出 HTML</button>
                  </>
                )}
                <span className="kv">已选 {v6.picked.length} 篇证据论文</span>
              </div>
              {v6.note && <p className="row-meta cp-status">{v6.note}</p>}
              {v6.plan && (
                <div className="cp-plan" data-testid="writing-plan">
                  <p className="kv">
                    提纲：{v6.plan.sections.length} 节
                    {v6.plan.perspectives?.length ? ` · 视角：${v6.plan.perspectives.join(" / ")}` : ""}
                    {v6.plan.guardrails?.length ? ` · 规划守卫：${v6.plan.guardrails.join(" · ")}` : ""}
                  </p>
                  <div className="cp-chips">
                    {v6.plan.sections.map((s) => (
                      <span key={`plan-${s.title}`} className="chip"
                        title={(s.questions ?? []).join("；")}>
                        {s.title} · 证据 {s.evidence_count ?? (s.evidence?.length ?? 0)}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {v6.draft && (
              <>
                {v6.draft.guardrails?.length ? (
                  <p className="kv cp-note-warn">
                    guardrails：{v6.draft.guardrails.slice(0, 8).join(" · ")}
                  </p>
                ) : null}
                {v6.draft.sections.map((s) => {
                  const b = sectionBadge(s);
                  const cov = coverageLine(s);
                  return (
                    <div className="card" key={`v6-${s.title}`} data-testid="writing-section">
                      <h2>{s.title}
                        <span className={`chip${b.tone === "warn" ? " warn" : b.tone === "ok" ? " ok" : ""} cp-chip-gap`}
                          title={b.tip}>{b.label}</span>
                        {cov && <span className="chip cp-chip-gap" title="本节论断覆盖（V1 总线校验）">{cov}</span>}
                        {s.evidence_count != null && s.evidence_count < 3 && (
                          <span className="chip warn cp-chip-gap">证据 {s.evidence_count} 条</span>
                        )}
                      </h2>
                      <p className="cp-section-body">{s.content}</p>
                    </div>
                  );
                })}
                {v6.draft.references?.used?.length ? (
                  <div className="card">
                    <h2>白名单审计：正文引用 {v6.draft.references.used.length} /
                      白名单 {v6.draft.references.whitelist_size} 条（未引用 {v6.draft.references.unused_count} 条备选）
                    </h2>
                    <div className="cp-chips">
                      {v6.draft.references.used.map((r) => (
                        <span key={`v6-r-${r.ref_id}`} className="chip ok"
                          title={`${r.authors} ${r.year ? `(${r.year})` : "(年份缺失)"} ${r.venue}${r.arxiv_id ? " · arXiv:" + r.arxiv_id : ""}`}>
                          [R{r.ref_id}] {r.title.slice(0, 40)}
                        </span>
                      ))}
                    </div>
                  </div>
                ) : null}
              </>
            )}
          </>
        )}

        {tab === "viz" && (
          <>
            <div className="card">
              <h2>CSV 数据可视化</h2>
              <p className="cp-lead">
                雷达图＝多维指标雷达（指标 = 选定 y 列，每个 x 类别一个多边形，半径上限取该指标全量最大值 ×1.1）；
                3D 数据请用「3D 散点」；「雷达（3D 透视）」为 2D radar + CSS 三层透视近似
                （ECharts 无原生 radar3D）。柱状图类别 &gt;60 时按数值 Top60 +「其他（聚合）」降采样，图注统计仍用全量数据。
              </p>
              <div className="cp-viz-row">
                <label className="btn ghost cp-file-btn">
                  <Upload size={16} /> 上传 CSV
                  <input type="file" accept=".csv" className="cp-file"
                    onChange={(e) => cp.uploadCsv(e.target.files?.[0] ?? null)} />
                </label>
                {cp.datasets.length > 0 && (
                  <select className="input" value={cp.dsId} onChange={(e) => cp.setDsId(e.target.value)}>
                    {cp.datasets.map((d) => (
                      <option key={d.id} value={d.id}>{d.name}（{d.row_count} 行）</option>
                    ))}
                  </select>
                )}
                <div className="seg">
                  {CHART_TYPES.map((c) => (
                    <button key={c.t} type="button" className={cp.chartType === c.t ? "on" : ""}
                      aria-pressed={cp.chartType === c.t} onClick={() => cp.setChartType(c.t)}
                      title={c.title}>
                      {c.label}
                    </button>
                  ))}
                </div>
                <button className="btn" onClick={() => void runChart()} disabled={!cp.dsId || chartBusy}>
                  {chartBusy ? "生成中…" : "生成图表 + 图注"}
                </button>
              </div>
              {cp.dsId && (() => {
                const ds = cp.datasets.find((d) => d.id === cp.dsId);
                return ds ? (
                  <div className="cp-cols">
                    <span className="row-meta">X 轴：</span>
                    <select className="input input-sm" value={cp.xCol} onChange={(e) => cp.setXCol(e.target.value)}>
                      {ds.columns.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
                    </select>
                    <span className="row-meta">Y 数值列：</span>
                    {ds.columns.filter((c) => c.dtype === "number").map((c) => (
                      <label key={c.name} className="check-chip">
                        <input type="checkbox" checked={cp.yCols.includes(c.name)}
                          onChange={() => cp.setYCols((prev) => prev.includes(c.name)
                            ? prev.filter((x) => x !== c.name) : [...prev, c.name])} />
                        <span>{c.name}</span>
                      </label>
                    ))}
                  </div>
                ) : null;
              })()}
              {cp.vizNote && <p className="row-meta cp-status">{cp.vizNote}</p>}
            </div>

            {cp.chart && (
              <div className="card">
                <h2>{cp.chart.spec.title}
                  <span className="chip cp-chip-gap">
                    {cp.chart.spec.type}{isRadar3d ? " · 3D 透视" : ""}
                  </span>
                  {chartSpec?.downsampled && (
                    <span className="chip warn cp-chip-gap"
                      title={`类别数 ${chartSpec.downsampled.total_rows} → 展示 ${chartSpec.downsampled.shown_rows}；图注统计仍用全量数据`}>
                      大数据降采样：{chartSpec.downsampled.method}（{chartSpec.downsampled.total_rows} → {chartSpec.downsampled.shown_rows}）
                    </span>
                  )}
                  {isRadar3d && (
                    <span className="chip warn cp-chip-gap">
                      ECharts 无原生 radar3D（CSS 透近似）
                    </span>
                  )}
                </h2>
                {cp.chart.spec.type === "table" ? (
                  <div className="cp-table-wrap">
                    <table className="table">
                      <thead><tr>{(cp.chart.spec.columns ?? []).map((c) => (
                        <th key={c}>{c}</th>
                      ))}</tr></thead>
                      <tbody>{(cp.chart.spec.rows ?? []).slice(0, 30).map((r, i) => (
                        <tr key={i}>{r.map((cell, j) => (
                          <td key={j}>{cell}</td>
                        ))}</tr>
                      ))}</tbody>
                    </table>
                    {cp.chart.spec.row_count && cp.chart.spec.row_count > 30 && (
                      <p className="kv">…共 {cp.chart.spec.row_count} 行（预览前 30 行）</p>
                    )}
                  </div>
                ) : isRadar3d ? (
                  <Radar3DLayers spec={cp.chart.spec} />
                ) : <EChart spec={cp.chart.spec} />}
                {cp.chart.caption && (
                  <p className="cp-caption">
                    <b>Figure Caption：</b>{cp.chart.caption}
                    <span className="chip cp-chip-gap"
                      title="图注数字全部来自数据集确定性统计（极值/趋势/对比），可逐个回溯">数字可回溯数据集</span>
                  </p>
                )}
              </div>
            )}
          </>
        )}

        {tab === "translate" && (
          <div className="card">
            <h2>中 → 英学术翻译</h2>
            <p className="cp-lead">中文摘要/段落 → 符合学术规范的英文：术语一致、不增删论断、公式与 [n] 引用原样保留（占位符校验不过自动回退）。</p>
            <textarea className="input cp-trans-in" value={cp.zhText} onChange={(e) => cp.setZhText(e.target.value)}
              aria-label="中文原文"
              placeholder="粘贴中文摘要或段落……" />
            <div className="cp-acts">
              <button className="btn" onClick={() => void runTranslate()} disabled={trBusy}>
                {trBusy ? "生成中…" : "翻译为学术英文"}
              </button>
              {cp.enOut && (
                <button className="mini-btn" onClick={() => {
                  const a = document.createElement("a");
                  a.href = URL.createObjectURL(new Blob([cp.enOut], { type: "text/markdown" }));
                  a.download = "translation-en.md";
                  a.click();
                }}>导出 MD</button>
              )}
            </div>
            {cp.trNote && <p className="row-meta cp-status">{cp.trNote}</p>}
            {cp.enOut && (
              <div className="cp-trans-out">
                <p className="cp-trans-text">{cp.enOut}</p>
              </div>
            )}
          </div>
        )}

        {tab === "diagram" && (
          <>
            <div className="card">
              <h2>架构拓扑图脚本</h2>
              <p className="cp-lead">
                描述系统/方法 → 结构化 DiagramSpec → 确定性生成 Mermaid / Graphviz DOT / TikZ 源码 +
                matplotlib 渲染 PNG（不执行任意代码；幽灵边自动剔除）。LLM 不可用时自动规则降级
                （按 →/{"->"}/=&gt; 拆链 + 句读/逗号拆步，≤12 节点），仍出四格式脚本并以
                guardrail=diagram_rule_fallback 如实标注。
              </p>
              <textarea className="input cp-dg-in" value={cp.archDesc} onChange={(e) => cp.setArchDesc(e.target.value)}
                aria-label="架构描述"
                placeholder="如：一个 RAG 系统：Query 改写器 → Retriever（从向量库取 top-k）→ Reranker → Generator 生成带引用的回答" />
              <div className="cp-acts">
                <button className="btn" onClick={() => void runDiagram()} disabled={dgBusy}>
                  {dgBusy ? "生成中…" : "生成四种脚本"}
                </button>
              </div>
              {cp.dgNote && <p className="row-meta cp-status">{cp.dgNote}</p>}
              {cp.dgGuardrail === "diagram_rule_fallback" && (
                <p className="kv cp-note-warn">
                  LLM 不可用 → 已按规则降级解析（guardrail=diagram_rule_fallback）：
                  节点/边由箭头链与句读拆分确定性生成，非 LLM 结构化结果。
                </p>
              )}
            </div>

            {dg && (
              <>
                <div className="card">
                  <h2>Mermaid 预览
                    <span className={`chip ${dg.validation?.mermaid?.ok ? "ok" : "warn"} cp-chip-gap`}>
                      {dg.validation?.mermaid?.ok ? "语法通过" : "校验失败"}
                    </span>
                  </h2>
                  <MermaidPreview code={dg.sources.mermaid} />
                </div>
                {(["dot", "tikz"] as const).map((k) => (
                  <div className="card" key={k}>
                    <h2>
                      {k === "dot" ? "Graphviz DOT" : "TikZ (LaTeX)"}
                      <span className={`chip ${dg.validation?.[k]?.ok ? "ok" : "warn"} cp-chip-gap`}>
                        {dg.validation?.[k]?.ok ? "结构校验通过" : "校验失败"}
                      </span>
                      <button type="button" className="mini-btn cp-chip-gap"
                        onClick={() => copySrc(dg.sources[k])}>
                        <Copy size={12} /> 复制源码
                      </button>
                    </h2>
                    <div className="code-block">
                      <pre>{dg.sources[k]}</pre>
                    </div>
                  </div>
                ))}
                <div className="card">
                  <h2>Matplotlib 渲染
                    <span className={`chip ${dg.matplotlib?.ok ? "ok" : "warn"} cp-chip-gap`}>
                      {dg.matplotlib?.ok ? "sandbox 渲染成功" : "渲染失败（可复制 Mermaid/DOT 源码使用）"}
                    </span>
                  </h2>
                  {dg.matplotlib?.ok && dg.matplotlib.image_url && (
                    <img className="cp-fig" src={mediaUrl(dg.matplotlib.image_url)} alt="拓扑图" />
                  )}
                  {dg.matplotlib?.ok && dg.matplotlib.image_url && (
                    <p className="row-meta cp-status">
                      PNG 经 API base 拼接：{mediaUrl(dg.matplotlib.image_url)}
                    </p>
                  )}
                </div>
              </>
            )}
          </>
        )}

        <p className="cp-footnote">
          Copilot 全部产出遵循 Evidence-First：写作引用白名单与证据包、图注数字可回溯、
          翻译占位符校验。LLM 不可用时各功能如实降级（不冒充）。前往
          <Link href="/chat">Chat</Link> 体验 Agent 编排，或
          <Link href="/discover">检索发现</Link> 补充文献。
        </p>
      </div>
    </div>
  );
}
