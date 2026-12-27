/**
 * graph/DynamicsCard：图谱动态分析卡（社区演化 / 研究谱系 / 主题爆发）。
 * 覆盖：折叠/展开与取消高亮按钮；演化线点击高亮（onPick key + members）、社区/分支称呼、色点令牌、
 * 事件时间线文案；主线路径高亮与主线网络、条宽、截断标签回落完整标题；爆发词等级徽章、
 * 进行中芯片、强度条宽度与 aria、相关论文标题截短；各段退化态与 caveat 文案。
 */
import { cleanup, fireEvent, render } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import DynamicsCard from "../DynamicsCard";
import type { BurstItem, EvoThread, GraphDynamics, LineagePath } from "@/lib/api";

const threadOf = (over: Partial<EvoThread> = {}): EvoThread => ({
  id: 0, first_year: 2019, last_year: 2022, peak: 3, size: 3, sizes: [],
  members: ["a", "b"], final_community: 2, color_index: 2, terms: ["bert", "gpt"], ...over,
});

const pathOf = (over: Partial<LineagePath> = {}): LineagePath => ({
  id: "P1", kind: "global", papers: ["a", "b"], hops: 1, weight: 9, weight_norm: 0.9,
  years: [2019, 2021], labels: ["A 标签", "B 标签"], pivot: "a", root: "a", front: "b",
  terms: ["t1", "t2"], ...over,
});

const burstOf = (over: Partial<BurstItem> = {}): BurstItem => ({
  term: "diffusion", start: 2020, end: 2022, weight: 8, level: 3, hits: 10, docs: 6,
  base: 0.05, share: 0.2, series: [], still_active: true, related: ["r1", "r2", "r3"], ...over,
});

const dynamicsOf = (over: Partial<GraphDynamics> = {}): GraphDynamics => ({
  status: "ok",
  sub_status: { evolution: "ok", lineage: "ok", bursts: "ok" },
  evolution: {
    status: "ok", years: [2019, 2022], isolated: 0, n_insufficient: 0, caveat: "",
    snapshots: [], trends: {},
    threads: [
      threadOf(),
      threadOf({
        id: 1, first_year: 2020, last_year: 2021, peak: 2, final_community: null,
        color_index: 0, members: ["c"], terms: [],
      }),
    ],
    events: [
      { year: 2019, type: "birth", thread: 0, papers: ["a", "b"] },
      { year: 2020, type: "join", thread: 0, papers: ["c"] },
      { year: 2021, type: "split", thread: 0, papers: [], children: [1] },
      { year: 2022, type: "death", thread: 1, papers: [], threads: [0] },
    ],
  },
  lineage: {
    status: "ok", edge_count: 20, cycles_removed: 0, max_generation: 2,
    paths: [
      pathOf(),
      pathOf({ id: "P2", kind: "key_route", papers: ["x"], labels: [], years: [], terms: [] }),
      pathOf({ id: "P3", kind: "weird" as LineagePath["kind"], papers: ["b"], labels: ["B 覆盖"] }),
    ],
    network: { nodes: ["a", "b"], edges: [["a", "b"]] },
    generations: {}, front: [], roots: [], caveat: "",
  },
  bursts: {
    status: "ok", corpus: { docs: 12, years: [2019, 2022], terms: 3 },
    items: [
      burstOf(),
      burstOf({ term: "llm", level: 2, weight: 4, still_active: false, related: [] }),
      burstOf({ term: "gnn", level: 1, weight: 2, still_active: false, related: [] }),
      burstOf({ term: "mystery", level: 99, weight: 0.2, still_active: false, related: [] }),
    ],
    timeline: [
      { year: 2019, docs: 1, terms: [] },
      { year: 2020, docs: 2, terms: ["diffusion", "llm"] },
    ],
    caveat: "caveat-bursts",
  },
  caveats: [],
  ...over,
});

const TITLES = new Map<string, string>([
  ["a", "标题A"],
  ["b", "标题B"],
  ["r1", "相关论文标题一很长很长很长很长很长很长超过二十八个字符需要截断显示"],
  ["r2", "相关二"],
  ["r3", "相关三"],
]);

