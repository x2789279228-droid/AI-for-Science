/**
 * 图谱页「论断图」模式（V2 论断图谱，全拦桩，0 次真实 /api/claims 依赖）：
 * ① 打开 /graph 默认停在引用图——整页不发任何 /api/claims 请求；切「论断」后画布节点、
 *    论断清单与冲突清单全部由桩数据渲染（孤立论断按投影纪律不进画布）。
 * ② 画布点节点 → 抽屉懒加载详情：证据链（引文 / 页码 / status）、关系出边（关系名 + 置信度 +
 *    规则 / 模型来源徽标）、冲突分区；详情并入画布（清单外的邻接论断随边出现）。
 * 拦桩写法沿用 vertical.spec.ts 的 routeChat 分发与 pages.spec.ts / vertical.spec.ts 58 的
 * 接口 fulfill 口径：一个 handler 按 pathname 分发，计数器精确到「是否发过请求」。
 */
import { expect, test, type Page, type Route } from "@playwright/test";

const papers = [
  { id: "p1", title: "演示论文 A（Attention）", status: "active", parsed: true, page_count: 8, arxiv_id: "", doc_type: "paper" },
  { id: "p2", title: "演示论文 B", status: "active", parsed: true, page_count: 6, arxiv_id: "", doc_type: "paper" },
];

const citationGraph = {
  backend: "citation-graph", edge_count: 1, external_count: 0,
  nodes: [
    { paper_id: "p1", title: "演示论文 A", pagerank: 0.1, in_degree: 1, out_degree: 0, betweenness: 0, year: 2017, community: 0, role: "" },
    { paper_id: "p2", title: "演示论文 B", pagerank: 0.1, in_degree: 0, out_degree: 1, betweenness: 0, year: 2018, community: 0, role: "" },
  ],
  edges: [{ source: "p1", target: "p2", weight: 0.5, examples: [] }],
  communities: [{ id: 0, size: 2, top_paper: "演示论文 A" }],
  modularity: 0.4, insights: { cornerstone: [], peripheral: [] },
};

const sky = { refs: [], stats: { papers: 2, total_refs: 0, multi_cited: 0, unresolved: 0, min_cited: 2 } };
const health = { status: "ok", llm: { available: false }, papers: 2 };

const CLAIM_A = "clm_e2e_a";
const CLAIM_B = "clm_e2e_b";
const claims = [
  { id: CLAIM_A, text_norm: "Transformer（big）在 WMT14 英译法上取得 41.0 BLEU", polarity: "positive",
    paper_id: "p1", support_count: 2, conflict_count: 1, last_seen: 2 },
  { id: CLAIM_B, text_norm: "该模型英译法 BLEU 低于 40", polarity: "negative",
    paper_id: "p2", support_count: 1, conflict_count: 1, last_seen: 3 },
  { id: "clm_e2e_c", text_norm: "孤立论断：无任何关系边，按投影纪律不进画布", polarity: "qualified",
    paper_id: "p1", support_count: 0, conflict_count: 0, last_seen: 1 },
];
const conflicts = [{
  src_claim_id: CLAIM_A, dst_claim_id: CLAIM_B, confidence: 0.9, relation_source: "rule",
  src_text: claims[0].text_norm, dst_text: claims[1].text_norm, src_paper: "p1", dst_paper: "p2",
}];
// 任意 claim_id 的详情都回这同一份（断言只认内容，不认 id）；edges_out 牵一个清单外论断进画布
const claimDetail = {
  ...claims[0], scope: "paper", first_seen: 1, artifact_id: "", thread_id: "",
  evidence: [
    { chunk_id: "c_e2e_1", paper_id: "p1", page: 4, quote: "the big transformer achieves 41.0 BLEU on EN-FR",
      status: "supported", artifact_id: "", seen_at: 1 },
    { chunk_id: "c_e2e_2", paper_id: "p1", page: 5, quote: "40.6 BLEU for the base model",
      status: "needs_check", artifact_id: "", seen_at: 2 },
  ],
  edges_out: [
    { dst_claim_id: CLAIM_B, relation: "contradicts", confidence: 0.9, relation_source: "rule" },
    { dst_claim_id: "clm_e2e_ghost", relation: "supports", confidence: 0.8, relation_source: "llm" },
  ],
  edges_in: [],
  aliases: [],
};

const fulfill = (route: Route, body: unknown) =>
  route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });

