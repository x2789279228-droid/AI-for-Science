/**
 * graph/InsightCards：图谱洞察卡组（领域综述 / 外部进展核查 / 社区综述 / 研究缝隙）。
 * 覆盖：SurveyCard 空态不渲染、缓存命中芯片、说明与操作按钮回调、EvidenceText 引用芯片；
 * ChecksCard 三态徽章与置信度、外部证据/被判理由二选一、共同提及芯片、空态文案；
 * SummaryCard guardrails 与论断标注三态（含截断）；
 * IdeasCard 两侧计数与空态、依据/主题爆发（升温 vs 曾爆发）/来源页码/被引/理由回落。
 */
import { fireEvent, render } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import { ChecksCard, IdeasCard, SummaryCard, SurveyCard } from "../InsightCards";
import type { FutureCheckItem, IdeaItem, SurveySection } from "@/lib/api";

const sectionOf = (over: Partial<SurveySection> = {}): SurveySection => ({
  title: "一、概述", content: "领域内容 [E1]", claims: [], anchors: { "[E1]": { page: 2, section_path: "1" } }, ...over,
});

const ideaOf = (over: Partial<IdeaItem> = {}): IdeaItem => ({
  id: 1, idea_text: "想法", source_paper: "paper-abcdefghij123",
  anchor: { page: null, bbox: [], section_path: "" }, successors: [], cited_count: 0,
  status: "open", reason: "", evidence: [], ...over,
});

describe("SurveyCard", () => {
  test("sections 为空：整卡不渲染", () => {
    const { container } = render(
      <SurveyCard sections={[]} note="" cached={false} activeCount={0} onExport={vi.fn()} onCollapse={vi.fn()} />,
    );
    expect(container.firstChild).toBeNull();
  });

  test("完整渲染：标题批次数、缓存命中芯片、note、操作按钮回调、各节标题与 [E#] 芯片悬停信息", () => {
    const onExport = vi.fn();
    const onCollapse = vi.fn();
    const { container } = render(
      <SurveyCard
        sections={[
          sectionOf(),
          sectionOf({ title: "二、方法", content: "无引用内容", anchors: {} }),
          sectionOf({ title: "三、数据集", content: "有 [E2] 无锚点", anchors: {} }),
        ]}
        note="模型综合 3 篇" cached activeCount={12}
        onExport={onExport} onCollapse={onCollapse} />,
    );
    const card = container.querySelector(".card")!;
    const h2 = card.querySelector("h2")!;
    expect(h2.textContent).toBe("领域综述（整批 12 篇 · 五节结构）缓存命中");
    expect(h2.querySelector(".chip.ok")!.textContent).toBe("缓存命中");
    expect(card.querySelector("p.kv")!.textContent).toBe("模型综合 3 篇");

    const [exportBtn, collapseBtn] = [...card.querySelectorAll(".gp-card-actions button")];
    expect(exportBtn.textContent).toBe("导出 MD");
    expect(collapseBtn.textContent).toBe("收起");
    fireEvent.click(exportBtn);
    fireEvent.click(collapseBtn);
    expect(onExport).toHaveBeenCalledTimes(1);
    expect(onCollapse).toHaveBeenCalledTimes(1);

    const sections = [...card.querySelectorAll(".gp-section")];
    expect(sections.length).toBe(3);
    expect(sections.map((s) => s.querySelector("h3")!.textContent))
      .toEqual(["一、概述", "二、方法", "三、数据集"]);
    const chip = sections[0].querySelector(".anchor-chip")!;
    expect(chip.textContent).toBe("[E1]");
    expect(chip.getAttribute("title")).toBe("p2 · §1");
    expect(sections[1].querySelector(".anchor-chip")).toBeNull();
    expect(sections[2].querySelector(".anchor-chip")!.getAttribute("title")).toBe("锚点信息");
  });

  test("无缓存且无 note：不渲染缓存芯片与说明段", () => {
    const { container } = render(
      <SurveyCard sections={[sectionOf()]} note="" cached={false} activeCount={1}
        onExport={vi.fn()} onCollapse={vi.fn()} />,
    );
    expect(container.querySelector("h2 .chip")).toBeNull();
    expect(container.querySelector("p.kv")).toBeNull();
  });
});