const baseProps = () => ({
  dynamics: dynamicsOf(), titles: TITLES, open: false, activeKey: null,
  onPick: vi.fn(), onClear: vi.fn(), onToggle: vi.fn(),
});

test("折叠态：只渲染卡头与操作按钮；无 activeKey 不显示取消高亮；展开按钮 aria-expanded=false 并回调 onToggle", () => {
  const props = baseProps();
  const { container, getByTestId } = render(<DynamicsCard {...props} />);
  const root = getByTestId("graph-dynamics");
  expect(root.id).toBe("dynamics");
  expect(root.querySelector("h2")!.textContent)
    .toBe("动态分析社区演化 · 研究谱系 · 主题爆发计算结果，非文献证据");
  expect([...root.querySelectorAll(".gp-card-actions .mini-btn")].map((b) => b.textContent))
    .toEqual(["展开"]);
  const toggle = root.querySelector(".gp-card-actions .mini-btn")!;
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(container.querySelector("[data-testid='dyn-evo']")).toBeNull();
  expect(container.querySelector("[data-testid='dyn-lineage']")).toBeNull();
  expect(container.querySelector("[data-testid='dyn-bursts']")).toBeNull();
  fireEvent.click(toggle);
  expect(props.onToggle).toHaveBeenCalledTimes(1);
  expect(props.onClear).not.toHaveBeenCalled();
});

test("展开态头部：activeKey 非空出现「取消高亮」并回调 onClear；展开按钮文案变「收起」、aria-expanded=true", () => {
  const props = baseProps();
  const onPick = vi.fn();
  const { container } = render(
    <DynamicsCard {...props} open activeKey="network" onPick={onPick} />,
  );
  const buttons = [...container.querySelectorAll(".gp-card-actions .mini-btn")];
  expect(buttons.map((b) => b.textContent)).toEqual(["取消高亮", "收起"]);
  expect(buttons[1].getAttribute("aria-expanded")).toBe("true");
  fireEvent.click(buttons[0]);
  expect(props.onClear).toHaveBeenCalledTimes(1);
  fireEvent.click(buttons[1]);
  expect(props.onToggle).toHaveBeenCalledTimes(1);
});

test("社区演化：标题年份跨度与演化线数、演化线按钮（社区 N / 分支 N、色点令牌、词芯片、active on 类）点击回调 onPick", () => {
  const onPick = vi.fn();
  const props = baseProps();
  const { container, getByTestId } = render(
    <DynamicsCard {...props} open activeKey="thread:0" onPick={onPick} />,
  );
  const sec = getByTestId("dyn-evo");
  expect(sec.querySelector(".gp-h3")!.textContent).toContain("社区演化");
  expect(sec.querySelector(".gp-h3 .chip")!.textContent).toBe("2019–2022 · 演化线 2");
  expect(sec.querySelector(".gp-dyn-hint")!.textContent)
    .toContain("点一条演化线 → 画布高亮其成员；拖动上方时间机可看到社区随年份生长");

  const threads = [...sec.querySelectorAll(".gp-evo-thread")];
  expect(threads.length).toBe(2);
  expect(threads[0].classList.contains("on")).toBe(true);
  expect(threads[1].classList.contains("on")).toBe(false);
  expect(threads[0].querySelector("b")!.textContent).toBe("社区 2");
  expect(threads[1].querySelector("b")!.textContent).toBe("分支 1");
  expect(threads[0].querySelector(".gp-evo-dot")!.getAttribute("style"))
    .toContain("var(--viz-3)");
  expect(threads[0].querySelector(".row-meta")!.textContent).toBe("2019–2022 · 峰值 3 篇");
  expect([...threads[0].querySelectorAll(".chip")].map((c) => c.textContent))
    .toEqual(["bert", "gpt"]);
  expect(threads[1].querySelectorAll(".chip").length).toBe(0);

  fireEvent.click(threads[0]);
  expect(onPick).toHaveBeenLastCalledWith("thread:0", ["a", "b"]);
  fireEvent.click(threads[1]);
  expect(onPick).toHaveBeenLastCalledWith("thread:1", ["c"]);
});

