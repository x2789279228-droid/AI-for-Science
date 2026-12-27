/**
 * app/copilot/page.tsx 写作/可视化 Copilot 页冒烟测试（选做项）。
 * 覆盖：默认写作页渲染与四个功能 tab（aria-pressed 与入参传给 useCopilot）；
 * 四区 tab 切换渲染对应标题；写作区输入/选文/生成按钮/导出与白名单审计/guardrail 文案。
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { Paper, WritingOut } from "@/lib/api";

import CopilotPage from "../copilot/page";

const hookState = vi.hoisted(() => ({
  cp: {} as Record<string, unknown>,
  v6: {} as Record<string, unknown>,
  tabs: [] as string[],
  emit: vi.fn(),
}));
vi.mock("@/features/copilot/useCopilot", () => ({
  useCopilot: (tab: string) => {
    hookState.tabs.push(tab);
    return hookState.cp;
  },
}));
vi.mock("@/features/copilot/useWritingV6", () => ({
  useWritingV6: () => hookState.v6,
  coverageLine: () => "",
  sectionBadge: () => ({ tone: "gray", label: "待写", tip: "" }),
}));
vi.mock("@/lib/island", () => ({ useIsland: () => ({ emit: hookState.emit }) }));
vi.mock("@/components/ShellContext", () => ({ useShell: () => ({ theme: "light" }) }));

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "论文A", arxiv_id: "", page_count: 1, supersedes: "",
  parsed: true, docir_path: "", created_at: 1, ...over,
});

function makeCp(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    papers: [], idea: "", setIdea: vi.fn(), picked: [], setPicked: vi.fn(),
    writing: null, writeNote: "", busy: false, runWriting: vi.fn(), exportWriting: vi.fn(),
    datasets: [], dsId: "", setDsId: vi.fn(), chart: null, chartType: "bar", setChartType: vi.fn(),
    xCol: "", setXCol: vi.fn(), yCols: [], setYCols: vi.fn(), vizNote: "",
    uploadCsv: vi.fn(), runChart: vi.fn(),
    zhText: "", setZhText: vi.fn(), enOut: "", trNote: "", runTranslate: vi.fn(),
    archDesc: "", setArchDesc: vi.fn(), diagram: null, dgNote: "", dgGuardrail: null, runDiagram: vi.fn(),
    ...over,
  };
}

function makeV6(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    idea: "", setIdea: vi.fn(), picked: [], setPicked: vi.fn(),
    plan: null, draft: null, busy: false, note: "",
    planWriting: vi.fn(), confirmAndDraft: vi.fn(), resumeDraft: vi.fn(),
    exportMd: vi.fn(), reset: vi.fn(), ...over,
  };
}

const writingOf = (over: Partial<WritingOut> = {}): WritingOut => ({
  outline: {}, sections: [], content_md: "", guardrails: [],
  references: { used: [], unused_count: 0, whitelist_size: 0 },
  ...over,
});

beforeEach(() => {
  hookState.tabs = [];
  hookState.emit.mockReset();
  hookState.cp = makeCp();
  hookState.v6 = makeV6();
});

afterEach(() => {
  vi.restoreAllMocks();
});

// 默认写作 tab：页头/tabs/两块写作卡渲染，未选论文时生成按钮禁用；useCopilot 收到 "write"。
test("copilot 页：默认写作区域与四个功能 tab 渲染", () => {
  render(<CopilotPage />);
  expect(screen.getByRole("heading", { name: "Copilot" })).toBeTruthy();
  expect(screen.getByText("无幻觉写作 · 数据可视化 · 学术翻译")).toBeTruthy();
  const tabs = screen.getAllByRole("button").filter((b) => /^[①②③④]/.test(b.textContent || ""));
  expect(tabs.map((b) => b.textContent)).toEqual([
    "① 论文框架", "② CSV 可视化", "③ 中→英学术翻译", "④ 拓扑图脚本",
  ]);
  expect(tabs[0].getAttribute("aria-pressed")).toBe("true");
  expect(hookState.tabs).toContain("write");
  expect(screen.getByRole("heading", { name: "无幻觉论文框架" })).toBeTruthy();
  expect(screen.getByRole("heading", { name: /V6 可验证写作（提纲确认 → 分节起草 → 每节覆盖）/ })).toBeTruthy();
  expect((screen.getByLabelText("研究主题") as HTMLInputElement).value).toBe("");
  expect((screen.getByLabelText("研究主题（V6）") as HTMLInputElement).value).toBe("");
  expect(screen.getByRole("button", { name: "生成论文框架" }).hasAttribute("disabled")).toBe(true);
  expect(screen.getByRole("button", { name: "生成提纲" }).hasAttribute("disabled")).toBe(true);
  expect(screen.getAllByText("已选 0 篇证据论文")).toHaveLength(2);   // V1 写作 + V6 写作各一处
});

// 四个功能 tab 切换：对应 heading 渲染，aria-pressed 更新，useCopilot 依次收到 viz/translate/diagram。
test("copilot 页：tab 切换渲染各功能区并把 tab 传给 useCopilot", () => {
  render(<CopilotPage />);

  fireEvent.click(screen.getByRole("button", { name: "② CSV 可视化" }));
  expect(screen.getByRole("button", { name: "② CSV 可视化" }).getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByRole("heading", { name: "CSV 数据可视化" })).toBeTruthy();
  expect(hookState.tabs).toContain("viz");

  fireEvent.click(screen.getByRole("button", { name: "③ 中→英学术翻译" }));
  expect(screen.getByRole("heading", { name: "中 → 英学术翻译" })).toBeTruthy();
  expect((screen.getByLabelText("中文原文") as HTMLTextAreaElement).value).toBe("");
  expect(hookState.tabs).toContain("translate");

  fireEvent.click(screen.getByRole("button", { name: "④ 拓扑图脚本" }));
  expect(screen.getByRole("heading", { name: "架构拓扑图脚本" })).toBeTruthy();
  expect((screen.getByLabelText("架构描述") as HTMLTextAreaElement).value).toBe("");
  expect(hookState.tabs).toContain("diagram");

  fireEvent.click(screen.getByRole("button", { name: "① 论文框架" }));
  expect(screen.getByRole("heading", { name: "无幻觉论文框架" })).toBeTruthy();
});

// 写作区：研究主题输入、论文勾选、生成/导出回调；已生成结果渲染章节/白名单审计/guardrail/引用不足提示。
test("copilot 页：写作区输入/选文/生成导出与结果审计渲染", () => {
  const setIdea = vi.fn();
  const setPicked = vi.fn();
  const runWriting = vi.fn();
  const exportWriting = vi.fn();
  hookState.cp = makeCp({
    papers: [paperOf()], picked: ["p1"], idea: "旧主题", setIdea, setPicked,
    runWriting, exportWriting, writeNote: "构建 References 白名单…",
    writing: writingOf({
      sections: [
        { title: "Abstract", content: "摘要正文", cited_refs: [], deterministic: true, evidence_count: 2 },
        { title: "Method", content: "方法正文", cited_refs: [1], evidence_count: 3 },
      ],
      references: {
        used: [{ ref_id: 1, title: "文献标题甲", authors: "作者A", year: 2024, venue: "Venue", arxiv_id: "", doi: "" }],
        unused_count: 2, whitelist_size: 3,
      },
      guardrails: ["refs_underused:2"],
    }),
  });
  const { container } = render(<CopilotPage />);

  const ideaInput = screen.getByLabelText("研究主题") as HTMLInputElement;
  expect(ideaInput.value).toBe("旧主题");
  fireEvent.change(ideaInput, { target: { value: "新主题" } });
  expect(setIdea).toHaveBeenCalledWith("新主题");

  const checkbox = container.querySelector(".cp-picks input[type='checkbox']") as HTMLInputElement;
  expect(checkbox.checked).toBe(true);
  fireEvent.click(checkbox);
  expect(setPicked).toHaveBeenCalledWith(expect.any(Function));
  const updater = setPicked.mock.calls[0][0] as (prev: string[]) => string[];
  expect(updater(["p1"])).toEqual([]);
  expect(updater([])).toEqual(["p1"]);

  expect(screen.getByText("已选 1 篇证据论文")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "生成论文框架" }));
  expect(runWriting).toHaveBeenCalledTimes(1);
  expect(screen.getByText("构建 References 白名单…")).toBeTruthy();

  // 结果区：章节、代码组装标记、证据不足、审计与 guardrail 提示
  expect(screen.getByRole("heading", { name: /Abstract/ })).toBeTruthy();
  expect(screen.getByText("代码组装 · 0 编造")).toBeTruthy();
  expect(screen.getByText("证据不足")).toBeTruthy();
  expect(screen.getByText("摘要正文")).toBeTruthy();
  expect(container.textContent).toContain("白名单审计：正文引用 1 / 白名单 3 条（未引用 2 条备选）");
  expect(screen.getByText("[R1] 文献标题甲")).toBeTruthy();
  expect(container.textContent).toContain("引用不足，已如实标注：正文实际引用 2 条");
  expect(container.textContent).toContain("refs_underused:2");

  fireEvent.click(screen.getByRole("button", { name: "导出 MD" }));
  expect(exportWriting).toHaveBeenCalledWith("md");
  fireEvent.click(screen.getByRole("button", { name: "导出 HTML" }));
  expect(exportWriting).toHaveBeenCalledWith("html");
});
