/**
 * chat/AnswerParts：回答附属部件全家桶。
 * 覆盖：Pipeline 折叠/展开与并行检索聚合；FinalMeta 各类徽章、记忆冲突展开与深链跳转、
 * 证据清单导出（fetch / Blob 边界打桩）；OutlineView；GraphView；CompareTableView 单元格溯源与冲突；
 * Fold；Claims 汇总/展开/三态徽章/支撑 chip/键盘；EvidenceModal 对话框语义（焦点圈定与还原、
 * Esc、遮罩）/来源标签/读数标记/格子定位/图块缩略图/缺页码回退；freshnessText 全部口径；
 * hasBriefContent；MemoryBriefCard 计数/漂移/证据 chip 回放；MemoryLocModal 回放浮层。
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  Claims, CompareTableView, EvidenceModal, FinalMeta, Fold, freshnessText,
  GraphView, hasBriefContent, MemoryBriefCard, MemoryLocModal, OutlineView, Pipeline,
} from "../AnswerParts";
import type {
  Anchor, BriefEvidence, BriefItem, Claim, CompareTable, FinalEvent, GraphData,
  Hit, MemoryAnchor, MemoryBriefEvent, TraceCard,
} from "@/lib/api";
import { API } from "@/lib/api";

const routerPush = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: routerPush }) }));

vi.mock("@/components/PdfAnchored", () => ({
  default: (props: { paperId: string; page: number; bbox?: number[] }) => (
    <div data-testid="pdf-anchored" data-paper={props.paperId} data-page={String(props.page)}
      data-bbox={JSON.stringify(props.bbox ?? null)} />
  ),
}));

beforeEach(() => routerPush.mockClear());
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const cardOf = (node: string, over: Partial<TraceCard> = {}): TraceCard => ({
  node, title: `${node} 标题`, summary: `${node} 摘要`, payload: {}, ...over,
});

const finalOf = (over: Partial<FinalEvent> = {}): FinalEvent => ({
  answer: "答", claims: [], mode: "generative", guardrails: [], ...over,
});

const anchorOf = (over: Partial<Anchor> = {}): Anchor => ({
  page: 3, section_path: "2 Method", paper_id: "p1", paper_label: "Paper One",
  bbox: [0, 0, 1, 1], chunk_id: "c1", block_ids: ["b1"], ...over,
});

const memAnchorOf = (over: Partial<MemoryAnchor> = {}): MemoryAnchor => ({
  memory_id: "m1", kind: "finding", conversation_id: "conv1", turn: 1,
  thread_id: "t1", content: "当时的内容", ts: 1700000000, ...over,
});

const hitOf = (over: Partial<Hit> = {}): Hit => ({
  chunk_id: "c1", paper_id: "p1", page: 1, section_path: "1", score: 1, text: "命中文本", ...over,
});

let briefSeq = 0;
const briefItemOf = (over: Partial<BriefItem> = {}): BriefItem => {
  briefSeq += 1;
  return {
    hypothesis: {
      id: `h${briefSeq}`, content: "假设内容", status: "active", ts_iso: "2026-01-01T00:00:00Z",
      conversation_id: "c1", turn: 1, thread_id: "t1",
    },
    verdict: "supported", verdict_source: "judge", reasoning: "", confidence: 0.9,
    evidence: [], ...over,
  };
};

const briefEvidenceOf = (over: Partial<BriefEvidence> = {}): BriefEvidence => ({
  source: "memory", kind: "finding",
  content: "这是一段很长的证据内容超过二十六个字符用来验证截断效果",
  memory_id: "m1", conversation_id: "conv123", turn: 2, thread_id: "th1",
  e_refs: [], ts_iso: "2026-01-02T00:00:00Z", ...over,
});

describe("Pipeline", () => {
  test("面包屑芯片：retrieve_task 合并为「并行检索 ×N」；点击与键盘切换展开，详情渲染卡片与 payload", () => {
    const cards: TraceCard[] = [
      cardOf("router", { title: "路由", summary: "s1", payload: { a: 1 } }),
      cardOf("retrieve_task", { title: "检索 1" }),
      cardOf("retrieve_task", { title: "检索 2" }),
      cardOf("executor_fuse", { title: "融合", summary: "s2", payload: { big: "x".repeat(500) } }),
    ];
    const { container } = render(<Pipeline cards={cards} />);
    const root = container.querySelector(".pipeline")!;
    expect(root.getAttribute("role")).toBe("button");
    expect(root.getAttribute("tabIndex")).toBe("0");
    expect(root.getAttribute("aria-expanded")).toBe("false");
    expect([...root.querySelectorAll(".pipe-row .chip")].map((c) => c.textContent))
      .toEqual(["路由", "并行检索 ×2", "融合"]);

    fireEvent.click(root);
    expect(root.getAttribute("aria-expanded")).toBe("true");
    expect(root.classList.contains("open")).toBe(true);
    const pipeCards = [...root.querySelectorAll(".pipe-card")];
    expect(pipeCards.length).toBe(4);
    expect(pipeCards[0].textContent).toContain("路由 · s1");
    expect(pipeCards[0].querySelector("pre")!.textContent).toBe('{\n "a": 1\n}');
    expect(pipeCards[1].querySelector("pre")).toBeNull();   // 空 payload 不出 pre
    expect(pipeCards[3].querySelector("pre")!.textContent!.length).toBe(420);

    fireEvent.keyDown(root, { key: "Enter" });
    expect(root.getAttribute("aria-expanded")).toBe("false");
    fireEvent.keyDown(root, { key: " " });
    expect(root.getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(root, { key: "a" });
    expect(root.getAttribute("aria-expanded")).toBe("true");
  });
});

describe("FinalMeta", () => {
  test("普通生成回答且无任何元信息 → 不渲染；只有未知 guardrail 也不渲染", () => {
    const { container, rerender } = render(<FinalMeta final={finalOf()} />);
    expect(container.firstChild).toBeNull();
    rerender(<FinalMeta final={finalOf({ guardrails: ["totally_unknown"] })} />);
    expect(container.firstChild).toBeNull();
  });

  test("徽章齐全：协作链 / 抽取式 / 部分回答 / guardrails（未知键过滤）/ 数值不一致 / 充分性", () => {
    const final = finalOf({
      mode: "extractive",
      handoffs: [
        { from: "router", to: "reader", note: "n1" },
        { from: "router", to: "writer", note: "n2" },
        { from: "reader", to: "compare", note: "n3" },
      ],
      partial_missing: ["子问题A", "子问题B"],
      guardrails: ["timeout", "unknown_xyz", "invalid_citation:E9"],
      conflicts: [
        { claim_a: 0, claim_b: 1, text_a: "A 10", text_b: "B 20", evidence_a: { eid: "E1" }, evidence_b: { eid: "E2" }, source: "rule" },
      ],
      sufficiency: { verdict: "partial", covered: ["方法"], missing: ["实验", "结果"], confidence: 0.6 },
    });
    const { container } = render(<FinalMeta final={final} />);
    const meta = container.querySelector(".final-meta")!;
    const handoff = [...meta.querySelectorAll(".badge")].find((b) => b.textContent!.includes("协作链"))!;
    expect(handoff.textContent).toBe("协作链 reader → writer → compare");
    expect(handoff.getAttribute("title")).toBe("router → reader：n1\nrouter → writer：n2\nreader → compare：n3");
    expect(meta.textContent).toContain("抽取式证据模式（无 LLM）");
    const partial = [...meta.querySelectorAll(".badge")].find((b) => b.textContent!.includes("部分回答"))!;
    expect(partial.textContent).toBe("部分回答 · 2 个子问题未在文档中找到明确表述");
    expect(partial.getAttribute("title")).toBe("以下子问题文档未明确说明：\n子问题A\n子问题B");
    expect(meta.textContent).toContain("执行超时");
    expect(meta.textContent).toContain("越界引用 E9 已剔除");
    expect(meta.textContent).not.toContain("unknown");
    const conflict = [...meta.querySelectorAll(".badge")].find((b) => b.textContent!.includes("数值不一致"))!;
    expect(conflict.textContent).toBe("数值不一致 ×1（并列呈现，待核对）");
    expect(conflict.getAttribute("title")).toContain("· A 10 [E1]\n  vs B 20 [E2]");
    expect(conflict.getAttribute("title")).toContain("规则口径 source=rule，不作孰对孰错裁决");
    expect(meta.textContent).toContain("充分性 partial · 覆盖 1/3 面");
    const suff = [...meta.querySelectorAll(".badge")].find((b) => b.textContent!.includes("充分性"))!;
    expect(suff.getAttribute("title")).toBe("子问题覆盖面：\n已覆盖：方法\n缺失：实验、结果");
  });

  test("充分性 partial 且覆盖/缺失都为空时 title 显示「（无）」", () => {
    const { container } = render(
      <FinalMeta final={finalOf({ sufficiency: { verdict: "partial", covered: [], missing: [], confidence: 0 } })} />,
    );
    const suff = [...container.querySelectorAll(".badge")].find((b) => b.textContent!.includes("充分性"))!;
    expect(suff.getAttribute("title")).toBe("子问题覆盖面：\n已覆盖：（无）\n缺失：（无）");
    expect(suff.textContent).toContain("覆盖 0/0 面");
  });

  test("记忆冲突：徽章点击/键盘展开清单，带 memory_id 的条目点击与 Enter 跳 /memory?event=…，缺 id 的不可点", () => {
    const final = finalOf({
      memory_conflicts: [
        { memory_id: "mem 1", memory_text: "记忆说 A", memory_origin: "user", claim_text: "论文说 B", evidence: { eid: "E4" } },
        { memory_text: "记忆说 C", claim_text: "论文说 D" },
      ],
    });
    const { container, getByTestId } = render(<FinalMeta final={final} />);
    const badge = getByTestId("mc-conflict-badge");
    expect(badge.textContent).toContain("记忆与论文不一致 ×2");
    expect(badge.getAttribute("aria-expanded")).toBe("false");
    expect(badge.getAttribute("role")).toBe("button");
    expect(badge.getAttribute("tabIndex")).toBe("0");
    expect(badge.getAttribute("title")).toContain("· [mem 1] 记忆说 A（user）\n  vs 论文说 B [E4]");

    fireEvent.click(badge);
    expect(badge.getAttribute("aria-expanded")).toBe("true");
    const list = getByTestId("mc-conflict-list");
    const items = within(list).getAllByTestId("mc-conflict-item");
    expect(items.length).toBe(2);
    expect(items[0].getAttribute("role")).toBe("button");
    expect(items[0].getAttribute("tabIndex")).toBe("0");
    expect(items[0].getAttribute("data-memory-id")).toBe("mem 1");
    expect([...items[0].querySelectorAll(".chip")].map((c) => c.textContent)).toEqual(["mem 1", "E4"]);
    fireEvent.click(items[0]);
    expect(routerPush).toHaveBeenCalledWith("/memory?event=mem%201");

    fireEvent.keyDown(items[0], { key: "Enter" });
    expect(routerPush).toHaveBeenCalledTimes(2);

    expect(items[1].getAttribute("role")).toBeNull();
    expect(items[1].getAttribute("tabIndex")).toBeNull();
    expect(items[1].getAttribute("title")).toBe("该冲突缺记忆 id，无法跳转");
    fireEvent.click(items[1]);
    expect(routerPush).toHaveBeenCalledTimes(2);

    fireEvent.keyDown(badge, { key: " " });
    expect(badge.getAttribute("aria-expanded")).toBe("false");
    expect(container.querySelector("[data-testid='mc-conflict-list']")).toBeNull();
    fireEvent.keyDown(badge, { key: "Enter" });
    expect(container.querySelector("[data-testid='mc-conflict-list']")).toBeTruthy();
  });

  test("导出证据清单：点击与 Enter 都请求 manifest、生成 Blob 下载并释放对象 URL；失败与抛错静默", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const createURL = vi.fn(() => "blob:abc");
    const revokeURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createURL });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeURL });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    const { getByText } = render(<FinalMeta final={finalOf({ artifact_id: "art1" })} />);
    const badge = getByText("导出证据清单");
    expect(badge.getAttribute("role")).toBe("button");
    expect(badge.getAttribute("tabIndex")).toBe("0");
    expect(badge.getAttribute("title")).toContain("art1");

    fetchMock.mockResolvedValueOnce({ ok: true, json: vi.fn().mockResolvedValue({ a: 1 }) });
    fireEvent.click(badge);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(`${API}/api/artifacts/art1/manifest`));
    await waitFor(() => expect(clickSpy).toHaveBeenCalledTimes(1));
    expect(createURL).toHaveBeenCalledTimes(1);
    expect(revokeURL).toHaveBeenCalledWith("blob:abc");

    fetchMock.mockResolvedValueOnce({ ok: true, json: vi.fn().mockResolvedValue({ b: 2 }) });
    fireEvent.keyDown(badge, { key: "Enter" });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(clickSpy).toHaveBeenCalledTimes(2));

    // 非 2xx：直接返回，不下载
    fetchMock.mockResolvedValueOnce({ ok: false });
    fireEvent.click(badge);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(clickSpy).toHaveBeenCalledTimes(2);

    // 网络异常：吞掉不抛
    fetchMock.mockRejectedValueOnce(new Error("network down"));
    fireEvent.click(badge);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(clickSpy).toHaveBeenCalledTimes(2);
  });
});

describe("OutlineView / GraphView / Fold", () => {
  test("OutlineView：列出全部大纲小节", () => {
    const { container } = render(<OutlineView outline={{ title: "T", sections: ["引言", "方法", "实验"] }} />);
    expect(container.querySelector(".artifact-title")!.textContent)
      .toContain("写作大纲（Writer Agent · 正文按此结构生成，逐节带引用）");
    expect([...container.querySelectorAll("ol li")].map((li) => li.textContent))
      .toEqual(["引言", "方法", "实验"]);
  });

  test("GraphView：标题统计（节点/边/外部引用/backend）与 Top PageRank 行；无 metrics 时回落 0 边与空态", () => {
    const graph: GraphData = {
      nodes: [{ id: "p1", title: "A", arxiv_id: "" }, { id: "p2", title: "B", arxiv_id: "" }],
      edges: [{ source: "p1", target: "p2" }],
      external_count: 4,
      metrics: {
        backend: "networkx", edge_count: 3,
        nodes: [
          {
            paper_id: "p1", title: "Transformer 论文标题非常非常长超过三十个字符需要被截断显示",
            pagerank: 0.5, in_degree: 2, out_degree: 1, betweenness: 0, year: 2020, community: 0, role: "core",
          },
          {
            paper_id: "p2", title: "短标题", pagerank: 0.25,
            in_degree: 1, out_degree: 1, betweenness: 0, year: null, community: 0, role: "core",
          },
        ],
      },
    };
    const { container, rerender } = render(<GraphView graph={graph} />);
    const title = container.querySelector(".artifact-title")!.textContent!;
    expect(title).toBe(
      "引用图谱（Graph Agent · 仅由 references 元数据建边 · 2 节点 · 3 边 · 外部引用 4 条 · backend networkx）",
    );
    const rows = [...container.querySelectorAll(".pr-row")];
    expect(rows.length).toBe(2);
    expect(rows[0].querySelector(".ellipsis")!.textContent).toBe(graph.metrics!.nodes[0].title.slice(0, 30));
    expect(rows[0].querySelector(".num")!.textContent).toBe("PageRank 0.5 · 被引 2 · 引出 1");
    expect(rows[0].querySelector(".pr-track i")!.getAttribute("style")).toContain("width: 100%");

    rerender(<GraphView graph={{ nodes: [], edges: [] }} />);
    const emptyTitle = container.querySelector(".artifact-title")!.textContent!;
    expect(emptyTitle).toBe(
      "引用图谱（Graph Agent · 仅由 references 元数据建边 · 0 节点 · 0 边 · backend ）",   // metrics 缺省时 backend 后为空
    );
    expect(container.textContent).toContain("库内暂无引用边。");
    expect(container.querySelector("a")!.getAttribute("href")).toBe("/graph");
  });

  test("Fold：details/summary 渲染标题与折叠内容", () => {
    const { container } = render(<Fold title={<span>标题节点</span>}><p>折叠内容</p></Fold>);
    const details = container.querySelector("details.fold")!;
    expect(details.querySelector("summary")!.textContent).toBe("标题节点");
    expect(details.querySelector(".fold-body p")!.textContent).toBe("折叠内容");
  });
});

describe("CompareTableView", () => {
  const tableOf = (over: Partial<CompareTable> = {}): CompareTable => ({
    papers: ["p1", "p2"],
    titles: { p1: "Transformer 论文标题很长很长很长很长很长很长" },
    rows: [
      {
        dimension: "模型",
        cells: [
          {
            paper_id: "p1", found: true, chunk_id: "c1", eid: "E1", page: 3,
            section_path: "2 Method", quote: "长引文".repeat(40),
          },
          { paper_id: "p2", found: false },
        ],
      },
    ],
    ...over,
  });

  test("表头截断标题并带 P 序号；找到的格子渲染 chip+引文截断，未找到的显示「未找到」", () => {
    const anchors = { E1: anchorOf({ chunk_id: "c1" }) };
    const { container } = render(<CompareTableView table={tableOf()} anchors={anchors} />);
    const ths = [...container.querySelectorAll("thead th")];
    expect(ths[0].textContent).toBe("维度");
    expect(ths[1].textContent).toBe(`P1 · ${"Transformer 论文标题很长很长很长很长很长很长".slice(0, 22)}`);
    expect(ths[2].textContent).toBe("P2 · P2");
    const dim = container.querySelector("td.dim")!;
    expect(dim.textContent).toBe("模型");
    expect(dim.querySelector(".badge")).toBeNull();

    const cells = [...container.querySelectorAll("tbody td")];
    const chip = cells[1].querySelector(".chip")!;
    expect(chip.textContent).toBe("E1 · 原文 p3 · §2 Method");
    expect(chip.getAttribute("role")).toBe("button");
    expect(chip.getAttribute("tabIndex")).toBe("0");
    expect(chip.classList.contains("clickable")).toBe(true);
    expect(chip.getAttribute("title")).toBe("点击查看原文页 + 高亮");
    const quote = cells[1].querySelector(".kv")!.textContent!;
    expect(quote).toBe(`${"长引文".repeat(40).slice(0, 90)}…`);
    expect(cells[2].querySelector(".badge.warn")!.textContent).toBe("未找到");
  });

  test("点击与键盘激活可溯源格子：回调 (eid, anchor, quote)；无匹配锚点的格子不可点、无 eid 时省略编号", () => {
    const a1 = anchorOf({ chunk_id: "c1" });
    const onEvidence = vi.fn();
    const { container, rerender } = render(
      <CompareTableView table={tableOf()} anchors={{ E1: a1 }} onEvidence={onEvidence} />,
    );
    let chip = container.querySelector("tbody td .chip")!;
    fireEvent.click(chip);
    const quote = "长引文".repeat(40);
    expect(onEvidence).toHaveBeenLastCalledWith("E1", a1, quote);
    fireEvent.keyDown(chip, { key: "Enter" });
    expect(onEvidence).toHaveBeenLastCalledWith("E1", a1, quote);
    expect(onEvidence).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(chip, { key: " " });
    expect(onEvidence).toHaveBeenCalledTimes(3);
    fireEvent.keyDown(chip, { key: "a" });
    expect(onEvidence).toHaveBeenCalledTimes(3);

    // 锚点缺失：不可点样式、无 role/tabIndex/title
    rerender(<CompareTableView table={tableOf()} anchors={{}} onEvidence={onEvidence} />);
    chip = container.querySelector("tbody td .chip")!;
    expect(chip.classList.contains("clickable")).toBe(false);
    expect(chip.getAttribute("role")).toBeNull();
    expect(chip.getAttribute("tabIndex")).toBeNull();
    expect(chip.getAttribute("title")).toBeNull();
    fireEvent.click(chip);
    expect(onEvidence).toHaveBeenCalledTimes(3);

    // 无 eid、无 page、无 section_path：回退「原文 p1 · §前言」
    const t2 = tableOf({
      rows: [{
        dimension: "维度",
        conflict: true,
        cells: [{ paper_id: "p1", found: true, chunk_id: "cx", page: undefined, section_path: "", quote: "短" }],
      }],
    });
    rerender(<CompareTableView table={t2} anchors={{}} />);
    const c2 = container.querySelector("tbody td:nth-child(2) .chip")!;
    expect(c2.textContent).toBe("原文 p1 · §前言");
    expect(c2.textContent).not.toContain("undefined");
    expect(container.querySelector("td.dim .badge.warn")!.textContent).toContain("冲突");
  });
});

describe("Claims", () => {
  test("无 claims 整块不渲染", () => {
    const { container } = render(<Claims claims={[]} hits={[]} />);
    expect(container.firstChild).toBeNull();
  });

  test("汇总行：四态计数按顺序拼接（已支持在前 / 无已支持时以「（」起头），点击切换展开", () => {
    const claims: Claim[] = [
      { text: "s1", status: "supported", support: [] },
      { text: "s2", status: "supported", support: [] },
      { text: "n1", status: "needs_check", support: [] },
      { text: "a1", status: "absent", support: [] },
      { text: "u1", status: "unsupported", support: [] },
    ];
    const { container, getByTestId, rerender } = render(<Claims claims={claims} hits={[]} />);
    const head = getByTestId("claims-toggle");
    expect(head.getAttribute("aria-expanded")).toBe("false");
    expect(head.textContent).toContain(
      "逐论断溯源 · 5 条（已验证 2 · 需核对 1 · 未涉及 1 · 未验证 1）",
    );
    expect(container.querySelector(".claims-block")!.classList.contains("open")).toBe(false);
    fireEvent.click(head);
    expect(head.getAttribute("aria-expanded")).toBe("true");
    expect(container.querySelector(".claims-block")!.classList.contains("open")).toBe(true);
    fireEvent.click(head);
    expect(head.getAttribute("aria-expanded")).toBe("false");

    rerender(<Claims claims={[{ text: "n", status: "needs_check", support: [] }]} hits={[]} />);
    expect(getByTestId("claims-toggle").textContent).toContain("逐论断溯源 · 1 条（需核对 1）");

    rerender(<Claims claims={[
      { text: "a", status: "absent", support: [] },
      { text: "u", status: "unsupported", support: [] },
    ]} hits={[]} />);
    expect(getByTestId("claims-toggle").textContent).toContain("逐论断溯源 · 2 条（未涉及 1 · 未验证 1）");
  });

  test("论断行：三态徽章与类名、引文/语义徽章、长文本 160 字截断、需核对未命中数值提示", () => {
    const long = "论".repeat(170);
    const claims: Claim[] = [
      {
        text: long, status: "supported", support: [], quote_status: "unverified",
        semantic_status: "partial",
      },
      {
        text: "需核对", status: "needs_check", support: [],
        unverified_numbers: ["3.2", "4.5"], semantic_status: "unchecked",
      },
      { text: "未涉及", status: "absent", support: [] },
      { text: "未验证", status: "unsupported", support: [] },
    ];
    const { container } = render(<Claims claims={claims} hits={[]} />);
    const rows = [...container.querySelectorAll(".claim")];
    expect(rows.length).toBe(4);
    expect(rows[0].classList.contains("unverified")).toBe(false);
    expect(rows[0].classList.contains("needs-check")).toBe(false);
    expect(rows[1].classList.contains("needs-check")).toBe(true);
    expect(rows[2].classList.contains("absent")).toBe(true);
    expect(rows[3].classList.contains("unverified")).toBe(true);
    // 第一行：已验证 + 引文待核 + 部分支撑
    expect([...rows[0].querySelectorAll(".claim-row .badge")].map((b) => b.textContent))
      .toEqual(["已验证", "引文待核", "部分支撑"]);
    expect(rows[0].querySelector(".claim-row span:last-child")!.textContent)
      .toBe(`${"论".repeat(160)}…`);
    // 第二行：需核对 + 语义未核 + 未命中数值提示
    expect([...rows[1].querySelectorAll(".claim-row .badge")].map((b) => b.textContent))
      .toEqual(["需核对", "语义未核"]);
    expect(rows[1].querySelector(".anchor-warn")!.textContent)
      .toBe("以下数值未在证据原文中命中：3.2、4.5（请人工核对）");
    expect(rows[0].querySelector(".anchor-warn")).toBeNull();
    expect(rows[2].querySelector(".badge.gray")!.getAttribute("title"))
      .toContain("诚实负向发现");
    expect(rows[3].querySelector(".badge.warn")!.textContent).toBe("未验证");
  });

  test("支撑 chip：点击原始块级 bbox 优先、无名锚点也能回调 undefined；Enter/Space 激活；不冒泡展开论断", () => {
    const a1 = anchorOf({ chunk_id: "c1" });
    const a2 = anchorOf({ chunk_id: "c2", page: 4 });
    const onEvidence = vi.fn();
    const claims: Claim[] = [{
      text: "短论断", status: "supported",
      support: [
        {
          eid: "E1", page: 2, section_path: "1 Intro", chunk_id: "c1", quote: "q1",
          block_bbox: [0.1, 0.2, 0.3, 0.4],
        },
        { eid: "E2", page: 4, section_path: "", chunk_id: "c2", quote: "q2" },
        { eid: "E9", page: 5, section_path: "X", chunk_id: "c9", quote: "q9" },
      ],
    }];
    const { container } = render(
      <Claims claims={claims} anchors={{ E1: a1, E2: a2 }} hits={[]} onEvidence={onEvidence} />,
    );
    const row = container.querySelector(".claim")!;
    const chips = [...row.querySelectorAll(".anchor-chip")];
    expect(chips.length).toBe(3);
    expect(chips[0].textContent).toBe("E1 · p2 §1 Intro");
    expect(chips[0].getAttribute("role")).toBe("button");
    expect(chips[0].getAttribute("tabIndex")).toBe("0");
    expect(chips[0].getAttribute("title")).toBe("点击查看原文 p2（原句块级高亮）");
    expect(chips[1].textContent).toBe("E2 · p4 §前言");
    expect(chips[1].getAttribute("title")).toBe("点击查看原文 p4");
    expect(chips[2].getAttribute("title")).toBeNull();

    fireEvent.click(chips[0]);
    expect(onEvidence).toHaveBeenLastCalledWith("E1", { ...a1, bbox: [0.1, 0.2, 0.3, 0.4] }, "q1");
    // 点击支撑 chip 不展开论断详情
    expect(row.getAttribute("aria-expanded")).toBe("false");
    expect(row.querySelector(".evidence")).toBeNull();

    fireEvent.keyDown(chips[1], { key: "Enter" });
    expect(onEvidence).toHaveBeenLastCalledWith("E2", a2, "q2");
    fireEvent.keyDown(chips[2], { key: " " });
    expect(onEvidence).toHaveBeenLastCalledWith("E9", undefined, "q9");
    expect(onEvidence).toHaveBeenCalledTimes(3);
  });

  test("展开论断：点击/键盘切换 aria-expanded；support 有 quote 用 quote，空 quote 回退命中块文本；缺面/未验证有如实说明", () => {
    const claims: Claim[] = [
      {
        text: "已支持论断", status: "supported",
        support: [
          { eid: "E1", page: 2, section_path: "1 Intro", chunk_id: "c1", quote: "原文引句" },
          { eid: "E2", page: 4, section_path: "", chunk_id: "c2", quote: "" },
        ],
      },
      { text: "未涉及论断", status: "absent", support: [] },
      { text: "未验证论断", status: "unsupported", support: [] },
    ];
    const { container } = render(<Claims claims={claims} hits={[hitOf({ chunk_id: "c2", text: "命中块全文" })]} />);
    const rows = [...container.querySelectorAll(".claim")];
    expect(rows[0].getAttribute("role")).toBe("button");
    expect(rows[0].getAttribute("tabIndex")).toBe("0");

    fireEvent.click(rows[0]);
    expect(rows[0].getAttribute("aria-expanded")).toBe("true");
    const evidences = [...rows[0].querySelectorAll(".evidence")];
    expect(evidences.length).toBe(2);
    expect(evidences[0].textContent).toBe("E1 · 原文 · 第 2 页 · 1 Intro原文引句");
    expect(evidences[1].textContent).toBe("E2 · 原文 · 第 4 页 · 前言命中块全文");

    fireEvent.keyDown(rows[0], { key: "Enter" });
    expect(rows[0].getAttribute("aria-expanded")).toBe("false");
    expect(rows[0].querySelector(".evidence")).toBeNull();

    // 切换到第二行（同一时间只展开一条）
    fireEvent.click(rows[1]);
    expect(rows[1].getAttribute("aria-expanded")).toBe("true");
    expect(rows[1].querySelector(".evidence")!.textContent)
      .toBe("系统如实报告该论文未涉及此维度（诚实负向发现，非编造）。");
    fireEvent.keyDown(rows[2], { key: " " });
    expect(rows[2].getAttribute("aria-expanded")).toBe("true");
    expect(rows[1].getAttribute("aria-expanded")).toBe("false");
    expect(rows[2].querySelector(".evidence")!.textContent)
      .toBe("检索结果中未找到支撑此论断的原文，请人工核对。");
  });
});

describe("EvidenceModal", () => {
  test("完整证据卡：dialog 语义、来源标签/读数标记/格子定位、PdfAnchored 入参、引文、关闭按钮；焦点圈定与关后还原", () => {
    const trigger = document.createElement("button");
    document.body.appendChild(trigger);
    trigger.focus();
    const onClose = vi.fn();
    const anchor = anchorOf({
      source_label: "caption", has_readout: true, cell_row: 0, cell_col: 1, cell_text: "0.91",
    });
    const { container, unmount } = render(
      <EvidenceModal loc={{ eid: "E1", anchor, quote: "引文内容" }} onClose={onClose} />,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.getAttribute("aria-label")).toBe("E1 原文溯源");
    expect(dialog.getAttribute("tabIndex")).toBe("-1");
    expect(document.activeElement).toBe(dialog);
    expect(dialog.querySelector(".ev-head b")!.textContent).toBe("E1 · 原文溯源");
    expect([...dialog.querySelectorAll(".ev-head .chip")].map((c) => c.textContent))
      .toEqual(["p3 · §2 Method", "Paper One", "图注", "含模型读数"]);
    expect(screen.getByTestId("ev-source-label").getAttribute("title"))
      .toBe("证据来源类型（V7 方针：界面标明来源）");
    expect(screen.getByTestId("ev-readout-mark").textContent).toContain("含模型读数");
    expect(screen.getByTestId("ev-cell-loc").textContent).toBe("第 1 行 · 第 2 列：0.91");
    expect(screen.getByTestId("ev-cell-loc").getAttribute("title"))
      .toBe("表格格子级定位（行/列由 compare 解析下发；高亮为表格所在区域）");
    const pdf = screen.getByTestId("pdf-anchored");
    expect(pdf.getAttribute("data-paper")).toBe("p1");
    expect(pdf.getAttribute("data-page")).toBe("3");
    expect(pdf.getAttribute("data-bbox")).toBe("[0,0,1,1]");
    expect(dialog.querySelector(".ev-quote")!.textContent).toContain("引文（校验器逐字比对）");
    expect(dialog.querySelector(".ev-quote")!.textContent).toContain("引文内容");

    // 点击浮层内部不关闭，点关闭按钮关闭
    fireEvent.click(dialog);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "关闭" }));
    expect(onClose).toHaveBeenCalledTimes(1);

    // Esc 在 document 捕获段被截停并关闭
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(document, { key: "a" });
    expect(onClose).toHaveBeenCalledTimes(2);

    unmount();
    expect(document.activeElement).toBe(trigger);
    trigger.remove();
  });

  test("无编号与遮罩点击：aria-label 回退「原文溯源」、点遮罩关闭；无 paper/page 时不出 PDF 并如实说明", () => {
    const onClose = vi.fn();
    const { container } = render(
      <EvidenceModal
        loc={{ anchor: anchorOf({ paper_id: "", page: 0, source_label: undefined, kind: "table" }) }}
        onClose={onClose} />,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-label")).toBe("原文溯源");
    expect(dialog.querySelector(".ev-head b")!.textContent).toBe("原文溯源");
    expect([...dialog.querySelectorAll(".ev-head .chip")].map((c) => c.textContent))
      .toEqual(["p0 · §2 Method", "Paper One", "表格"]);
    expect(screen.queryByTestId("pdf-anchored")).toBeNull();
    expect(dialog.textContent).toContain("该锚点缺少论文/页码信息，无法渲染原文页。");
    expect(container.querySelector(".ev-quote")).toBeNull();

    fireEvent.click(dialog);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(container.querySelector(".ev-overlay")!);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  test("图块锚点：渲染缩略图 + 图注来源/模型说明标签（无 block_ids 不出图注来源）；无 figure_id 走普通 PDF 分支；格子回退文案", () => {
    const { container, rerender } = render(
      <EvidenceModal
        loc={{
          eid: "E5",
          anchor: anchorOf({
            kind: "figure", figure_id: "f1", paper_id: "p7", page: 2,
            block_ids: ["b1"], cell_anchor_fallback: true,
          }),
        }}
        onClose={vi.fn()} />,
    );
    const img = screen.getByTestId("figure-thumb") as HTMLImageElement;
    expect(img.getAttribute("src")).toBe(`${API}/api/papers/p7/figure/f1`);
    expect(img.getAttribute("alt")).toBe("图缩略图");
    expect(img.className).toBe("ev-figure");
    const chips = [...container.querySelectorAll(".final-meta .chip")].map((c) => c.textContent);
    expect(chips).toEqual(["图注来源", "模型说明"]);
    expect(screen.getByTestId("ev-cell-loc").textContent).toBe("已定位到表格区域（格子未精确）");
    expect(screen.getByTestId("ev-cell-loc").getAttribute("title"))
      .toBe("后端无格子级坐标：只定位到表格区域，格子未精确");
    expect(screen.getByTestId("pdf-anchored").getAttribute("data-paper")).toBe("p7");

    rerender(
      <EvidenceModal
        loc={{ anchor: anchorOf({ kind: "figure", figure_id: undefined, block_ids: [] }) }}
        onClose={vi.fn()} />,
    );
    expect(screen.queryByTestId("figure-thumb")).toBeNull();
    expect(screen.getByTestId("pdf-anchored").getAttribute("data-bbox")).toBe("[0,0,1,1]");

    // bbox 长度不是 4：不透传 bbox
    rerender(
      <EvidenceModal loc={{ anchor: anchorOf({ bbox: [0, 0, 1] }) }} onClose={vi.fn()} />,
    );
    expect(screen.getByTestId("pdf-anchored").getAttribute("data-bbox")).toBe("null");
  });
});

describe("freshnessText", () => {
  test("有年份+有年份未知+更晚引用+有新版：逐段拼接，标题截 18 字", () => {
    const t1 = "A very long title that exceeds eighteen chars";
    const t2 = "B very long title that exceeds eighteen chars";
    const s = freshnessText({
      n_papers: 5, n_papers_undated: 2, years: [2019, 2022],
      newer_cited: [{ title: t1, cited_by_newer: 3 }],
      superseded: [{ title: t2 }],
    });
    expect(s).toBe(
      `该假设依据的论文发表于 2019–2022 年（5 篇，另有 2 篇年份未知）`
      + ` · 库内有更晚论文引用了它们：${t1.slice(0, 18)}（+3）`
      + ` · 有新版本：${t2.slice(0, 18)}`,
    );
  });

  test("有年份无未知：括号只有篇数；多个更晚引用用顿号连接", () => {
    const s = freshnessText({
      n_papers: 3, years: [2020, 2021],
      newer_cited: [{ title: "Short A", cited_by_newer: 1 }, { title: "Short B", cited_by_newer: 2 }],
      superseded: [],
    });
    expect(s).toBe("该假设依据的论文发表于 2020–2021 年（3 篇） · 库内有更晚论文引用了它们：Short A（+1）、Short B（+2）");
  });

  test("无年份：旧载荷缺 n_papers_undated 时把 n_papers 全算年份未知；显式 0 篇未知则如实说 0 篇有年份", () => {
    expect(freshnessText({ n_papers: 4, years: null, newer_cited: [], superseded: [] }))
      .toBe("该假设依据 4 篇年份未知的论文");
    expect(freshnessText({ n_papers: 0, n_papers_undated: 0, years: null, newer_cited: [], superseded: [] }))
      .toBe("该假设依据 0 篇有年份的论文");
    expect(freshnessText({ n_papers: 0, n_papers_undated: 2, years: [2020, 2021], newer_cited: [], superseded: [] }))
      .toBe("该假设依据 2 篇年份未知的论文");
  });
});

describe("hasBriefContent", () => {
  test("null / empty / 空 items 且无漂移提示都不出卡；有 items 或仅有漂移提示才出卡", () => {
    expect(hasBriefContent(null)).toBe(false);
    expect(hasBriefContent(undefined)).toBe(false);
    expect(hasBriefContent({ empty: true })).toBe(false);
    expect(hasBriefContent({})).toBe(false);
    expect(hasBriefContent({ items: [], drift_hint: "" })).toBe(false);
    expect(hasBriefContent({ items: [briefItemOf()] })).toBe(true);
    expect(hasBriefContent({ drift_hint: "有新证据动摇了假设" })).toBe(true);
  });
});

describe("MemoryBriefCard", () => {
  test("无内容不渲染；默认展开，头部汇总各判定态计数、漂移徽标与引擎口径", () => {
    const { container, rerender } = render(
      <MemoryBriefCard brief={null} onReplay={vi.fn()} />,
    );
    expect(container.firstChild).toBeNull();
    rerender(<MemoryBriefCard brief={{ empty: true }} onReplay={vi.fn()} />);
    expect(container.firstChild).toBeNull();

    const brief: MemoryBriefEvent = {
      engine: "judge",
      drift_hint: "ATLAS 漂移：假设偏离",
      items: [
        briefItemOf({ verdict: "supported" }),
        briefItemOf({ verdict: "supported" }),
        briefItemOf({ verdict: "refuted" }),
        briefItemOf({ verdict: "weird" as BriefItem["verdict"], verdict_source: "rule" }),
      ],
    };
    rerender(<MemoryBriefCard brief={brief} onReplay={vi.fn()} />);
    const root = screen.getByTestId("memory-brief-card");
    expect(root.classList.contains("open")).toBe(true);
    const head = root.querySelector(".brief-head")!;
    expect(head.getAttribute("aria-expanded")).toBe("true");
    expect(head.getAttribute("title")).toBe("收起研究简报");
    expect(head.querySelector("b")!.textContent).toBe("研究简报");
    expect([...head.querySelectorAll(".badge")].map((b) => b.textContent))
      .toEqual(["已支持 2", "已推翻 1", "weird 1", "漂移提示"]);
    expect(root.querySelector(".brief-sub .chip.accent")!.textContent).toBe("开场 · 假设 vs 新证据");
    expect([...root.querySelectorAll(".brief-sub .chip")].map((c) => c.textContent))
      .toEqual(["开场 · 假设 vs 新证据", "judge 复核"]);
    const drift = screen.getByTestId("memory-drift-hint");
    expect(drift.textContent).toBe("ATLAS 漂移：假设偏离");
    expect(drift.getAttribute("title")).toBe("ATLAS 漂移指标降级口径：文字提示（借思想，非隐层干预）");
    expect([...root.querySelectorAll("[data-testid='memory-brief-verdict']")].map((e) => e.textContent))
      .toEqual(["已支持", "已支持", "已推翻", "weird"]);

    fireEvent.click(head);
    expect(head.getAttribute("aria-expanded")).toBe("false");
    expect(head.getAttribute("title")).toBe("展开研究简报");
    rerender(<MemoryBriefCard brief={{ ...brief, engine: "rule" }} onReplay={vi.fn()} />);
    expect(container.querySelectorAll(".brief-sub .chip")[1].textContent).toBe("规则判定");
  });

  test("collapsed：初始折叠，点击展开；条目渲染理由与时效行，空字段不渲染", () => {
    const brief: MemoryBriefEvent = {
      items: [
        briefItemOf({
          hypothesis: {
            id: "h1", content: "假设一", status: "active", ts_iso: "2026-01-01T00:00:00Z",
            conversation_id: "c1", turn: 1, thread_id: "t1",
          },
          reasoning: "因为证据一致",
          evidence_freshness: {
            n_papers: 2, years: [2020, 2021], newer_cited: [], superseded: [],
          },
        }),
        briefItemOf({
          hypothesis: {
            id: "h2", content: "假设二", status: "active", ts_iso: "2026-01-01T00:00:00Z",
            conversation_id: "c1", turn: 1, thread_id: "t1",
          },
          verdict: "neutral",
        }),
      ],
    };
    const { container } = render(<MemoryBriefCard brief={brief} onReplay={vi.fn()} collapsed />);
    const root = screen.getByTestId("memory-brief-card");
    expect(root.classList.contains("open")).toBe(false);
    const head = root.querySelector(".brief-head")!;
    expect(head.getAttribute("aria-expanded")).toBe("false");
    expect(head.getAttribute("title")).toBe("展开研究简报");
    fireEvent.click(head);
    expect(head.getAttribute("aria-expanded")).toBe("true");

    const items = [...container.querySelectorAll(".brief-item")];
    expect(items.length).toBe(2);
    expect(items[0].querySelector(".brief-row")!.textContent).toBe("已支持假设一");
    expect(items[0].querySelector(".brief-meta")!.textContent).toBe("因为证据一致");
    expect(screen.getByTestId("memory-brief-freshness").textContent)
      .toBe("该假设依据的论文发表于 2020–2021 年（2 篇）");
    expect(items[0].querySelectorAll(".brief-meta").length).toBe(2);
    expect(items[1].querySelectorAll(".brief-meta").length).toBe(0);
    expect(items[1].querySelector(".badge")!.textContent).toBe("待复核");
  });

  test("证据 chip：最多展示 4 枚，带 thread_id 的可点/键盘回放（ts 由 ts_iso 换算秒，缺省 0，memory_id 缺省回落 M#）；无会话上下文不可点", () => {
    const onReplay = vi.fn();
    const evidence: BriefEvidence[] = [
      briefEvidenceOf({ memory_id: "", relation: "supports", thread_id: "th1", ts_iso: "2026-01-02T00:00:00Z" }),
      briefEvidenceOf({ memory_id: "m2", relation: undefined, thread_id: "th2", ts_iso: undefined }),
      briefEvidenceOf({ memory_id: "m3", thread_id: "" }),
      briefEvidenceOf({ memory_id: "m4" }),
      briefEvidenceOf({ memory_id: "m5" }),
    ];
    const brief: MemoryBriefEvent = {
      items: [briefItemOf({ evidence })],
    };
    const { container } = render(<MemoryBriefCard brief={brief} onReplay={onReplay} />);
    const chips = [...container.querySelectorAll("[data-testid='memory-evidence-chip']")];
    expect(chips.length).toBe(4);
    expect(chips[0].textContent).toBe(
      `supports · ${evidence[0].content.slice(0, 26)}…`,
    );
    expect(chips[0].getAttribute("data-clickable")).toBe("1");
    expect(chips[0].getAttribute("role")).toBe("button");
    expect(chips[0].getAttribute("tabIndex")).toBe("0");
    expect(chips[0].getAttribute("title")).toBe("点击回放该轮问答（M# 会话回放）");
    expect(chips[1].getAttribute("role")).toBe("button");
    expect(chips[1].getAttribute("title")).toBe("点击回放该轮问答（M# 会话回放）");

    fireEvent.click(chips[0]);
    expect(onReplay).toHaveBeenLastCalledWith("M1", {
      memory_id: "", kind: "finding", conversation_id: "conv123", turn: 2,
      thread_id: "th1", content: evidence[0].content,
      ts: Date.parse("2026-01-02T00:00:00Z") / 1000,
    });
    fireEvent.keyDown(chips[1], { key: "Enter" });
    expect(onReplay).toHaveBeenLastCalledWith("m2", {
      memory_id: "m2", kind: "finding", conversation_id: "conv123", turn: 2,
      thread_id: "th2", content: evidence[1].content, ts: 0,
    });
    fireEvent.keyDown(chips[0], { key: "Space" });
    expect(onReplay).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(chips[0], { key: " " });
    expect(onReplay).toHaveBeenCalledTimes(3);

    // 图谱边证据（无 thread_id）：不可点、无 role/tabIndex、点击不回调
    expect(chips[2].getAttribute("data-clickable")).toBe("0");
    expect(chips[2].getAttribute("role")).toBeNull();
    expect(chips[2].getAttribute("tabIndex")).toBeNull();
    expect(chips[2].getAttribute("title")).toBe("图谱边证据（无会话上下文）");
    fireEvent.click(chips[2]);
    expect(onReplay).toHaveBeenCalledTimes(3);
  });
});

describe("MemoryLocModal", () => {
  const locOf = (over: Partial<MemoryAnchor> = {}) => ({
    mid: "M2", a: memAnchorOf(over),
  });

  test("回放浮层：dialog 语义、kind/会话轮次/时间芯片、当时记录、thread 尾号与打开会话按钮", () => {
    const onOpenConv = vi.fn();
    const onClose = vi.fn();
    const { container } = render(
      <MemoryLocModal
        loc={locOf({ conversation_id: "conv123456789", turn: 3, content: "当时的提问与回答" })}
        onOpenConv={onOpenConv} onClose={onClose} />,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.getAttribute("aria-label")).toBe("M2 会话轮次回放");
    expect(dialog.querySelector(".ev-head b")!.textContent).toBe("M2 · 会话轮次回放");
    const chips = [...dialog.querySelectorAll(".ev-head .chip")];
    expect(chips[0].textContent).toBe("finding");
    expect(chips[1].textContent).toBe("会话 conv1234 · 第 3 轮");
    expect(chips[2].textContent).toBe(new Date(1700000000 * 1000).toLocaleString());
    expect(screen.getByTestId("memory-loc-content").textContent)
      .toContain("当时记录");
    expect(screen.getByTestId("memory-loc-content").textContent).toContain("当时的提问与回答");
    expect(dialog.querySelector(".ev-foot .kv")!.textContent).toBe("t1");

    fireEvent.click(screen.getByTestId("memory-open-conv"));
    expect(onOpenConv).toHaveBeenCalledWith("conv123456789");

    fireEvent.click(dialog);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "关闭" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.click(container.querySelector(".ev-overlay")!);
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  test("无会话 id 与无时间：不渲染会话芯片与打开会话按钮，也不渲染时间芯片；Esc 关闭", () => {
    const onClose = vi.fn();
    const { container } = render(
      <MemoryLocModal loc={locOf({ conversation_id: "", ts: 0 })} onOpenConv={vi.fn()} onClose={onClose} />,
    );
    const dialog = screen.getByRole("dialog");
    expect([...dialog.querySelectorAll(".ev-head .chip")].map((c) => c.textContent)).toEqual(["finding"]);
    expect(screen.queryByTestId("memory-open-conv")).toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(container.querySelector(".ev-modal")).toBeTruthy();
    // Esc 只响应一次、其它键不响应
    fireEvent.keyDown(document, { key: "x" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