test("社区演化事件时间线：诞生/加入/分裂/解散四类文案逐条渲染", () => {
  const props = baseProps();
  const { container } = render(<DynamicsCard {...props} open />);
  const items = [...container.querySelectorAll("[data-testid='dyn-evo'] .gp-evo-timeline li")];
  expect(items.length).toBe(4);
  expect(items.map((li) => li.textContent)).toEqual([
    "2019社区 2 诞生（2 篇）",
    "20201 篇论文加入社区 2",
    "2021社区 2 分裂出分支 1",
    "2022分支 1 解散（成员散入社区 2）",
  ]);
});

test("研究谱系：边数/代数、网络高亮按钮、路径 aria-pressed/on 类、⾊条宽度、链式标签与标题回落", () => {
  const onPick = vi.fn();
  const props = baseProps();
  const { container, getByTestId } = render(
    <DynamicsCard {...props} open activeKey="path:P1" onPick={onPick} />,
  );
  const sec = getByTestId("dyn-lineage");
  expect(sec.querySelector(".gp-h3 .chip")!.textContent).toBe("20 条库内引用边 · 3 代");
  expect(sec.querySelector(".gp-dyn-hint")!.textContent)
    .toContain("点一条主线 → 画布高亮这条线上的论文与引用边");

  const netBtn = sec.querySelector(".gp-dyn-hint .mini-btn")!;
  expect(netBtn.textContent).toBe("高亮主线网络（2 篇）");
  expect(netBtn.classList.contains("on")).toBe(false);
  fireEvent.click(netBtn);
  expect(onPick).toHaveBeenLastCalledWith("network", ["a", "b"]);

  const rows = [...sec.querySelectorAll(".gp-path-row")];
  expect(rows.length).toBe(3);
  expect(rows[0].classList.contains("on")).toBe(true);
  expect(rows[1].classList.contains("on")).toBe(false);
  const btns = rows.map((r) => r.querySelector(".gp-path-btn")!);
  expect(btns.map((b) => b.getAttribute("aria-pressed"))).toEqual(["true", "false", "false"]);

  // 第一行：全局主线、篇数/年份/terms、90% 条宽、带标签与标题的链
  expect(btns[0].querySelector(".chip")!.textContent).toBe("全局主线");
  expect(btns[0].querySelector(".row-meta")!.textContent).toBe("2 篇 · 2019–2021 · t1 / t2");
  expect(btns[0].querySelector(".gp-bar i")!.getAttribute("style")).toContain("width: 90%");
  const chain = [...btns[0].querySelectorAll(".gp-path-chain .chip")];
  expect(chain.map((c) => c.textContent)).toEqual(["A 标签", "B 标签"]);
  expect(chain.map((c) => c.getAttribute("title"))).toEqual(["标题A", "标题B"]);
  expect(btns[0].querySelectorAll(".gp-path-arrow").length).toBe(1);
  fireEvent.click(btns[0]);
  expect(onPick).toHaveBeenLastCalledWith("path:P1", ["a", "b"]);

  // 第二行：key_route 中文标签、labels 为空时回落 title(id)，未知 id 原样显示；years/terms 为空不追加
  expect(btns[1].querySelector(".chip")!.textContent).toBe("关键路线");
  expect(btns[1].querySelector(".row-meta")!.textContent).toBe("1 篇 · ");
  expect([...btns[1].querySelectorAll(".gp-path-chain .chip")].map((c) => c.textContent))
    .toEqual(["x"]);
  fireEvent.click(btns[1]);
  expect(onPick).toHaveBeenLastCalledWith("path:P2", ["x"]);

  // 第三行：未知 kind 原样显示；labels 覆盖 title
  expect(btns[2].querySelector(".chip")!.textContent).toBe("weird");
  expect(btns[2].querySelector(".gp-path-chain .chip")!.textContent).toBe("B 覆盖");
  expect(btns[2].querySelector(".gp-path-chain .chip")!.getAttribute("title")).toBe("标题B");
});

