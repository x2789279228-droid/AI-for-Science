/**
 * app/discover/page.tsx 检索发现页冒烟测试。
 * 覆盖：四区 tabs 切换与 aria-pressed / useDiscover(zone) 入参；
 * 搜索区输入/检索/auto 勾选/示例词/results 行（未解析标注、下载态、复现仓库）；
 * 追踪区 trackMsg 通道（含 A5 的「已下载，但移除追踪项失败」提示）与订阅/条目操作；
 * 推荐区渲染与赞踩/重新生成；参考文献区过滤 chip。
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { ArxivEntry, MultiEntry, Recommendation, TrackedItem, TrackingSub } from "@/lib/api";

import DiscoverPage from "../discover/page";

const hookState = vi.hoisted(() => ({
  value: {} as Record<string, unknown>,
  zones: [] as string[],
}));
vi.mock("@/features/discover/useDiscover", () => ({
  useDiscover: (zone: string) => {
    hookState.zones.push(zone);
    return hookState.value;
  },
}));

const entryOf = (over: Partial<MultiEntry> = {}): MultiEntry => ({
  title: "Resolved Paper", authors: ["A", "B"], year: 2024, venue: "NeurIPS",
  doi: "", arxiv_id: "2401.1", citation_count: 42, abstract: "这是摘要内容，展示截断。",
  sources: ["arxiv", "s2"], resolved: true, ...over,
});

const subOf = (over: Partial<TrackingSub> = {}): TrackingSub => ({
  id: "ts1", name: "线性注意力", query_type: "keyword", value: "linear attention",
  enabled: 1, new_count: 2, ...over,
});

const itemOf = (over: Partial<TrackedItem> = {}): TrackedItem => ({
  id: "item1", sub_id: "ts1", arxiv_id: "2402.1", title: "追踪到的论文",
  published: "2026-01-02", authors: [], status: "new", added_at: 1, ...over,
});

const recOf = (over: Partial<Recommendation> = {}): Recommendation => ({
  id: "r1", title: "推荐论文", arxiv_id: "2401.9",
  scores: { relevance: 0.8, recency: null }, reason: "与你的关键词高度相关", ...over,
});

/** useDiscover 返回面（缺省全空）。 */
function makeDiscover(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    papers: [],
    query: "", setQuery: vi.fn(), auto: false, setAuto: vi.fn(),
    phase: "idle", statusLine: "", entries: [], source: "",
    picked: "", dlState: null, finalPaper: "", repros: {}, reproBusy: false,
    run: vi.fn(), runAuto: vi.fn(), download: vi.fn(), loadRepro: vi.fn(),
    refsText: "", setRefsText: vi.fn(), refsBusy: false, refsNote: "",
    libRefs: null, hideCheap: true, setHideCheap: vi.fn(), visibleLibRefs: [],
    runRefs: vi.fn(), importLibRefs: vi.fn(),
    subs: [], items: [], subName: "", setSubName: vi.fn(),
    subValue: "", setSubValue: vi.fn(), subType: "keyword", setSubType: vi.fn(),
    trackMsg: "", addSub: vi.fn(), refreshTrack: vi.fn(), delSub: vi.fn(),
    dismissItem: vi.fn(), ingestTracked: vi.fn(),
    recs: [], recNote: "", recBusy: false, voted: {}, loadRecs: vi.fn(), vote: vi.fn(),
    ...over,
  };
}

beforeEach(() => {
  hookState.zones = [];
  hookState.value = makeDiscover();
});

afterEach(() => {
  vi.restoreAllMocks();
});

// 默认搜索区：标题/四个 tabs（默认第一项 aria-pressed）/输入与检索/auto 勾选/示例词按钮。
test("discover 页：搜索区渲染、输入与检索/示例词/auto 交互", () => {
  const setQuery = vi.fn();
  const setAuto = vi.fn();
  const run = vi.fn();
  hookState.value = makeDiscover({ setQuery, setAuto, run });
  render(<DiscoverPage />);

  expect(screen.getByRole("heading", { name: "检索 · 追踪 · 推荐" })).toBeTruthy();
  const tabs = screen.getAllByRole("button").filter((b) => /^[①②③④]/.test(b.textContent || ""));
  expect(tabs.map((b) => b.textContent)).toEqual([
    "① 多源搜索", "② 参考文献下钻", "③ arXiv 追踪", "④ 个性化推荐",
  ]);
  expect(tabs[0].getAttribute("aria-pressed")).toBe("true");
  expect(tabs[1].getAttribute("aria-pressed")).toBe("false");
  expect(hookState.zones).toContain("search");

  expect(screen.getByRole("heading", { name: "多源搜索" })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("研究方向检索"), { target: { value: "mamba" } });
  expect(setQuery).toHaveBeenCalledWith("mamba");
  fireEvent.click(screen.getByRole("button", { name: "多源检索" }));
  expect(run).toHaveBeenCalledWith();

  fireEvent.click(screen.getByRole("checkbox"));
  expect(setAuto).toHaveBeenCalledWith(true);
  fireEvent.click(screen.getByText("linear attention Mamba"));
  expect(run).toHaveBeenCalledWith("linear attention Mamba");
});

