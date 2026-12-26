"use client";

/** 图谱工具条 + 信息条 + 批量选择器 + 节点抽屉（R14 自 app/graph/page.tsx 逐字迁出）。 */
import Link from "next/link";
import { Fragment, useEffect, useRef } from "react";
import { Activity, GitBranch, Info, Maximize, Pin, X } from "@/components/icons";
import type { EvoTrend, FullGraph, GraphNode, GraphSky, LineagePath, Paper } from "@/lib/api";
import { ROLE_BADGE } from "@/features/graph/graph-constants";
import type { GraphMode } from "@/features/graph/kgProject";
import { hasDynamics, trendText } from "@/features/graph/dynamics";
import { nodeLabel } from "@/features/graph/labels";

/** 「引用图｜实体图｜论断图」视图切换（GraphRAG 段 6 起步，论断图为 V2 增补）：
 *  三种视图的工具条共用的唯一新增控件；默认引用图。 */
export function GraphModeSwitch({ mode, onChange }: { mode: GraphMode; onChange: (m: GraphMode) => void }) {
  return (
    <div className="gp-mode-switch" role="group" aria-label="图谱视图切换" data-testid="graph-mode-switch">
      <button className={`mini-btn${mode === "citation" ? " on" : ""}`} data-testid="graph-mode-citation"
        aria-pressed={mode === "citation"} onClick={() => onChange("citation")}
        title="论文为节点、引用为边（PageRank · Louvain 社区 · 引用含金量）">引用图</button>
      <button className={`mini-btn${mode === "kg" ? " on" : ""}`} data-testid="graph-mode-kg"
        aria-pressed={mode === "kg"} onClick={() => onChange("kg")}
        title="实体图：方法 / 模型 / 数据集 / 任务 / 指标为节点，共现与类型化关系为边">实体图</button>
      <button className={`mini-btn${mode === "claims" ? " on" : ""}`} data-testid="graph-mode-claims"
        aria-pressed={mode === "claims"} onClick={() => onChange("claims")}
        title="论断图：论断为节点，支持 / 矛盾 / 扩展 / 复现关系为边；点节点看证据、关系与冲突">论断</button>
    </div>
  );
}

/** 工具条公共段（两种视图同款同序：图谱信息 / 选择论文 / 沉浸全屏 / 导出 PNG·JSON / 视图切换）；
 *  children = 视图专属控件（引用图：社区下拉 + 生成类动作；实体图：无）。 */
export function GraphToolbarBase({ immersive, setImmersive, infoOpen, setInfoOpen,
  showPicker, setShowPicker, pickedIds, mode, onMode, onExportPng, onExportJson,
  infoTestid, immersiveTestid, infoPopId, children }: {
  immersive: boolean; setImmersive: (v: boolean) => void;
  infoOpen: boolean; setInfoOpen: React.Dispatch<React.SetStateAction<boolean>>;
  showPicker: boolean; setShowPicker: React.Dispatch<React.SetStateAction<boolean>>;
  pickedIds: string[];
  mode: GraphMode; onMode: (m: GraphMode) => void;
  onExportPng: () => void; onExportJson: () => void;
  infoTestid: string; immersiveTestid: string; infoPopId: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="toolbar gp-toolbar">
      <button className={`mini-btn${infoOpen ? " on" : ""}`} data-testid={infoTestid}
        aria-expanded={infoOpen} aria-controls={infoPopId}
        onClick={() => setInfoOpen((v) => !v)}>
        <Info size={14} /> 图谱信息
      </button>
      <button className={`mini-btn${showPicker ? " on" : ""}`}
        aria-expanded={showPicker}
        onClick={() => setShowPicker((v) => !v)}>
        选择论文（{pickedIds.length || "全部"}）
      </button>
      <button className="mini-btn" data-testid={immersiveTestid}
        title="大屏畅想：隐藏侧边栏，画布占满视口（Esc 退出）"
        onClick={() => setImmersive(!immersive)}>
        <Maximize size={14} /> {immersive ? "退出沉浸" : "沉浸全屏"}
      </button>
      <button className="mini-btn" onClick={onExportPng}>导出 PNG</button>
      <button className="mini-btn" onClick={onExportJson}>导出 JSON</button>
      <GraphModeSwitch mode={mode} onChange={onMode} />
      {children}
    </div>
  );
}

