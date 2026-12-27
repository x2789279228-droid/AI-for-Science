/**
 * app/library/page.tsx 文献库页冒烟测试。
 * 覆盖：空库（学术/普通双模式文案）；上传队列进行中（上传/解析进度 + notice）；
 * 列表失败态与重试；取消解析任务按正确 jobId 调用并在失败时被 catch（console.error 留痕、页面不崩）。
 * useLibrary 以可控桩替代；PaperRow / ConfirmDialog 走真实组件。
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { Job, Paper } from "@/lib/api";

import LibraryPage from "../library/page";

const shellState = vi.hoisted(() => ({ docMode: "scholar" as "scholar" | "general" }));
vi.mock("@/components/ShellContext", () => ({
  useShell: () => ({ docMode: shellState.docMode }),
}));

const libState = vi.hoisted(() => ({ value: {} as Record<string, unknown> }));
vi.mock("@/features/library/useLibrary", () => ({
  useLibrary: () => libState.value,
}));

const apiMocks = vi.hoisted(() => ({ cancelJob: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, cancelJob: apiMocks.cancelJob };
});

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "论文甲", arxiv_id: "", page_count: 5, supersedes: "",
  parsed: false, docir_path: "", created_at: 1, ...over,
});

const jobOf = (over: Partial<Job> = {}): Job => ({
  id: "j1", status: "running", progress: 0.4, message: "解析中", ...over,
});

/** 页面所需的 useLibrary 返回面（缺省为空库）。 */
function makeLib(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    papers: [], archived: [], families: [],
    grouped: { groups: [], singles: [] },
    jobs: {}, paperJob: {}, queue: [], notice: "",
    dragging: false, setDragging: vi.fn(), busyId: "",
    collapsedFams: {}, setCollapsedFams: vi.fn(),
    renameId: "", renameText: "", setRenameText: vi.fn(),
    fileRef: { current: null },
    upload: vi.fn(), onDrop: vi.fn(), decide: vi.fn(), diffHref: vi.fn(),
    startRename: vi.fn(), cancelRename: vi.fn(), confirmRename: vi.fn(), rowActions: vi.fn(),
    restore: vi.fn(), removeArchived: vi.fn(),
    listFailed: false, retryList: vi.fn(),
    ...over,
  };
}

beforeEach(() => {
  shellState.docMode = "scholar";
  apiMocks.cancelJob.mockReset();
  libState.value = makeLib();
});

afterEach(() => {
  vi.restoreAllMocks();
});

// 学术模式空库：页头与空态文案；无列表失败条。
test("library 页：学术模式空库显示空态文案", () => {
  render(<LibraryPage />);
  expect(screen.getByRole("heading", { name: "文献库" })).toBeTruthy();
  expect(screen.getByText("上传论文 PDF")).toBeTruthy();
  expect(screen.getByText("已入库（0）")).toBeTruthy();
  expect(screen.getByText("暂无论文，先上传一份 PDF。")).toBeTruthy();
  expect(screen.queryByTestId("library-list-error")).toBeNull();
});

// 普通模式空库：文案切换为文档库/上传文档 PDF/暂无文档，且上传区无学术同族提示。
test("library 页：普通模式空库文案", () => {
  shellState.docMode = "general";
  render(<LibraryPage />);
  expect(screen.getByRole("heading", { name: "文档库" })).toBeTruthy();
  expect(screen.getByText("上传文档 PDF")).toBeTruthy();
  expect(screen.getByText("暂无文档，先上传一份 PDF。")).toBeTruthy();
  expect(screen.getByText(/教材 \/ 讲义 \/ 报告/)).toBeTruthy();
});