test("研究谱系：network.nodes 为空时不渲染网络按钮；activeKey=network 时该按钮带 on 类", () => {
  const d = dynamicsOf();
  d.lineage!.network = { nodes: [], edges: [] };
  const props = baseProps();
  const { queryByTestId, unmount } = render(
    <DynamicsCard {...props} dynamics={d} open activeKey="network" />,
  );
  expect(queryByTestId("dyn-lineage")!.querySelector(".gp-dyn-hint .mini-btn")).toBeNull();
  unmount();

  const d2 = dynamicsOf();
  const view = render(
    <DynamicsCard {...props} dynamics={d2} open activeKey="network" />,
  );
  const btn = view.getByTestId("dyn-lineage").querySelector(".gp-dyn-hint .mini-btn")!;
  expect(btn.classList.contains("on")).toBe(true);
});

test("主题爆发：语料统计、等级徽章（爆发 warn / 升温 ok / 突起 gray / 未知原样）、进行中、强度条与 aria、基线、相关论文截短", () => {
  const props = baseProps();
  const { getByTestId } = render(<DynamicsCard {...props} open />);
  const sec = getByTestId("dyn-bursts");
  expect(sec.querySelector(".gp-h3 .chip")!.textContent).toBe("12 条有年份文献 · 2019–2022");
  const items = [...sec.querySelectorAll(".gp-burst")];
  expect(items.length).toBe(4);

  const first = items[0];
  expect(first.querySelector("b")!.textContent).toBe("diffusion");
  expect(first.querySelector(".chip.num")!.textContent).toBe("2020–2022");
  const badges = [...first.querySelectorAll(".badge")];
  expect(badges.map((b) => b.textContent)).toEqual(["爆发"]);
  expect(badges[0].className).toBe("badge warn");
  expect(first.querySelector(".chip.ok")!.textContent).toBe("进行中");
  const bar = first.querySelector(".gp-bar")!;
  expect(bar.getAttribute("role")).toBe("img");
  expect(bar.getAttribute("aria-label")).toBe("「diffusion」爆发强度");
  expect(bar.querySelector("i")!.getAttribute("style")).toContain("width: 100%");
  expect([...first.querySelectorAll(".row-meta")][0].textContent).toBe("10 次 / 6 篇 · 基线 5.0%");
  const relText = [...first.querySelectorAll(".row-meta")][1].textContent!;
  expect(relText).toBe(
    `引用这些文献的库内论文：${TITLES.get("r1")!.slice(0, 28)}…、相关二 等 3 篇`,
  );

  expect(items[1].querySelector(".badge")!.textContent).toBe("升温");
  expect(items[1].querySelector(".badge")!.className).toBe("badge ok");
  expect(items[1].querySelector(".chip.ok")).toBeNull();
  expect(items[1].querySelector(".gp-bar i")!.getAttribute("style")).toContain("width: 50%");
  expect(items[1].querySelectorAll(".row-meta").length).toBe(1);
  expect(items[2].querySelector(".badge")!.textContent).toBe("突起");
  expect(items[2].querySelector(".badge")!.className).toBe("badge gray");
  expect(items[3].querySelector(".badge")!.textContent).toBe("99");
  expect(items[3].querySelector(".badge")!.className).toBe("badge gray");
  // 极弱词保底 6%
  expect(items[3].querySelector(".gp-bar i")!.getAttribute("style")).toContain("width: 6%");
});

test("主题爆发：逐年主题词只渲染有词年份；空 items 显示未检出与 caveat；全空 timeline 不渲染词表", () => {
  const props = baseProps();
  const { container } = render(<DynamicsCard {...props} open />);
  const timeline = container.querySelector("ol.gp-evo-wrap")!;
  expect(timeline.getAttribute("aria-label")).toBe("逐年主题词");
  const lis = [...timeline.querySelectorAll("li")];
  expect(lis.length).toBe(1);
  expect(lis[0].textContent).toBe("2020diffusion · llm");
  expect(container.querySelector(".gp-dyn-caveat")!.textContent).toBe("caveat-bursts");

  cleanup();
  const d = dynamicsOf();
  d.bursts!.items = [];
  d.bursts!.caveat = "无爆发数据";
  const v = render(<DynamicsCard {...props} dynamics={d} open />);
  const sec = v.getByTestId("dyn-bursts");
  expect(sec.textContent).toContain("未检出显著的爆发主题。无爆发数据");
  expect(sec.querySelector(".gp-dyn-caveat")).toBeNull();
  expect(sec.querySelector("ol.gp-evo-wrap")).toBeNull();
});