// 搜索区结果行：已解析/未解析标注、作者/来源/被引/复现评分片、选中态与下载/查复现回调、离线回放提示。
test("discover 页：搜索结果行、未解析标注、下载态与离线回放提示", () => {
  const download = vi.fn();
  const loadRepro = vi.fn();
  const resolved = entryOf();
  const unresolved = entryOf({
    title: "Raw Title", authors: [], arxiv_id: "", sources: ["s2"], resolved: false,
    citation_count: null, abstract: "",
  });
  hookState.value = makeDiscover({
    phase: "done", statusLine: "已有结果", source: "cache_offline", finalPaper: "p9",
    entries: [resolved, unresolved], picked: "2401.1",
    dlState: { key: "2401.1", msg: "下载中…" },
    repros: { "2401.1": [{ repo: "x/y", stars: 12, license: "MIT", url: "u", pushed_at: "", repro_score: 3 }] },
    download, loadRepro,
  });
  const { container } = render(<DiscoverPage />);

  expect(screen.getByText("已有结果")).toBeTruthy();
  expect(screen.getByText("离线回放 · tool_cache（联网后自动恢复）")).toBeTruthy();
  expect(screen.getByRole("link", { name: /打开阅读器/ }).getAttribute("href")).toBe("/reader/p9");
  expect(screen.getByRole("link", { name: /去提问/ }).getAttribute("href")).toBe("/chat");

  expect(screen.getByText("Resolved Paper")).toBeTruthy();
  expect(screen.getByText("A · B")).toBeTruthy();
  expect(screen.getByText("被引 42")).toBeTruthy();
  expect(screen.getByText("x/y · 复现风险分 3")).toBeTruthy();
  expect(screen.getByText("下载中…")).toBeTruthy();
  const selectedBtn = screen.getByRole("button", { name: "已选择" });
  expect(selectedBtn.classList.contains("ds-on")).toBe(true);
  fireEvent.click(selectedBtn);
  expect(download).toHaveBeenCalledWith(resolved);

  expect(screen.getByText("Raw Title")).toBeTruthy();
  expect(screen.getByText("未解析（如实标注，不冒充）")).toBeTruthy();
  expect(container.querySelector(".ds-row-soft")).toBeTruthy();
  const reproBtn = screen.getAllByRole("button", { name: "查复现风险" });
  expect(reproBtn).toHaveLength(2);
  fireEvent.click(reproBtn[0]);
  expect(loadRepro).toHaveBeenCalledWith("2401.1", "Resolved Paper");
});

// 追踪区：tab 切换、trackMsg 提示通道（A5 的「已下载，但移除追踪项失败」文案）、订阅/条目操作。
test("discover 页：追踪区渲染 trackMsg 与订阅/条目/表单交互", () => {
  const addSub = vi.fn();
  const refreshTrack = vi.fn();
  const delSub = vi.fn();
  const dismissItem = vi.fn();
  const ingestTracked = vi.fn();
  const setSubName = vi.fn();
  const setSubValue = vi.fn();
  const setSubType = vi.fn();
  const item = itemOf();
  hookState.value = makeDiscover({
    trackMsg: "已下载，但移除追踪项失败：网络错误",
    subs: [subOf()], items: [item],
    addSub, refreshTrack, delSub, dismissItem, ingestTracked,
    subName: "", setSubName, subValue: "", setSubValue, subType: "keyword", setSubType,
  });
  render(<DiscoverPage />);

  const trackTab = screen.getByRole("button", { name: "③ arXiv 追踪" });
  fireEvent.click(trackTab);
  expect(trackTab.getAttribute("aria-pressed")).toBe("true");
  expect(hookState.zones).toContain("track");
  expect(screen.getByRole("heading", { name: "arXiv 动态追踪（Sickle OAI-PMH / Atom 双通道）" })).toBeTruthy();
  expect(screen.getByText("已下载，但移除追踪项失败：网络错误")).toBeTruthy();

  const subChip = screen.getByText(/线性注意力（linear attention）· 新 2/);
  expect(subChip).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "删除订阅 线性注意力" }));
  expect(delSub).toHaveBeenCalledWith("ts1");

  expect(screen.getByText("追踪到的论文")).toBeTruthy();
  expect(screen.getByText("2402.1")).toBeTruthy();
  expect(screen.getByText("2026-01-02")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "下载并解析" }));
  expect(ingestTracked).toHaveBeenCalledWith(item);
  fireEvent.click(screen.getByRole("button", { name: "忽略" }));
  expect(dismissItem).toHaveBeenCalledWith("item1");

  fireEvent.change(screen.getByLabelText("订阅名"), { target: { value: "新订阅" } });
  expect(setSubName).toHaveBeenCalledWith("新订阅");
  fireEvent.change(screen.getByLabelText("订阅值"), { target: { value: "attention" } });
  expect(setSubValue).toHaveBeenCalledWith("attention");
  fireEvent.change(screen.getByDisplayValue("关键词"), { target: { value: "category" } });
  expect(setSubType).toHaveBeenCalledWith("category");
  fireEvent.click(screen.getByRole("button", { name: "订阅" }));
  expect(addSub).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "立即刷新" }));
  expect(refreshTrack).toHaveBeenCalledTimes(1);
});

