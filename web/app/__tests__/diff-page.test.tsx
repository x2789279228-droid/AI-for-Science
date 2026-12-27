/**
 * app/diff/[id]/page.tsx DiffLens 版本差异页冒烟测试。
 * 覆盖：useParams id + ?base= 传入 API；cached 路径渲染摘要/章节/段落高亮/数值与未变化折叠；
 * 缺少 base 参数与 getPaper 失败的错误态；非 cached 轮询至 done / error 的收口。
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { DiffPayload, DiffSection, Job, Paper } from "@/lib/api";

import DiffPage from "../diff/[id]/page";

const nav = vi.hoisted(() => ({ id: "t1", search: "?base=b1" }));
vi.mock("next/navigation", () => ({
  useParams: () => ({ id: nav.id }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));

const apiMocks = vi.hoisted(() => ({
  getPaper: vi.fn(),
  startVersionDiff: vi.fn(),
  fetchVersionDiff: vi.fn(),
}));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    getPaper: apiMocks.getPaper,
    startVersionDiff: apiMocks.startVersionDiff,
    fetchVersionDiff: apiMocks.fetchVersionDiff,
  };
});

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "b1", title: "旧版论文", arxiv_id: "", page_count: 10, supersedes: "",
  parsed: true, docir_path: "", created_at: 1, ...over,
});

const sectionOf = (over: Partial<DiffSection> = {}): DiffSection => ({
  status: "aligned", title: "章节", base_title: "", changed: 0, paras: [], ...over,
});

function payloadOf(): DiffPayload {
  return {
    sections: [
      sectionOf({ status: "added", title: "新增章节", target_page: 0 }),
      sectionOf({
        status: "aligned", title: "方法", base_title: "方法旧称", changed: 1,
        base_page: 0, target_page: 1,
        paras: [{
          op: "replaced", base: "旧句子甲", target: "新句子乙",
          hl: [{ a: [0, 1], b: [0, 1], tag: "eq" }],
          numbers: [{ direction: "removed", value: "0.5", section: "方法" }],
        }],
      }),
      sectionOf({ status: "aligned", title: "附录标题", changed: 0 }),
    ],
    numbers: [{ direction: "added", value: "3.14", section: "Method" }],
    summary: { bullets: [{ type: "change", text: "新增了方法章节" }], engine: "extractive" },
    stats: {
      sections_added: 1, sections_removed: 0, sections_changed: 0,
      paras_changed: 1, numbers_changed: 1,
    },
  };
}

const jobOf = (over: Partial<Job> = {}): Job => ({
  id: "j1", status: "done", progress: 1, message: "完成", ...over,
});

beforeEach(() => {
  nav.id = "t1";
  nav.search = "?base=b1";
  apiMocks.getPaper.mockReset().mockImplementation(async (id: string) =>
    paperOf({ id, title: id === "b1" ? "旧版论文" : "新版论文" }));
  apiMocks.startVersionDiff.mockReset().mockResolvedValue({ cached: true, job_id: null });
  apiMocks.fetchVersionDiff.mockReset().mockResolvedValue({
    diff_id: "d1", stats: payloadOf().stats, payload: payloadOf(),
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// cached 路径：id/base 传给 API，渲染标题、统计、摘要、章节差异/高亮/数值与未变化章节折叠。
test("diff 页：cached 路径按 id/base 取数并渲染差异载荷", async () => {
  const { container } = render(<DiffPage />);
  await waitFor(() => expect(apiMocks.fetchVersionDiff).toHaveBeenCalledWith("t1", "b1"));

  expect(apiMocks.getPaper.mock.calls).toEqual([["b1"], ["t1"]]);
  expect(apiMocks.startVersionDiff).toHaveBeenCalledWith("t1", "b1");
  await waitFor(() => expect(container.textContent).toContain("旧版《旧版论文》 → 新版《新版论文》"));
  expect(container.textContent).toContain("新增了方法章节");
  expect(container.textContent).toContain("抽取式摘要");
  expect(container.textContent).toContain("章节变更");
  expect(container.textContent).toContain("新增章节");
  expect(container.textContent).toContain("原：方法旧称");
  expect(container.textContent).toContain("1 处修改");
  expect(container.textContent).toContain("旧句子甲");
  expect(container.textContent).toContain("新句子乙");
  expect(container.querySelector(".hl-eq")!.textContent).toBe("旧");
  expect(container.textContent).toContain("数值变化（1）");
  expect(container.textContent).toContain("3.14");
  expect(container.textContent).toContain("@Method");

  // 未变化章节默认收起，点击展开
  expect(container.textContent).not.toContain("附录标题");
  fireEvent.click(screen.getByRole("button", { name: "展开未变化章节（1）" }));
  expect(container.textContent).toContain("附录标题");
  expect(screen.getByRole("button", { name: "收起未变化章节" })).toBeTruthy();
});

// 缺少 ?base=：直接给出错误提示，不发起任何 API 请求。
test("diff 页：缺少 base 参数显示错误且不请求 API", async () => {
  nav.search = "";
  render(<DiffPage />);
  expect(await screen.findByText("缺少 ?base= 旧版本 id")).toBeTruthy();
  expect(apiMocks.getPaper).not.toHaveBeenCalled();
  expect(apiMocks.startVersionDiff).not.toHaveBeenCalled();
});

// 论文详情拉取失败：错误消息展示在 alert 区，不进入启动差异。
test("diff 页：getPaper 失败显示错误消息", async () => {
  apiMocks.getPaper.mockRejectedValueOnce(new Error("论文拉取失败"));
  render(<DiffPage />);
  expect(await screen.findByText("论文拉取失败")).toBeTruthy();
  expect(apiMocks.startVersionDiff).not.toHaveBeenCalled();
  expect(screen.queryByText(/正在对齐章节并计算差异/)).toBeNull();
});

// 非 cached：轮询任务直到 done → 再取 payload 渲染（poll 请求带 no-store）。
test("diff 页：非 cached 任务轮询到 done 后拉取并渲染差异", async () => {
  apiMocks.startVersionDiff.mockResolvedValue({ cached: false, job_id: "j1" });
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true, status: 200, json: async () => jobOf({ status: "done", progress: 1, message: "完成" }),
  });
  vi.stubGlobal("fetch", fetchMock);
  const { container } = render(<DiffPage />);

  await waitFor(() => expect(apiMocks.fetchVersionDiff).toHaveBeenCalledWith("t1", "b1"));
  expect(fetchMock).toHaveBeenCalledWith(expect.stringMatching(/\/api\/jobs\/j1$/), { cache: "no-store" });
  await waitFor(() => expect(container.textContent).toContain("新增了方法章节"));
});

// 非 cached：任务终态 error → 显示任务消息并停止轮询（不再调用 fetchVersionDiff）。
test("diff 页：轮询任务 error 显示失败消息", async () => {
  apiMocks.startVersionDiff.mockResolvedValue({ cached: false, job_id: "j2" });
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true, status: 200, json: async () => jobOf({ id: "j2", status: "error", progress: 0.3, message: "差异失败原因" }),
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<DiffPage />);

  expect(await screen.findByText("差异失败原因")).toBeTruthy();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(apiMocks.fetchVersionDiff).not.toHaveBeenCalled();
});
