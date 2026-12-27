/**
 * chat/TracePanel：右侧执行 Trace 时间线（执行 / 证据包 / 论断三个分页）。
 * 覆盖：空态与分页切换（aria-pressed）；计划→工具调用→工具结果点亮/展开详情（点击与键盘）；
 * 执行中步骤自动展开、完成后自动收起；工具统计条（调用/失败/失败分类/恢复）；
 * 计划变体（model/react/补检索/时间窗/thought）；计划外工具独立行；
 * trace 卡片路由/融合/恢复/生成；verifier 通过/部分覆盖/证据不足；证据包自然序与时效 chip 与回调；
 * 论断三态徽章与截断；busy / final 收尾行；滚动到底。
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeAll, beforeEach, expect, test, vi } from "vitest";

import TracePanel from "../TracePanel";
import type {
  Anchor, Claim, FinalEvent, PlanEvent, TLEvent, ToolCallEvent, ToolResultEvent, TraceCard, VerifierEvent,
} from "@/lib/api";

const scrollToSpy = vi.fn();
beforeAll(() => {
  Element.prototype.scrollTo = scrollToSpy as unknown as typeof Element.prototype.scrollTo;
});
beforeEach(() => scrollToSpy.mockClear());

const ev = (kind: TLEvent["kind"], data: unknown): TLEvent =>
  ({ kind, data } as TLEvent);

const cardOf = (node: string, over: Partial<TraceCard> = {}): TraceCard => ({
  node, title: `${node} 卡`, summary: `${node} 摘要`, payload: {}, ...over,
});

const planOf = (over: Partial<PlanEvent> = {}): PlanEvent => ({
  round: 1, mode: "rule", source: undefined,
  steps: [
    { step_id: "s1-1", title: "检索方法", aspect: "方法", paper_id: "p1", query: "方法 q" },
    { step_id: "s1-2", title: "检索实验", aspect: "实验", paper_id: "p2", query: "实验 q" },
  ],
  ...over,
});

const callOf = (over: Partial<ToolCallEvent> = {}): ToolCallEvent => ({
  step_id: "s1-1", tool: "kb_search", args: { q: "方法" }, ...over,
});

const resultOf = (over: Partial<ToolResultEvent> = {}): ToolResultEvent => ({
  step_id: "s1-1", ok: true, summary: "命中 3 块", refs: ["c1", "c2", "c3"],
  elapsed_ms: 120, payload: {}, ...over,
});

const anchorOf = (over: Partial<Anchor> = {}): Anchor => ({
  page: 1, section_path: "0", paper_id: "p1", paper_label: "P1",
  bbox: [0, 0, 1, 1], chunk_id: "c1", block_ids: ["b1"], ...over,
});

const finalOf = (over: Partial<FinalEvent> = {}): FinalEvent => ({
  answer: "答", claims: [], mode: "generative", guardrails: [], ...over,
});

test("空态：三个分页按钮齐全、执行页 aria-pressed=true、等待提示与无统计条；切到证据包/论断显示对应空提示", () => {
  const { container, getByRole } = render(<TracePanel tl={[]} busy={false} final={null} />);
  const group = getByRole("group", { name: "溯源面板分页" });
  const [run, evTab, claimsTab] = within(group).getAllByRole("button");
  expect(run.textContent).toBe("执行");
  expect(run.getAttribute("aria-pressed")).toBe("true");
  expect(evTab.textContent).toBe("证据包");
  expect(evTab.getAttribute("aria-pressed")).toBe("false");
  expect(claimsTab.textContent).toBe("论断");
  expect(container.querySelector(".tl-stats")).toBeNull();
  expect(container.querySelector(".trace-body")!.textContent)
    .toContain("等待首次提问 · 提问后这里逐步点亮");
  expect(scrollToSpy).toHaveBeenCalled();

  fireEvent.click(evTab);
  expect(evTab.getAttribute("aria-pressed")).toBe("true");
  expect(run.getAttribute("aria-pressed")).toBe("false");
  expect((container.querySelector(".trace-body") as HTMLElement).style.display).toBe("none");
  expect(container.querySelector(".ev-pane")!.textContent)
    .toContain("回答完成后，这里列出全部 [E#] 证据锚点——点击直达原文。");

  fireEvent.click(claimsTab);
  expect(claimsTab.getAttribute("aria-pressed")).toBe("true");
  expect(container.querySelector(".ev-pane")!.textContent)
    .toContain("回答完成后，这里逐条列出 ClaimTrace 校验的论断与结论。");
});

test("收尾行：busy 且无 final 显示「Agent 执行中…」；final 到达后显示耗时与 trace 尾号，不再显示执行中", () => {
  const { container, rerender } = render(<TracePanel tl={[]} busy final={null} />);
  expect(container.textContent).toContain("Agent 执行中…");
  const busyRow = [...container.querySelectorAll(".tl-row")].find((r) => r.textContent!.includes("Agent 执行中"))!;
  expect(busyRow.querySelector(".tl-dot.tl-running")).toBeTruthy();

  rerender(<TracePanel tl={[]} busy
    final={finalOf({ elapsed: 2.5, thread_id: "conv-1:abc123" })} />);
  expect(container.textContent).not.toContain("Agent 执行中…");
  const doneRow = [...container.querySelectorAll(".tl-row")].find((r) => r.textContent!.includes("图执行完成"))!;
  expect(doneRow.querySelector(".tl-dot.tl-done")).toBeTruthy();
  expect(doneRow.textContent).toContain("2.5s");
  expect(doneRow.textContent).toContain("trace abc123");

  rerender(<TracePanel tl={[]} busy={false} final={finalOf({ elapsed: undefined, thread_id: undefined })} />);
  const minimal = [...container.querySelectorAll(".tl-row")].find((r) => r.textContent!.includes("图执行完成"))!;
  expect(minimal.textContent).toBe("图执行完成");
});

test("计划→工具调用→工具结果：步骤状态（完成/失败/降级）与圆点Class，模型亲选工具带 accent 芯片", () => {
  const tl: TLEvent[] = [
    ev("plan", planOf({
      steps: [
        { step_id: "s1-1", title: "检索方法", aspect: "方法", paper_id: "p1", query: "q1" },
        { step_id: "s1-2", title: "检索实验", aspect: "实验", paper_id: "p2", query: "q2" },
        { step_id: "s1-3", title: "检索结果", aspect: "结果", paper_id: "p3", query: "q3" },
      ],
    })),
    ev("tool_call", callOf({ decision: "model" })),
    ev("tool_result", resultOf()),
    ev("tool_result", resultOf({ step_id: "s1-2", ok: false, summary: "超时", refs: [], elapsed_ms: 500 })),
    ev("tool_result", resultOf({
      step_id: "s1-3", ok: true, degraded: "bm25_only", summary: "降级", refs: [], elapsed_ms: 40,
    })),
  ];
  const { container } = render(<TracePanel tl={tl} busy={false} final={null} />);
  const head = container.querySelector(".tl-round-head")!;
  expect(head.textContent).toContain("检索计划");
  expect(head.textContent).toContain("3 步");
  expect(head.querySelector(".tl-dot.tl-done")).toBeTruthy();

  const steps = [...container.querySelectorAll(".tl-step")];
  expect(steps.length).toBe(3);
  const [s1, s2, s3] = steps.map((s) => s.querySelector(".tl-step-head")!);
  expect(s1.querySelector(".tl-step-title")!.textContent).toBe("检索方法");
  expect(s1.querySelector(".chip")!.textContent).toBe("kb_search");
  expect(s1.querySelector(".chip")!.classList.contains("accent")).toBe(true);
  expect(s1.querySelector(".kv")!.textContent).toBe("完成 · 120ms");
  expect(s1.querySelector(".tl-dot")!.classList.contains("tl-done")).toBe(true);

  expect(s2.querySelector(".kv")!.textContent).toBe("失败 · 500ms");
  expect(s2.querySelector(".tl-dot")!.classList.contains("tl-fail")).toBe(true);
  expect(s2.querySelector(".chip")!.classList.contains("accent")).toBe(false);

  expect(s3.querySelector(".kv")!.textContent).toBe("BM25 降级 · 40ms");
  expect(s3.querySelector(".tl-dot")!.classList.contains("tl-warn")).toBe(true);
});

test("步骤展开/收起：点击或 Enter/Space 切换 aria-expanded，详情展示工具参数与返回结果 JSON", () => {
  const tl: TLEvent[] = [
    ev("plan", planOf()),
    ev("tool_call", callOf({ step_id: "s1-1", args: { q: "方法", top_k: 5 } })),
    ev("tool_result", resultOf({
      step_id: "s1-1", summary: "命中 3 块", refs: ["c1", "c2", "c3"], elapsed_ms: 120,
      payload: { took: 12 },
    })),
    ev("tool_result", resultOf({
      step_id: "s1-2", ok: false, summary: "超时", refs: [], elapsed_ms: 500,
    })),
  ];
  const { container } = render(<TracePanel tl={tl} busy={false} final={null} />);
  const heads = [...container.querySelectorAll(".tl-step-head")];
  expect(heads[0].getAttribute("aria-expanded")).toBe("false");
  expect(container.querySelector(".tl-step-detail")).toBeNull();

  fireEvent.click(heads[0]);
  expect(heads[0].getAttribute("aria-expanded")).toBe("true");
  const details = [...container.querySelectorAll(".tl-step-detail")];
  expect(details.length).toBe(1);
  const pres = details[0].querySelectorAll("pre.pipe-payload");
  expect(pres.length).toBe(2);
  expect(JSON.parse(pres[0].textContent!)).toEqual({ q: "方法", top_k: 5 });
  expect(JSON.parse(pres[1].textContent!)).toEqual({
    ok: true, summary: "命中 3 块", refs: 3, took: 12,
  });

  fireEvent.click(heads[0]);
  expect(container.querySelector(".tl-step-detail")).toBeNull();

  const evKey = fireEvent.keyDown(heads[1], { key: "Enter" });
  expect(evKey).toBe(false);
  expect(heads[1].getAttribute("aria-expanded")).toBe("true");
  const detail2 = container.querySelector(".tl-step-detail")!;
  expect(detail2.querySelectorAll("pre.pipe-payload").length).toBe(1);
  expect(JSON.parse(detail2.querySelector("pre")!.textContent!)).toEqual({
    ok: false, summary: "超时", refs: 0,
  });
  expect(detail2.textContent).not.toContain("工具参数");

  fireEvent.keyDown(heads[1], { key: " " });
  expect(heads[1].getAttribute("aria-expanded")).toBe("false");
  // 其它键不响应
  fireEvent.keyDown(heads[1], { key: "a" });
  expect(heads[1].getAttribute("aria-expanded")).toBe("false");
});

test("运行中步骤自动展开（显示工具参数），结果到达转完成后自动收起", () => {
  const tl: TLEvent[] = [
    ev("plan", planOf({ steps: [planOf().steps[0]] })),
    ev("tool_call", callOf({ args: { q: "进行中" } })),
  ];
  const { container, rerender } = render(<TracePanel tl={tl} busy final={null} />);
  let head = container.querySelector(".tl-step-head")!;
  expect(head.getAttribute("aria-expanded")).toBe("true");
  expect(head.querySelector(".kv")!.textContent).toBe("执行中");
  expect(head.querySelector(".tl-dot")!.classList.contains("tl-running")).toBe(true);
  expect(container.querySelector(".tl-step-detail")!.textContent).toContain('"q": "进行中"');

  rerender(<TracePanel tl={[...tl, ev("tool_result", resultOf())]} busy={false} final={null} />);
  head = container.querySelector(".tl-step-head")!;
  expect(head.getAttribute("aria-expanded")).toBe("false");
  expect(container.querySelector(".tl-step-detail")).toBeNull();
  expect(head.querySelector(".kv")!.textContent).toBe("完成 · 120ms");
});

test("统计条：tool_call 计数、失败结果、failure 与 recover 事件分别汇总，仅在 calls>0 时渲染", () => {
  const tl: TLEvent[] = [
    ev("tool_call", callOf({ step_id: "a", tool: "t1" })),
    ev("tool_call", callOf({ step_id: "b", tool: "t2" })),
    ev("tool_result", resultOf({ step_id: "a", ok: true })),
    ev("tool_result", resultOf({ step_id: "b", ok: false, error: "x" })),
    ev("failure", { kind: "tool_error", message: "boom" }),
    ev("recover", cardOf("recover")),
  ];
  const { container, rerender } = render(<TracePanel tl={tl} busy={false} final={null} />);
  const stats = container.querySelector(".tl-stats")!;
  expect(stats.getAttribute("title")).toBe("本轮工具调用统计（V4 轨迹评测口径）");
  expect(stats.textContent).toBe("工具调用 2 · 失败 1 · 失败分类 1 · 恢复 1");

  // 仅有失败/恢复事件、没有工具调用时不渲染统计条
  rerender(<TracePanel tl={[ev("failure", {}), ev("recover", cardOf("recover"))]} busy={false} final={null} />);
  expect(container.querySelector(".tl-stats")).toBeNull();
});

test("计划变体：react 第 2 轮（模型复盘 + 模型自主追加 + thought + 时间窗）；非 react 第 2 轮；模型规划芯片", () => {
  const { container, rerender } = render(
    <TracePanel
      tl={[ev("plan", planOf({
        round: 2, source: "react", thought: "证据不足，补充检索",
        time_window: { label: "2019 年起", mode: "since" },
      }))]}
      busy={false} final={null} />,
  );
  let head = container.querySelector(".tl-round-head")!;
  expect(head.textContent).toContain("模型复盘 · 第 2 轮计划");
  expect(head.querySelector(".badge.ok")!.textContent).toBe("模型自主追加");
  expect(head.querySelector(".badge.time-chip")!.textContent).toContain("时间窗 2019 年起");
  expect(head.querySelector(".chip.accent")).toBeNull();
  const thought = [...container.querySelectorAll(".tl-round .kv")].find((e) => e.textContent!.startsWith("模型："))!;
  expect(thought.textContent).toBe("模型：证据不足，补充检索");
  expect(thought.getAttribute("title")).toBe("证据不足，补充检索");

  rerender(<TracePanel tl={[ev("plan", planOf({ round: 2 }))]} busy={false} final={null} />);
  head = container.querySelector(".tl-round-head")!;
  expect(head.textContent).toContain("补检索 · 第 2 轮计划");
  expect(head.querySelector(".badge.warn")!.textContent).toBe("证据不足→补检索");
  expect(container.querySelector(".tl-round .kv")!.textContent).toBe("2 步");

  rerender(<TracePanel tl={[ev("plan", planOf({ source: "model" }))]} busy={false} final={null} />);
  head = container.querySelector(".tl-round-head")!;
  expect(head.textContent).toContain("检索计划");
  expect(head.querySelector(".chip.accent")!.textContent).toBe("模型规划");
  expect(head.querySelector(".badge.time-chip")).toBeNull();
  expect(container.querySelector(".tl-round .kv")!.textContent).toBe("2 步");
});

test("计划外工具：无 step_id 直调生成独立工具行（运行中自动展开）；未知 step_id 也能被后续结果点亮", () => {
  const { container } = render(
    <TracePanel
      tl={[
        ev("tool_call", callOf({ step_id: undefined, tool: "get_meta", args: { paper_id: "p1" }, decision: "rule" })),
        ev("tool_call", callOf({ step_id: "ghost", tool: "align_dimension", args: {}, decision: "rule" })),
        ev("tool_result", resultOf({ step_id: "ghost", summary: "对齐 2 维", refs: [], elapsed_ms: 7 })),
      ]}
      busy={false} final={null} />,
  );
  const steps = [...container.querySelectorAll(".tl-step")];
  expect(steps.length).toBe(2);
  const first = steps[0].querySelector(".tl-step-head")!;
  expect(first.querySelector(".tl-step-title")!.textContent).toBe("get_meta");
  expect(first.querySelector(".chip")!.textContent).toBe("get_meta");
  expect(first.querySelector(".kv")!.textContent).toBe("执行中");
  expect(first.getAttribute("aria-expanded")).toBe("true");
  expect(steps[0].querySelector(".tl-step-detail")!.textContent).toContain('"paper_id": "p1"');

  const second = steps[1].querySelector(".tl-step-head")!;
  expect(second.querySelector(".tl-step-title")!.textContent).toBe("align_dimension");
  expect(second.querySelector(".kv")!.textContent).toBe("完成 · 7ms");
});

test("trace 卡片：router / executor_fuse(+evidence 回填) / recover(改写) / responder 渲染，未知节点忽略；无 evidence 时通道回落 bm25", () => {
  const hits = [
    { chunk_id: "c1", paper_id: "p1", page: 1, section_path: "1", score: 1, text: "a" },
    { chunk_id: "c2", paper_id: "p1", page: 2, section_path: "2", score: 0.8, text: "b" },
  ];
  const tl: TLEvent[] = [
    ev("trace", cardOf("router", { summary: "单篇问答" })),
    ev("trace", cardOf("executor_fuse", { summary: "融合 5 块" })),
    ev("evidence", { channels: ["dense", "bm25"], bm25_count: 2, dense_count: 3, hits }),
    ev("trace", cardOf("recover", {
      title: "查询改写", summary: "重写 1 个查询", payload: { rewrites: { q1: "q1 改写" } },
    })),
    ev("trace", cardOf("responder", { summary: "生成 300 字" })),
    ev("trace", cardOf("planner", { summary: "不应出现的卡片" })),
  ];
  const { container, rerender } = render(<TracePanel tl={tl} busy={false} final={null} />);
  const text = container.querySelector(".trace-body")!.textContent!;
  expect(text).toContain("意图识别 · 单篇问答");
  expect(text).toContain("证据融合 · 融合 5 块");
  expect(text).toContain("命中 2 块 · 通道 dense+bm25");
  expect(text).toContain("查询改写");
  expect(text).toContain("重写 1 个查询");
  expect(text).toContain("改写：q1 → q1 改写");
  expect(text).toContain("生成回答 · 生成 300 字");
  expect(text).not.toContain("不应出现的卡片");

  rerender(<TracePanel
    tl={[
      ev("evidence", { channels: ["dense"], bm25_count: 0, dense_count: 0, hits: [] }),
      ev("trace", cardOf("executor_fuse", { summary: "空融合" })),
      ev("evidence", { channels: [], bm25_count: 0, dense_count: 0, hits: [] }),
    ]}
    busy={false} final={null} />);
  const t2 = container.querySelector(".trace-body")!.textContent!;
  expect(t2).toContain("命中 0 块 · 通道 bm25");
});

test("verifier 三分支：pass 一行摘要；partial 部分覆盖警示；insufficient 证据不足并提示补检索", () => {
  const tl: TLEvent[] = [
    ev("verifier", { verdict: "pass", missing: [], evidence_count: 3, action: "respond" } as VerifierEvent),
    ev("verifier", { verdict: "partial", missing: ["方法", "实验"], evidence_count: 2, action: "recover" } as VerifierEvent),
    ev("verifier", { verdict: "insufficient", missing: [], evidence_count: 0, action: "recover" } as VerifierEvent),
  ];
  const { container } = render(<TracePanel tl={tl} busy={false} final={null} />);
  const text = container.querySelector(".trace-body")!.textContent!;
  expect(text).toContain("证据校验 · 通过 · 3 块覆盖全部检索面");
  expect(text).toContain("部分覆盖");
  expect(text).toContain("缺面补检索 · 已覆盖面照常作答");
  expect(text).toContain("2 个检索面暂缺证据：方法、实验（补检索无果将如实标注「文档未明确说明」）");
  expect(text).toContain("证据不足");
  expect(text).toContain("触发补检索");
  expect(text).toContain("缺少 0 个检索面：—");
  const alerts = container.querySelectorAll(".verifier-alert");
  expect(alerts.length).toBe(2);
  expect(alerts[0].classList.contains("recover")).toBe(true);
  expect(alerts[0].querySelector(".tl-dot.tl-warn")).toBeTruthy();
  expect(alerts[1].querySelector(".tl-dot.tl-fail")).toBeTruthy();
});

test("证据包分页：锚点按自然序（E1/E2/E10）排列，年份/超窗/有新版/被更晚引用芯片齐全，点击回调 (eid, anchor)", () => {
  const anchors = {
    E10: anchorOf({ page: 10, section_path: "5", paper_label: "P10", cited_by_newer: 3 }),
    E2: anchorOf({
      page: 2, section_path: "1", paper_label: "P2", year: 2020,
      in_window: false, superseded_by: "p9", cited_by_newer: 2,
    }),
    E1: anchorOf({ page: 1, section_path: "0", paper_label: "P1", year: null }),
  };
  const onEvidence = vi.fn();
  const { container, getByRole } = render(
    <TracePanel tl={[]} busy={false} final={finalOf({ anchors })} onEvidence={onEvidence} />,
  );
  const evTab = getByRole("button", { name: "证据包 3" });
  fireEvent.click(evTab);
  const rows = [...container.querySelectorAll(".ev-row")];
  expect(rows.length).toBe(3);
  expect(rows.map((r) => r.getAttribute("title"))).toEqual([
    "第 1 页 · §0", "第 2 页 · §1", "第 10 页 · §5",
  ]);
  expect(rows.map((r) => [...r.querySelectorAll(".chip")].map((c) => c.textContent))).toEqual([
    ["E1"],
    ["E2", "2020", "超窗", "有新版"],
    ["E10", "+3"],
  ]);
  expect(rows[1].querySelector(".ev-meta b")!.textContent).toBe("P2");
  expect(rows[1].querySelector(".ev-meta .kv")!.textContent).toBe("第 2 页 · §1");
  expect(rows[2].querySelectorAll(".chip")[1].getAttribute("title")).toBe("库内更晚论文引用了它");
  expect(rows[2].querySelectorAll(".chip")[1].className).not.toContain("warn");

  fireEvent.click(rows[1]);
  expect(onEvidence).toHaveBeenCalledWith("E2", anchors.E2);
  fireEvent.click(rows[2]);
  expect(onEvidence).toHaveBeenCalledWith("E10", anchors.E10);
});

test("证据包：未传 onEvidence 时行按钮 disabled（不可点）；无锚点时 tab 不带计数", () => {
  const { container, getByRole, rerender } = render(
    <TracePanel tl={[]} busy={false}
      final={finalOf({ anchors: { E1: anchorOf() } })} />,
  );
  fireEvent.click(getByRole("button", { name: "证据包 1" }));
  const row = container.querySelector(".ev-row") as HTMLButtonElement;
  expect(row.disabled).toBe(true);
  expect(row.querySelector(".ev-caret")).toBeTruthy();

  rerender(<TracePanel tl={[]} busy={false} final={finalOf({ anchors: {} })} />);
  expect(screen.getByRole("button", { name: "证据包" })).toBeTruthy();
  expect(container.querySelector(".ev-pane")!.textContent)
    .toContain("回答完成后，这里列出全部 [E#] 证据锚点——点击直达原文。");
});

test("论断分页：四态徽章、长文本截断 96 字、支撑条数，仅在有论断时显示尾注", () => {
  const claims: Claim[] = [
    {
      text: "短论断", status: "supported",
      support: [{ eid: "E1", page: 2, section_path: "1", chunk_id: "c1", quote: "q" }],
    },
    { text: "长" + "x".repeat(120), status: "needs_check", support: [] },
    { text: "未涉及论断", status: "absent", support: [] },
    { text: "未验证论断", status: "unsupported", support: [] },
  ];
  const { container, getByRole } = render(
    <TracePanel tl={[]} busy={false} final={finalOf({ claims })} />,
  );
  fireEvent.click(getByRole("button", { name: "论断 4" }));
  const rows = [...container.querySelectorAll(".claim-mini-row")];
  expect(rows.length).toBe(4);
  expect(rows.map((r) => r.querySelector(".badge")!.textContent)).toEqual([
    "已验证", "需核对", "未涉及", "未验证",
  ]);
  expect(rows[0].querySelector(".claim-mini-text")!.textContent).toBe("短论断");
  const longText = rows[1].querySelector(".claim-mini-text")!.textContent!;
  expect(longText.length).toBe(97);
  expect(longText.endsWith("…")).toBe(true);
  expect(rows[0].querySelector(".kv")!.textContent).toBe("1 条支撑");
  expect(rows[1].querySelector(".kv")!.textContent).toBe("");
  expect(container.querySelector(".trace-note")!.textContent)
    .toContain("L1-L4 逐条校验口径见回答内「逐论断溯源」展开块。");
});

test("论断分页：无 claims（或 final 为 null）时 tab 不带计数并显示空提示", () => {
  const { container, getByRole } = render(<TracePanel tl={[]} busy={false} final={null} />);
  fireEvent.click(getByRole("button", { name: "论断" }));
  expect(container.querySelector(".ev-pane")!.textContent)
    .toContain("回答完成后，这里逐条列出 ClaimTrace 校验的论断与结论。");
  expect(container.querySelector(".trace-note")).toBeNull();
});