export function GraphToolbar({ immersive, setImmersive, infoOpen, setInfoOpen,
  showPicker, setShowPicker, pickedIds, commId, setCommId, graph, sky,
  activeIds, onSurvey, surveying, onSummary, summarizing, onIdeas,
  checks, onChecks, onDynamics, onExportPng, onExportJson, mode, onMode }: {
  immersive: boolean; setImmersive: (v: boolean) => void;
  infoOpen: boolean; setInfoOpen: React.Dispatch<React.SetStateAction<boolean>>;
  showPicker: boolean; setShowPicker: React.Dispatch<React.SetStateAction<boolean>>;
  pickedIds: string[];
  commId: number; setCommId: (id: number) => void;
  graph: FullGraph; sky: GraphSky | null | undefined;
  activeIds: string[];
  onSurvey: () => void; surveying: boolean;
  onSummary: () => void; summarizing: boolean;
  onIdeas: () => void;
  checks: unknown[] | null; onChecks: () => void;
  onDynamics: () => void;
  onExportPng: () => void; onExportJson: () => void;
  mode: GraphMode; onMode: (m: GraphMode) => void;
}) {
  return (
    <>
      <GraphToolbarBase
        immersive={immersive} setImmersive={setImmersive}
        infoOpen={infoOpen} setInfoOpen={setInfoOpen}
        showPicker={showPicker} setShowPicker={setShowPicker}
        pickedIds={pickedIds} mode={mode} onMode={onMode}
        onExportPng={onExportPng} onExportJson={onExportJson}
        infoTestid="graph-info" immersiveTestid="graph-immersive" infoPopId="graph-info-pop">
        <select className="input input-sm gp-comm-select" value={commId}
          onChange={(e) => setCommId(Number(e.target.value))}>
          {graph.communities.map((c) => (
            <option key={c.id} value={c.id}>社区 {c.id}（{c.size} 篇）</option>
          ))}
        </select>
        <span className="gp-toolbar-actions">
          <button className="btn" onClick={onSurvey} disabled={surveying || activeIds.length < 2}>
            {surveying ? "领域综述生成中…" : "生成领域综述"}
          </button>
          <button className="mini-btn" onClick={onSummary} disabled={summarizing}>
            {summarizing ? "社区综述…" : "社区综述"}
          </button>
          <button className="mini-btn" onClick={onIdeas}>研究缝隙分析</button>
          <button className="mini-btn" onClick={onChecks}>
            {checks ? "收起外部核查" : "外部最新进展核查"}
          </button>
          {hasDynamics(graph.dynamics) && (
            <button className="mini-btn" data-testid="graph-dynamics-jump" onClick={onDynamics}
              title="图谱动态分析：社区演化 / 研究谱系 / 主题爆发（画布下方）">
              <Activity size={13} /> 动态分析
            </button>
          )}
        </span>
      </GraphToolbarBase>
      {infoOpen && (
        <div className="graph-info-pop" data-testid="graph-info-pop" id="graph-info-pop">
          <span className="chip num">{graph.nodes.length} 节点 · {graph.edge_count} 边</span>
          <span className="chip num">外部引用 {graph.external_count} 条</span>
          {sky && (
            <span className="chip num" title="被 ≥2 篇库内文献共同引用的外部参考文献（/api/graph/sky 聚合，如实数据）">
              背景星 {sky.refs.length} 颗
            </span>
          )}
          <span className="chip num">backend {graph.backend}</span>
          {graph.modularity != null && (
            <span className="chip num">模块度 Q={graph.modularity}</span>
          )}
          {graph.insights?.cornerstone?.length > 0 && (
            <span className="chip"><Pin size={12} />基石 ×{graph.insights.cornerstone.length}</span>
          )}
          {graph.insights?.peripheral?.length > 0 && (
            <span className="chip"><GitBranch size={12} />边缘衍生 ×{graph.insights.peripheral.length}</span>
          )}
          {hasDynamics(graph.dynamics) && (
            <span className="chip" title="图谱动态分析（计算结果）：演化线 / 研究主线 / 爆发主题条数，详见画布下方「动态分析」">
              <Activity size={12} />
              {`演化线 ${graph.dynamics.evolution?.threads.length ?? 0} · `
                + `主线 ${graph.dynamics.lineage?.paths.length ?? 0} · `
                + `爆发 ${graph.dynamics.bursts?.items.length ?? 0}`}
            </span>
          )}          {(() => {
            // 含金量统计兼容：新后端写入 insights；旧响应/缓存挂在响应顶层
            // （web/lib/api 的 FullGraph 尚未声明顶层字段，用局部断言兼容，不改共享类型）
            const legacy = graph as FullGraph & {
              class_stat?: Record<string, number>;
              mention_count?: number;
            };
            const stat = graph.insights?.class_stat ?? legacy.class_stat;
            if (!stat) return null;
            const mentions = graph.insights?.mention_count ?? legacy.mention_count;
            return (
              <span className="chip" title={`实质/背景/凑数 · 共 ${mentions ?? 0} 处引用标记`}>
                含金量：实质 {stat.substantive ?? 0} ·
                背景 {stat.background ?? 0} ·
                凑数 {stat.perfunctory ?? 0}
              </span>
            );
          })()}
        </div>
      )}
    </>
  );
}

