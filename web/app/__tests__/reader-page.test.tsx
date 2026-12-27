/**
 * app/reader/page.tsx 书架索引页冒烟测试。
 * 覆盖：加载中 → 空架两态；已解析/解析中书籍列表与续读进度（localStorage rdpos）；
 * 列表失败态 + 重试；普通模式隐藏 arXiv 且传 docType=general。
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { Paper } from "@/lib/api";

import ReaderShelfPage from "../reader/page";

const shellState = vi.hoisted(() => ({ docMode: "scholar" as "scholar" | "general" }));
vi.mock("@/components/ShellContext", () => ({
  useShell: () => ({ docMode: shellState.docMode }),
}));

const apiMocks = vi.hoisted(() => ({ listPapers: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listPapers: apiMocks.listPapers };
});

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "注意力机制论文", arxiv_id: "2401.12345v2", page_count: 10,
  supersedes: "", parsed: true, docir_path: "", created_at: 1, ...over,
});

beforeEach(() => {
  localStorage.clear();
  shellState.docMode = "scholar";
  apiMocks.listPapers.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

// 初始 pending 渲染「加载书架中…」；resolve 空数组后转为「书架空空」空态。
test("reader 页：加载中提示 → 空架提示", async () => {
  let resolve!: (v: Paper[]) => void;
  const pending = new Promise<Paper[]>((r) => { resolve = r; });
  apiMocks.listPapers.mockReturnValue(pending);
  render(<ReaderShelfPage />);

  expect(screen.getByText("加载书架中…")).toBeTruthy();
  expect(apiMocks.listPapers).toHaveBeenCalledWith(false, "paper");

  await act(async () => { resolve([]); });
  expect(await screen.findByText("书架空空")).toBeTruthy();
  expect(screen.getByText("0 本可读")).toBeTruthy();
  expect(screen.queryByText("加载书架中…")).toBeNull();
});

// 已解析书卡：显示版本 chip、arXiv（去 v 后缀）、页数、续读进度条与 pN/M；
// 解析中文档进入「解析中(暂不可读)」区；rdpos 存档页数 >1 才显示进度。
test("reader 页：已解析书卡渲染、续读进度与解析中分区", async () => {
  localStorage.setItem("rdpos:p1", JSON.stringify({ page: 3 }));
  localStorage.setItem("rdpos:p2", JSON.stringify({ page: 1 }));
  apiMocks.listPapers.mockResolvedValue([
    paperOf({ id: "p1", title: "论文一", version: "v2", page_count: 10 }),
    paperOf({ id: "p2", title: "论文二", page_count: 8, arxiv_id: "" }),
    paperOf({ id: "p3", title: "解析中文档", parsed: false }),
  ]);
  const { container } = render(<ReaderShelfPage />);

  expect(await screen.findByText("论文一")).toBeTruthy();
  expect(screen.getByText("2 本可读 · 1 本解析中")).toBeTruthy();
  const links = [...container.querySelectorAll("a.sh-book")] as HTMLAnchorElement[];
  expect(links.map((a) => a.getAttribute("href"))).toEqual(["/reader/p1", "/reader/p2"]);
  const p1 = links[0];
  expect(p1.querySelector(".chip")!.textContent).toBe("v2");
  expect(p1.querySelector(".sh-book-meta")!.textContent).toBe("arXiv:2401.12345 · 10 页");
  expect(p1.querySelector(".sh-book-read")!.textContent).toContain("续读 p3/10");
  expect((p1.querySelector(".sh-book-progress i") as HTMLElement).style.width).toBe("30%");
  const p2 = links[1];
  expect(p2.querySelector(".sh-book-read")!.textContent).toBe("从第一页开始 →");
  expect(p2.querySelector(".sh-book-progress")).toBeNull();

  expect(screen.getByText("解析中(暂不可读)")).toBeTruthy();
  const parsing = container.querySelector(".sh-book-unreadable")!;
  expect(parsing.querySelector(".sh-book-title")!.textContent).toBe("解析中文档");
  expect(parsing.querySelector(".sh-book-read")!.textContent).toContain("解析中…");
});

// 列表拉取失败：显示错误条与重试按钮，点击重试后重新拉取并恢复空态（不再误报空架）。
test("reader 页：列表失败显示错误条，重试后重新加载", async () => {
  apiMocks.listPapers.mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce([]);
  render(<ReaderShelfPage />);

  const err = await screen.findByTestId("shelf-error");
  expect(err.textContent).toContain("文献列表不可用——请确认 API 已启动后");
  expect(screen.queryByText("书架空空")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalledTimes(2));
  expect(await screen.findByText("书架空空")).toBeTruthy();
  expect(screen.queryByTestId("shelf-error")).toBeNull();
});

// 普通模式：按文档模式拉取（general），书卡 chip 显示 PDF 且不渲染 arXiv 号。
test("reader 页：普通模式按 general 拉取且隐藏 arXiv", async () => {
  shellState.docMode = "general";
  localStorage.setItem("rdpos:p1", JSON.stringify({ page: 5 }));
  apiMocks.listPapers.mockResolvedValue([paperOf({ id: "p1", title: "文档一", page_count: 10, version: "v9" })]);
  const { container } = render(<ReaderShelfPage />);

  expect(await screen.findByText("文档一")).toBeTruthy();
  expect(apiMocks.listPapers).toHaveBeenCalledWith(false, "general");
  const book = container.querySelector("a.sh-book")!;
  expect(book.querySelector(".chip")!.textContent).toBe("PDF");
  expect(book.querySelector(".sh-book-meta")!.textContent).toBe("10 页");
  expect(book.querySelector(".sh-book-read")!.textContent).toContain("续读 p5/10");
  expect((book.querySelector(".sh-book-progress i") as HTMLElement).style.width).toBe("50%");
});