/** /graph 页需要的全部接口拦桩；返回 /api/claims 的命中计数器（断言「默认视图零请求」用）。 */
async function stubGraphPage(page: Page) {
  const hits = { list: 0, conflicts: 0, detail: 0 };
  await page.route("**/api/papers**", (route) => fulfill(route, { papers }));
  await page.route("**/api/health**", (route) => fulfill(route, health));
  await page.route("**/api/graph**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/+$/, "");
    if (path.endsWith("/api/graph/sky")) return fulfill(route, sky);
    if (path.endsWith("/api/graph")) return fulfill(route, citationGraph);
    return route.fallback();
  });
  await page.route("**/api/claims**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/+$/, "");
    if (path.endsWith("/api/claims/conflicts")) {
      hits.conflicts += 1;
      return fulfill(route, { conflicts });
    }
    if (/\/api\/claims\/[^/]+$/.test(path)) {
      hits.detail += 1;
      return fulfill(route, claimDetail);
    }
    hits.list += 1;
    return fulfill(route, { claims });
  });
  return hits;
}

/** 打开 /graph 并等引用图画布就绪（dev 栈首访要编译 /graph chunk，给足超时）。 */
async function openCitationGraph(page: Page) {
  await page.goto("/graph");
  const cite = page.getByTestId("graph-2d");
  await expect(cite).toHaveAttribute("data-visible-nodes", "2", { timeout: 90_000 });
  return cite;
}

test("论断图 ①：默认引用图不发 /api/claims；切「论断」后节点 / 清单 / 冲突由桩数据渲染", async ({ page }) => {
  test.setTimeout(180_000);
  const hits = await stubGraphPage(page);
  const cite = await openCitationGraph(page);
  await expect(cite.locator("canvas").first(), "引用图画布已渲染").toBeAttached({ timeout: 60_000 });

  // 默认视图不变：引用图按在「引用图」，论断图元素不存在，且整页零 /api/claims 请求
  const sw = page.getByTestId("graph-mode-switch");
  await expect(sw.getByTestId("graph-mode-citation")).toHaveAttribute("aria-pressed", "true");
  await expect(sw.getByTestId("graph-mode-claims")).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("graph-claims-2d")).toHaveCount(0);
  await expect(page.getByTestId("claims-polarity-bar")).toHaveCount(0);
  expect(hits, "默认引用图视图不得发出任何 /api/claims 请求").toEqual({ list: 0, conflicts: 0, detail: 0 });

  // 切「论断」：清单 / 冲突面拉桩数据；画布只画有关系边的论断（孤立论断不进画布）
  await sw.getByTestId("graph-mode-claims").click();
  await expect(sw.getByTestId("graph-mode-claims")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".time-machine")).toHaveCount(0);   // 类型筛选行占时间机的位置
  const g2d = page.getByTestId("graph-claims-2d");
  await expect(g2d).toHaveAttribute("data-visible-nodes", "2", { timeout: 60_000 });
  await expect(g2d).toHaveAttribute("data-visible-edges", "1");
  expect(hits.list, "论断清单恰好拉了一次").toBe(1);
  expect(hits.conflicts, "冲突面恰好拉了一次").toBe(1);
  expect(hits.detail, "选中前没有详情请求").toBe(0);

  // 极性筛选行 + 论断清单（截断文本 + 极性徽标 + 支持/冲突计数）+ 冲突清单分区
  const bar = page.getByTestId("claims-polarity-bar");
  for (const p of ["positive", "negative", "qualified"]) {
    await expect(bar.getByTestId(`claims-polarity-${p}`).locator("input")).toBeChecked();
  }
  const items = page.getByTestId("claims-item");
  await expect(items).toHaveCount(3);
  await expect(items.first()).toContainText("41.0 BLEU");
  await expect(items.first()).toContainText("支 2 · 冲 1");
  await expect(page.getByTestId("claims-conflict-item")).toContainText("低于 40");

  // 极性筛选（纯前端投影，不重发请求）：隐藏「否定」→ 矛盾边两端只剩一端，画布清空
  await bar.getByTestId("claims-polarity-negative").locator("input").uncheck();
  await expect(page.getByTestId("claims-polarity-meta")).toContainText("已隐藏 1 类");
  await expect(g2d).toHaveAttribute("data-visible-nodes", "0", { timeout: 15_000 });
  expect(hits.list).toBe(1);
  await bar.getByTestId("claims-polarity-negative").locator("input").check();
  await expect(g2d).toHaveAttribute("data-visible-nodes", "2", { timeout: 15_000 });

  // 切回引用图：画布 / 论断件卸载，时间机复原；/api/claims 计数不再增长
  await sw.getByTestId("graph-mode-citation").click();
  await expect(page.getByTestId("graph-claims-2d")).toHaveCount(0);
  await expect(page.getByTestId("claims-list-card")).toHaveCount(0);
  await expect(page.locator(".time-machine")).toBeVisible();
  expect(hits).toEqual({ list: 1, conflicts: 1, detail: 0 });
});