/** 批量选择器（默认全库；2–50 护栏与后端一致）。 */
export function GraphPicker({ papers, pickedIds, togglePick, onPickAll, onClear }: {
  papers: Paper[]; pickedIds: string[];
  togglePick: (id: string) => void;
  onPickAll: () => void; onClear: () => void;
}) {
  return (
    <div className="gp-picker">
      <div className="gp-picker-head">
        <button className="mini-btn" onClick={onPickAll}>全选</button>
        <button className="mini-btn" onClick={onClear}>清空（=全部）</button>
        <span className="stat-meta">
          已选 {pickedIds.length || papers.length} / {papers.length} 篇（赛题建议批量 5–20 篇；≥2 篇可建图）
        </span>
      </div>
      <div className="gp-picker-list">
        {papers.map((p) => (
          <label key={p.id} className="check-chip">
            <input type="checkbox"
              checked={pickedIds.length ? pickedIds.includes(p.id) : true}
              onChange={() => togglePick(p.id)} />
            <span title={p.title || p.id}>{(p.title || p.id).slice(0, 26)}</span>
          </label>
        ))}
      </div>
    </div>
  );
}

/** 节点详情抽屉：点击节点右侧滑入，点遮罩/空白画布/Esc 关闭（v3：CSS 过渡替代 framer-motion）。 */
export function GraphDrawer({ selected, setSelected, selectedEdges, lineage }: {
  selected: GraphNode;
  setSelected: (n: GraphNode | null) => void;
  selectedEdges: FullGraph["edges"];
  lineage: { earlier: { id: string; year: number | null; title: string }[];
             later: { id: string; year: number | null; title: string }[];
             pathsThrough: LineagePath[]; trend: EvoTrend | null } | null;
}) {
  const drawerRef = useRef<HTMLElement>(null);

  // Esc 先关抽屉（document 捕获段截停）：否则 ShellContext 的全局 Esc 会直接退出沉浸模式，
  // 用户想关的是抽屉。开时聚焦抽屉、关时还原焦点（最小 dialog 语义）。
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    drawerRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      e.preventDefault();
      setSelected(null);
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      prev?.focus?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <>
      <div className="drawer-mask" onClick={() => setSelected(null)} />
      <aside className="drawer open gp-drawer" data-testid="graph-drawer"
        role="dialog" aria-modal="true" aria-label={`节点详情：${selected.title}`}
        ref={drawerRef} tabIndex={-1}>
        <div className="gp-drawer-head">
          <b className="gp-drawer-title" title={selected.title}>{selected.title}</b>
          <button className="mini-btn" onClick={() => setSelected(null)}>
            <X size={14} /> 关闭
          </button>
        </div>
        <div className="gp-drawer-body">
          <div className="gp-drawer-chips">
            {selected.role && (
              <span className={`badge ${selected.role === "cornerstone" ? "ok" : "gray"}`}
                title={selected.role_reason ?? undefined}>
                {selected.role === "cornerstone" ? <Pin size={12} /> : <GitBranch size={12} />}
                {ROLE_BADGE[selected.role] ?? selected.role}
              </span>
            )}
            {selected.year && <span className="chip num">{selected.year} 年</span>}
            <span className="chip">社区 {selected.community}</span>
            {lineage?.trend?.trend && (
              <span className={`chip ${lineage.trend.trend === "rising" ? "ok" : lineage.trend.trend === "declining" ? "warn" : ""}`}
                    title={`库内相对名次的变化（0 = 最高）：${lineage.trend.first_year} 年 ${lineage.trend.first_rank} → 现在 ${lineage.trend.last_rank}`}>
                {trendText(lineage.trend)}
              </span>
            )}
            <Link className="chip accent" href={`/reader/${selected.paper_id}`}>打开阅读器 →</Link>
            <Link className="chip" href={`/chat?paper=${selected.paper_id}`}>去问答 →</Link>
          </div>
          <div className="kv num gp-drawer-metrics">
            PageRank <b>{selected.pagerank}</b> · 被引 <b>{selected.in_degree}</b> ·
            引出 <b>{selected.out_degree}</b> · 介数 <b>{selected.betweenness}</b>
            {selected.time_rank != null && <> · 时间序位 <b>{selected.time_rank}</b></>}
          </div>
          {selected.role_reason && (
            <p className="kv gp-role-reason">
              {selected.role_reason}
            </p>
          )}
          {/* 时序生态（第 4 步）：谱系——沿引用边的先后链（更早的=它引用的 /
              更晚的=引用它的），带年份；库内边稀疏时只列直接邻居 */}
          {lineage && (lineage.earlier.length > 0 || lineage.later.length > 0) && (
            <div className="gp-lineage" data-testid="graph-lineage">
              <h2>谱系</h2>
              {lineage.earlier.length > 0 && (
                <p className="kv gp-lineage-row">
                  <b>更早的（它引用的）：</b>
                  {lineage.earlier.map((x) => (
                    <span key={x.id} className="chip">
                      {nodeLabel(x.title)} {x.year}
                    </span>
                  ))}
                </p>
              )}
              {lineage.later.length > 0 && (
                <p className="kv gp-lineage-row">
                  <b>更晚的（引用它的）：</b>
                  {lineage.later.map((x) => (
                    <span key={x.id} className="chip">
                      {nodeLabel(x.title)} {x.year}
                    </span>
                  ))}
                </p>
              )}
            </div>
          )}
          {/* 图谱动态化：经过该论文的研究主线（主路径分析；知识流：被引 → 引用） */}
          {lineage && lineage.pathsThrough.length > 0 && (
            <div className="gp-lineage" data-testid="graph-mainline">
              <h2>主线谱系</h2>
              {lineage.pathsThrough.slice(0, 2).map((p) => (
                <p key={p.id} className="kv gp-lineage-row gp-path">
                  <b>{p.id}：</b>
                  {p.papers.map((pid, i) => (
                    <Fragment key={pid}>
                      {i > 0 && <span className="gp-path-arrow" aria-hidden="true">→</span>}
                      <span className={`chip${pid === selected.paper_id ? " accent" : ""}`}>
                        {nodeLabel(p.labels[i] ?? pid)} {p.years[i] ?? ""}
                      </span>
                    </Fragment>
                  ))}
                </p>
              ))}
            </div>
          )}
          <h2>引用明细（实质性引用句）</h2>
          {selectedEdges.flatMap((e) => e.examples ?? []).length === 0 && (
            <p className="kv">无实质性引用句记录（边或为背景/凑数引用）。</p>
          )}
          {selectedEdges.flatMap((e) => e.examples ?? []).slice(0, 4).map((x, i) => (
            <p key={i} className="gp-quote">
              「{x.sentence.slice(0, 80)}」<span className="chip ok">实质</span>
            </p>
          ))}
        </div>
      </aside>
    </>
  );
}

