/**
 * components/reader/ReferencesPanel.tsx：参考文献含金量面板。
 * 覆盖：visible=false 不渲染；手风琴开合类/aria/title/onToggle；含金量汇总（实质/背景/凑数）与
 * 隐藏凑数按钮（accent/aria-pressed/stopPropagation/过滤 perfunctory）；条目标题回落（title→raw→未解析）、
 * 含金量 chip 色与文案、意图 chip 映射与未知原样、无引用句标记、arXiv/库内（去版本号）/正文×N 芯片、
 * highlightRef 高亮；点击与 Enter/Space 跳转、其它键不响应；title 取 examples 以 —— 连接。
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import ReferencesPanel, { type ReferencesPanelProps } from "../ReferencesPanel";
import type { RefEntry } from "@/features/reader/docir-types";

const refOf = (over: Partial<RefEntry> = {}): RefEntry => ({
  index: 1, title: "Attention Is All You Need", arxiv_id: "1706.03762", ...over,
});

const propsOf = (over: Partial<ReferencesPanelProps> = {}): ReferencesPanelProps => ({
  visible: true,
  refs: [refOf()],
  open: true,
  onToggle: vi.fn(),
  panelRef: { current: null },
  highlightRef: null,
  onJump: vi.fn(),
  libraryArxivIds: new Set<string>(),
  fullRefsIndex: new Map<number, string[]>(),
  refQuality: null,
  hideCheapRefs: false,
  onHideCheapRefs: vi.fn(),
  ...over,
});

test("visible=false：不渲染任何内容", () => {
  const { container } = render(<ReferencesPanel {...propsOf({ visible: false })} />);
  expect(container.firstChild).toBeNull();
});

test("手风琴头：open 类、aria-expanded、title 随开合、点击回调 onToggle；无 refQuality 时不出过滤钮与汇总", () => {
  const onToggle = vi.fn();
  const { container, rerender } = render(<ReferencesPanel {...propsOf({ onToggle })} />);
  const root = container.querySelector(".card.acc.rd-refs")!;
  expect(root.classList.contains("open")).toBe(true);
  const head = root.querySelector(".rd-acc-toggle")!;
  expect(head.getAttribute("aria-expanded")).toBe("true");
  expect(head.getAttribute("title")).toBe("收起参考文献");
  expect(head.textContent).toContain("References（1 条 · 点击条目跳到正文首个引用处）");
  fireEvent.click(head);
  expect(onToggle).toHaveBeenCalledTimes(1);
  expect(container.querySelector(".rd-chip-btn")).toBeNull();
  expect(container.querySelector(".rd-ref-sum")).toBeNull();

  rerender(<ReferencesPanel {...propsOf({ onToggle, open: false })} />);
  expect(root.classList.contains("open")).toBe(false);
  expect(head.getAttribute("aria-expanded")).toBe("false");
  expect(head.getAttribute("title")).toBe("展开参考文献");
});

test("条目渲染：title/raw/未解析回落、arXiv 芯片、库内标记（剥离版本号）、正文 ×N、highlightRef on 类；点击与键盘跳转", () => {
  const refs: RefEntry[] = [
    refOf({ index: 1, title: "Title One", arxiv_id: "1706.03762v3" }),
    refOf({ index: 2, title: "", raw: "Raw Entry", arxiv_id: "" }),
    refOf({ index: 3, title: "", raw: "", arxiv_id: "2101.00001" }),
  ];
  const fullRefsIndex = new Map<number, string[]>([[1, ["b1", "b2"]]]);
  const onJump = vi.fn();
  const { container } = render(
    <ReferencesPanel {...propsOf({
      refs, onJump, highlightRef: 2,
      libraryArxivIds: new Set(["1706.03762"]), fullRefsIndex,
    })} />,
  );
  const rows = [...container.querySelectorAll(".rd-ref-row")] as HTMLElement[];
  expect(rows.length).toBe(3);
  expect(rows.map((r) => r.getAttribute("data-refidx"))).toEqual(["1", "2", "3"]);
  expect(rows.map((r) => r.classList.contains("on"))).toEqual([false, true, false]);
  expect(rows[0].querySelector(".rd-ref-idx")!.textContent).toBe("[1]");
  expect(rows[0].querySelector(".rd-ref-title")!.textContent).toBe("Title One");
  expect(rows[1].querySelector(".rd-ref-title")!.textContent).toBe("Raw Entry");
  expect(rows[2].querySelector(".rd-ref-title")!.textContent).toBe("（未解析出标题）");
  // 第一行：arXiv 芯片 + 库内（v3 剥离后命中）
  const chips1 = [...rows[0].querySelectorAll(".chip")].map((c) => c.textContent);
  expect(chips1).toEqual(["1706.03762v3", "库内", "正文 ×2"]);
  // 第二行无 arxiv/引用
  expect([...rows[1].querySelectorAll(".chip")]).toEqual([]);
  // 第三行 arxiv 不在库内
  expect([...rows[2].querySelectorAll(".chip")].map((c) => c.textContent)).toEqual(["2101.00001"]);
  expect(rows[0].querySelector(".chip[title='正文出现次数（当前页）']")!.textContent).toBe("正文 ×2");

  expect(rows[0].getAttribute("role")).toBe("button");
  expect(rows[0].getAttribute("tabIndex")).toBe("0");
  fireEvent.click(rows[0]);
  expect(onJump).toHaveBeenLastCalledWith(1);
  const enter = fireEvent.keyDown(rows[1], { key: "Enter" });
  expect(enter).toBe(false);
  expect(onJump).toHaveBeenLastCalledWith(2);
  fireEvent.keyDown(rows[2], { key: " " });
  expect(onJump).toHaveBeenLastCalledWith(3);
  fireEvent.keyDown(rows[0], { key: "a" });
  expect(onJump).toHaveBeenCalledTimes(3);
});

describe("含金量（refQuality）", () => {
  const quality = {
    1: { cls: "substantive", intent: "uses", weight: 0.9, mention_count: 3, examples: ["引句一", "引句二"] },
    2: { cls: "background", intent: "compares", weight: 0.5, mention_count: 1, examples: [] },
    3: { cls: "perfunctory", intent: "critiques", weight: 0.1, mention_count: 1, examples: [] },
    4: { cls: "perfunctory", intent: "background", weight: 0.12, mention_count: 2, examples: ["凑数引句"] },
    5: { cls: "weird", intent: "perfunctory", weight: 0.2, mention_count: 1, examples: [] },
    6: { cls: "background", intent: "custom_intent", weight: 0.4, mention_count: 1, examples: [] },
  };
  const refs = Array.from({ length: 7 }, (_, i) => refOf({ index: i + 1, title: `Ref ${i + 1}`, arxiv_id: "" }));

  test("汇总计数、过滤按钮 aria-pressed/accent 与 stopPropagation，隐藏凑数后仅过滤 perfunctory 条目（无引用句条目保留）", () => {
    const onToggle = vi.fn();
    const onHideCheapRefs = vi.fn();
    const { container, rerender } = render(
      <ReferencesPanel {...propsOf({ refs, refQuality: quality, onToggle, onHideCheapRefs })} />,
    );
    expect(container.querySelector(".rd-ref-sum")!.textContent!)
      .toMatch(/实质\s*1\s*·\s*背景\s*2\s*·\s*凑数\s*2/);
    const chipBtn = container.querySelector(".rd-chip-btn") as HTMLButtonElement;
    expect(chipBtn.textContent).toBe("隐藏凑数引用");
    expect(chipBtn.getAttribute("aria-pressed")).toBe("false");
    expect(chipBtn.classList.contains("accent")).toBe(false);
    fireEvent.click(chipBtn);
    expect(onHideCheapRefs).toHaveBeenCalledTimes(1);
    expect(onToggle).not.toHaveBeenCalled();   // stopPropagation

    rerender(<ReferencesPanel {...propsOf({ refs, refQuality: quality, hideCheapRefs: true })} />);
    const chipBtn2 = container.querySelector(".rd-chip-btn") as HTMLButtonElement;
    expect(chipBtn2.textContent).toBe("已隐藏凑数（点击恢复）");
    expect(chipBtn2.getAttribute("aria-pressed")).toBe("true");
    expect(chipBtn2.classList.contains("accent")).toBe(true);
    const idx = [...container.querySelectorAll(".rd-ref-row")].map((r) => r.getAttribute("data-refidx"));
    // 3/4 为 perfunctory 被隐藏；5 cls 非 perfunctory 保留；7 无引用句保留
    expect(idx).toEqual(["1", "2", "5", "6", "7"]);
  });

  test("条目内芯片：含金量色（实质 ok/凑数 warn/背景无附加色）+ 意图映射与未知原样 + 无引用句提示 + examples title", () => {
    const { container, rerender } = render(
      <ReferencesPanel {...propsOf({ refs, refQuality: quality, hideCheapRefs: false })} />,
    );
    const rows = [...container.querySelectorAll(".rd-ref-row")] as HTMLElement[];
    // 1: substantive + uses
    const q1 = rows[0].querySelectorAll(".chip");
    expect(q1[0].className).toBe("chip ok");
    expect(q1[0].textContent).toBe("实质");
    expect(q1[0].getAttribute("title")).toBe("含金量 0.9（3 处引用句）");
    expect(q1[1].textContent).toBe("沿用");
    expect(rows[0].getAttribute("title")).toBe("引句一\n——\n引句二");
    // 2: background + compares（无附加色类）
    const q2 = rows[1].querySelectorAll(".chip");
    expect(q2[0].className).toBe("chip ");
    expect(q2[0].textContent).toBe("背景");
    expect(q2[1].textContent).toBe("对比");
    expect(rows[1].getAttribute("title")).toBe("");   // examples 空数组 join → ""
    // 3: perfunctory + critiques
    const q3 = rows[2].querySelectorAll(".chip");
    expect(q3[0].className).toBe("chip warn");
    expect(q3[0].textContent).toBe("凑数");
    expect(q3[1].textContent).toBe("质疑");
    // 4: 意图 background → 背景
    expect(rows[3].querySelectorAll(".chip")[1].textContent).toBe("背景");
    expect(rows[3].getAttribute("title")).toBe("凑数引句");
    // 5: 未知 cls → 文案回落凑数且无 warn（仅 substantive/perfunctory 有色）
    expect(rows[4].querySelectorAll(".chip")[0].className).toBe("chip ");
    expect(rows[4].querySelectorAll(".chip")[0].textContent).toBe("凑数");
    expect(rows[4].querySelectorAll(".chip")[1].textContent).toBe("凑数");
    // 6: 未知 intent 原样显示
    expect(rows[5].querySelectorAll(".chip")[1].textContent).toBe("custom_intent");
    // 7: 无质量条目 → 无引用句；且无 title
    expect(rows[6].textContent).toContain("无引用句");
    expect(rows[6].querySelectorAll(".chip").length).toBe(0);
    expect(rows[6].getAttribute("title")).toBeNull();

    // refQuality 为 null 时同样不渲染「无引用句」（仅在有 refQuality 时提示）
    rerender(<ReferencesPanel {...propsOf({ refs, refQuality: null })} />);
    expect(container.textContent).not.toContain("无引用句");
  });
});
