"use client";

/**
 * 引用图谱（模块五）：AntV G6 交互图谱 + 批量选择（5–20 篇）。
 * - 节点大小 = PageRank、颜色 = Louvain 社区、边粗细 = 引用含金量（加权）
 * - 基石 / 边缘衍生 角色徽章（图标 + 文字）（规则可解释，答辩可讲）
 * - 整批领域综述（五节结构，SSE 流式，[E#] 锚点 + ClaimTrace 校验，缓存复用）
 * - 外部最新进展核查（S2 证据，open_unverified 诚实态）+ PNG/JSON 导出
 * v4 阶段二：清言式设计系统——页头/工具条/信息条/画布卡/抽屉全部套基元，
 * 样式收敛到 styles/pages/graph.css；业务逻辑与 G6 建图交互不变。
 * R14 功能化：数据/时间机/G6 画布/洞察 SSE 外迁 features/graph/*（逐字），
 * 工具条/信息条/选择器/抽屉迁 components/graph/GraphChrome，洞察卡迁
 * InsightCards；本页承载编排与画布卡（行为逐字保留）。
 */
import { useEffect, useRef } from "react";
import { useShell } from "@/components/ShellContext";
import TimeMachine from "@/components/graph/TimeMachine";
import { GraphDrawer, GraphPicker, GraphToolbar } from "@/components/graph/GraphChrome";
import { ChecksCard, IdeasCard, SummaryCard, SurveyCard } from "@/components/graph/InsightCards";
import { useGraphData } from "@/features/graph/useGraphData";
import { useLineage, useTimeMachine } from "@/features/graph/useTimeMachine";
import { useGraphCanvas } from "@/features/graph/useGraphCanvas";
import { useGraphInsights } from "@/features/graph/useGraphInsights";
import { useIsland } from "@/lib/island";

export default function GraphPage() {
  const { immersive, setImmersive, theme } = useShell();
  const island = useIsland();
  const d = useGraphData();
  const tm = useTimeMachine(d.graph, d.sky, d.selected);
  const lineage = useLineage(d.graph, d.selected);
  const { containerRef, exportPng } = useGraphCanvas(
    tm.graph2d, d.setSelected, d.setSelectedEdges, (s) => d.setErr(s), theme);
  const ins = useGraphInsights({
    hasGraph: !!d.graph, graphNodes: d.graph?.nodes.map((n) => n.paper_id) ?? [],
    activeIds: d.activeIds, commId: d.commId,
  });

  // 评审导览的「分析研究缝隙」落到 /graph#ideas：锚点卡片要分析完才存在，落地时什么都看不到。
  // 图谱就绪后自动开跑一次（只跑一次），结果出来再滚到卡片。
  const ideasAutoRef = useRef({ ran: false, scrolled: false });
  const wantIdeas = typeof window !== "undefined" && window.location.hash === "#ideas";
  useEffect(() => {
    if (!wantIdeas || !d.graph || ideasAutoRef.current.ran || ins.ideasBusy || ins.ideas) return;
    ideasAutoRef.current.ran = true;
    ins.runIdeas();
  }, [wantIdeas, d.graph, ins]);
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
            <span className="page-sub">PageRank · Louvain 社区 · 引用含金量</span>
          </div>
        </header>
        {d.err && <div className="card"><p className="kv">{d.err}</p></div>}
        {d.graph && (
          <>
            <GraphToolbar
              immersive={immersive} setImmersive={setImmersive}
              infoOpen={d.infoOpen} setInfoOpen={d.setInfoOpen}
              showPicker={d.showPicker} setShowPicker={d.setShowPicker}
              pickedIds={d.pickedIds}
              commId={d.commId} setCommId={d.setCommId}
              graph={d.graph} sky={d.sky} activeIds={d.activeIds}
              onSurvey={ins.runSurvey} surveying={ins.surveying}
              onSummary={ins.runSummary} summarizing={ins.summarizing}
              onIdeas={ins.runIdeas}
              checks={ins.checks} onChecks={ins.runChecks}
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
              </div>
            </div>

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
        {!d.graph && !d.err && <div className="card"><p className="kv">加载图谱中…</p></div>}
      </div>
    </div>
  );
}
