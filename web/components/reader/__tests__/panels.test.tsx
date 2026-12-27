/**
 * components/reader/Panels.tsx：阅读器面板组（StatusStrip / TocTree / SearchPanel）。
 * 覆盖：状态条页码/加载中、当前章节 chip 截断、页数/blocks/表图公式计数、扫描件与长文档徽章、
 * 阅读进度百分比与封顶、翻译进度（含 total=0 保底 5%）；
 * 标题树引擎名、层级缩进/加粗、当前项 active、附录徽章、点击与 Enter/Space 跳转并关抽屉、空态；
 * 全文搜索面板搜索中/条数标题、页码与章节芯片（_front → 前言）、高亮片段、点击与键盘跳转、无命中。
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import { SearchPanel, StatusStrip, TocTree } from "../Panels";
import type { DocIRMeta, OutlinePayload, TocEntry } from "@/features/reader/docir-types";
import type { SearchHit } from "@/lib/api";

const metaOf = (over: Partial<DocIRMeta> = {}): DocIRMeta => ({
  title: "论文", arxiv_id: "", page_count: 10, ...over,
});

const outlineOf = (over: Partial<OutlinePayload> = {}): OutlinePayload => ({
  meta: metaOf(), toc: [], references: [], figures: [], pages: [0, 1, 2],
  block_count: 12, tables_count: 2, ...over,
});

const tocOf = (over: Partial<TocEntry> = {}): TocEntry => ({
  level: 1, title: "1 引言", page: 0, id: "s1", ...over,
});

describe("StatusStrip", () => {
  test("页码/加载中、章节 chip（超 26 字截断）、页数/blocks/表图公式计数、进度百分比", () => {
    const longTitle = "这是一个非常非常非常非常非常非常长的章节标题超过二十六个字";
    const { container } = render(
      <StatusStrip page={3} pageLoading activeToc={tocOf({ title: longTitle })}
        meta={metaOf({ page_count: 10, quality: { formula_count: 4 } })}
        outline={outlineOf({ block_count: 12, tables_count: 2, figures: [figOf(), figOf()] })}
        translating={{ done: 1, total: 4 }} />,
    );
    const text = container.querySelector(".rd-status")!.textContent!;
    expect(text).toContain("第 3 页 · 加载中…");
    const tocChip = container.querySelector(".rd-status .chip")!;
    expect(tocChip.textContent).toBe(`§${longTitle.slice(0, 26)}…`);
    expect(tocChip.getAttribute("title")).toBe("当前章节（随滚动/翻页更新）");
    expect(text).toContain("10 页");
    expect(text).toContain("12 blocks");
    expect(text).toContain("2 表 · 2 图 · 4 公式");
    // 阅读进度 3/10 = 30%
    const bars = [...container.querySelectorAll(".rd-status-bars .progress > div")];
    expect(bars.map((b) => b.getAttribute("style")!.replace(/;$/, ""))).toEqual([
      "width: 30%", "width: 25%",
    ]);
    expect(container.querySelector(".rd-progress-read")!.getAttribute("title"))
      .toBe("阅读进度：第 3/10 页");
  });

  test("无 activeToc / 无公式数：不渲染章节 chip 与公式后缀；进度封顶 100%；翻译 total=0 保底 5%", () => {
    const { container } = render(
      <StatusStrip page={20} pageLoading={false} activeToc={null} meta={metaOf({ page_count: 5 })}
        outline={outlineOf({ figures: [], tables_count: 0 })}
        translating={{ done: 0, total: 0 }} />,
    );
    const text = container.querySelector(".rd-status")!.textContent!;
    expect(text).toContain("第 20 页");
    expect(text).not.toContain("加载中");
    expect(text).not.toContain("公式");
    expect(container.querySelector(".rd-status .chip[title='当前章节（随滚动/翻页更新）']")).toBeNull();
    expect(text).toContain("0 表 · 0 图");
    const bars = [...container.querySelectorAll(".rd-status-bars .progress > div")];
    expect(bars[0].getAttribute("style")).toContain("width: 100%");
    expect(bars[1].getAttribute("style")).toContain("width: 5%");
  });

  test("扫描件与长文档徽章：按 meta 开关出现", () => {
    const { container, rerender } = render(
      <StatusStrip page={1} pageLoading={false} activeToc={null}
        meta={metaOf({ scanned: true, long_doc: true })} outline={outlineOf()} translating={null} />,
    );
    const warns = [...container.querySelectorAll(".chip.warn")];
    expect(warns.map((w) => w.textContent)).toEqual(["扫描件 · OCR/VLM"]);
    expect(warns[0].getAttribute("title")).toBe("含扫描/OCR 识别页，识别结果可能不准确");
    expect(container.textContent).toContain("长文档 · 按需加载");
    expect(container.querySelector(".rd-status-bars .progress")).toBeTruthy();
    expect(container.querySelectorAll(".rd-status-bars .progress").length).toBe(1);   // translating null 不出翻译进度

    rerender(
      <StatusStrip page={1} pageLoading={false} activeToc={null}
        meta={metaOf()} outline={outlineOf()} translating={null} />,
    );
    expect(container.querySelector(".chip.warn")).toBeNull();
    expect(container.textContent).not.toContain("长文档");
  });
});

const figOf = () => ({ id: "f1", page: 0, caption: "" });

describe("TocTree", () => {
  test("标题引擎名与空态：mineru → MinerU，其余 → DocIR；无目录提示", () => {
    const v = render(
      <TocTree outline={outlineOf({ meta: metaOf({ parse_engine: "mineru" }) })}
        activeToc={null} gotoSection={vi.fn()} closeDrawer={vi.fn()} />,
    );
    expect(v.container.querySelector("h2")!.textContent).toBe("标题树（MinerU 解析）");
    expect(v.container.querySelector(".kv")!.textContent).toBe("未识别出标题结构。");
    v.unmount();
    const v2 = render(
      <TocTree outline={outlineOf({ meta: metaOf({ parse_engine: "pymupdf" }) })}
        activeToc={null} gotoSection={vi.fn()} closeDrawer={vi.fn()} />,
    );
    expect(v2.container.querySelector("h2")!.textContent).toBe("标题树（DocIR 解析）");
  });

  test("层级缩进/加粗、当前项 active（id 或 page:title 匹配）、附录徽章、页码、点击与键盘跳转并关闭抽屉", () => {
    const toc: TocEntry[] = [
      tocOf({ level: 1, title: "1 引言", page: 0, id: "s1" }),
      tocOf({ level: 2, title: "1.1 背景", page: 0, id: "s2" }),
      tocOf({ level: 1, title: "附录 A", page: 2, id: undefined, appendix: true }),
    ];
    const gotoSection = vi.fn();
    const closeDrawer = vi.fn();
    const { container } = render(
      <TocTree outline={outlineOf({ toc })}
        activeToc={tocOf({ level: 2, title: "1.1 背景", page: 0, id: "s2" })}
        gotoSection={gotoSection} closeDrawer={closeDrawer} />,
    );
    const rows = [...container.querySelectorAll(".toc-item")];
    expect(rows.length).toBe(3);
    expect(rows.map((r) => r.classList.contains("active"))).toEqual([false, true, false]);
    expect(rows[0].querySelector("b")!.textContent).toBe("1 引言");   // level 1 加粗
    expect(rows[1].querySelector("b")).toBeNull();
    expect(rows[1].textContent).toContain("1.1 背景");
    expect((rows[1].parentElement as HTMLElement).style.paddingLeft).toBe("14px");
    expect(rows[2].querySelector(".rd-toc-appendix")!.textContent).toBe("附录");
    expect(rows[2].querySelector(".rd-toc-appendix")!.getAttribute("title")).toBe("附录章节（结构化标记）");
    expect(rows[0].querySelector(".toc-page")!.textContent).toBe("p1");
    expect(rows[2].querySelector(".toc-page")!.textContent).toBe("p3");
    expect(rows[0].getAttribute("role")).toBe("button");
    expect(rows[0].getAttribute("tabIndex")).toBe("0");

    fireEvent.click(rows[0]);
    expect(gotoSection).toHaveBeenLastCalledWith(toc[0]);
    expect(closeDrawer).toHaveBeenCalledTimes(1);
    const enter = fireEvent.keyDown(rows[0], { key: "Enter" });
    expect(enter).toBe(false);
    expect(gotoSection).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(rows[2], { key: " " });
    expect(gotoSection).toHaveBeenLastCalledWith(toc[2]);
    fireEvent.keyDown(rows[1], { key: "a" });
    expect(gotoSection).toHaveBeenCalledTimes(3);
    expect(closeDrawer).toHaveBeenCalledTimes(3);
  });

  test("activeToc 按 page:title 匹配（无 id 条目）", () => {
    const toc = [tocOf({ id: undefined, page: 1, title: "无 id 章" })];
    const { container } = render(
      <TocTree outline={outlineOf({ toc })} activeToc={tocOf({ id: undefined, page: 1, title: "无 id 章" })}
        gotoSection={vi.fn()} closeDrawer={vi.fn()} />,
    );
    expect(container.querySelector(".toc-item")!.classList.contains("active")).toBe(true);
  });
});

describe("SearchPanel", () => {
  const hitOf = (over: Partial<SearchHit> = {}): SearchHit => ({
    chunk_id: "c1", page: 1, section_path: "2 Method", snippet: "attention is all you need",
    score: 1, block_ids: ["b1"], ...over,
  });

  test("搜索中标题；命中行页码/章节芯片、高亮片段、点击与键盘跳转、其他键不响应", () => {
    const onJump = vi.fn();
    const hits = [
      hitOf({ chunk_id: "c1", page: 1, section_path: "2 Method", snippet: "Attention 机制 attention 很重要" }),
      hitOf({ chunk_id: "c2", page: 0, section_path: "_front", snippet: "front matter" }),
      hitOf({ chunk_id: "c3", page: 2, section_path: "", snippet: "no section" }),
    ];
    const { container, rerender } = render(
      <SearchPanel searching searchHits={hits} query="attention" onJump={onJump} />,
    );
    expect(container.querySelector("h2")!.textContent).toBe("全文搜索中…");
    const rows = [...container.querySelectorAll(".rd-hit")];
    expect(rows.length).toBe(3);
    // 第一行：页码 p2、章节 §2 Method、命中词大小写不敏感 mark
    expect(rows[0].querySelector(".chip")!.textContent).toBe("p2");
    expect(rows[0].querySelectorAll(".chip")[1].textContent).toBe("§2 Method");
    expect([...rows[0].querySelectorAll("mark")].map((m) => m.textContent))
      .toEqual(["Attention", "attention"]);
    // 第二行：_front → 前言
    expect(rows[1].querySelectorAll(".chip")[1].textContent).toBe("§前言");
    // 第三行：空 section_path 不出章节芯片
    expect(rows[2].querySelectorAll(".chip").length).toBe(1);

    expect(rows[0].getAttribute("role")).toBe("button");
    expect(rows[0].getAttribute("tabIndex")).toBe("0");
    fireEvent.click(rows[0]);
    expect(onJump).toHaveBeenLastCalledWith(hits[0]);
    const enter = fireEvent.keyDown(rows[1], { key: "Enter" });
    expect(enter).toBe(false);
    expect(onJump).toHaveBeenLastCalledWith(hits[1]);
    fireEvent.keyDown(rows[2], { key: " " });
    expect(onJump).toHaveBeenLastCalledWith(hits[2]);
    fireEvent.keyDown(rows[0], { key: "x" });
    expect(onJump).toHaveBeenCalledTimes(3);

    rerender(<SearchPanel searching={false} searchHits={hits} query="attention" onJump={onJump} />);
    expect(container.querySelector("h2")!.textContent).toBe("全文搜索（3 条 · FTS）");
  });

  test("无命中且非搜索中：显示「无命中。」；searchHits 为 null 时标题 0 条且不显示无命中", () => {
    const { container, rerender } = render(
      <SearchPanel searching={false} searchHits={[]} query="zzz" onJump={vi.fn()} />,
    );
    expect(container.querySelector("h2")!.textContent).toBe("全文搜索（0 条 · FTS）");
    expect(container.querySelector(".kv")!.textContent).toBe("无命中。");

    rerender(<SearchPanel searching={false} searchHits={null} query="zzz" onJump={vi.fn()} />);
    expect(container.querySelector("h2")!.textContent).toBe("全文搜索（0 条 · FTS）");
    expect(container.querySelector(".kv")).toBeNull();
  });
});