describe("ChecksCard", () => {
  test("三态判定徽章（solved warn / partial gray / open ok）与置信度百分比；外部证据列表与共同提及芯片；无外部证据时只显示理由", () => {
    const checks: FutureCheckItem[] = [
      {
        idea_text: "想法一", source_paper: "p1", verdict: "solved", confidence: 0.85,
        reason: "已有工作解决",
        external: [
          { title: "Ext Paper", year: 2023, citation_count: 12, abstract: "" },
          { title: "Ext Two", year: 2024, citation_count: null, abstract: "" },
        ],
        mention_papers: ["p1", "p2"],
      },
      {
        idea_text: "想法二", source_paper: "p2", verdict: "partial", confidence: 0,
        reason: "部分解决", external: [], mention_papers: ["p1"],
      },
      {
        idea_text: "想法三", source_paper: "p3", verdict: "open", confidence: 0.5,
        reason: "无人做", external: [], mention_papers: ["a", "b", "c"],
      },
    ];
    const { container } = render(<ChecksCard checks={checks} msg="核查说明" />);
    expect(container.querySelector("h2")!.textContent)
      .toContain("外部最新进展核查");
    expect(container.querySelector("h2 .chip")!.textContent).toBe("S2 证据 · open_unverified 诚实态");
    expect(container.querySelector("p.kv")!.textContent).toBe("核查说明");

    const rows = [...container.querySelectorAll(".gp-check")];
    expect(rows.length).toBe(3);
    expect(rows.map((r) => r.querySelector(".badge")!.textContent))
      .toEqual(["solved 85%", "partial", "open 50%"]);
    expect(rows[0].querySelector(".badge")!.className).toBe("badge warn");
    expect(rows[1].querySelector(".badge")!.className).toBe("badge gray");
    expect(rows[2].querySelector(".badge")!.className).toBe("badge ok");
    expect(rows.map((r) => r.querySelector(".row-title")!.textContent))
      .toEqual(["solved 85%想法一", "partial想法二", "open 50%想法三"]);

    const ext = rows[0].querySelector(".gp-check-ext")!;
    expect(ext.textContent).toContain("外部证据：");
    expect(ext.textContent).toContain("· [2023] Ext Paper（被引 12）");
    expect(ext.textContent).toContain("· [2024] Ext Two");
    expect(ext.textContent).toContain("判定：已有工作解决");
    expect(rows[1].querySelector(".gp-check-ext")).toBeNull();
    expect(rows[1].querySelector(".gp-meta-gap")!.textContent).toBe("部分解决");

    expect(rows[0].querySelector(".row-actions .chip")!.textContent).toBe("2 篇共同提及");
    expect(rows[1].querySelector(".row-actions")).toBeNull();
    expect(rows[2].querySelector(".row-actions .chip")!.textContent).toBe("3 篇共同提及");
  });

  test("checks 为空：显示未抽取到 future work 的说明；msg 仍渲染", () => {
    const { container } = render(<ChecksCard checks={[]} msg="暂无" />);
    expect(container.textContent)
      .toContain("未抽取到 future work 想法（所选论文尾章无明确未来方向表述）。");
    expect(container.querySelector("p.kv")!.textContent).toBe("暂无");
    expect(container.querySelectorAll(".gp-check").length).toBe(0);
  });
});

describe("SummaryCard", () => {
  test("社区号、逐论断标注芯片、引用芯片与 guardrails 行", () => {
    const { container } = render(
      <SummaryCard
        commId={3} summary="社区总结 [E1]" anchors={{ "[E1]": { page: 5, section_path: "X" } }}
        guardrails={["g1", "g2"]}
        claims={[
          { status: "supported", text: "论断一" },
          { status: "unsupported", text: "论断二" },
          { status: "pending", text: "长".repeat(100) },
        ]} />,
    );
    expect(container.querySelector("h2")!.textContent).toContain("社区 3 演进综述");
    expect(container.querySelector("h2")!.textContent).toContain("逐论断经 ClaimTrace 标注（不回写）");
    const chip = container.querySelector(".anchor-chip")!;
    expect(chip.textContent).toBe("[E1]");
    expect(chip.getAttribute("title")).toBe("p5 · §X");
    expect(container.querySelector(".gp-guardrails")!.textContent).toBe("guardrails: g1 · g2");

    const claimRows = [...container.querySelectorAll(".gp-claim")];
    expect(claimRows.length).toBe(3);
    expect(claimRows[0].querySelector(".chip")!.className).toContain("ok");
    expect(claimRows[0].textContent).toBe("supported论断一");
    expect(claimRows[0].querySelector("svg")).toBeTruthy();
    expect(claimRows[1].querySelector(".chip")!.className).toContain("warn");
    expect(claimRows[1].textContent).toBe("unsupported论断二");
    expect(claimRows[1].querySelector("svg")).toBeTruthy();
    expect(claimRows[2].querySelector(".chip")!.className).toBe("chip ");
    expect(claimRows[2].textContent).toBe("?pending" + "长".repeat(80));
  });

  test("guardrails 与 claims 为空：不渲染对应区块", () => {
    const { container } = render(
      <SummaryCard commId={1} summary="只有总结" anchors={{}} guardrails={[]} claims={[]} />,
    );
    expect(container.querySelector(".gp-guardrails")).toBeNull();
    expect(container.querySelector(".gp-claims")).toBeNull();
    expect(container.textContent).toContain("只有总结");
  });
});

