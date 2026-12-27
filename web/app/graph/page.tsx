"use client";

/**
 * 引用图谱（模块五）：AntV G6 交互图谱 + 批量选择（5–20 篇）。
 * - 节点大小 = PageRank、颜色 = Louvain 社区、边粗细 = 引用含金量（加权）
 * - 基石 / 边缘衍生 角色徽章（图标 + 文字）（规则可解释，答辩可讲）
 * - 整批领域综述（五节结构，SSE 流式，[E#] 锚点 + ClaimTrace 标注，缓存复用）
 * - 外部最新进展核查（S2 证据，open_unverified 诚实态）+ PNG/JSON 导出
 * v4 阶段二：清言式设计系统——页头/工具条/信息条/画布卡/抽屉全部套基元，
 * 样式收敛到 styles/pages/graph.css；业务逻辑与 G6 建图交互不变。
 * R14 功能化：数据/时间机/G6 画布/洞察 SSE 外迁 features/graph/*（逐字），
 * 工具条/信息条/选择器/抽屉迁 components/graph/GraphChrome，洞察卡迁
 * InsightCards；本页承载编排与画布卡（行为逐字保留）。
 * GraphRAG 段 6：「引用图｜实体图」视图切换——默认引用图不变；实体图模式复用同一个 G6 画布
 * hook（第二个实例，容器只在实体图模式下挂载）+ 类型筛选行 + 实体抽屉，数据经 useKgData。
 * V2 论断图谱：视图切换扩成「引用图｜实体图｜论断图」——论断图（第三个画布实例，数据经
 * useClaimsData：清单 + 冲突面 + 选中论断详情）点节点看证据 / 关系 / 冲突；默认引用图不变。
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useShell } from "@/components/ShellContext";
import TimeMachine from "@/components/graph/TimeMachine";
import DynamicsCard from "@/components/graph/DynamicsCard";
import { GraphDrawer, GraphModeSwitch, GraphPicker, GraphToolbar } from "@/components/graph/GraphChrome";
import { KgEntityDrawer, KgToolbar, KgTypeChips } from "@/components/graph/KgChrome";
import { ClaimDrawer, ClaimListPanel, ClaimsPolarityChips, ClaimsToolbar } from "@/components/graph/ClaimsChrome";
import { ChecksCard, IdeasCard, SummaryCard, SurveyCard } from "@/components/graph/InsightCards";
import { useGraphData } from "@/features/graph/useGraphData";
import { KG_BACKBONE_K, KG_CANVAS_LAYOUT } from "@/features/graph/kgProject";
import type { GraphMode } from "@/features/graph/kgProject";
import { CLAIMS_CANVAS_LAYOUT } from "@/features/graph/claimsProject";
import { useKgData } from "@/features/graph/useKgData";
import { useClaimsData } from "@/features/graph/useClaimsData";
import { useLineage, useTimeMachine } from "@/features/graph/useTimeMachine";
import { useGraphCanvas } from "@/features/graph/useGraphCanvas";
import { useGraphInsights } from "@/features/graph/useGraphInsights";
import { hasDynamics } from "@/features/graph/dynamics";
import { useIsland } from "@/lib/island";

const noopSetEdges = () => {};   // 实体图画布没有「引用明细」可填

export default function GraphPage() {
  const { immersive, setImmersive, theme } = useShell();
  const island = useIsland();
  const d = useGraphData();
  const tm = useTimeMachine(d.graph, d.sky);
  const lineage = useLineage(d.graph, d.selected);
  // GraphRAG 段 6 + V2 论断图谱：「引用图｜实体图｜论断图」视图切换（默认引用图；
  // 实体图 / 论断图数据只在各自模式下拉取——引用图视图不发任何 /api/kg、/api/claims 请求）
  const [mode, setMode] = useState<GraphMode>("citation");
  const kg = useKgData(mode === "kg", d.pickedIds);
  const claims = useClaimsData(mode === "claims", d.pickedIds);
  // 引用图画布数据随视图置空：切到实体图时引用图容器已卸载，数据置空才触发 effect 清理销毁
  // G6 实例（否则实例挂在已卸载的旧容器上，切回来画布是空的）。
  const { containerRef, exportPng, highlight } = useGraphCanvas(
    mode === "citation" ? tm.graph2d : null, d.setSelected, d.setSelectedEdges, (s) => d.setErr(s), theme);
  // 第二个画布实例（实体图）：容器只在实体图模式下挂载，与引用图画布同一套 hook / 交互
  //（投影节点的 paper_id 承载实体 id，回调里取回）
  const kgCanvas = useGraphCanvas(kg.graph, (n) => kg.setSelectedId(n?.paper_id ?? null), noopSetEdges,
    (s) => kg.setErr(s), theme, KG_CANVAS_LAYOUT);
  // 第三个画布实例（论断图）：同上，paper_id 承载 claim id；冲突清单行点击 → 高亮冲突两端
  const claimsCanvas = useGraphCanvas(claims.graph, (n) => claims.setSelectedId(n?.paper_id ?? null), noopSetEdges,
    (s) => claims.setErr(s), theme, CLAIMS_CANVAS_LAYOUT);
  // 冲突高亮状态单一事实源在这里：冲突行再点一次 = 取消（与引用图 dynFocus 同一套做法）
  const [claimsFocus, setClaimsFocus] = useState<readonly [string, string] | null>(null);
  const pickConflict = (pair: readonly [string, string]) => {
    if (claimsFocus && [...claimsFocus].sort().join("|") === [...pair].sort().join("|")) {
      setClaimsFocus(null);
      claimsCanvas.highlight(null);
      return;
    }
    setClaimsFocus(pair);
    claimsCanvas.highlight(pair);
  };
  // 图谱动态化：动态分析卡挂在画布卡之下（首屏不变）；点演化线 / 主线 → 画布高亮。
  // 高亮状态单一事实源在这里：卡片的高亮项与画布右上角的「取消高亮」共用。
  const [dynOpen, setDynOpen] = useState(true);
  const [dynFocus, setDynFocus] = useState<{ key: string; ids: string[] } | null>(null);
  const dyn = d.graph?.dynamics;
  // 标题取完整论文列表（爆发词的相关论文可能是孤立节点，不在图谱节点里）
  const dynTitles = useMemo(
    () => new Map(d.papers.map((p) => [p.id, p.title])), [d.papers]);
  const pickDyn = (key: string, ids: readonly string[]) => {
    if (dynFocus?.key === key) { setDynFocus(null); highlight(null); return; }
    setDynFocus({ key, ids: [...ids] });
    highlight(ids);
    // 画布在卡片上方：点完滚回画布才能看到高亮（取消按钮同时出现在画布右上角）
    document.querySelector(".graph-canvas-card")?.scrollIntoView({ block: "start", behavior: "smooth" });
  };
  const clearDyn = () => { setDynFocus(null); highlight(null); };
  // 切换视图时收起两侧的抽屉与高亮（状态不跨视图残留）
  const switchMode = (m: GraphMode) => {
    if (m === mode) return;
    setMode(m);
    d.setSelected(null); d.setSelectedEdges([]);
    kg.setSelectedId(null);
    claims.setSelectedId(null);
    setClaimsFocus(null);
    claimsCanvas.highlight(null);
    clearDyn();
  };
  const jumpToDynamics = () => {
    setDynOpen(true);
    document.getElementById("dynamics")?.scrollIntoView({ block: "start", behavior: "smooth" });
  };
  const ins = useGraphInsights({
    hasGraph: !!d.graph, graphNodes: d.graph?.nodes.map((n) => n.paper_id) ?? [],
    activeIds: d.activeIds, commId: d.commId,
  });

  // 评审导览的「分析研究缝隙」落到 /graph#ideas：锚点卡片要分析完才存在，落地时什么都看不到。
  // 图谱就绪后自动开跑一次（只跑一次），结果出来再滚到卡片。
  const ideasAutoRef = useRef({ noticed: false, ran: false, scrolled: false });
  const wantIdeas = typeof window !== "undefined" && window.location.hash === "#ideas";
  // 落地即点亮动态岛：/api/graph 冷态可达 10s+，此前落地后到图谱就绪前是一段无反馈静默，
  // 会被误读为「研究缝隙打不开」；先说明会自动开跑，随后同 key 原位 morph 成分析进度。
  useEffect(() => {
    if (!wantIdeas || ideasAutoRef.current.noticed) return;
    ideasAutoRef.current.noticed = true;
    island.emit({ key: "ideas", kind: "progress", title: "研究缝隙",
      detail: "图谱数据就绪后自动开始分析…", indeterminate: true });
  }, [wantIdeas, island]);
  useEffect(() => {
    if (!wantIdeas || !d.graph || ideasAutoRef.current.ran || ins.ideasBusy || ins.ideas) return;
    ideasAutoRef.current.ran = true;
    ins.runIdeas();
  }, [wantIdeas, d.graph, ins]);
  // 图谱拉取失败 → 自动分析跑不了，把落地提示换成错误终态，避免进度态悬挂
  useEffect(() => {
    if (!wantIdeas || !d.err) return;
    island.emit({ key: "ideas", kind: "error", title: "研究缝隙无法自动开始",
      detail: `图谱数据加载失败：${d.err}` });
  }, [wantIdeas, d.err, island]);
  useEffect(() => {
    if (!wantIdeas || !ins.ideas || ideasAutoRef.current.scrolled) return;
    ideasAutoRef.current.scrolled = true;
    document.getElementById("ideas")?.scrollIntoView({ block: "start" });
  }, [wantIdeas, ins.ideas]);

  return (
    <div className="page">
      <div className="page-inner">
        <header className="page-head">
          <div className="page-head-main">
            <h1>引用图谱</h1>
            <span className="page-sub">{mode === "kg"
              ? "实体图 · 共现与类型化关系 · 实体社区"
              : mode === "claims" ? "论断图 · 证据 · 关系 · 冲突"
              : "PageRank · Louvain 社区 · 引用含金量"}</span>
          </div>
        </header>
        {mode === "kg" && (
          <>
            {kg.err && <div className="card"><p className="kv">{kg.err}</p></div>}
            <KgToolbar
              immersive={immersive} setImmersive={setImmersive}
              infoOpen={d.infoOpen} setInfoOpen={d.setInfoOpen}
              showPicker={d.showPicker} setShowPicker={d.setShowPicker}
              pickedIds={d.pickedIds} payload={kg.payload}
              mode={mode} onMode={switchMode}
              onExportPng={() => { void kgCanvas.exportPng(() => island.emit({ key: "gp", kind: "error", title: "PNG 导出失败", detail: "G6 版本差异——可用 JSON 导出" }), "entity-graph.png"); }}
              onExportJson={() => {
                if (!kg.payload) return;
                const a = document.createElement("a");
                a.href = URL.createObjectURL(
                  new Blob([JSON.stringify(kg.payload, null, 2)], { type: "application/json" }));
                a.download = "entity-graph.json";
                a.click();
                URL.revokeObjectURL(a.href);
              }}
            />
            {d.showPicker && (
              <GraphPicker papers={d.papers} pickedIds={d.pickedIds}
                togglePick={d.togglePick}
                onPickAll={() => d.setPickedIds(d.papers.map((p) => p.id))}
                onClear={() => d.setPickedIds([])} />
            )}
            <div className={`card graph-canvas-card card-in${immersive ? " gp-immersive" : ""}${kg.selectedId ? " gp-lift" : ""}`}>
              {/* 类型筛选行占引用图模式时间机的位置；筛选是纯前端投影，不重发请求 */}
              {kg.payload && <KgTypeChips payload={kg.payload} shown={kg.shown} onToggle={kg.toggleType} />}
              <div className="gp-canvas-wrap">
                <div ref={kgCanvas.containerRef} className="gp-canvas" data-testid="graph-kg-2d"
                  role="img" aria-label="实体图画布（节点大小=关联度 · 颜色=实体社区 · 边粗=共现次数）"
                  data-visible-nodes={kg.graph?.nodes.length ?? 0}
                  data-visible-edges={kg.graph?.edge_count ?? 0} />
                {kg.loading && <div className="gp-canvas-hint">实体图加载中…</div>}
                {!kg.loading && !kg.err && !kg.graph?.nodes.length && (
                  <div className="gp-canvas-hint" data-testid="kg-empty">
                    没有可显示的相连实体——重新勾选类型，或导入论文后等待后台构建。
                  </div>
                )}
                <div className="graph-legend">
                  <span className="gp-leg"><i className="dot" aria-hidden="true" />大小=关联度</span>
                  <span className="gp-leg"><i className="dot accent" aria-hidden="true" />颜色=实体社区</span>
                  <span className="gp-leg"><i className="gp-leg-line" aria-hidden="true" />边粗=共现次数</span>
                  <span className="gp-leg" title="全量共现边有数千条，画布只画每个实体最强的几条 + 全部类型化关系；全量在接口与 JSON 导出里">
                    边=共现骨干（每实体最强 {KG_BACKBONE_K} 条的并集）+ 类型化关系
                  </span>
                </div>
                <div className="gp-canvas-note">点击实体节点 → 实体抽屉</div>
              </div>
            </div>
            {kg.node && (
              <KgEntityDrawer node={kg.node} detail={kg.detail} detailErr={kg.detailErr}
                communities={kg.payload?.communities ?? []}
                onClose={() => kg.setSelectedId(null)} onPick={kg.setSelectedId} />
            )}
          </>
        )}
        {mode === "claims" && (
          <>
            {claims.err && <div className="card"><p className="kv">{claims.err}</p></div>}
            <ClaimsToolbar
              immersive={immersive} setImmersive={setImmersive}
              infoOpen={d.infoOpen} setInfoOpen={d.setInfoOpen}
              showPicker={d.showPicker} setShowPicker={d.setShowPicker}
              pickedIds={d.pickedIds} list={claims.list}
              conflicts={claims.conflicts} detail={claims.detail}
              mode={mode} onMode={switchMode}
              onExportPng={() => { void claimsCanvas.exportPng(() => island.emit({ key: "gp", kind: "error", title: "PNG 导出失败", detail: "G6 版本差异——可用 JSON 导出" }), "claim-graph.png"); }}
              onExportJson={() => {
                if (!claims.list) return;
                const a = document.createElement("a");
                a.href = URL.createObjectURL(
                  new Blob([JSON.stringify({ claims: claims.list, conflicts: claims.conflicts }, null, 2)],
                    { type: "application/json" }));
                a.download = "claim-graph.json";
                a.click();
                URL.revokeObjectURL(a.href);
              }}
            />
            {d.showPicker && (
              <GraphPicker papers={d.papers} pickedIds={d.pickedIds}
                togglePick={d.togglePick}
                onPickAll={() => d.setPickedIds(d.papers.map((p) => p.id))}
                onClear={() => d.setPickedIds([])} />
            )}
            <div className={`card graph-canvas-card card-in${immersive ? " gp-immersive" : ""}${claims.selectedId ? " gp-lift" : ""}`}>
              {/* 极性筛选行占引用图模式时间机的位置；筛选是纯前端投影，不重发请求 */}
              {claims.list && (
                <ClaimsPolarityChips list={claims.list} shown={claims.shown} onToggle={claims.togglePolarity} />
              )}
              <div className="gp-canvas-wrap">
                <div ref={claimsCanvas.containerRef} className="gp-canvas" data-testid="graph-claims-2d"
                  role="img" aria-label="论断图画布（节点=论断 · 颜色=极性 · 红边=冲突 · 边粗=置信度）"
                  data-visible-nodes={claims.graph?.nodes.length ?? 0}
                  data-visible-edges={claims.graph?.edge_count ?? 0} />
                {claims.loading && <div className="gp-canvas-hint">论断图加载中…</div>}
                {!claims.loading && !claims.err && !claims.graph?.nodes.length && (
                  <div className="gp-canvas-hint" data-testid="claims-empty">
                    没有可显示的论断关系——论断入库后后台构建关系边，或调整极性筛选再看。
                  </div>
                )}
                <div className="graph-legend">
                  <span className="gp-leg"><i className="dot" aria-hidden="true" />大小=关系度</span>
                  <span className="gp-leg"><i className="dot accent" aria-hidden="true" />颜色=极性（肯定/否定/限定）</span>
                  <span className="gp-leg"><i className="gp-leg-line" aria-hidden="true" />边粗=置信度</span>
                  <span className="gp-leg" title="矛盾（contradicts）= 冲突面口径的边，走警示色；其余关系按置信度铺开">
                    红边=冲突（矛盾）
                  </span>
                </div>
                <div className="gp-canvas-note">点击论断节点 → 论断抽屉</div>
              </div>
            </div>
            {claims.list && (
              <ClaimListPanel list={claims.list} conflicts={claims.conflicts} selectedId={claims.selectedId}
                onPick={claims.setSelectedId} onHighlightConflict={pickConflict} />
            )}
            {claims.node && (
              <ClaimDrawer node={claims.node} list={claims.list ?? []} detail={claims.detail}
                detailErr={claims.detailErr} conflicts={claims.conflicts}
                onClose={() => claims.setSelectedId(null)} onPick={claims.setSelectedId} />
            )}
          </>
        )}
        {/* 引用图未就绪 / 构建失败（如库内不足 2 篇）时也保留视图切换——实体图不受引用图门槛限制 */}
        {mode === "citation" && !d.graph && d.err && (
          <div className="toolbar gp-toolbar">
            <GraphModeSwitch mode={mode} onChange={switchMode} />
          </div>
        )}
        {mode === "citation" && d.err && <div className="card"><p className="kv">{d.err}</p></div>}
        {mode === "citation" && d.graph && (
          <>
            <GraphToolbar
              immersive={immersive} setImmersive={setImmersive}
              infoOpen={d.infoOpen} setInfoOpen={d.setInfoOpen}
              showPicker={d.showPicker} setShowPicker={d.setShowPicker}
              pickedIds={d.pickedIds}
              commId={d.commId} setCommId={d.setCommId}
              graph={d.graph} sky={d.sky} activeIds={d.activeIds}
              mode={mode} onMode={switchMode}
              onSurvey={ins.runSurvey} surveying={ins.surveying}
              onSummary={ins.runSummary} summarizing={ins.summarizing}
              onIdeas={ins.runIdeas}
              checks={ins.checks} onChecks={ins.runChecks}
              onDynamics={jumpToDynamics}
              onExportPng={() => { void exportPng(() => island.emit({ key: "gp", kind: "error", title: "PNG 导出失败", detail: "G6 版本差异——可用 JSON 导出" })); }}
              onExportJson={() => {
                if (!d.graph) return;
                const a = document.createElement("a");
                a.href = URL.createObjectURL(
                  new Blob([JSON.stringify(d.graph, null, 2)], { type: "application/json" }));
                a.download = "citation-graph.json";
                a.click();
                URL.revokeObjectURL(a.href);
              }}
            />
            {d.showPicker && (
              <GraphPicker papers={d.papers} pickedIds={d.pickedIds}
                togglePick={d.togglePick}
                onPickAll={() => d.setPickedIds(d.papers.map((p) => p.id))}
                onClear={() => d.setPickedIds([])} />
            )}

            <SurveyCard sections={ins.surveySections} note={ins.surveyNote}
              cached={ins.surveyCached} activeCount={d.activeIds.length}
              onExport={ins.exportSurveyMd}
              onCollapse={() => { ins.setSurveySections([]); ins.setSurveyNote(""); }} />

            {ins.checks && <ChecksCard checks={ins.checks} msg={ins.checkMsg} />}

            <div className={`card graph-canvas-card card-in${immersive ? " gp-immersive" : ""}${d.selected ? " gp-lift" : ""}`}
              style={{
                ["--i" as string]: 1,
                // v2.3.1 抽屉交互修复：抽屉开启时画布浮于 drawer-mask 之上——抽屉开着时
                // 节点仍可点（点其他节点直接切换详情），空白画布由 canvas:click 负责关闭；
                // 遮罩只罩画布以外的页面区域（层级见 graph.css 的 .gp-lift，随 --z-drawer 令牌）。
              }}>
              {/* data-visible-nodes/edges：实际渲染的节点/边数（e2e 据此断言过滤与统计同口径） */}
              <TimeMachine minYear={tm.tmBounds[0]} maxYear={tm.tmBounds[1]}
                range={tm.tmRange} onRange={tm.setTmRange} stats={tm.tmStats} />
              <div className="gp-canvas-wrap">
                <div ref={containerRef} className="gp-canvas" data-testid="graph-2d"
                  role="img" aria-label="引用图谱画布（节点大小=PageRank · 颜色=社区 · 边粗=引用含金量）"
                  data-visible-nodes={tm.graph2d?.nodes.length ?? 0}
                  data-visible-edges={tm.graph2d?.edges.length ?? 0} />
                <div className="graph-legend">
                  <span className="gp-leg"><i className="dot" aria-hidden="true" />大小=PageRank</span>
                  <span className="gp-leg"><i className="dot accent" aria-hidden="true" />颜色=社区</span>
                  <span className="gp-leg">基=基石论文</span>
                  <span className="gp-leg"><i className="gp-leg-line" aria-hidden="true" />边粗=含金量</span>
                  <span className="gp-leg">背景星=共同引用的外部文献</span>
                </div>
                <div className="gp-canvas-note">（红边=基石 / 绿边=边缘衍生）· 点击节点 → 详情抽屉</div>
                {dynFocus && (
                  <button className="mini-btn gp-focus-clear" data-testid="graph-focus-clear"
                    title="取消动态分析卡的主线 / 演化线高亮" onClick={clearDyn}>取消高亮</button>
                )}
              </div>
            </div>

            {/* 动态分析（图谱动态化）：社区演化 / 研究谱系 / 主题爆发——画布之下，默认视图首屏不变 */}
            {dyn && hasDynamics(dyn) && (
              <DynamicsCard dynamics={dyn} titles={dynTitles} open={dynOpen}
                activeKey={dynFocus?.key ?? null} onPick={pickDyn} onClear={clearDyn}
                onToggle={() => setDynOpen((v) => !v)} />
            )}

            {/* 节点详情抽屉：点击节点右侧滑入，点遮罩/空白画布关闭（v3：CSS 过渡替代 framer-motion） */}
            {d.selected && (
              <GraphDrawer selected={d.selected} setSelected={d.setSelected}
                selectedEdges={d.selectedEdges} lineage={lineage} />
            )}

            {ins.summary && (
              <SummaryCard commId={d.commId} summary={ins.summary} anchors={ins.anchors}
                guardrails={ins.guardrails} claims={ins.claims} />
            )}

            {ins.ideas && <IdeasCard ideas={ins.ideas} msg={ins.ideasMsg} />}
          </>
        )}
        {mode === "citation" && !d.graph && !d.err && <div className="card"><p className="kv">加载图谱中…</p></div>}
      </div>
    </div>
  );
}
