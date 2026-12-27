/**
 * graph/KgChrome：实体图模式外壳件（工具条 / 类型筛选 / 实体详情抽屉）。
 * 覆盖：工具条公共段与信息条（未构建 / 已构建各事实 / payload 为空不出条）；
 * 类型筛选行计数、勾选态、隐藏提示与回调；抽屉 dialog 语义（焦点、Esc、遮罩、关闭）、
 * 类型/来源/社区芯片、指标、别名（去自身）、描述、社区摘要（EvidenceText / 状态文案回落）、
 * 出现论文链接、相邻实体点击、证据块空白归一截断；加载中 / 失败 / 无数据回落。
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import { KgEntityDrawer, KgToolbar, KgTypeChips } from "../KgChrome";
import type {
  KgCommunity, KgEntityDetail, KgEntityType, KgNode, KgPayload, KgStats,
} from "@/lib/api";

const nodeOf = (over: Partial<KgNode> = {}): KgNode => ({
  id: "kge_1", name: "transformer", type: "model", aliases: ["transformer", "vanilla transformer"],
  description: "一句话说明", source: "seed", paper_count: 2, mention_count: 5, degree: 4,
  community: 0, ...over,
});

const communityOf = (over: Partial<KgCommunity> = {}): KgCommunity => ({
  id: 0, label: "attention · transformer", member_count: 3, papers: 2, year_span: [2017, 2020],
  summary_status: "done", summary: "社区综述 [E1]",
  anchors: { "[E1]": { page: 2, section_path: "1", paper_id: "p1", chunk_id: "c1" } },
  members: ["kge_1"], ...over,
});

const statsOf = (over: Partial<KgStats> = {}): KgStats => ({
  built: true, entities: 10, mentions: 20, edges: 12, papers: 5, adjacency: {},
  by_source: { seed: 3, rule: 2, llm: 1 }, by_type: {}, llm_status: {},
  communities: 2, communities_summarized: 1, built_at: null,
  entities_total: 10, entities_in_scope: 10, isolated_dropped: 2, ...over,
});

const payloadOf = (over: Partial<KgPayload> = {}): KgPayload => ({
  nodes: [
    nodeOf(),
    nodeOf({ id: "kge_2", name: "attention", type: "method", source: "rule" }),
    nodeOf({ id: "kge_3", name: "BLEU", type: "metric", source: "llm" }),
  ],
  edges: [], communities: [communityOf()], stats: statsOf(), types: ["method", "model"], ...over,
});

const detailOf = (over: Partial<KgEntityDetail> = {}): KgEntityDetail => ({
  ...nodeOf(),
  papers: [{ id: "p1", title: "Attention Is All You Need", pub_year: 2017, mentions: 3 }],
  neighbors: [{ ...nodeOf({ id: "kge_2", name: "attention", type: "method" }), relation: "cooccur", weight: 5, direction: "out" }],
  chunks: [{
    chunk_id: "c1", paper_id: "p1", page: 3, section_path: "2 Method", kind: "detail",
    n: 1, block_ids: [], text: "证据\t文本\n多行   空白",
  }],
  community_info: {
    community_id: 0, label: "社区标签LLM", summary: "社区摘要LLM [E1]", summary_status: "done", member_count: 3,
  },
  ...over,
});

describe("KgToolbar", () => {
  const props = (over: Partial<Parameters<typeof KgToolbar>[0]> = {}) => ({
    immersive: false, setImmersive: vi.fn(),
    infoOpen: false, setInfoOpen: vi.fn(),
    showPicker: false, setShowPicker: vi.fn(),
    pickedIds: ["p1"] as string[],
    payload: payloadOf() as KgPayload | null,
    mode: "kg" as const, onMode: vi.fn(),
    onExportPng: vi.fn(), onExportJson: vi.fn(),
    ...over,
  });

  test("公共工具条 testid；信息条列举事实（实体/关系、社区、覆盖论文、来源分布、摘要进度）", () => {
    const setInfoOpen = vi.fn();
    const { container, rerender } = render(<KgToolbar {...props({ setInfoOpen })} />);
    expect(screen.getByTestId("kg-info")).toBeTruthy();
    expect(screen.getByTestId("kg-immersive")).toBeTruthy();
    expect(container.querySelector("[data-testid='kg-info-pop']")).toBeNull();
    fireEvent.click(screen.getByTestId("kg-info"));
    expect(setInfoOpen).toHaveBeenCalledTimes(1);
    expect((setInfoOpen.mock.calls[0][0] as (v: boolean) => boolean)(false)).toBe(true);

    rerender(<KgToolbar {...props({ infoOpen: true })} />);
    const pop = screen.getByTestId("kg-info-pop");
    expect(pop.id).toBe("kg-info-pop");
    const labels = [...pop.querySelectorAll(".chip")].map((c) => c.textContent);
    expect(labels).toEqual([
      "3 实体 · 0 关系",
      "1 实体社区",
      "覆盖 5 篇论文",
      "来源：种子 3 · 规则 2 · 模型 1",
      "社区摘要 1/2",
    ]);
    expect(pop.querySelector(".chip")!.getAttribute("title"))
      .toContain("库内共 10 个实体");
    expect(pop.querySelector(".chip")!.getAttribute("title")).toContain("孤立 2 个不进画布");

    // 尚未构建：如实说明不编造 0
    rerender(<KgToolbar {...props({ infoOpen: true, payload: payloadOf({ stats: statsOf({ built: false }) }) })} />);
    expect([...container.querySelectorAll("[data-testid='kg-info-pop'] .chip")].map((c) => c.textContent))
      .toEqual(["实体图尚未构建"]);

    // payload 为空：即使 infoOpen 也不渲染
    rerender(<KgToolbar {...props({ infoOpen: true, payload: null })} />);
    expect(container.querySelector("[data-testid='kg-info-pop']")).toBeNull();
  });
});

describe("KgTypeChips", () => {
  test("六类计数与标签、未筛选全勾选与提示、筛选后隐藏计数、点击回调", () => {
    const onToggle = vi.fn();
    const payload = payloadOf();
    const { container, rerender } = render(
      <KgTypeChips payload={payload} shown={null} onToggle={onToggle} />,
    );
    const bar = screen.getByRole("group", { name: "实体类型筛选" });
    expect(bar.getAttribute("data-testid")).toBe("kg-type-bar");
    const labels = [...bar.querySelectorAll("label.check-chip")];
    expect(labels.map((l) => l.textContent)).toEqual([
      "方法 1", "模型 1", "数据集 0", "任务 0", "指标 1", "其他 0",
    ]);
    expect(labels.map((l) => l.getAttribute("data-testid"))).toEqual([
      "kg-type-method", "kg-type-model", "kg-type-dataset",
      "kg-type-task", "kg-type-metric", "kg-type-other",
    ]);
    expect([...bar.querySelectorAll("input")].map((i) => (i as HTMLInputElement).checked))
      .toEqual(Array(6).fill(true));
    expect(screen.getByTestId("kg-type-meta").textContent).toBe("取消勾选 = 隐藏该类实体");
    fireEvent.click(bar.querySelectorAll("input")[0]);
    expect(onToggle).toHaveBeenCalledWith("method");

    rerender(<KgTypeChips payload={payload} shown={["method", "model"] as KgEntityType[]} onToggle={onToggle} />);
    expect([...container.querySelectorAll(".check-chip input")].map((i) => (i as HTMLInputElement).checked))
      .toEqual([true, true, false, false, false, false]);
    expect(container.querySelector("[data-testid='kg-type-meta']")!.textContent)
      .toBe("已隐藏 4 类 · 重新勾选即恢复");
  });
});

describe("KgEntityDrawer", () => {
  test("dialog 语义与关闭：自动聚焦、Esc 截停关闭、遮罩/关闭按钮、卸载还原焦点", () => {
    const trigger = document.createElement("button");
    document.body.appendChild(trigger);
    trigger.focus();
    const onClose = vi.fn();
    const { container, unmount } = render(
      <KgEntityDrawer node={nodeOf()} detail={detailOf()} detailErr=""
        communities={[communityOf()]} onClose={onClose} onPick={vi.fn()} />,
    );
    const dialog = screen.getByTestId("kg-drawer");
    expect(dialog.getAttribute("role")).toBe("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.getAttribute("aria-label")).toBe("实体详情：transformer");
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

  test("完整内容：类型/来源/社区芯片、指标、别名（去自身）、描述、社区摘要（[E#] 芯片）、论文链接、相邻实体点击、证据块", () => {
    const onPick = vi.fn();
    render(
      <KgEntityDrawer node={nodeOf()} detail={detailOf()} detailErr=""
        communities={[communityOf()]} onClose={vi.fn()} onPick={onPick} />,
    );
    const dialog = screen.getByTestId("kg-drawer");
    expect(dialog.querySelector(".gp-drawer-title")!.textContent).toBe("transformer");
    expect(dialog.querySelector(".gp-drawer-title")!.getAttribute("title")).toBe("transformer");

    const chips = [...dialog.querySelectorAll(".gp-drawer-chips > *")];
    expect(chips.map((c) => c.textContent)).toEqual(["模型", "种子词表", "社区标签LLM"]);
    expect(chips[0].className).toBe("badge ok");
    expect(chips[1].getAttribute("title")).toContain("实体来源：种子词表（人工）");
    expect(chips[2].getAttribute("title")).toBe("实体社区（共现图的 Louvain 划分，3 个实体）");

    const metrics = dialog.querySelector(".gp-drawer-metrics")!.textContent!.replace(/\s+/g, " ");
    expect(metrics).toContain("提及 5");
    expect(metrics).toContain("论文 2");
    expect(metrics).toContain("关联度 4");

    const aliases = dialog.querySelector("[data-testid='kg-aliases']")!;
    expect([...aliases.querySelectorAll(".chip")].map((c) => c.textContent))
      .toEqual(["vanilla transformer"]);
    expect(dialog.querySelector(".gp-role-reason")!.textContent).toBe("一句话说明");

    const summary = dialog.querySelector("[data-testid='kg-community-summary']")!;
    expect(summary.querySelector("h2")!.textContent).toBe("社区摘要");
    const evChip = summary.querySelector(".anchor-chip")!;
    expect(evChip.textContent).toBe("[E1]");
    expect(evChip.getAttribute("title")).toBe("p2 · §1");

    const paperLink = dialog.querySelector("a.accent")!;
    expect(paperLink.getAttribute("href")).toBe("/reader/p1");
    expect(paperLink.getAttribute("title")).toBe("Attention Is All You Need");
    expect(paperLink.textContent).toBe("Attention · 3 次");

    const nb = dialog.querySelector("[data-testid='kg-neighbor']") as HTMLButtonElement;
    expect(nb.textContent).toBe("attention");
    expect(nb.getAttribute("title")).toBe("cooccur · 权重 5 · 点击查看该实体");
    fireEvent.click(nb);
    expect(onPick).toHaveBeenCalledWith("kge_2");

    const chunk = dialog.querySelector("[data-testid='kg-chunk']")!;
    const src = chunk.querySelector("a.gp-quote-src")!;
    expect(src.getAttribute("href")).toBe("/reader/p1?page=3");
    expect(src.getAttribute("title")).toBe("2 Method");
    expect(src.textContent).toBe("p3 · §2 Method");
    expect(chunk.textContent).toContain("证据 文本 多行 空白…");
  });

  test("回落态：detail 为空显示「加载中…」；失败显示失败提示；空桶显示「无。」；无 detail 时用节点别名、无描述不渲染；社区摘要状态文案回落", () => {
    const node = nodeOf({
      name: "transformer", aliases: ["transformer", "tf"], description: "", community: 9,
    });
    const { container, rerender } = render(
      <KgEntityDrawer node={node} detail={null} detailErr=""
        communities={[communityOf({ id: 9, label: "规则社区", summary: "", summary_status: "pending" })]}
        onClose={vi.fn()} onPick={vi.fn()} />,
    );
    let dialog = screen.getByTestId("kg-drawer");
    // 节点别名兜底（去自身）；无描述不渲染
    expect([...dialog.querySelectorAll("[data-testid='kg-aliases'] .chip")].map((c) => c.textContent))
      .toEqual(["tf"]);
    expect(dialog.querySelector(".gp-role-reason")).toBeNull();
    expect(dialog.textContent).toContain("加载中…");
    // 社区摘要回落状态文案
    expect(dialog.querySelector("[data-testid='kg-community-summary']")!.textContent)
      .toContain("摘要待生成");
    // 社区 chip 用 community.label，标题带成员数
    const commChip = [...dialog.querySelectorAll(".gp-drawer-chips .chip")]
      .find((c) => c.textContent === "规则社区")!;
    expect(commChip.getAttribute("title")).toBe("实体社区（共现图的 Louvain 划分，3 个实体）");

    // detailErr
    rerender(<KgEntityDrawer node={node} detail={null} detailErr="boom"
      communities={[]} onClose={vi.fn()} onPick={vi.fn()} />);
    dialog = screen.getByTestId("kg-drawer");
    expect(dialog.textContent).toContain("详情加载失败，稍后重试。");
    // 无社区：chip 的 title 不带成员数
    const commChip2 = [...dialog.querySelectorAll(".gp-drawer-chips .chip")]
      .find((c) => c.textContent === "规则社区");
    expect(commChip2).toBeUndefined();
    const sourceChip = [...dialog.querySelectorAll(".gp-drawer-chips .chip")]
      .find((c) => c.textContent === "种子词表")!;
    expect(sourceChip).toBeTruthy();

    // detail 存在但桶为空 → 「无。」；摘要状态 unavailable 走 community_info；communities 为空时标题不带成员数
    rerender(<KgEntityDrawer node={node}
      detail={detailOf({
        papers: [], neighbors: [], chunks: [], aliases: [],
        community_info: { community_id: 9, label: "仅详情标签", summary: "", summary_status: "unavailable", member_count: 3 },
      })}
      detailErr="" communities={[]} onClose={vi.fn()} onPick={vi.fn()} />);
    dialog = screen.getByTestId("kg-drawer");
    expect(dialog.textContent).toContain("无。");
    expect(dialog.querySelector("[data-testid='kg-community-summary']")!.textContent)
      .toContain("暂不可用（LLM 未配置 / 不可用）");
    const commChip3 = [...dialog.querySelectorAll(".gp-drawer-chips .chip")]
      .find((c) => c.textContent === "仅详情标签")!;
    expect(commChip3.getAttribute("title")).toBe("实体社区（共现图的 Louvain 划分）");
    expect(container.querySelector(".drawer-mask")).toBeTruthy();
  });
});
