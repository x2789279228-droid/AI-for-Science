/**
 * library/PaperRow：文献行（同族预警 / 行内重命名 / 解析进度 / 动作列）+ famChips / famMeta。
 * 覆盖：已解析默认行（标题/元信息/阅读问答链接/动作按钮与回调/忙碌禁用）；
 * 普通文档模式隐藏学术语义；已解析忽略 last_job；未解析无任务/服务端 last_job 三态/本地任务优先级；
 * 进度条宽度与取消回调；同族预警方向两态、相似度百分比、分项 chips 过滤与两位小数、arXiv 同源、差异链接、
 * 三态决策回调与禁用；重命名输入（change / Enter / Escape / blur / 保存 / 取消 / 阻止失焦）；
 * 彻底删除确认框；famChips / famMeta 分支。
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import PaperRow, { famChips, famMeta } from "../PaperRow";
import type { PaperRowProps } from "../PaperRow";
import type { DedupAlert, Job, Paper } from "@/lib/api";

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "Attention Is All You Need", arxiv_id: "1706.03762", page_count: 15,
  supersedes: "", parsed: true, docir_path: "", created_at: 0, ...over,
});

const jobOf = (over: Partial<Job> = {}): Job => ({
  id: "j1", status: "running", progress: 0.4, message: "解析中", ...over,
});

const alertOf = (over: Partial<DedupAlert> = {}): DedupAlert => ({
  id: "a1", score: 0.87, breakdown: { title: 0.9, vector: 0.75, same_arxiv_id: true },
  reason: "标题高度相似", direction: "new", other_paper_id: "p2", other_title: "同族论文",
  other_version: "v2", duplicate_of: "p2", title: "Attention Is All You Need", ...over,
});

const propsOf = (over: Partial<PaperRowProps> = {}): PaperRowProps => ({
  p: paperOf(), isGeneral: false, jobs: {}, paperJob: {}, busyId: "",
  renameId: "", renameText: "", setRenameText: vi.fn(),
  onDecide: vi.fn(), diffHref: vi.fn((p, a) => `/diff/${p.id}/${a.id}`),
  onStartRename: vi.fn(), onCancelRename: vi.fn(), onConfirmRename: vi.fn(),
  onRowActions: vi.fn(), onCancelJob: vi.fn(), ...over,
});

test("已解析文献：标题、元信息、站内阅读/问答链接、动作按钮回调；无解析进度与预警", () => {
  const props = propsOf();
  const { container } = render(<PaperRow {...props} />);
  expect(container.querySelector(".row-title")!.textContent).toBe("Attention Is All You Need");
  expect(container.querySelector(".row-meta")!.textContent).toBe("arXiv:1706.03762 · 15 页 · id p1");
  const links = [...container.querySelectorAll(".row-actions a.mini-btn")];
  expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
    ["阅读", "/reader/p1"], ["问答", "/chat?paper=p1"],
  ]);
  expect(container.querySelector(".lib-progress")).toBeNull();
  expect(container.querySelector(".lib-alert")).toBeNull();

  const renameBtn = screen.getByRole("button", { name: "重命名" });
  const reparseBtn = screen.getByRole("button", { name: "重新解析" });
  const deleteBtn = screen.getByRole("button", { name: "删除" });
  fireEvent.click(renameBtn);
  expect(props.onStartRename).toHaveBeenCalledWith(props.p);
  fireEvent.click(reparseBtn);
  expect(props.onRowActions).toHaveBeenCalledWith(props.p, "reparse");
  fireEvent.click(deleteBtn);
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("彻底删除这篇文献？");
  expect(dialog.textContent).toContain("《Attention Is All You Need》的文件与全部索引将被清理，不可恢复。");
  fireEvent.click(within(dialog).getByRole("button", { name: "彻底删除" }));
  expect(props.onRowActions).toHaveBeenLastCalledWith(props.p, "delete");
});

test("忙碌中（busyId 命中）：重命名 / 重新解析 / 删除按钮全部禁用", () => {
  const props = propsOf({ busyId: "p1" });
  render(<PaperRow {...props} />);
  for (const name of ["重命名", "重新解析", "删除"]) {
    const btn = screen.getByRole("button", { name }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
  }
});

test("学术模式：显示 arXiv / 页数 / 取代旧版 / 已被新版取代；普通模式隐藏这三类学术语义", () => {
  const p = paperOf({ supersedes: "old", superseded_by: "new" });
  const { container, rerender } = render(<PaperRow {...propsOf({ p })} />);
  expect(container.querySelector(".row-meta")!.textContent)
    .toBe("arXiv:1706.03762 · 15 页 · 取代库中旧版 · 已被新版取代 · id p1");

  rerender(<PaperRow {...propsOf({ p, isGeneral: true })} />);
  expect(container.querySelector(".row-meta")!.textContent).toBe("15 页 · id p1");

  // 缺 arXiv / 页数时不出现对应片段
  rerender(<PaperRow {...propsOf({ p: paperOf({ arxiv_id: "", page_count: 0 }) })} />);
  expect(container.querySelector(".row-meta")!.textContent).toBe("id p1");
});

test("已解析文献忽略 last_job（即使服务端任务失败也只展示链接，不显示失败芯片）", () => {
  const p = paperOf({ last_job: jobOf({ status: "error", message: "解析失败" }) });
  const { container } = render(<PaperRow {...propsOf({ p })} />);
  expect(container.textContent).not.toContain("失败：解析失败");
  expect(container.querySelectorAll(".row-actions a.mini-btn").length).toBe(2);
});

test("未解析且无任务：如实显示未解析芯片，标题回退「(解析中…)」，无阅读/问答链接", () => {
  const p = paperOf({ parsed: false, title: "" });
  const { container } = render(<PaperRow {...propsOf({ p })} />);
  expect(container.querySelector(".row-title")!.textContent).toBe("(解析中…)");
  expect(container.querySelector(".row-actions .chip")!.textContent)
    .toBe("未解析（可点「重新解析」）");
  expect(container.querySelectorAll(".row-actions a.mini-btn").length).toBe(0);
  expect(container.querySelector(".lib-progress")).toBeNull();
  expect(container.querySelector(".lib-progress + *")).toBeNull();
});

test("服务端 last_job 兜底：running 显示进度条与百分比 + 取消按钮；error 显示失败原因；cancelled 显示已取消", () => {
  const pRunning = paperOf({
    parsed: false, last_job: jobOf({ id: "sj1", status: "running", progress: 0.65, message: "解析第 3 页" }),
  });
  const props = propsOf({ p: pRunning });
  const { container, rerender } = render(<PaperRow {...props} />);
  expect(container.querySelector(".lib-progress > div")!.getAttribute("style"))
    .toContain("width: 65%");
  expect(container.querySelector(".lib-progress")).toBeTruthy();
  expect(container.querySelector(".row-actions .chip")!.textContent).toBe("解析第 3 页 65%");
  const cancel = screen.getByRole("button", { name: "取消" });
  expect(cancel.parentElement).toBeTruthy();
  fireEvent.click(cancel);
  expect(props.onCancelJob).toHaveBeenCalledWith("sj1");

  rerender(<PaperRow {...propsOf({ p: paperOf({ parsed: false, last_job: jobOf({ status: "error", message: "PDF 损坏" }) }) })} />);
  expect(container.querySelector(".row-actions .chip")!.textContent).toBe("失败：PDF 损坏");
  expect(container.querySelector(".row-actions .chip")!.getAttribute("title")).toBe("PDF 损坏");
  expect(container.querySelector(".lib-progress")).toBeNull();
  expect(screen.queryByRole("button", { name: "取消" })).toBeNull();

  rerender(<PaperRow {...propsOf({ p: paperOf({ parsed: false, last_job: jobOf({ status: "cancelled" }) }) })} />);
  expect(container.querySelector(".row-actions .chip")!.textContent).toBe("已取消（可点「重新解析」）");
});

test("本地任务优先于服务端 last_job：状态空消息回落 status、进度 0 显示 0%、cancel_requested 视为进行中", () => {
  const p = paperOf({
    parsed: false,
    last_job: jobOf({ id: "sj", status: "error", message: "服务端错误" }),
  });
  const jobs = {
    j1: jobOf({ id: "j1", status: "cancel_requested", progress: 0, message: "" }),
  };
  const props = propsOf({ p, jobs, paperJob: { p1: "j1" } });
  const { container } = render(<PaperRow {...props} />);
  expect(container.querySelector(".lib-progress > div")!.getAttribute("style")).toContain("width: 0%");
  expect(container.querySelector(".row-actions .chip")!.textContent).toBe("cancel_requested 0%");
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(props.onCancelJob).toHaveBeenCalledWith("j1");

  // paperJob 缺此论文时回落 last_job
  const { container: c2 } = render(<PaperRow {...propsOf({ p, jobs, paperJob: {} })} />);
  expect(c2.querySelector(".row-actions .chip")!.textContent).toBe("失败：服务端错误");
});

describe("同族预警", () => {
  test("direction=new / existing 文案两态、版本号可选、相似度百分比、分项 chips 过滤与两位小数、arXiv 同源、差异链接", () => {
    const breakdown = {
      title: 0.9, vector: 0.75, author: 0.5, minhash: 0.33, rerank: 0.8, llm: 0.9,
      containment: 0.4, ngram: 0.6, year: 1, unknown: 1, same_arxiv_id: true,
    };
    const p = paperOf({ dedup_alerts: [alertOf({ breakdown, other_version: "" }), alertOf({
      id: "a2", direction: "existing", other_title: "既有论文", other_version: "v3", score: 0.5,
      breakdown: { same_arxiv_id: false },
    })] });
    const props = propsOf({ p });
    const { container } = render(<PaperRow {...props} />);
    const alerts = [...container.querySelectorAll(".lib-alert")];
    expect(alerts.length).toBe(2);

    const first = alerts[0];
    const text = first.querySelector(".lib-alert-main > div")!.textContent!;
    expect(text).toContain("疑似同族版本：");
    expect(text).toContain("《同族论文》，综合相似度 87%。标题高度相似");
    expect(text).not.toContain("（v2）");
    const chips = [...first.querySelectorAll(".score-chip")].map((c) => c.textContent);
    expect(chips).toEqual([
      "标题 0.90", "摘要向量 0.75", "作者 0.50", "正文指纹 0.33", "精排 0.80", "LLM复核 0.90",
      "包含度 0.40", "字符n-gram 0.60", "年份 1.00", "arXiv 同源", "查看差异 →",
    ]);
    const diff = first.querySelector("a.score-chip")!;
    expect(diff.getAttribute("href")).toBe("/diff/p1/a1");

    const second = alerts[1];
    expect(second.querySelector(".lib-alert-main > div")!.textContent)
      .toContain("库中新上传了同族版本：");
    expect(second.querySelector(".lib-alert-main > div")!.textContent).toContain("《既有论文》（v3）");
    expect(second.querySelector(".lib-alert-main > div")!.textContent).toContain("综合相似度 50%");
    expect([...second.querySelectorAll(".score-chip")].map((c) => c.textContent))
      .toEqual(["查看差异 →"]);
  });

  test("旧载荷 dedup_alert 兜底为单条预警；dedup_alerts 为空数组时不回落", () => {
    const legacy = paperOf({ dedup_alert: alertOf() });
    const { container, rerender } = render(<PaperRow {...propsOf({ p: legacy })} />);
    expect(container.querySelectorAll(".lib-alert").length).toBe(1);
    expect(container.querySelector(".lib-alert-main > div")!.textContent).toContain("《同族论文》（v2）");

    rerender(<PaperRow {...propsOf({ p: paperOf({ dedup_alerts: [], dedup_alert: alertOf() }) })} />);
    expect(container.querySelectorAll(".lib-alert").length).toBe(0);
  });

  test("三态决策按钮回调 (paper, alert, decision)；忙碌中禁用", () => {
    const p = paperOf({ dedup_alert: alertOf() });
    const props = propsOf({ p });
    const { container } = render(<PaperRow {...props} />);
    const buttons = [...container.querySelectorAll(".decision-row button")];
    expect(buttons.map((b) => b.textContent))
      .toEqual(["覆盖（启用新版）", "保留库中版本", "并存"]);
    fireEvent.click(buttons[0]);
    expect(props.onDecide).toHaveBeenLastCalledWith(p, p.dedup_alert, "cover");
    fireEvent.click(buttons[1]);
    expect(props.onDecide).toHaveBeenLastCalledWith(p, p.dedup_alert, "keep");
    fireEvent.click(buttons[2]);
    expect(props.onDecide).toHaveBeenLastCalledWith(p, p.dedup_alert, "coexist");

    const { container: busyContainer } = render(<PaperRow {...propsOf({ p, busyId: "p1" })} />);
    const busyButtons = [...busyContainer.querySelectorAll(".decision-row button")] as HTMLButtonElement[];
    expect(busyButtons.every((b) => b.disabled)).toBe(true);
  });
});

test("行内重命名：输入框预填与变更回调；Enter 确认、Escape 取消、blur 取消；保存/取消按钮与 mousedown 阻止失焦", () => {
  const props = propsOf({ renameId: "p1", renameText: "旧标题" });
  const { container } = render(<PaperRow {...props} />);
  const input = screen.getByLabelText("修改标题") as HTMLInputElement;
  expect(input.value).toBe("旧标题");
  expect(input.className).toContain("lib-rename-input");
  // 编辑态不渲染标题/元信息
  expect(container.querySelector(".row-title")).toBeNull();
  expect(container.querySelector(".row-meta")).toBeNull();

  fireEvent.change(input, { target: { value: "新标题" } });
  expect(props.setRenameText).toHaveBeenCalledWith("新标题");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(props.onConfirmRename).toHaveBeenCalledWith(props.p);
  fireEvent.keyDown(input, { key: "Escape" });
  expect(props.onCancelRename).toHaveBeenCalledTimes(1);
  fireEvent.blur(input);
  expect(props.onCancelRename).toHaveBeenCalledTimes(2);

  const save = screen.getByRole("button", { name: "保存" });
  const cancel = screen.getByRole("button", { name: "取消" });
  expect(fireEvent.mouseDown(save)).toBe(false);   // onMouseDown preventDefault 保住焦点
  expect(fireEvent.mouseDown(cancel)).toBe(false);
  fireEvent.click(save);
  expect(props.onConfirmRename).toHaveBeenCalledTimes(2);
  fireEvent.click(cancel);
  expect(props.onCancelRename).toHaveBeenCalledTimes(3);
});

describe("famChips / famMeta", () => {
  test("famChips：版本数、最新版本（可选）、待决策数（>0 才出）", () => {
    const { container, rerender } = render(famChips({
      family_id: "f1", canonical_id: "p2", canonical_title: "T", canonical_version: "v2",
      pending_alerts: 1, versions: [],
    }));
    expect([...container.querySelectorAll(".chip")].map((c) => c.textContent))
      .toEqual(["0 个版本", "最新 v2", "1 条待决策"]);

    rerender(<>
      {famChips({
        family_id: "f1", canonical_id: "p1", canonical_title: "T", canonical_version: "",
        pending_alerts: 0, versions: [],
      })}
    </>);
    expect([...container.querySelectorAll(".chip")].map((c) => c.textContent))
      .toEqual(["0 个版本"]);
  });

  test("famMeta：arXiv + 页数；缺 arXiv；缺页数显示「解析中」；空列表返回 null", () => {
    const { container, rerender } = render(<>{famMeta([paperOf({ arxiv_id: "1706.1", page_count: 9 })])}</>);
    expect(container.textContent).toBe("arXiv:1706.1 · 9 页");
    rerender(<>{famMeta([paperOf({ arxiv_id: "", page_count: 9 })])}</>);
    expect(container.textContent).toBe("9 页");
    rerender(<>{famMeta([paperOf({ arxiv_id: "1706.1", page_count: 0 })])}</>);
    expect(container.textContent).toBe("arXiv:1706.1 · 解析中");
    rerender(<>{famMeta([])}</>);
    expect(container.textContent).toBe("");
  });
});