describe("IdeasCard", () => {
  test("失败/空白态：两侧计数 0 且各显示「暂无。」", () => {
    const { container } = render(<IdeasCard ideas={{ solved: [], open: [] }} msg="暂无想法" />);
    expect(container.querySelector("#ideas")).toBeTruthy();
    expect(container.querySelector("h2")!.textContent).toContain("研究缝隙分析");
    expect(container.querySelector("h2")!.textContent).toContain("Future Work 去重过滤：已失效 vs 值得做");
    expect(container.querySelector("p.kv")!.textContent).toBe("暂无想法");
    const h3s = [...container.querySelectorAll(".gp-h3")].map((h) => h.textContent);
    expect(h3s).toEqual(["已失效 / 有进展（0）", "真正值得做的方向（0，按被引数升序）"]);
    expect([...container.querySelectorAll(".grid-2 > div > p.kv")].map((p) => p.textContent))
      .toEqual(["暂无。", "暂无。"]);
  });

  test("已失效项：状态芯片、依据行截断；值得做项：主题爆发「主题升温/曾爆发」徽章、来源/页码/被引/理由回落", () => {
    const ideas = {
      solved: [ideaOf({
        id: 1, idea_text: "旧想法", status: "solved",
        evidence: [{ paper_id: "paper-1234567890extra", page: 4, text: "依据文本".repeat(20) }],
      })],
      open: [
        ideaOf({
          id: 2, idea_text: "新方向", source_paper: "paper-abcdefghij123",
          anchor: { page: 7, bbox: [], section_path: "" }, cited_count: 5,
          topic_burst: { term: "llm", start: 2022, end: 2024, level: 3, still_active: true, weight: 2 },
        }),
        ideaOf({
          id: 3, idea_text: "老方向", source_paper: "paper-zzzzzzzzzz", cited_count: 1,
          reason: "有后续跟进",
          topic_burst: { term: "gnn", start: 2019, end: 2021, level: 2, still_active: false, weight: 1 },
        }),
      ],
    };
    const { container } = render(<IdeasCard ideas={ideas} msg="分析完成" />);
    const solved = container.querySelectorAll(".gp-ideas > div")[0];
    const open = container.querySelectorAll(".gp-ideas > div")[1];

    const sRow = solved.querySelector(".gp-idea")!;
    expect(sRow.querySelector(".chip")!.textContent).toBe("solved");
    expect(sRow.querySelector(".row-title")!.textContent).toBe("solved 旧想法");
    expect(sRow.querySelector(".row-meta")!.textContent)
      .toBe(`依据：paper-1234 p4「${"依据文本".repeat(20).slice(0, 60)}」`);

    const [o1, o2] = [...open.querySelectorAll(".gp-idea")];
    expect(o1.querySelector(".chip.ok")!.textContent).toBe("open · 缝隙");
    const burst1 = o1.querySelector(".row-meta .chip")!;
    expect(burst1.className).toContain("warn");
    expect(burst1.textContent).toBe("主题升温 · llm");
    expect(burst1.getAttribute("title"))
      .toBe("该方向命中的爆发主题「llm」（2022–2024，参考文献语料检测）");
    expect(o1.querySelectorAll(".row-meta").length).toBe(2);
    expect(o1.querySelectorAll(".row-meta")[1].textContent)
      .toBe("来源 paper-abcd p7 · 库内被引 5 篇 · 无后续跟进");

    const burst2 = o2.querySelector(".row-meta .chip")!;
    expect(burst2.className).not.toContain("warn");
    expect(burst2.textContent).toBe("曾爆发 · gnn");
    expect(o2.querySelectorAll(".row-meta")[1].textContent)
      .toBe("来源 paper-zzzz · 库内被引 1 篇 · 有后续跟进");
  });
});
