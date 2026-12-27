/**
 * chat/EvidenceTimeBand：回答下方的证据时效摘要行 + 年份时间带。
 * 覆盖：零信息不渲染；时间窗行（label/mode、库内/窗外/未标年份、无 papers）；
 * 单年份全带年份 / 部分带年份；多年份全带 / 部分带；超窗、有新版（按论文去重）、
 * 被更晚引用（按论文去重）；时间带 ≥2 年才画、悬停 title、点击回调参数。
 */
import { fireEvent, render } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import EvidenceTimeBand from "../EvidenceTimeBand";
import type { Anchor, FinalEvent, Paper } from "@/lib/api";

const finalOf = (over: Partial<FinalEvent> = {}): FinalEvent => ({
  answer: "答", claims: [], mode: "generative", guardrails: [], ...over,
});

const anchorOf = (over: Partial<Anchor> = {}): Anchor => ({
  page: 1, section_path: "1 Intro", paper_id: "p1", paper_label: "P1",
  bbox: [0, 0, 1, 1], chunk_id: "c1", block_ids: ["b1"], ...over,
});

const paperOf = (id: string, title: string): Paper => ({
  id, title, arxiv_id: "", page_count: 0, supersedes: "", parsed: true,
  docir_path: "", created_at: 0,
});

test("既无时间窗也无带年份锚点：整块隐藏（旧会话回放零影响）", () => {
  const { container } = render(
    <EvidenceTimeBand final={finalOf({ anchors: { E1: anchorOf() } })}
      papers={[]} onEvidence={vi.fn()} />,
  );
  expect(container.firstChild).toBeNull();
});

test("仅时间窗：渲染「时间窗 <label> · 库内/窗外/未标年份」；无 papers 时只显示 label", () => {
  const { container, rerender } = render(
    <EvidenceTimeBand
      final={finalOf({
        time_window: {
          expr: "2019 年起", mode: "since", y_from: 2019, y_to: null, label: "2019 年起",
          papers: { in: ["a", "b"], outside: ["c"], undated: ["d"] },
        },
      })}
      papers={[]} onEvidence={vi.fn()} />,
  );
  const row = container.querySelector(".band-row")!;
  expect(row.textContent).toContain(
    "时间窗 2019 年起 · 库内命中 2 篇 · 窗外 1 篇 · 未标年份 1 篇",
  );
  expect(container.querySelector(".band-years")).toBeNull();

  rerender(
    <EvidenceTimeBand
      final={finalOf({
        time_window: { expr: "近年", mode: "recent", y_from: null, y_to: null },
      })}
      papers={[]} onEvidence={vi.fn()} />,
  );
  // 无 label 回退 mode；papers 缺省不追加统计；undated 为空不出现「未标年份」
  expect(container.querySelector(".band-row")!.textContent).toContain("时间窗 recent");
  expect(container.querySelector(".band-row")!.textContent).not.toContain("库内命中");

  rerender(
    <EvidenceTimeBand
      final={finalOf({
        time_window: {
          expr: "x", mode: "range", y_from: 2019, y_to: 2021, label: "2019–2021",
          papers: { in: ["a"], outside: [], undated: [] },
        },
      })}
      papers={[]} onEvidence={vi.fn()} />,
  );
  expect(container.querySelector(".band-row")!.textContent)
    .toContain("时间窗 2019–2021 · 库内命中 1 篇 · 窗外 0 篇");
  expect(container.querySelector(".band-row")!.textContent).not.toContain("未标年份");
});

test("单年份且锚点全部带年份：显示「证据均来自 YYYY 年的论文（N 条）」，不画时间带", () => {
  const { container } = render(
    <EvidenceTimeBand
      final={finalOf({ anchors: { E1: anchorOf({ year: 2017 }), E2: anchorOf({ year: 2017 }) } })}
      papers={[]} onEvidence={vi.fn()} />,
  );
  expect(container.querySelectorAll(".band-row")[0].textContent)
    .toContain("证据均来自 2017 年的论文（2 条）");
  expect(container.querySelector(".band-years")).toBeNull();
});

test("单年份但部分锚点无年份：如实标注带年份数量（不说「均来自」）", () => {
  const { container } = render(
    <EvidenceTimeBand
      final={finalOf({ anchors: { E1: anchorOf({ year: 2017 }), E2: anchorOf({ year: null }) } })}
      papers={[]} onEvidence={vi.fn()} />,
  );
  const text = container.querySelector(".band-row")!.textContent!;
  expect(text).toContain("证据年份 2017 年（带年份 1/2 条，其余年份未知）");
  expect(text).not.toContain("均来自");
  expect(container.querySelector(".band-years")).toBeNull();
});