// 上传/解析队列：上传中与解析中两种态展示名称、状态文字、进度条宽度，notice 提示渲染。
test("library 页：上传/解析队列进行中与 notice 提示", () => {
  libState.value = makeLib({
    queue: [
      { key: "q1", name: "上传中.pdf", frac: 0.3, phase: "uploading", message: "上传中 30%" },
      { key: "q2", name: "解析中.pdf", frac: 1, phase: "parsing", message: "排队解析…", jobId: "j1" },
      { key: "q3", name: "失败.pdf", frac: 1, phase: "error", message: "网络错误" },
    ],
    jobs: { j1: jobOf({ progress: 0.5 }) },
    notice: "已有 2 个任务在队列中",
  });
  const { container } = render(<LibraryPage />);
  expect(screen.getByText("上传中.pdf")).toBeTruthy();
  expect(screen.getByText("解析中.pdf")).toBeTruthy();
  expect(screen.getByText("排队解析…")).toBeTruthy();
  expect(screen.getByText("失败：网络错误")).toBeTruthy();
  expect(screen.getByText("已有 2 个任务在队列中")).toBeTruthy();
  const bars = [...container.querySelectorAll(".queue-item .progress div")] as HTMLElement[];
  expect(bars.map((b) => b.style.width)).toEqual(["30%", "50%"]);
  const uploading = container.querySelector(".queue-item.uploading")!;
  expect(uploading.querySelector(".queue-name")!.textContent).toBe("上传中.pdf");
  expect(container.querySelector(".queue-item.error")).toBeTruthy();
});

// 列表失败态：显式错误条 + 重试按钮（不显示「暂无论文」误导空态）。
test("library 页：列表失败显示错误条且重试按钮触发 retryList", () => {
  const retryList = vi.fn();
  libState.value = makeLib({ listFailed: true, retryList });
  render(<LibraryPage />);
  const err = screen.getByTestId("library-list-error");
  expect(err.textContent).toContain("文献列表不可用——请确认 API 已启动后");
  expect(screen.queryByText("暂无论文，先上传一份 PDF。")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  expect(retryList).toHaveBeenCalledTimes(1);
});

// 取消解析任务成功：PaperRow 的「取消」按 job 绑定（paperJob → job.id）调用 cancelJob。
test("library 页：点击取消任务以正确 jobId 调用 cancelJob", async () => {
  const paper = paperOf({ id: "p1", title: "论文甲" });
  apiMocks.cancelJob.mockResolvedValue(undefined);
  libState.value = makeLib({
    papers: [paper],
    grouped: { groups: [], singles: [paper] },
    jobs: { "job-42": jobOf({ id: "job-42", message: "解析中", progress: 0.4 }) },
    paperJob: { p1: "job-42" },
  });
  render(<LibraryPage />);
  expect(screen.getByText("已入库（1）")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await waitFor(() => expect(apiMocks.cancelJob).toHaveBeenCalledWith("job-42"));
  expect(apiMocks.cancelJob).toHaveBeenCalledTimes(1);
});

// 取消解析任务失败：reject 被页面 catch 并 console.error 留痕，不产生未处理 rejection、页面不崩。
test("library 页：cancelJob reject 被捕获并 console.error，页面保持渲染", async () => {
  const err = new Error("后端忙");
  const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  const paper = paperOf({ id: "p1", title: "论文甲" });
  apiMocks.cancelJob.mockRejectedValueOnce(err);
  libState.value = makeLib({
    papers: [paper],
    grouped: { groups: [], singles: [paper] },
    jobs: { j1: jobOf({ id: "j1" }) },
    paperJob: { p1: "j1" },
  });
  render(<LibraryPage />);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));

  await waitFor(() => expect(errorSpy).toHaveBeenCalledTimes(1));
  expect(errorSpy.mock.calls[0][0]).toBe("取消解析任务失败（j1）：");
  expect(errorSpy.mock.calls[0][1]).toBe(err);
  // 页面仍在：标题与列表条目未消失
  expect(screen.getByText("已入库（1）")).toBeTruthy();
  expect(screen.getByText("论文甲")).toBeTruthy();
});