// 追踪区空条目，推荐区：空态/推荐列表/评分片/理由与赞踩、重新生成；空追踪提示同步断言。
test("discover 页：推荐区渲染与赞踩/重新生成，追踪空条目提示", () => {
  const loadRecs = vi.fn();
  const vote = vi.fn();
  hookState.value = makeDiscover({
    recs: [recOf()], recNote: "已生成 1 条", loadRecs, vote,
  });
  const view = render(<DiscoverPage />);

  fireEvent.click(screen.getByRole("button", { name: "④ 个性化推荐" }));
  expect(hookState.zones).toContain("rec");
  expect(screen.getByRole("heading", { name: "个性化推荐（本地库画像 · 可解释打分）" })).toBeTruthy();
  expect(screen.getByText("已生成 1 条")).toBeTruthy();
  expect(screen.getByText("推荐论文")).toBeTruthy();
  expect(screen.getByText(/与你的关键词高度相关/)).toBeTruthy();
  expect(screen.getByText("relevance 0.8")).toBeTruthy();
  expect(screen.getByText("recency N/A")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /有用/ }));
  expect(vote).toHaveBeenCalledWith(recOf(), 1);
  fireEvent.click(screen.getByRole("button", { name: /不相关/ }));
  expect(vote).toHaveBeenCalledWith(recOf(), -1);
  fireEvent.click(screen.getByRole("button", { name: "重新生成推荐" }));
  expect(loadRecs).toHaveBeenCalledWith(true);
  view.unmount();

  // 空推荐提示
  hookState.value = makeDiscover({ recs: [], recBusy: false });
  render(<DiscoverPage />);
  fireEvent.click(screen.getByRole("button", { name: "④ 个性化推荐" }));
  expect(screen.getByText(/暂无推荐——先到「arXiv 追踪」添加订阅并刷新/)).toBeTruthy();
});

// 参考文献下钻区：库内导入过滤 chip 文案与切换回调；空追踪条提示（切到追踪区观察）。
test("discover 页：参考文献区过滤 chip 与追踪空条目提示", () => {
  const setHideCheap = vi.fn();
  const e1 = entryOf({ title: "实质文献", arxiv_id: "2401.7" });
  hookState.value = makeDiscover({
    libRefs: { entries: [e1], quality: { 0: { cls: "substantive", weight: 0.8, mention_count: 2, examples: [] } } },
    visibleLibRefs: [{ entry: e1, refIdx: 0 }], hideCheap: true, setHideCheap,
    refsNote: "解析完成", subs: [], items: [],
  });
  render(<DiscoverPage />);
  fireEvent.click(screen.getByRole("button", { name: "② 参考文献下钻" }));
  expect(hookState.zones).toContain("refs");
  expect(screen.getByRole("heading", { name: "参考文献列表下钻" })).toBeTruthy();
  expect(screen.getByText("解析完成")).toBeTruthy();
  expect(screen.getByText("实质文献")).toBeTruthy();
  expect(screen.getByText("实质")).toBeTruthy();
  expect(screen.getByText("2401.7")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "已自动剔除 0 条凑数引用（点击恢复）" }));
  expect(setHideCheap).toHaveBeenCalledWith(expect.any(Function));
  const fn = setHideCheap.mock.calls[0][0] as (v: boolean) => boolean;
  expect(fn(true)).toBe(false);

  fireEvent.click(screen.getByRole("button", { name: "③ arXiv 追踪" }));
  expect(screen.getByText(/暂无新条目——添加订阅后点「立即刷新」/)).toBeTruthy();
});