test("论断图 ②：画布点节点 → 抽屉出现证据 / 关系 / 冲突，详情并入画布", async ({ page }) => {
  test.setTimeout(180_000);
  const hits = await stubGraphPage(page);
  await openCitationGraph(page);
  const sw = page.getByTestId("graph-mode-switch");
  await sw.getByTestId("graph-mode-claims").click();
  const g2d = page.getByTestId("graph-claims-2d");
  await expect(g2d).toHaveAttribute("data-visible-nodes", "2", { timeout: 60_000 });
  await expect(g2d.locator("canvas").first(), "论断图画布未渲染").toBeAttached({ timeout: 60_000 });

  // 画布没有 DOM 节点：按 7×7 网格试点直到抽屉出现（空点 = 取消选中，无副作用；同 vertical 54）。
  // 试点可能命中 a 或 b 任一节点——先只断言「点节点 → 抽屉 + 详情懒加载」这一步。
  const box = (await g2d.boundingBox())!;
  const drawer = page.getByTestId("claims-drawer");
  let hit = false;
  for (let r = 1; r <= 7 && !hit; r++) {
    for (let c = 1; c <= 7 && !hit; c++) {
      await page.mouse.click(box.x + (box.width * c) / 8, box.y + (box.height * r) / 8);
      hit = await drawer.waitFor({ state: "visible", timeout: 250 }).then(() => true, () => false);
      if (hit) break;
    }
  }
  expect(hit, "网格点击未命中任何论断节点").toBe(true);
  const probedTitle = (await drawer.locator(".gp-drawer-title").textContent()) ?? "";
  expect([claims[0].text_norm, claims[1].text_norm], `抽屉标题「${probedTitle}」不在桩清单里`).toContain(probedTitle);
  await expect(drawer.getByRole("heading", { name: "证据链" })).toBeVisible();
  expect(hits.detail, "点节点 → 详情懒加载发了一次请求").toBeGreaterThanOrEqual(1);
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();

  // 确定性重开：点清单行里的论断 a（与点画布节点同一 setSelectedId 路径），做逐字段的抽屉断言
  await page.locator('[data-testid="claims-item"]', { hasText: "41.0 BLEU" }).click();
  await expect(drawer.locator(".gp-drawer-title")).toContainText("41.0 BLEU", { timeout: 15_000 });

  // 详情懒加载并入画布：清单外的邻接论断随 supports 边出现（2 节点 1 边 → 3 节点 2 边）
  await expect(g2d).toHaveAttribute("data-visible-nodes", "3", { timeout: 15_000 });
  await expect(g2d).toHaveAttribute("data-visible-edges", "2");

  // 证据链：引文 + 页码 + status 徽标
  const evidence = drawer.getByTestId("claims-evidence");
  await expect(evidence).toHaveCount(2);
  await expect(evidence.first()).toContainText("41.0 BLEU on EN-FR");
  await expect(evidence.first()).toContainText("p4");
  await expect(evidence.first()).toContainText("已支持");
  await expect(evidence.nth(1)).toContainText("待核对");

  // 关系：出边 = 矛盾（规则）+ 支持（模型），带置信度；入边空态如实
  await expect(drawer.getByRole("heading", { name: "关系（出边 →）" })).toBeVisible();
  const edgesOut = drawer.getByTestId("claims-edge-out");
  await expect(edgesOut).toHaveCount(2);
  await expect(edgesOut.first()).toContainText("矛盾");
  await expect(edgesOut.first()).toContainText("90% · 规则");
  await expect(edgesOut.nth(1)).toContainText("支持");
  await expect(edgesOut.nth(1)).toContainText("80% · 模型");
  await expect(drawer.getByTestId("claims-edges-in")).toContainText("无。");

  // 冲突分区：对方论断文本 + 置信度 + 来源
  await expect(drawer.getByTestId("claims-drawer-conflict").first()).toContainText("低于 40");
  await expect(drawer.getByTestId("claims-drawer-conflict").first()).toContainText("90% · 规则");

  // Esc 关抽屉（截停全局 Esc），画布层级回落
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(page.locator(".graph-canvas-card")).not.toHaveClass(/gp-lift/);
});