test("多年份：摘要「证据年份 起始–结束」，按年聚合出时间带，悬停带编号年份标题，点击回调首个锚点", () => {
  const onEvidence = vi.fn();
  const a2 = anchorOf({ year: 2017, paper_id: "p2" });
  const a3 = anchorOf({ year: 2017, paper_id: "p3" });
  const a10 = anchorOf({ year: 2022, paper_id: "p10" });
  const { container } = render(
    <EvidenceTimeBand
      final={finalOf({ anchors: { E10: a10, E2: a2, E3: a3 } })}
      papers={[
        paperOf("p2", "Paper\nTwo"),
        paperOf("p3", "Paper Three"),
        paperOf("p10", "Paper Ten"),
      ]}
      onEvidence={onEvidence} />,
  );
  expect(container.querySelector(".band-row")!.textContent).toContain("证据年份 2017–2022");
  const buttons = [...container.querySelectorAll(".band-years button")];
  expect(buttons.map((b) => b.textContent)).toEqual(["2017 ×2", "2022 ×1"]);
  // 2017 年首个锚点 E2，标题取前两篇论文标题（换行归一为空格）
  expect(buttons[0].getAttribute("title")).toBe("E2 · 2017 · Paper Two · Paper Three");
  expect(buttons[1].getAttribute("title")).toBe("E10 · 2022 · Paper Ten");
  fireEvent.click(buttons[0]);
  expect(onEvidence).toHaveBeenCalledWith("E2", a2);
  fireEvent.click(buttons[1]);
  expect(onEvidence).toHaveBeenCalledWith("E10", a10);
});

test("多年份部分带年份：摘要追加「（带年份 m/n 条）」", () => {
  const { container } = render(
    <EvidenceTimeBand
      final={finalOf({
        anchors: { E1: anchorOf({ year: 2017 }), E2: anchorOf({ year: 2020 }), E3: anchorOf() },
      })}
      papers={[]} onEvidence={vi.fn()} />,
  );
  expect(container.querySelector(".band-row")!.textContent)
    .toContain("证据年份 2017–2020（带年份 2/3 条）");
});

test("时效提示：超窗条数、有新版按论文去重、被更晚引用按论文去重并计数", () => {
  const { container } = render(
    <EvidenceTimeBand
      final={finalOf({
        anchors: {
          E1: anchorOf({ year: 2017, paper_id: "p1", in_window: false, superseded_by: "p9" }),
          E2: anchorOf({ year: 2017, paper_id: "p1", superseded_by: "p8" }),   // 同论文只算 1 篇
          E3: anchorOf({ year: 2020, paper_id: "p2", cited_by_newer: 3 }),
          E4: anchorOf({ paper_id: "p3" }),
        },
      })}
      papers={[]} onEvidence={vi.fn()} />,
  );
  const text = container.querySelector(".band-row")!.textContent!;
  expect(text).toContain("证据年份 2017–2020（带年份 3/4 条）");
  expect(text).toContain("1 条超窗");
  expect(text).toContain("1 篇有新版");
  expect(text).toContain("，其中 1 篇被库内更晚的论文引用");
});

test("年份按钮：找不到论文标题时不追加分隔点；同一年超过两篇论文只列前两个标题", () => {
  const { container } = render(
    <EvidenceTimeBand
      final={finalOf({
        anchors: {
          E1: anchorOf({ year: 2019, paper_id: "missing" }),
          E2: anchorOf({ year: 2020, paper_id: "a" }),
          E3: anchorOf({ year: 2020, paper_id: "b" }),
          E4: anchorOf({ year: 2020, paper_id: "c" }),
        },
      })}
      papers={[paperOf("a", "A"), paperOf("b", "B"), paperOf("c", "C")]}
      onEvidence={vi.fn()} />,
  );
  const buttons = [...container.querySelectorAll(".band-years button")];
  expect(buttons[0].getAttribute("title")).toBe("E1 · 2019");
  expect(buttons[1].getAttribute("title")).toBe("E2 · 2020 · A · B");
});

describe("非带年份分支", () => {
  test("锚点全部无年份且无时间窗 → null；有时间窗则仍显示时间窗行", () => {
    const undated = finalOf({ anchors: { E1: anchorOf({ year: null }) } });
    const { container, rerender } = render(
      <EvidenceTimeBand final={undated} papers={[]} onEvidence={vi.fn()} />,
    );
    expect(container.firstChild).toBeNull();
    rerender(
      <EvidenceTimeBand
        final={{ ...undated, time_window: { expr: "x", mode: "since", y_from: 2019, y_to: null, label: "2019 年起" } }}
        papers={[]} onEvidence={vi.fn()} />,
    );
    expect(container.querySelector(".band-row")!.textContent).toContain("时间窗 2019 年起");
  });
});
