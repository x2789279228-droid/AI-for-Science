/**
 * graph/GraphChrome：引用图工具条/信息条/选择器/节点抽屉（含三视图切换与公共工具条基座）。
 * 覆盖：GraphModeSwitch 三态 aria 与回调；GraphToolbarBase 信息/选择论文/沉浸/导出/children；
 * GraphToolbar 社区下拉与生成类按钮禁用/文案/回调、动态分析入口条件、信息条各 chip（节点/边/外部/背景星/
 * backend/模块度/基石/边缘/动态计数/含金量含旧载荷兼容）；GraphPicker 默认全选/勾选/统计/按钮；
 * GraphDrawer 抽屉语义（焦点、Esc、遮罩、关闭）、角色徽章/年份/社区/趋势/链接/指标/角色理由/
 * 谱系（更早/更晚/主线谱系）/引用明细截断与空态。
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, test, vi } from "vitest";

import {
  GraphDrawer, GraphModeSwitch, GraphPicker, GraphToolbar, GraphToolbarBase,
} from "../GraphChrome";
import type {
  EvoTrend, FullGraph, GraphNode, GraphSky, LineagePath, Paper,
} from "@/lib/api";
import type { GraphMode } from "@/features/graph/kgProject";

const nodeOf = (over: Partial<GraphNode> = {}): GraphNode => ({
  paper_id: "p1", title: "Attention Is All You Need", pagerank: 0.5, in_degree: 3, out_degree: 2,
  betweenness: 0.1, year: 2017, community: 0, role: "cornerstone", ...over,
});

const pathOf = (over: Partial<LineagePath> = {}): LineagePath => ({
  id: "P1", kind: "global", papers: ["p1", "p2"], hops: 1, weight: 9, weight_norm: 0.9,
  years: [2017, 2020], labels: ["Attention", "后续"], pivot: "p1", root: "p1", front: "p2", terms: [],
  ...over,
});

const trendOf = (over: Partial<EvoTrend> = {}): EvoTrend => ({
  trend: "rising", first_year: 2017, first_rank: 0.8, last_rank: 0.2, peak_rank: 0.1, ...over,
});

const graphOf = (over: Partial<FullGraph> = {}): FullGraph => ({
  backend: "networkx", edge_count: 3, external_count: 2,
  nodes: [nodeOf(), nodeOf({ paper_id: "p2", title: "B", role: "peripheral", community: 1 })],
  edges: [], communities: [{ id: 0, size: 2, top_paper: "p1" }, { id: 1, size: 1, top_paper: "p2" }],
  modularity: 0.42,
  insights: { cornerstone: [nodeOf()], peripheral: [nodeOf({ paper_id: "p2" })], class_stat: { substantive: 2, background: 1, perfunctory: 0 }, mention_count: 3 },
  ...over,
});

const skyOf = (): GraphSky => ({
  refs: [{ k: "k1", title: "Ref", year: 2015, arxiv_id: "", doi: "", n: 2, cited_by: ["p1"] }],
  stats: { papers: 2, total_refs: 4, multi_cited: 1, unresolved: 0, min_cited: 2 },
});

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "Paper One", arxiv_id: "", page_count: 10, supersedes: "", parsed: true,
  docir_path: "", created_at: 0, ...over,
});

describe("GraphModeSwitch", () => {
  test("三按钮：选中态 on/aria-pressed 跟随 mode，点击回调 onChange", () => {
    const onChange = vi.fn();
    const { container, rerender } = render(<GraphModeSwitch mode="kg" onChange={onChange} />);
    const group = screen.getByRole("group", { name: "图谱视图切换" });
    expect(group.getAttribute("data-testid")).toBe("graph-mode-switch");
    const btns = [...container.querySelectorAll("button")] as HTMLButtonElement[];
    expect(btns.map((b) => b.textContent)).toEqual(["引用图", "实体图", "论断"]);
    expect(btns.map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "true", "false"]);
    expect(btns.map((b) => b.classList.contains("on"))).toEqual([false, true, false]);
    expect(btns[0].getAttribute("title")).toContain("论文为节点、引用为边");
    fireEvent.click(btns[0]);
    fireEvent.click(btns[2]);
    expect(onChange.mock.calls.map((c) => c[0])).toEqual(["citation", "claims"]);
    rerender(<GraphModeSwitch mode="claims" onChange={onChange} />);
    expect([...container.querySelectorAll("button")].map((b) => b.getAttribute("aria-pressed")))
      .toEqual(["false", "false", "true"]);
  });
});

describe("GraphToolbarBase", () => {
  function Harness({ onExportPng = vi.fn(), onExportJson = vi.fn(), pickedIds = [] as string[] }) {
    const [immersive, setImmersive] = useState(false);
    const [infoOpen, setInfoOpen] = useState(false);
    const [showPicker, setShowPicker] = useState(false);
    const [mode, setMode] = useState<GraphMode>("citation");
    return (
      <GraphToolbarBase
        immersive={immersive} setImmersive={setImmersive}
        infoOpen={infoOpen} setInfoOpen={setInfoOpen}
        showPicker={showPicker} setShowPicker={setShowPicker}
        pickedIds={pickedIds} mode={mode} onMode={setMode}
        onExportPng={onExportPng} onExportJson={onExportJson}
        infoTestid="t-info" immersiveTestid="t-imm" infoPopId="t-pop">
        <span data-testid="extra">额外控件</span>
      </GraphToolbarBase>
    );
  }

  test("信息按钮 aria-expanded/aria-controls 与 on 类；选择论文文案随已选数；沉浸按钮文案切换；导出回调；children 渲染", () => {
    const onPng = vi.fn();
    const onJson = vi.fn();
    render(<Harness onExportPng={onPng} onExportJson={onJson} pickedIds={["a", "b"]} />);
    const info = screen.getByTestId("t-info");
    expect(info.textContent).toContain("图谱信息");
    expect(info.getAttribute("aria-expanded")).toBe("false");
    expect(info.getAttribute("aria-controls")).toBe("t-pop");
    fireEvent.click(info);
    expect(info.getAttribute("aria-expanded")).toBe("true");
    expect(info.classList.contains("on")).toBe(true);

    const pickerBtn = screen.getByRole("button", { name: "选择论文（2）" });
    expect(pickerBtn.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(pickerBtn);
    expect(pickerBtn.getAttribute("aria-expanded")).toBe("true");
    expect(pickerBtn.classList.contains("on")).toBe(true);

    const imm = screen.getByTestId("t-imm");
    expect(imm.textContent).toContain("沉浸全屏");
    expect(imm.getAttribute("title")).toContain("大屏畅想");
    fireEvent.click(imm);
    expect(imm.textContent).toContain("退出沉浸");
    fireEvent.click(imm);
    expect(imm.textContent).toContain("沉浸全屏");

    fireEvent.click(screen.getByRole("button", { name: "导出 PNG" }));
    fireEvent.click(screen.getByRole("button", { name: "导出 JSON" }));
    expect(onPng).toHaveBeenCalledTimes(1);
    expect(onJson).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("extra").textContent).toBe("额外控件");
    // 视图切换联动
    fireEvent.click(screen.getByTestId("graph-mode-kg"));
    expect(screen.getByTestId("graph-mode-kg").getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByTestId("graph-mode-citation").getAttribute("aria-pressed")).toBe("false");
  });

  test("已选为空时按钮文案显示「全部」", () => {
    render(<Harness pickedIds={[]} />);
    expect(screen.getByRole("button", { name: "选择论文（全部）" })).toBeTruthy();
  });
});

describe("GraphToolbar", () => {
  const toolbarProps = (over: Partial<Parameters<typeof GraphToolbar>[0]> = {}) => ({
    immersive: false, setImmersive: vi.fn(),
    infoOpen: false, setInfoOpen: vi.fn(),
    showPicker: false, setShowPicker: vi.fn(),
    pickedIds: [] as string[], commId: 0, setCommId: vi.fn(),
    graph: graphOf(), sky: skyOf(), activeIds: ["p1", "p2"],
    onSurvey: vi.fn(), surveying: false,
    onSummary: vi.fn(), summarizing: false,
    onIdeas: vi.fn(),
    checks: null as unknown[] | null, onChecks: vi.fn(),
    onDynamics: vi.fn(), onExportPng: vi.fn(), onExportJson: vi.fn(),
    mode: "citation" as GraphMode, onMode: vi.fn(),
    ...over,
  });

  test("社区下拉与生成类按钮：选项/回调、禁用条件与进行中文案、外部核查收起文案", () => {
    const props = toolbarProps();
    const { container } = render(<GraphToolbar {...props} />);
    const select = container.querySelector("select")! as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent))
      .toEqual(["社区 0（2 篇）", "社区 1（1 篇）"]);
    fireEvent.change(select, { target: { value: "1" } });
    expect(props.setCommId).toHaveBeenCalledWith(1);

    const survey = screen.getByRole("button", { name: "生成领域综述" }) as HTMLButtonElement;
    expect(survey.disabled).toBe(false);
    fireEvent.click(survey);
    expect(props.onSurvey).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "社区综述" }));
    expect(props.onSummary).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "研究缝隙分析" }));
    expect(props.onIdeas).toHaveBeenCalledTimes(1);
    const checks = screen.getByRole("button", { name: "外部最新进展核查" });
    fireEvent.click(checks);
    expect(props.onChecks).toHaveBeenCalledTimes(1);
    // 动态分析入口：dynamics 为空时不出现
    expect(screen.queryByTestId("graph-dynamics-jump")).toBeNull();
  });

  test("进行中/不足两篇禁用态、checks 已开文案、动态分析入口只在 hasDynamics 时出现", () => {
    const props = toolbarProps({
      activeIds: ["p1"], surveying: true, summarizing: true, checks: [],
      graph: graphOf({
        dynamics: {
          status: "ok",
          sub_status: { evolution: "ok", lineage: "ok", bursts: "ok" },
          evolution: {
            status: "ok", years: [2019, 2020], isolated: 0, n_insufficient: 0, caveat: "",
            snapshots: [], events: [], trends: {},
            threads: [{
              id: 0, first_year: 2019, last_year: 2020, peak: 2, size: 2, sizes: [], members: [],
              final_community: 0, color_index: 0, terms: [],
            }],
          },
          lineage: null, bursts: null, caveats: [],
        },
      }),
    });
    render(<GraphToolbar {...props} infoOpen />);
    expect((screen.getByRole("button", { name: "领域综述生成中…" }) as HTMLButtonElement).disabled)
      .toBe(true);
    expect((screen.getByRole("button", { name: "社区综述…" }) as HTMLButtonElement).disabled)
      .toBe(true);
    expect(screen.getByRole("button", { name: "收起外部核查" })).toBeTruthy();
    const dynBtn = screen.getByTestId("graph-dynamics-jump");
    expect(dynBtn.textContent).toContain("动态分析");
    fireEvent.click(dynBtn);
    expect(props.onDynamics).toHaveBeenCalledTimes(1);

    // sky 为空时不出现背景星；模块度为空时不出现 Q
    const v2 = render(<GraphToolbar {...toolbarProps({
      infoOpen: true, graph: graphOf({ modularity: null }), sky: null,
    })} />);
    const pop = v2.container.querySelector("[data-testid='graph-info-pop']")!;
    expect(pop.textContent).not.toContain("背景星");
    expect(pop.textContent).not.toContain("模块度");
  });

  test("信息条：节点/边/外部引用/背景星/backend/模块度/基石/边缘衍生/动态计数/含金量（含旧载荷顶层 class_stat 兼容）", () => {
    const graph = graphOf({
      dynamics: {
        status: "ok", sub_status: { evolution: "ok", lineage: "ok", bursts: "ok" },
        evolution: { status: "ok", years: [], isolated: 0, n_insufficient: 0, caveat: "", snapshots: [], events: [], trends: {}, threads: [{ id: 0, first_year: 2019, last_year: 2020, peak: 2, size: 2, sizes: [], members: [], final_community: 0, color_index: 0, terms: [] }] },
        lineage: { status: "ok", edge_count: 1, cycles_removed: 0, max_generation: 1, paths: [pathOf()], network: { nodes: [], edges: [] }, generations: {}, front: [], roots: [], caveat: "" },
        bursts: null, caveats: [],
      },
    });
    const { getByTestId, rerender, container } = render(
      <GraphToolbar {...toolbarProps({ infoOpen: true, graph })} />,
    );
    const pop = getByTestId("graph-info-pop");
    const chips = [...pop.querySelectorAll(".chip")];
    const texts = chips.map((c) => c.textContent);
    expect(texts).toContain("2 节点 · 3 边");
    expect(texts).toContain("外部引用 2 条");
    expect(texts).toContain("背景星 1 颗");
    expect(chips.find((c) => c.textContent === "背景星 1 颗")!.getAttribute("title"))
      .toContain("/api/graph/sky");
    expect(texts).toContain("backend networkx");
    expect(texts).toContain("模块度 Q=0.42");
    expect(texts).toContain("基石 ×1");
    const peri = chips.find((c) => c.textContent!.includes("边缘衍生"))!;
    expect(peri.textContent!.trim()).toBe("边缘衍生 ×1");
    expect(texts.find((t) => t!.includes("演化线 1"))).toContain("主线 1 · 爆发 0");
    const quality = chips.find((c) => c.textContent!.includes("含金量"))!;
    expect(quality.textContent).toBe("含金量：实质 2 · 背景 1 · 凑数 0");
    expect(quality.getAttribute("title")).toBe("实质/背景/凑数 · 共 3 处引用标记");

    // 旧响应：insights 里没有 class_stat/mention_count，顶层带类目统计
    const legacy = graphOf({
      insights: { cornerstone: [], peripheral: [] },
      class_stat: { substantive: 1, background: 0, perfunctory: 2 },
      mention_count: 9,
    } as Partial<FullGraph>);
    rerender(<GraphToolbar {...toolbarProps({ infoOpen: true, graph: legacy })} />);
    expect([...container.querySelectorAll(".graph-info-pop .chip")].map((c) => c.textContent))
      .toContain("含金量：实质 1 · 背景 0 · 凑数 2");
    expect(container.querySelector(".graph-info-pop .chip[title*='共 9 处']")).toBeTruthy();

    // 无任何类目统计：不出含金量 chip
    const noStat = graphOf({ insights: { cornerstone: [], peripheral: [] } });
    rerender(<GraphToolbar {...toolbarProps({ infoOpen: true, graph: noStat })} />);
    expect(container.querySelector(".graph-info-pop")!.textContent).not.toContain("含金量");
  });

  test("infoOpen=false 不渲染信息条", () => {
    const { container } = render(<GraphToolbar {...toolbarProps()} />);
    expect(container.querySelector("[data-testid='graph-info-pop']")).toBeNull();
  });
});

describe("GraphPicker", () => {
  test("pickedIds 为空视为全选；勾选/统计/标题截断/全选与清空回调", () => {
    const togglePick = vi.fn();
    const onPickAll = vi.fn();
    const onClear = vi.fn();
    const papers = [
      paperOf({ id: "p1", title: "标题一很长很长很长很长很长很长很长很长很长很长很长很长" }),
      paperOf({ id: "p2", title: "" }),
    ];
    const { container, rerender } = render(
      <GraphPicker papers={papers} pickedIds={[]} togglePick={togglePick}
        onPickAll={onPickAll} onClear={onClear} />,
    );
    expect(container.querySelector(".stat-meta")!.textContent)
      .toBe("已选 2 / 2 篇（赛题建议批量 5–20 篇；≥2 篇可建图）");
    const boxes = [...container.querySelectorAll("input[type='checkbox']")] as HTMLInputElement[];
    expect(boxes.map((b) => b.checked)).toEqual([true, true]);
    const labels = [...container.querySelectorAll("label.check-chip span")];
    expect(labels[0].textContent).toBe(papers[0].title.slice(0, 26));
    expect(labels[0].getAttribute("title")).toBe(papers[0].title);
    expect(labels[1].textContent).toBe("p2");   // 空标题回落 id
    fireEvent.click(boxes[0]);
    expect(togglePick).toHaveBeenCalledWith("p1");

    rerender(<GraphPicker papers={papers} pickedIds={["p2"]} togglePick={togglePick}
      onPickAll={onPickAll} onClear={onClear} />);
    const b2 = [...container.querySelectorAll("input[type='checkbox']")] as HTMLInputElement[];
    expect(b2.map((b) => b.checked)).toEqual([false, true]);
    expect(container.querySelector(".stat-meta")!.textContent).toContain("已选 1 / 2 篇");
    fireEvent.click(screen.getByRole("button", { name: "全选" }));
    fireEvent.click(screen.getByRole("button", { name: "清空（=全部）" }));
    expect(onPickAll).toHaveBeenCalledTimes(1);
    expect(onClear).toHaveBeenCalledTimes(1);
  });
});

describe("GraphDrawer", () => {
  const drawerProps = (over: Partial<Parameters<typeof GraphDrawer>[0]> = {}) => ({
    selected: nodeOf({ role_reason: "被引与中心性均最高", time_rank: 0.9 }),
    setSelected: vi.fn(),
    selectedEdges: [
      { source: "p1", target: "p2", weight: 1, examples: [{ sentence: "这是一句实质性引用句。".repeat(12), section: "1", cls: "substantive", w: 1 }] },
    ],
    lineage: {
      earlier: [{ id: "e1", year: 2015, title: "Earlier Paper" }],
      later: [{ id: "e2", year: 2020, title: "Later Paper" }],
      pathsThrough: [pathOf()],
      trend: trendOf(),
    },
    ...over,
  });

  test("抽屉语义：dialog/aria、自动聚焦与关闭后焦点还原、Esc/遮罩/关闭按钮都回调 setSelected(null)", () => {
    const trigger = document.createElement("button");
    document.body.appendChild(trigger);
    trigger.focus();
    const setSelected = vi.fn();
    const { container, unmount } = render(<GraphDrawer {...drawerProps({ setSelected })} />);
    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.getAttribute("aria-label")).toBe("节点详情：Attention Is All You Need");
    expect(dialog.getAttribute("data-testid")).toBe("graph-drawer");
    expect(document.activeElement).toBe(dialog);

    fireEvent.click(container.querySelector(".drawer-mask")!);
    expect(setSelected).toHaveBeenLastCalledWith(null);
    fireEvent.click(within(dialog).getByRole("button", { name: /关闭/ }));
    expect(setSelected).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(setSelected).toHaveBeenCalledTimes(3);
    fireEvent.keyDown(document, { key: "a" });
    expect(setSelected).toHaveBeenCalledTimes(3);

    unmount();
    expect(document.activeElement).toBe(trigger);
    trigger.remove();
  });

  test("内容：角色徽章/年份/社区/趋势/链接/指标/角色理由/谱系（更早、更晚、主线谱系）/引用明细", () => {
    const { container } = render(<GraphDrawer {...drawerProps()} />);
    const dialog = screen.getByRole("dialog");
    expect(dialog.querySelector(".gp-drawer-title")!.textContent).toBe("Attention Is All You Need");
    const chips = [...dialog.querySelectorAll(".gp-drawer-chips > *")];
    const role = chips.find((c) => c.textContent!.includes("基石"))!;
    expect(role.className).toBe("badge ok");
    expect(role.getAttribute("title")).toBe("被引与中心性均最高");
    expect(chips.find((c) => c.textContent === "2017 年")).toBeTruthy();
    expect(chips.find((c) => c.textContent === "社区 0")).toBeTruthy();
    const trend = chips.find((c) => c.textContent === "↑ 影响力上升")!;
    expect(trend.className).toContain("ok");
    expect(trend.getAttribute("title"))
      .toBe("库内相对名次的变化（0 = 最高）：2017 年 0.8 → 现在 0.2");
    const links = [...dialog.querySelectorAll(".gp-drawer-chips a")];
    expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      ["打开阅读器 →", "/reader/p1"], ["去问答 →", "/chat?paper=p1"],
    ]);
    const metrics = dialog.querySelector(".gp-drawer-metrics")!.textContent!;
    expect(metrics).toContain("PageRank 0.5");
    expect(metrics).toContain("被引 3");
    expect(metrics).toContain("引出 2");
    expect(metrics).toContain("介数 0.1");
    expect(metrics).toContain("时间序位 0.9");
    expect(dialog.querySelector(".gp-role-reason")!.textContent).toBe("被引与中心性均最高");

    const lineage = dialog.querySelector("[data-testid='graph-lineage']")!;
    expect(lineage.textContent).toContain("更早的（它引用的）：");
    expect(lineage.textContent).toContain("Earlier Paper 2015");
    expect(lineage.textContent).toContain("更晚的（引用它的）：");
    expect(lineage.textContent).toContain("Later Paper 2020");

    const mainline = dialog.querySelector("[data-testid='graph-mainline']")!;
    expect(mainline.textContent).toContain("P1：");
    const pathChips = [...mainline.querySelectorAll(".gp-path .chip")];
    expect(pathChips.map((c) => c.textContent!.trim())).toEqual(["Attention 2017", "后续 2020"]);
    expect(pathChips[0].classList.contains("accent")).toBe(true);   // 当前节点高亮
    expect(mainline.querySelectorAll(".gp-path-arrow").length).toBe(1);

    const quotes = [...dialog.querySelectorAll(".gp-quote")];
    expect(quotes.length).toBe(1);
    expect(quotes[0].textContent).toContain("「");
    expect(quotes[0].textContent).toContain("实质");
    expect(quotes[0].textContent!.length).toBeLessThan(120);
  });

  test("缺省态：无 role/年份/理由时对应元素不渲染；无谱系/主线不渲染；无引用句显示空态；趋势下降/稳定样式", () => {
    const selected = nodeOf({ role: "", year: null, role_reason: undefined, time_rank: undefined });
    const { container, rerender } = render(
      <GraphDrawer {...drawerProps({ selected, selectedEdges: [], lineage: null })} />,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog.querySelector(".badge.ok")).toBeNull();
    expect(dialog.textContent).not.toContain("2017 年");
    expect(dialog.textContent).not.toContain("时间序位");
    expect(dialog.querySelector("[data-testid='graph-lineage']")).toBeNull();
    expect(dialog.querySelector("[data-testid='graph-mainline']")).toBeNull();
    expect(dialog.textContent).toContain("无实质性引用句记录（边或为背景/凑数引用）。");

    // 非基石角色 + 下降趋势 + 谱系为空数组也不渲染
    rerender(<GraphDrawer {...drawerProps({
      selected: nodeOf({ role: "peripheral", year: 2017, time_rank: 0.2, role_reason: undefined }),
      lineage: {
        earlier: [], later: [], pathsThrough: [],
        trend: trendOf({ trend: "declining" }),
      },
    })} />);
    const d2 = screen.getByRole("dialog");
    const badge = [...d2.querySelectorAll(".gp-drawer-chips .badge")][0];
    expect(badge.textContent).toContain("边缘衍生");
    expect(badge.className).toBe("badge gray");
    expect(d2.querySelector("[data-testid='graph-lineage']")).toBeNull();
    expect(d2.textContent).toContain("↓ 影响力下降");
    expect(d2.querySelector(".chip.warn")).toBeTruthy();

    // stable 趋势：无额外色类
    rerender(<GraphDrawer {...drawerProps({
      lineage: { earlier: [], later: [], pathsThrough: [], trend: trendOf({ trend: "stable" }) },
    })} />);
    const stable = [...screen.getByRole("dialog").querySelectorAll(".gp-drawer-chips .chip")]
      .find((c) => c.textContent === "→ 影响力稳定")!;
    expect(stable.classList.contains("ok")).toBe(false);
    expect(stable.classList.contains("warn")).toBe(false);
  });
});
