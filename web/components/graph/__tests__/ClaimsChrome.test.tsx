/**
 * graph/ClaimsChrome：论断图模式外壳件（工具条 / 极性筛选 / 论断清单 + 冲突清单 / 论断详情抽屉）。
 * 覆盖：极性徽标色映射；工具条公共段与信息条（含选中详情事实 / list 为空不出条）；
 * 极性筛选行计数、勾选态、隐藏提示与回调；清单行截断/极性徽标/支持冲突计数/选中类/点击回调、
 * 空清单、冲突极多时的 24 条截断；抽屉 dialog 语义（焦点、Esc、遮罩、关闭）、极性/论文链接/范围/冲突徽章、
 * 指标、别名（去自身 + 截 12）、证据链（页码链接 / 缺失页码 / 状态 / 空 / 加载中 / 失败）、
 * 出边入边行（关系徽标色、对方文本回落、置信度百分比、来源、点击切换）、本论断冲突行。
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import {
  ClaimDrawer, ClaimListPanel, ClaimsPolarityChips, ClaimsToolbar, claimPolarityBadge,
} from "../ClaimsChrome";
import type { ClaimConflict, ClaimDetail, ClaimEvidence, ClaimItem } from "@/lib/api";

const claimOf = (over: Partial<ClaimItem> = {}): ClaimItem => ({
  id: "c1", text_norm: "论断一", polarity: "positive", paper_id: "p1",
  support_count: 3, conflict_count: 1, last_seen: 0, ...over,
});

const conflictOf = (over: Partial<ClaimConflict> = {}): ClaimConflict => ({
  src_claim_id: "c1", dst_claim_id: "c2", confidence: 0.8, relation_source: "rule",
  src_text: "论断一", dst_text: "论断二", src_paper: "p1", dst_paper: "p2", ...over,
});

const evOf = (over: Partial<ClaimEvidence> = {}): ClaimEvidence => ({
  chunk_id: "ch1", paper_id: "paper-abcdefghij123456", page: 3, quote: "证据引文原文",
  status: "supported", artifact_id: "a1", seen_at: 0, ...over,
});

const detailOf = (over: Partial<ClaimDetail> = {}): ClaimDetail => ({
  ...claimOf(), scope: "paper", first_seen: 0, artifact_id: "a1", thread_id: "t1",
  evidence: [evOf()],
  edges_out: [{ dst_claim_id: "c2", relation: "supports", confidence: 0.75, relation_source: "rule" }],
  edges_in: [{ src_claim_id: "c3", relation: "contradicts", confidence: 0.5, relation_source: "llm" }],
  aliases: ["c1", "alias1234567890abc"], ...over,
});

test("claimPolarityBadge：肯定绿 / 否定红 / 限定橙 / 其它灰", () => {
  expect(claimPolarityBadge("positive")).toBe("badge ok");
  expect(claimPolarityBadge("negative")).toBe("badge danger");
  expect(claimPolarityBadge("qualified")).toBe("badge warn");
  expect(claimPolarityBadge("whatever")).toBe("badge gray");
});

describe("ClaimsToolbar", () => {
  const props = (over: Partial<Parameters<typeof ClaimsToolbar>[0]> = {}) => ({
    immersive: false, setImmersive: vi.fn(),
    infoOpen: false, setInfoOpen: vi.fn(),
    showPicker: false, setShowPicker: vi.fn(),
    pickedIds: ["p1"] as string[],
    list: [claimOf(), claimOf({ id: "c2", paper_id: "p2", polarity: "negative" })] as ClaimItem[] | null,
    conflicts: [conflictOf()],
    detail: null as ClaimDetail | null,
    mode: "claims" as const, onMode: vi.fn(),
    onExportPng: vi.fn(), onExportJson: vi.fn(),
    ...over,
  });

  test("公共工具条 testid 透传；信息条在 infoOpen 且有清单时列出事实（含选中详情时追加出/入边）", () => {
    const setInfoOpen = vi.fn();
    const { container, rerender } = render(<ClaimsToolbar {...props({ setInfoOpen })} />);
    expect(screen.getByTestId("claims-info")).toBeTruthy();
    expect(screen.getByTestId("claims-immersive")).toBeTruthy();
    expect(container.querySelector("[data-testid='claims-info-pop']")).toBeNull();
    fireEvent.click(screen.getByTestId("claims-info"));
    // 更新函数式 setter 语义
    expect(setInfoOpen).toHaveBeenCalledTimes(1);
    const updater = setInfoOpen.mock.calls[0][0] as (v: boolean) => boolean;
    expect(updater(false)).toBe(true);

    rerender(<ClaimsToolbar {...props({ infoOpen: true })} />);
    const pop = screen.getByTestId("claims-info-pop");
    expect(pop.id).toBe("claims-info-pop");
    expect([...pop.querySelectorAll(".chip")].map((c) => c.textContent)).toEqual([
      "2 论断 · 1 冲突对", "覆盖 2 篇论文",
    ]);
    expect(pop.querySelector(".chip")!.getAttribute("title")).toContain("清单按 last_seen 倒序");

    rerender(<ClaimsToolbar {...props({ infoOpen: true, detail: detailOf() })} />);
    expect([...container.querySelectorAll("[data-testid='claims-info-pop'] .chip")].map((c) => c.textContent))
      .toEqual(["2 论断 · 1 冲突对", "覆盖 2 篇论文", "选中关系：出 1 · 入 1"]);

    // 清单未加载（null）→ 即使 infoOpen 也不渲染信息条
    rerender(<ClaimsToolbar {...props({ infoOpen: true, list: null })} />);
    expect(container.querySelector("[data-testid='claims-info-pop']")).toBeNull();
  });
});

describe("ClaimsPolarityChips", () => {
  test("三类计数与标签；未筛选时全勾选、提示取消勾选口径；筛选后展示已隐藏类数；点击回调 onToggle", () => {
    const list = [
      claimOf({ id: "c1", polarity: "positive" }),
      claimOf({ id: "c2", polarity: "positive" }),
      claimOf({ id: "c3", polarity: "negative" }),
      claimOf({ id: "c4", polarity: "weird" as ClaimItem["polarity"] }),
    ];
    const onToggle = vi.fn();
    const { container, rerender } = render(
      <ClaimsPolarityChips list={list} shown={null} onToggle={onToggle} />,
    );
    const bar = screen.getByRole("group", { name: "论断极性筛选" });
    expect(bar.getAttribute("data-testid")).toBe("claims-polarity-bar");
    const labels = [...bar.querySelectorAll("label.check-chip")];
    expect(labels.map((l) => l.textContent)).toEqual(["肯定 2", "否定 1", "限定 0"]);
    expect(labels.map((l) => l.getAttribute("data-testid")))
      .toEqual(["claims-polarity-positive", "claims-polarity-negative", "claims-polarity-qualified"]);
    const boxes = labels.map((l) => l.querySelector("input") as HTMLInputElement);
    expect(boxes.map((b) => b.checked)).toEqual([true, true, true]);
    expect(screen.getByTestId("claims-polarity-meta").textContent)
      .toBe("取消勾选 = 隐藏该极性论断");
    fireEvent.click(boxes[1]);
    expect(onToggle).toHaveBeenCalledWith("negative");

    rerender(<ClaimsPolarityChips list={list} shown={["positive"]} onToggle={onToggle} />);
    expect([...container.querySelectorAll(".check-chip input")].map((b) => (b as HTMLInputElement).checked))
      .toEqual([true, false, false]);
    expect(container.querySelector("[data-testid='claims-polarity-meta']")!.textContent)
      .toBe("已隐藏 2 类 · 重新勾选即恢复");
  });
});

describe("ClaimListPanel", () => {
  test("清单行：极性徽标/截断文本/支持冲突计数/选中 accent 类/点击回调；冲突清单行 title 与高亮回调", () => {
    const onPick = vi.fn();
    const onHighlightConflict = vi.fn();
    const list = [
      claimOf({ id: "c1", text_norm: "这是第一条很长的论断文本".repeat(5), support_count: 3, conflict_count: 1 }),
      claimOf({ id: "c2", text_norm: "第二条论断", polarity: "negative", support_count: 0, conflict_count: 0 }),
    ];
    const conflicts = [conflictOf({ src_text: "第一条论断", dst_text: "第二条论断" })];
    const { container } = render(
      <ClaimListPanel list={list} conflicts={conflicts} selectedId="c2"
        onPick={onPick} onHighlightConflict={onHighlightConflict} />,
    );
    expect(container.querySelector(".gp-picker-head b")!.textContent).toBe("论断清单（2）");
    const items = [...container.querySelectorAll("[data-testid='claims-item']")] as HTMLButtonElement[];
    expect(items.length).toBe(2);
    expect(items[0].classList.contains("accent")).toBe(false);
    expect(items[1].classList.contains("accent")).toBe(true);
    const badge0 = items[0].querySelector(".badge")!;
    expect(badge0.className).toBe("badge ok");
    expect(badge0.textContent).toBe("肯定");
    expect(items[0].textContent).toContain("支 3 · 冲 1");
    expect(items[0].getAttribute("title")).toBe(list[0].text_norm);
    expect(items[0].textContent).toContain("这是第一条很长的论断文本");
    expect(items[0].textContent).not.toContain(list[0].text_norm);   // claimBrief 截断
    expect(items[1].querySelector(".badge")!.className).toBe("badge danger");
    fireEvent.click(items[0]);
    expect(onPick).toHaveBeenCalledWith("c1");

    const cfSection = container.querySelector("[data-testid='claims-conflicts']")!;
    expect(cfSection.querySelector("h2")!.textContent).toBe("冲突清单（1）");
    const cf = cfSection.querySelector("[data-testid='claims-conflict-item']") as HTMLButtonElement;
    expect(cf.querySelector(".badge.danger")!.textContent).toBe("矛盾");
    expect(cf.textContent).toContain("第一条论断 ⇄ 第二条论断");
    expect(cf.getAttribute("title"))
      .toBe("第一条论断 ⇄ 第二条论断 · 点击在画布上高亮这对冲突");
    fireEvent.click(cf);
    expect(onHighlightConflict).toHaveBeenCalledWith(["c1", "c2"]);
  });

  test("空态：空清单提示与「没有 contradicts」提示；超过 24 对冲突只列 24 条并提示其余数量", () => {
    const { container, rerender } = render(
      <ClaimListPanel list={[]} conflicts={[]} selectedId={null}
        onPick={vi.fn()} onHighlightConflict={vi.fn()} />,
    );
    expect(screen.getByTestId("claims-list-empty").textContent)
      .toContain("库内还没有论断");
    expect(container.querySelector("[data-testid='claims-conflicts']")!.textContent)
      .toContain("没有 contradicts 关系——论断口径一致，或关系构建尚未覆盖。");

    const many = Array.from({ length: 30 }, (_, i) => conflictOf({
      src_claim_id: `c${i}`, dst_claim_id: `d${i}`, src_text: `源${i}`, dst_text: `靶${i}`,
    }));
    rerender(
      <ClaimListPanel list={[claimOf()]} conflicts={many} selectedId={null}
        onPick={vi.fn()} onHighlightConflict={vi.fn()} />,
    );
    expect(container.querySelectorAll("[data-testid='claims-conflict-item']").length).toBe(24);
    expect(container.querySelector("[data-testid='claims-conflicts'] .stat-meta")!.textContent)
      .toBe("仅显示前 24 对，其余 6 对见接口与 JSON 导出");
  });
});

describe("ClaimDrawer", () => {
  const node = claimOf({
    id: "c1", text_norm: "这是一条需要截断显示的比较长的论断原文用于标题", polarity: "qualified",
    paper_id: "p1", support_count: 5, conflict_count: 2,
  });
  const list = [
    node,
    claimOf({ id: "c2", text_norm: "对方论断二", polarity: "negative" }),
    claimOf({ id: "c3", text_norm: "对方论断三", polarity: "positive" }),
  ];
  const conflicts = [
    conflictOf({ src_claim_id: "c1", dst_claim_id: "c2", confidence: 0.66, relation_source: "rule" }),
    conflictOf({
      src_claim_id: "c9", dst_claim_id: "c10", src_text: "冲突外源文本", dst_text: "冲突外靶文本",
    }),
  ];

  test("dialog 语义与关闭：自动聚焦、Esc 关闭并拦截、遮罩与关闭按钮回调、卸载还原焦点", () => {
    const trigger = document.createElement("button");
    document.body.appendChild(trigger);
    trigger.focus();
    const onClose = vi.fn();
    const { container, unmount } = render(
      <ClaimDrawer node={node} list={list} detail={detailOf()} detailErr=""
        conflicts={conflicts} onClose={onClose} onPick={vi.fn()} />,
    );
    const dialog = screen.getByTestId("claims-drawer");
    expect(dialog.getAttribute("role")).toBe("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.getAttribute("aria-label")).toBe("论断详情：这是一条需要截断显示的比较长的论断原文…");
    expect(document.activeElement).toBe(dialog);

    fireEvent.click(container.querySelector(".drawer-mask")!);
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.click(within(dialog).getByRole("button", { name: /关闭/ }));
    expect(onClose).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(3);
    fireEvent.keyDown(document, { key: "x" });
    expect(onClose).toHaveBeenCalledTimes(3);
    unmount();
    expect(document.activeElement).toBe(trigger);
    trigger.remove();
  });

  test("内容：极性/论文链接/范围/冲突徽章、指标、别名（去自身截 12）、证据链（页码链接/状态/截断/缺页码）、出边入边、本论断冲突", () => {
    const onPick = vi.fn();
    const detail = detailOf({
      scope: "experiment",
      evidence: [
        evOf({ chunk_id: "ch1", page: 3, quote: "证据引文原文", status: "supported" }),
        evOf({ chunk_id: "ch2", paper_id: "p2", page: null, quote: "待核对引文", status: "needs_check" }),
        evOf({ chunk_id: "ch3", paper_id: "p3", page: 7, quote: "未支持引文", status: "unsupported" }),
        evOf({ chunk_id: "ch4", paper_id: "p4", page: 8, quote: "缺席引文", status: "absent" }),
        evOf({ chunk_id: "ch5", paper_id: "p5", page: 9, quote: "其他状态", status: "weird" as ClaimEvidence["status"] }),
        evOf({ chunk_id: "ch6", paper_id: "p6", page: 10, quote: "第六条" }),
        evOf({ chunk_id: "ch7", paper_id: "p7", page: 11, quote: "第七条不应显示" }),
      ],
      edges_out: [
        { dst_claim_id: "c2", relation: "supports", confidence: 0.75, relation_source: "rule" },
        { dst_claim_id: "c9", relation: "extends", confidence: 0.4, relation_source: "llm" },
        { dst_claim_id: "ghost", relation: "mystery" as ClaimDetail["edges_out"][number]["relation"], confidence: 0.1, relation_source: "other" as ClaimDetail["edges_out"][number]["relation_source"] },
      ],
      edges_in: [
        { src_claim_id: "c3", relation: "contradicts", confidence: 0.5, relation_source: "llm" },
      ],
      aliases: ["c1", "alias1234567890abc", "short"],
    });
    const { container } = render(
      <ClaimDrawer node={node} list={list} detail={detail} detailErr=""
        conflicts={conflicts} onClose={vi.fn()} onPick={onPick} />,
    );
    const dialog = screen.getByTestId("claims-drawer");
    const head = dialog.querySelector(".gp-drawer-head")!;
    expect(head.querySelector(".gp-drawer-title")!.textContent).toBe(node.text_norm);
    expect(head.querySelector(".gp-drawer-title")!.getAttribute("title")).toBe(node.text_norm);

    const chips = [...dialog.querySelectorAll(".gp-drawer-chips > *")];
    const pol = chips.find((c) => c.textContent === "限定")!;
    expect(pol.className).toBe("badge warn");
    const paper = chips.find((c) => c.textContent === "打开论文 →")!;
    expect(paper.getAttribute("href")).toBe("/reader/p1");
    expect(chips.find((c) => c.textContent === "experiment")).toBeTruthy();
    expect(chips.find((c) => c.textContent === "冲突 ×2")!.className).toBe("badge danger");

    const metrics = dialog.querySelector(".gp-drawer-metrics")!.textContent!.replace(/\s+/g, " ");
    expect(metrics).toContain("支持 5 · 冲突 2 · 证据 7 条");

    const aliases = dialog.querySelector("[data-testid='claims-aliases']")!;
    expect([...aliases.querySelectorAll(".chip")].map((c) => c.textContent))
      .toEqual(["alias1234567", "short"]);

    const evRows = [...dialog.querySelectorAll("[data-testid='claims-evidence']")];
    expect(evRows.length).toBe(6);   // 最多 6 条
    expect(evRows[0].querySelector("a")!.getAttribute("href")).toBe("/reader/paper-abcdefghij123456?page=3");
    expect(evRows[0].querySelector("a")!.textContent).toBe("p3 · paper-abcdefghij1…");
    expect(evRows[0].querySelector("a")!.getAttribute("title"))
      .toBe("paper-abcdefghij123456 · ch1");
    expect(evRows[0].querySelector(".badge.ok")!.textContent).toBe("已支持");
    expect(evRows[0].textContent).toContain("证据引文原文");
    expect(evRows[1].querySelector("a")!.textContent).toBe("p? · p2");
    expect(evRows[1].querySelector(".badge.warn")!.textContent).toBe("待核对");
    expect(evRows[2].querySelector(".badge.gray")!.textContent).toBe("未支持");
    expect(evRows[3].querySelector(".badge.gray")!.textContent).toBe("缺席");
    expect(evRows[4].querySelector(".badge.gray")!.textContent).toBe("weird");
    expect(evRows[5].textContent).toContain("第六条");
    expect(dialog.textContent).not.toContain("第七条不应显示");

    const outs = [...dialog.querySelectorAll("[data-testid='claims-edge-out']")] as HTMLButtonElement[];
    expect(outs.length).toBe(3);
    expect(outs[0].querySelector(".badge.ok")!.textContent).toBe("支持");
    expect(outs[0].textContent).toContain("论断二");   // 冲突面文本覆盖清单同名键
    expect(outs[0].querySelector(".stat-meta")!.textContent).toBe("75% · 规则");
    expect(outs[0].getAttribute("title")).toBe("支持 · 置信度 75% · 点击查看该论断");
    fireEvent.click(outs[0]);
    expect(onPick).toHaveBeenCalledWith("c2");
    // 清单外论断用冲突面文本兜底；再未知回退 id
    expect(outs[1].querySelector(".badge.gray")!.textContent).toBe("扩展");
    expect(outs[1].textContent).toContain("冲突外源文本");
    expect(outs[1].querySelector(".stat-meta")!.textContent).toBe("40% · 模型");
    expect(outs[2].querySelector(".badge.gray")!.textContent).toBe("mystery");
    expect(outs[2].textContent).toContain("ghost");   // 清单与冲突面都查不到 → 回落 id
    expect(outs[2].querySelector(".stat-meta")!.textContent).toBe("10% · other");

    const ins = [...dialog.querySelectorAll("[data-testid='claims-edge-in']")] as HTMLButtonElement[];
    expect(ins.length).toBe(1);
    expect(ins[0].querySelector(".badge.danger")!.textContent).toBe("矛盾");
    expect(ins[0].textContent).toContain("对方论断三");
    expect(ins[0].querySelector(".stat-meta")!.textContent).toBe("50% · 模型");
    fireEvent.click(ins[0]);
    expect(onPick).toHaveBeenCalledWith("c3");

    const drawerConflicts = [...dialog.querySelectorAll("[data-testid='claims-drawer-conflict']")];
    expect(drawerConflicts.length).toBe(1);
    expect(drawerConflicts[0].textContent).toContain("论断二");
    expect(drawerConflicts[0].textContent).toContain("66%");
    expect(drawerConflicts[0].textContent).toContain("规则");
    expect(drawerConflicts[0].getAttribute("title")).toBe("论断一 ⇄ 论断二");
    expect(container.querySelector(".drawer-mask")).toBeTruthy();
  });

  test("空/加载中/失败态：无证据与无关系时显示「加载中…」或「无。」或失败提示；无别名的节点、无论文链接、无冲突", () => {
    const bareNode = claimOf({ id: "c1", polarity: "" as ClaimItem["polarity"], paper_id: "", conflict_count: 0, text_norm: "裸论断" });
    const { container, rerender } = render(
      <ClaimDrawer node={bareNode} list={[bareNode]} detail={null} detailErr=""
        conflicts={[]} onClose={vi.fn()} onPick={vi.fn()} />,
    );
    let dialog = screen.getByTestId("claims-drawer");
    expect([...dialog.querySelectorAll(".gp-drawer-chips > *")].map((c) => c.textContent))
      .toEqual(["极性未知"]);
    expect(dialog.querySelector(".gp-drawer-metrics")!.textContent!.replace(/\s+/g, " "))
      .toContain("证据 … 条");
    expect(dialog.querySelector("[data-testid='claims-aliases']")).toBeNull();
    expect(dialog.textContent).toContain("加载中…");
    expect(dialog.textContent).toContain("没有涉及本论断的 contradicts 关系。");

    // detailErr：错误提示
    rerender(<ClaimDrawer node={bareNode} list={[bareNode]} detail={null} detailErr="boom"
      conflicts={[]} onClose={vi.fn()} onPick={vi.fn()} />);
    dialog = screen.getByTestId("claims-drawer");
    expect(dialog.querySelectorAll(".kv").length).toBeGreaterThan(0);
    expect(dialog.textContent).toContain("详情加载失败，稍后重试。");

    // detail 有值但各桶为空：显示「无。」
    rerender(<ClaimDrawer node={bareNode} list={[bareNode]}
      detail={detailOf({ evidence: [], edges_out: [], edges_in: [], aliases: [] })}
      detailErr="" conflicts={[]} onClose={vi.fn()} onPick={vi.fn()} />);
    dialog = screen.getByTestId("claims-drawer");
    expect(dialog.textContent).toContain("证据 0 条");
    expect(dialog.querySelectorAll(".kv").length).toBeGreaterThan(0);
    expect(dialog.textContent).toContain("无。");

    // 有 detail 但 evidence 为空，edges 有：证据段显示「无。」、入边段显示「无。」
    rerender(<ClaimDrawer node={bareNode} list={[bareNode]}
      detail={detailOf({ evidence: [], edges_in: [] })}
      detailErr="" conflicts={[]} onClose={vi.fn()} onPick={vi.fn()} />);
    expect(container.querySelector("[data-testid='claims-edges-in']")!.textContent).toBe("无。");
  });
});