test("演化段退化态：no_years / 默认原因 / 自定义 caveat / ok 时 caveat 追加", () => {
  const props = baseProps();
  const renderEvo = (evoOver: Partial<NonNullable<GraphDynamics["evolution"]>>) => {
    cleanup();
    const d = dynamicsOf();
    d.evolution = { ...d.evolution!, ...evoOver };
    return render(<DynamicsCard {...props} dynamics={d} open />).getByTestId("dyn-evo");
  };
  expect(renderEvo({ status: "no_years" }).textContent)
    .toContain("论文缺少发表年份，无法做社区演化。");
  expect(renderEvo({ status: "insufficient", caveat: "" }).textContent)
    .toContain("引用边不足，未做社区演化。");
  const custom = renderEvo({ status: "insufficient", caveat: "边太少" });
  expect(custom.textContent).toContain("边太少");
  expect(custom.querySelector(".gp-dyn-caveat")).toBeNull();

  const ok = renderEvo({ status: "ok", caveat: "演化告警" });
  expect(ok.querySelector(".gp-dyn-caveat")!.textContent).toBe("演化告警");
  cleanup();
});

test("谱系段退化态：非 ok 显示 caveat 或默认文案；ok 时 caveat 追加；bursts 为 null 时不崩", () => {
  const props = baseProps();
  const d = dynamicsOf();
  d.lineage = { ...d.lineage!, status: "insufficient", caveat: "引用边不足，未做主路径分析。" };
  const v1 = render(<DynamicsCard {...props} dynamics={d} open />);
  expect(v1.getByTestId("dyn-lineage").textContent).toContain("引用边不足，未做主路径分析。");
  expect(v1.getByTestId("dyn-lineage").querySelector(".gp-paths")).toBeNull();
  v1.unmount();

  const d2 = dynamicsOf();
  d2.lineage = { ...d2.lineage!, status: "none", caveat: "" };
  const v2 = render(<DynamicsCard {...props} dynamics={d2} open />);
  expect(v2.getByTestId("dyn-lineage").textContent).toContain("引用边不足，未做主路径分析。");
  v2.unmount();

  const d3 = dynamicsOf();
  d3.lineage = { ...d3.lineage!, status: "ok", caveat: "谱系告警" };
  const v3 = render(<DynamicsCard {...props} dynamics={d3} open />);
  expect(v3.getByTestId("dyn-lineage").querySelector(".gp-dyn-caveat")!.textContent)
    .toBe("谱系告警");
  v3.unmount();

  const d4 = dynamicsOf();
  d4.bursts = null;
  const v4 = render(<DynamicsCard {...props} dynamics={d4} open />);
  const sec = v4.getByTestId("dyn-bursts");
  expect(sec.querySelector(".gp-h3 .chip")!.textContent).toBe("0 条有年份文献 · ");
  expect(sec.textContent).toContain("未检出显著的爆发主题。");
});

test("三段全为 null：展开仍渲染骨架不崩，各方计数为 0/空", () => {
  const props = baseProps();
  const d = dynamicsOf({ evolution: null, lineage: null, bursts: null });
  const { getByTestId, container } = render(<DynamicsCard {...props} dynamics={d} open />);
  expect(getByTestId("dyn-evo").querySelector(".gp-h3 .chip")!.textContent)
    .toBe(" · 演化线 0");
  expect(getByTestId("dyn-evo").textContent).toContain("引用边不足，未做社区演化。");
  expect(getByTestId("dyn-lineage").querySelector(".gp-h3 .chip")!.textContent)
    .toBe("0 条库内引用边");
  expect(getByTestId("dyn-lineage").textContent).toContain("引用边不足，未做主路径分析。");
  expect(container.querySelector("[data-testid='dyn-bursts']")!.textContent)
    .toContain("未检出显著的爆发主题。");
});
