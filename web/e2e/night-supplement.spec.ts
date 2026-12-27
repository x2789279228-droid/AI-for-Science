/**
 * 夜间补测 A8（e2e）：图谱页「研究缝隙」自动落地链路 + 404。
 * 63 /graph#ideas 落地即出进度提示（/api/graph* 挂起：断言图谱就绪前动态岛已可见）；
 * 64 图谱加载失败 → 落地提示转错误终态（进度态不悬挂）；
 * 65 不存在的路径 → 404 界面 + 返回文献库入口 + 无未捕获 JS 错误；
 * 66 图谱就绪 → 自动发起缝隙分析（/api/ideas 打桩 SSE）→ 成功终态 + 研究缝隙卡片。
 * 全部接口拦桩：不依赖演示语料，/api/ideas 一律被 route 截获，0 次真实 LLM 调用。
 *
 * 第二阶段（阅读器 e2e，不点任何发起翻译的按钮，只用缓存译文）：
 * 67 PDF↔译文 宽度占比 50/60/70 切换 + localStorage 持久化 + 刷新保持 + 复原；
 * 68 DocIR 文本视图含公式页：行内公式成 .rd-inline-math（KaTeX），无残留裸 $；
 * 69 PDF↔译文：已译块的译文公式 / 未译块「暂显原文」的原文公式同样渲染为 KaTeX；
 * 70 双语视图句级联动不切碎公式（打桩 alignment）：同组双侧高亮 + 段内公式数 = $ 对数。
 *
 * 第二波（A8-b）：71 划词浮窗「加入术语表」失败（400/413/500）不得显示「已加入」，
 * 真实请求对照（隔离库）成功才显示「已加入」。
 *
 * 第三波（A8-c）：72 过期译文不下发、阅读器双语视图显示原文（隔离库写新鲜/过期两行，
 * 真后端 GET /translation + 界面；finally 清种子并断言无残留）。
 */
import { spawnSync } from "child_process";
import { resolve as resolvePath } from "path";
import { expect, test, type Locator, type Page, type Route } from "@playwright/test";
import { API, attentionPaperId } from "./preflight";

const health = { status: "ok", llm: { available: false }, papers: 0 };
const sky = { refs: [], stats: { papers: 0, total_refs: 0, multi_cited: 0, unresolved: 0, min_cited: 2 } };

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

const json = (route: Route, body: unknown) =>
  route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });

/** 页面壳（AppShell）会拉的接口：文献列表 / 健康 / 会话列表；全部打桩，不依赖本地演示库。 */
async function stubShell(page: Page) {
  await page.route("**/api/papers**", (route) => json(route, { papers: [] }));
  await page.route("**/api/health**", (route) => json(route, health));
  await page.route("**/api/conversations**", (route) => json(route, { conversations: [] }));
}

test("63 /graph#ideas 落地即出研究缝隙进度提示（图谱数据挂起未返回）", async ({ page }) => {
  test.setTimeout(120_000);
  await stubShell(page);
  let graphHits = 0;
  let ideasHits = 0;
  const held: Route[] = [];
  let release!: () => void;
  const gate = new Promise<void>((r) => { release = r; });
  // /api/graph 与 /api/graph/sky 都挂起（不 fulfill / 不 abort），模拟冷构建慢查询
  await page.route("**/api/graph**", async (route) => {
    graphHits += 1;
    held.push(route);
    await gate;
  });
  await page.route("**/api/ideas**", async (route) => {
    ideasHits += 1;
    await route.abort();
  });
  try {
    await page.goto("/graph#ideas");
    const toast = page.locator(".toast");
    await expect(toast).toBeVisible({ timeout: 30_000 });
    await expect(toast.locator(".toast-spinner")).toBeVisible();
    await expect(toast.locator(".toast-title")).toHaveText("研究缝隙");
    await expect(toast.locator(".toast-detail")).toContainText("图谱数据就绪后自动开始分析");
    // 图谱请求确已发出但被挂起：画布尚未挂载，页面仍在「加载图谱中…」
    await expect.poll(() => graphHits).toBeGreaterThan(0);
    await expect(page.getByTestId("graph-2d")).toHaveCount(0);
    await expect(page.getByText("加载图谱中…")).toBeVisible();
    // 图谱未就绪：不得提前发起 /api/ideas（真实 LLM 调用零次）
    expect(ideasHits, "图谱未就绪时不得发起缝隙分析请求").toBe(0);
  } finally {
    release();
    await Promise.allSettled(held.map((r) => r.abort()));
  }
});

test("64 /graph#ideas 图谱加载失败：提示转错误终态，进度态不悬挂", async ({ page }) => {
  test.setTimeout(120_000);
  await stubShell(page);
  let graphHits = 0;
  let ideasHits = 0;
  await page.route("**/api/graph**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/+$/, "");
    if (path.endsWith("/api/graph/sky")) return json(route, sky);
    graphHits += 1;
    return route.fulfill({
      status: 500, contentType: "application/json", body: JSON.stringify({ detail: "boom" }),
    });
  });
  await page.route("**/api/ideas**", async (route) => {
    ideasHits += 1;
    await route.abort();
  });
  await page.goto("/graph#ideas");
  const toast = page.locator(".toast");
  // 错误 toast 默认 3.2s 后自动收起：在同一断言块里同时校验各个字段，避免分步断言撞上 ttl
  await expect(async () => {
    await expect(toast.locator(".toast-title")).toHaveText("研究缝隙无法自动开始");
    await expect(toast.locator(".toast-detail")).toContainText("图谱数据加载失败：Error: HTTP 500");
    expect(await toast.locator(".toast-spinner").count(), "错误终态不得残留进度 spinner").toBe(0);
    expect(await toast.locator(".toast-icon.err").count(), "错误终态应显示错误图标").toBe(1);
  }).toPass({ timeout: 30_000 });
  // 错误卡常驻（不随 toast ttl 消失）：图谱未渲染、自动分析未发起
  await expect(page.locator(".card .kv").filter({ hasText: "HTTP 500" }).first()).toBeVisible();
  await expect(page.getByTestId("graph-2d")).toHaveCount(0);
  expect(graphHits).toBe(1);
  expect(ideasHits, "图谱加载失败不得再自动发起缝隙分析").toBe(0);
});

test("65 不存在路径：404 界面渲染、返回文献库入口可见、无未捕获 JS 错误", async ({ page }) => {
  await stubShell(page);
  const pageErrors: string[] = [];
  page.on("pageerror", (e) => pageErrors.push(String(e)));
  const resp = await page.goto("/e2e-missing-page-404");
  expect(resp?.status(), "未知路径应返回 HTTP 404").toBe(404);
  await expect(page.locator("main")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".empty-state .stat-value")).toHaveText("404");
  await expect(page.getByText("此页尚未印出")).toBeVisible();
  const back = page.getByRole("link", { name: /回到文献库/ });
  await expect(back).toBeVisible();
  await expect(back).toHaveAttribute("href", "/library");
  expect(pageErrors, "未捕获 JS 异常：" + pageErrors.join(" | ")).toEqual([]);
});

test("66 /graph#ideas 图谱就绪自动发起缝隙分析（打桩 SSE）→ 进度 → 成功终态 + 卡片", async ({ page }) => {
  test.setTimeout(180_000);
  await stubShell(page);
  const idea = {
    id: 1, idea_text: "e2e 研究缝隙：长程检索评测", source_paper: "p1",
    anchor: { page: 7, bbox: [], section_path: "Conclusion" },
    successors: [], cited_count: 0, status: "open", reason: "库内无后续跟进", evidence: [],
  };
  const posts: Array<{ paper_ids?: string[] }> = [];
  let releaseIdeas!: () => void;
  const ideasGate = new Promise<void>((r) => { releaseIdeas = r; });
  await page.route("**/api/graph**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/+$/, "");
    if (path.endsWith("/api/graph/sky")) return json(route, sky);
    if (path.endsWith("/api/graph")) return json(route, citationGraph);
    return route.fallback();
  });
  await page.route("**/api/ideas**", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    posts.push(route.request().postDataJSON() as { paper_ids?: string[] });
    await ideasGate;   // 先挂住，留出可断言的进度态
    const frames = [
      `event: status\ndata: ${JSON.stringify({ stage: "scan", note: "扫描 Conclusion/Limitation…" })}\n\n`,
      `event: final\ndata: ${JSON.stringify({ solved: [], open: [idea], total: 1 })}\n\n`,
      "event: done\ndata: {}\n\n",
    ].join("");
    await route.fulfill({
      status: 200, headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" },
      body: frames,
    });
  });
  try {
    await page.goto("/graph#ideas");
    // 图谱就绪后自动开跑一次：进度态先到位（/api/ideas 请求被挂住）
    const toast = page.locator(".toast");
    await expect(toast.locator(".toast-title")).toHaveText("研究缝隙分析中", { timeout: 60_000 });
    await expect(toast.locator(".toast-detail")).toContainText("Future Work 去重过滤");
    await expect(toast.locator(".toast-spinner")).toBeVisible();
    await expect(page.locator("#ideas")).toHaveCount(0);
    await expect.poll(() => posts.length, { timeout: 15_000 }).toBe(1);
    expect(posts[0].paper_ids, "自动分析只跑图谱内节点、且只跑一次").toEqual(["p1", "p2"]);

    releaseIdeas();
    // 成功终态与卡片同帧到达：toPass 同一轮内同时校验，避免撞上 toast 3.2s ttl
    await expect(async () => {
      await expect(page.locator("#ideas")).toBeVisible();
      await expect(page.locator("#ideas")).toContainText("研究缝隙分析");
      await expect(page.locator("#ideas")).toContainText("e2e 研究缝隙：长程检索评测");
      await expect(page.locator("#ideas")).toContainText("真正值得做的方向（1");
      await expect(toast.locator(".toast-title")).toHaveText("缝隙分析完成 · 1 条想法");
      await expect(toast.locator(".toast-detail")).toContainText("1 条 open · 0 条已有进展");
    }).toPass({ timeout: 30_000 });
    expect(posts.length, "自动分析只跑一次，不重复发起 LLM 请求").toBe(1);
  } finally {
    releaseIdeas();
  }
});

// ---------------- 第二阶段：阅读器（宽度占比 + 行内公式），全部读缓存、0 次 LLM ----------------

type ApiBlock = { id: string; type?: string; text?: string; bbox?: number[]; page?: number };
type CachedTrans = Record<string, { text?: string }>;

/** 与前端 features/reader/inline-math.ts 同口径的公式区间（仅测试侧计数用）。 */
function findMathRanges(s: string): Array<[number, number]> {
  const out: Array<[number, number]> = [];
  const escaped = (pos: number) => {
    let n = 0;
    for (let k = pos - 1; k >= 0 && s[k] === "\\"; k--) n++;
    return n % 2 === 1;
  };
  const space = (ch: string | undefined) => ch === undefined || /\s/.test(ch);
  const digit = (ch: string | undefined) => ch !== undefined && ch >= "0" && ch <= "9";
  let i = 0;
  while (i < s.length) {
    if (s[i] !== "$" || escaped(i)) { i++; continue; }
    if (s[i + 1] === "$") {
      let j = i + 2;
      while (j < s.length - 1) {
        if (s[j] === "\n") break;
        if (s[j] === "$" && s[j + 1] === "$" && !escaped(j)) break;
        j++;
      }
      if (j < s.length - 1 && s[j] === "$" && s[j + 1] === "$") {
        const inner = s.slice(i + 2, j);
        if (inner.trim() && !space(s[i + 2]) && !space(s[j - 1])) {
          out.push([i, j + 2]); i = j + 2; continue;
        }
      }
      i += 2; continue;
    }
    if (space(s[i + 1])) { i++; continue; }
    let j = i + 1;
    while (j < s.length) {
      if (s[j] === "\n") break;
      if (s[j] === "$" && !escaped(j)) {
        if (s[j + 1] === "$") { j += 2; continue; }
        break;
      }
      j++;
    }
    if (j < s.length && s[j] === "$" && s[j + 1] !== "$") {
      const inner = s.slice(i + 1, j);
      if (inner.trim() && !space(s[j - 1]) && !digit(s[j + 1])) {
        out.push([i, j + 1]); i = j + 1; continue;
      }
      i = digit(s[j + 1]) ? j + 1 : i + 1;
      continue;
    }
    i++;
  }
  return out;
}

/** 去掉已配对公式后是否不剩裸 `$`（用于挑「干净」的含公式块，避免 `$5` 之类误选）。 */
function noStrayDollar(s: string): boolean {
  const rs = findMathRanges(s);
  if (!rs.length) return false;
  let rest = "";
  let last = 0;
  for (const [a, b] of rs) { rest += s.slice(last, a); last = b; }
  rest += s.slice(last);
  return !rest.includes("$");
}

/** 含行内公式且带 bbox 的正文块（formula 块走 FormulaBlock，不计入行内公式）。 */
function isMathBlock(b: ApiBlock): boolean {
  return b.type !== "formula" && !!b.text && b.text.includes("$")
    && Array.isArray(b.bbox) && b.bbox.length === 4;
}

async function listPapers(): Promise<Array<{ id: string; title?: string }>> {
  const r = await fetch(`${API}/api/papers`);
  const j = await r.json();
  return (j.papers ?? []) as Array<{ id: string; title?: string }>;
}

async function listPaperIds(): Promise<string[]> {
  return (await listPapers()).map((p) => p.id);
}

async function fetchPageBlocks(pid: string, page0: number): Promise<ApiBlock[]> {
  const r = await fetch(`${API}/api/papers/${pid}/docir?page=${page0}`);
  if (!r.ok) return [];
  const j = await r.json();
  return (j.blocks ?? []) as ApiBlock[];
}

async function fetchCachedTrans(pid: string, lang = "zh"): Promise<CachedTrans> {
  const r = await fetch(`${API}/api/papers/${pid}/translation?lang=${lang}`);
  if (!r.ok) return {};
  const j = await r.json();
  return (j.blocks ?? {}) as CachedTrans;
}

/** 有一页「全部含公式块都干净」（无残留裸 $）的论文/页；找不到返回 null（调用方 test.skip）。 */
async function findCleanMathPage(): Promise<{ pid: string; page: number; math: ApiBlock[] } | null> {
  for (const pid of (await listPaperIds()).slice(0, 24)) {
    for (let p0 = 0; p0 < 12; p0++) {
      const blocks = await fetchPageBlocks(pid, p0);
      if (!blocks.length) continue;
      const math = blocks.filter(isMathBlock);
      if (math.length && math.every((b) => noStrayDollar(b.text ?? ""))) {
        return { pid, page: p0 + 1, math };
      }
    }
  }
  return null;
}

/** 找 PDF↔译文 需要的两类块：译文含公式的已译块（translated）与无缓存的未译公式块（untranslated）。 */
async function findPdfBiMathData(): Promise<{
  translated?: { pid: string; page: number; block: ApiBlock; text: string };
  untranslated?: { pid: string; page: number; block: ApiBlock };
}> {
  let translated: { pid: string; page: number; block: ApiBlock; text: string } | undefined;
  let untranslated: { pid: string; page: number; block: ApiBlock } | undefined;
  const papers = (await listPapers()).slice(0, 24);
  for (const { id: pid, title } of papers) {
    const cached = await fetchCachedTrans(pid);
    // 中文标题（CJK≥2）的论文前端自动切「中→英」，不会消费 zh 缓存译文——跳过已译侧候选
    const cjkTitle = ((title ?? "").match(/[\u4e00-\u9fff]/g) ?? []).length >= 2;
    for (let p0 = 0; p0 < 12 && !(translated && untranslated); p0++) {
      const blocks = await fetchPageBlocks(pid, p0);
      if (!blocks.length) continue;
      for (const b of blocks) {
        if (!isMathBlock(b)) continue;
        const t = cached[b.id];
        if (!cjkTitle && !translated && t?.text && noStrayDollar(t.text)) {
          translated = { pid, page: p0 + 1, block: b, text: t.text };
        }
        if (!untranslated && t === undefined && noStrayDollar(b.text ?? "")) {
          untranslated = { pid, page: p0 + 1, block: b };
        }
      }
    }
    if (translated && untranslated) break;
  }
  return { translated, untranslated };
}

/** 打开阅读器并切到「PDF↔译文」，等目标页与块列就绪。 */
async function openPdfBi(page: Page, pid: string, pageNo: number) {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=${pageNo}`);
  await expect(page.getByRole("button", { name: "PDF↔译文" })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "PDF↔译文" }).click();
  await expect(page.getByText(new RegExp(`译文（第 ${pageNo} 页`))).toBeVisible({ timeout: 30_000 });
}

/** KaTeX 必须真渲染：每个 .rd-inline-math 内都有 .katex 且 .katex-html 非空。 */
async function expectKatexRendered(scope: Locator, expectCount?: number) {
  const n = await scope.locator(".rd-inline-math").count();
  expect(n, "应有行内公式 .rd-inline-math").toBeGreaterThan(0);
  if (expectCount !== undefined) expect(n).toBe(expectCount);
  const ok = await scope.locator(".rd-inline-math").evaluateAll((els) => els.every((el) => {
    const katex = el.querySelector(".katex");
    const html = el.querySelector(".katex-html");
    return !!katex && !!html && (html.textContent ?? "").trim().length > 0;
  }));
  expect(ok, "每个 .rd-inline-math 都应含非空 KaTeX 渲染结果").toBe(true);
}

test("67 PDF↔译文宽度占比切换：默认 60% → 50% 写 localStorage 且刷新保持 → 点回 60% 复原", async ({ page }) => {
  test.setTimeout(120_000);
  const pid = await attentionPaperId();
  test.skip(!pid, "库内无论文（先 make demo 导入语料）");
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}`);
  await expect(page.getByRole("button", { name: "PDF↔译文" })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "PDF↔译文" }).click();

  const grid = page.locator(".rd-grid-pdf-bi");
  const group = page.getByRole("group", { name: "PDF 宽度占比" });
  await expect(grid).toHaveClass(/rd-pdf-ratio-60/);
  await expect(group).toBeVisible();
  await expect(group.getByRole("button", { name: "50%", exact: true })).toHaveAttribute("aria-pressed", "false");
  await expect(group.getByRole("button", { name: "60%", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(group.getByRole("button", { name: "70%", exact: true })).toHaveAttribute("aria-pressed", "false");

  await group.getByRole("button", { name: "50%", exact: true }).click();
  await expect(grid).toHaveClass(/rd-pdf-ratio-50/);
  await expect(group.getByRole("button", { name: "50%", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(group.getByRole("button", { name: "60%", exact: true })).toHaveAttribute("aria-pressed", "false");
  expect(await page.evaluate(() => localStorage.getItem("rd-pdf-bi-ratio"))).toBe("50");

  // 刷新后视图回到默认 PDF，再切回 PDF↔译文：占比从 localStorage 恢复为 50%
  await page.reload();
  await expect(page.getByRole("button", { name: "PDF↔译文" })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "PDF↔译文" }).click();
  await expect(page.locator(".rd-grid-pdf-bi")).toHaveClass(/rd-pdf-ratio-50/);
  const group2 = page.getByRole("group", { name: "PDF 宽度占比" });
  await expect(group2.getByRole("button", { name: "50%", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(await page.evaluate(() => localStorage.getItem("rd-pdf-bi-ratio"))).toBe("50");

  // 复原默认 60%，不把演示状态的合理默认留在 50%
  await group2.getByRole("button", { name: "60%", exact: true }).click();
  await expect(page.locator(".rd-grid-pdf-bi")).toHaveClass(/rd-pdf-ratio-60/);
  await expect(group2.getByRole("button", { name: "60%", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(await page.evaluate(() => localStorage.getItem("rd-pdf-bi-ratio"))).toBe("60");
});

test("68 原文栏行内公式：DocIR 文本视图含公式页出现 .rd-inline-math（KaTeX 非空）、无残留裸 $", async ({ page }) => {
  test.setTimeout(120_000);
  const found = await findCleanMathPage();
  test.skip(!found, "库内未找到含行内公式（$…$）且块带 bbox 的干净页（需 DocIR 含公式块）");
  const { pid, page: pageNo, math } = found!;
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=${pageNo}`);
  await expect(page.getByRole("button", { name: "DocIR", exact: true })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "DocIR", exact: true }).click();
  await expect(page.locator(`[data-bid="${math[0].id}"]`)).toBeVisible({ timeout: 30_000 });

  for (const b of math.slice(0, 8)) {
    const block = page.locator(`[data-bid="${b.id}"]`).first();
    await expect(block, `块 ${b.id} 应可见`).toBeVisible();
    const want = findMathRanges(b.text ?? "").length;
    expect(want).toBeGreaterThan(0);
    await expectKatexRendered(block, want);
    const visible = await block.innerText();
    expect(visible, `块 ${b.id} 可见文本残留裸 $`).not.toContain("$");
  }
});

test("69 译文栏行内公式：已译块译文公式渲染为 KaTeX；未译块暂显原文的公式同样渲染", async ({ page }) => {
  test.setTimeout(180_000);
  const { translated, untranslated } = await findPdfBiMathData();
  test.skip(!translated && !untranslated,
    "库内既无缓存译文含公式的块、也无未译公式块（需 /docir 含 $…$ 块与 /translation 缓存）");
  if (translated) {
    await openPdfBi(page, translated.pid, translated.page);
    const block = page.locator(`[data-bid="${translated.block.id}"]`).first();
    await expect(block).toBeVisible({ timeout: 30_000 });
    const want = findMathRanges(translated.text).length;
    expect(want).toBeGreaterThan(0);
    await expectKatexRendered(block, want);
    const visible = await block.innerText();
    expect(visible, `已译块 ${translated.block.id} 译文残留裸 $`).not.toContain("$");
    await expect(block.locator('p[title^="未翻译"]')).toHaveCount(0);
  } else {
    test.info().annotations.push({ type: "skip-part", description: "库内无缓存译文含公式的块，跳过已译侧断言" });
  }
  if (untranslated) {
    await openPdfBi(page, untranslated.pid, untranslated.page);
    const block = page.locator(`[data-bid="${untranslated.block.id}"]`).first();
    await expect(block).toBeVisible({ timeout: 30_000 });
    const fallback = block.locator('p[title*="暂显原文"]');
    await expect(fallback, "未译块应显示「暂显原文」").toBeVisible();
    const want = findMathRanges(untranslated.block.text ?? "").length;
    await expectKatexRendered(fallback, want);
    const visible = await fallback.innerText();
    expect(visible, `未译块 ${untranslated.block.id} 原文残留裸 $`).not.toContain("$");
  } else {
    test.info().annotations.push({ type: "skip-part", description: "库内无未译公式块（当前库已全译），跳过未译侧断言" });
  }
});

test("70 双语视图句级联动不切碎公式：同组双侧高亮、段内公式数 = $ 对数、跨公式边界合并", async ({ page }) => {
  test.setTimeout(120_000);
  const pid = "p_a8_math_align_demo";
  // 两句各含 1 对 $…$（共 2 个 .rd-inline-math）；配对跨度不切公式
  const s1 = "We set the model width to $d _ { m o d e l } = 5 1 2$ for all layers.";
  const d1 = "我们将模型宽度设为 $d _ { m o d e l } = 5 1 2$，适用于所有层。";
  const s2 = " Then dropout $P _ { d r o p } = 0 . 1$ is applied.";
  const d2 = " 随后应用 $P _ { d r o p } = 0 . 1$ 的丢弃。";
  const src = s1 + s2;
  const dst = d1 + d2;
  // b2：对齐边界故意落在公式内部（"$a + b$" 中间）——merge 后整块不挂句段，公式不被切碎
  const s3 = "Alpha $a + b$ beta.";
  const d3 = "阿尔法 $a + b$ 贝塔。";
  const cutSrc = s3.indexOf("$") + 3;   // 公式内部
  const cutDst = d3.indexOf("$") + 3;
  const pair = (srcSeg: string, dstSeg: string, sSpan: [number, number],
    dSpan: [number, number], confidence = 0.9) => ({
    src: srcSeg, dst: dstSeg, confidence, src_span: sSpan, dst_span: dSpan, n_src: 1, n_dst: 1 });
  const outline = {
    meta: { title: "A8 公式句级联动演示", arxiv_id: "", page_count: 1, parse_engine: "pymupdf" },
    toc: [{ level: 1, title: "Intro", page: 0 }],
    references: [], figures: [], pages: [0], block_count: 2, tables_count: 0,
  };
  const pageData = { blocks: [
    { id: "b1", type: "paragraph", text: src, page: 0, bbox: [0.1, 0.1, 0.9, 0.3], section_path: "1 Intro" },
    { id: "b2", type: "paragraph", text: s3, page: 0, bbox: [0.1, 0.4, 0.9, 0.5], section_path: "1 Intro" },
  ], tables: [], figures: [] };
  const translations = { blocks: {
    b1: { text: dst, format_ok: true, alignment: {
      pairs: [
        pair(s1, d1, [0, s1.length], [0, d1.length]),
        pair(s2, d2, [s1.length, src.length], [d1.length, dst.length]),
      ],
      unmatched_src: [], unmatched_dst: [], unmatched_src_spans: [], unmatched_dst_spans: [],
      n_src: 2, n_dst: 2, method: "dp",
    } },
    b2: { text: d3, format_ok: true, alignment: {
      pairs: [
        pair(s3, d3, [0, cutSrc], [0, cutDst]),
        pair(s3.slice(cutSrc), d3.slice(cutDst), [cutSrc, s3.length], [cutDst, d3.length]),
      ],
      unmatched_src: [], unmatched_dst: [], unmatched_src_spans: [], unmatched_dst_spans: [],
      n_src: 2, n_dst: 2, method: "dp",
    } },
  } };
  const paper = { id: pid, title: "A8 公式句级联动演示", status: "active", parsed: true,
    page_count: 1, arxiv_id: "", doc_type: "paper" };
  await page.route(`**/api/papers/${pid}/docir?outline=1`, (route) => json(route, outline));
  await page.route(`**/api/papers/${pid}/docir?page=*`, (route) => json(route, pageData));
  await page.route(`**/api/papers/${pid}/translation?**`, (route) => json(route, translations));
  await page.route(`**/api/papers/${pid}`, (route) => json(route, paper));

  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=1`);
  await expect(page.getByRole("button", { name: "双语" })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "双语" }).click();
  await expect(page.getByText("译文（block 级对齐）")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('[data-bid="b1"] [data-align-seg="src0"]')).toBeVisible({ timeout: 20_000 });

  // b1：悬停原文第一句 → 同组译文句一起高亮；该段内公式数 = 原文 $ 对数（1）
  const src0 = page.locator('[data-bid="b1"] [data-align-seg="src0"]');
  const dst0 = page.locator('[data-bid="b1"] [data-align-seg="dst0"]');
  await src0.hover();
  await expect(src0).toHaveClass(/rd-align-on/);
  await expect(dst0).toHaveClass(/rd-align-on/);
  await expect(page.locator('[data-bid="b1"] [data-align-seg="dst1"]')).not.toHaveClass(/rd-align-on/);
  const src0PairCount = (s1.match(/\$/g) ?? []).length / 2;   // 原文该句的 $ 对数
  expect(src0PairCount).toBe(1);
  await expectKatexRendered(src0, src0PairCount);
  await expectKatexRendered(dst0, (d1.match(/\$/g) ?? []).length / 2);
  expect((await src0.innerText()), "高亮句段残留裸 $").not.toContain("$");
  expect((await dst0.innerText()), "高亮译文段残留裸 $").not.toContain("$");
  // 反向：悬停译文第二句 → 原文第二句同步高亮
  await page.locator('[data-bid="b1"] [data-align-seg="dst1"]').hover();
  await expect(page.locator('[data-bid="b1"] [data-align-seg="src1"]')).toHaveClass(/rd-align-on/);

  // b2：对齐边界落在公式内部 → 合并为整段（不挂 data-align-seg），公式仍完整渲染（双侧各 1 个 KaTeX）
  await expect(page.locator('[data-bid="b2"] [data-align-seg]')).toHaveCount(0);
  await expectKatexRendered(page.locator('[data-bid="b2"]').first(), 1);
  await expectKatexRendered(page.locator('[data-bid="b2"]').nth(1), 1);
  expect(await page.locator('[data-bid="b2"]').first().innerText()).not.toContain("$");
  expect(await page.locator('[data-bid="b2"]').nth(1).innerText()).not.toContain("$");
});

test("71 加入术语表失败不显示「已加入」：400/413/500 保持「加入术语表」，真实成功才显示已加入", async ({ page, request }) => {
  test.setTimeout(120_000);
  const pid = "p_a8_term_demo";
  const termName = `e2e-term-${Date.now().toString(36)}`;
  const outline = {
    meta: { title: "A8 术语表失败态演示", arxiv_id: "", page_count: 1, parse_engine: "pymupdf" },
    toc: [{ level: 1, title: "Intro", page: 0 }],
    references: [], figures: [], pages: [0], block_count: 1, tables_count: 0,
  };
  const pageData = { blocks: [
    { id: "b1", type: "paragraph", text: "attention mechanism is all you need",
      page: 0, bbox: [0.1, 0.1, 0.9, 0.2], section_path: "1 Intro" },
  ], tables: [], figures: [] };
  const paper = { id: pid, title: "A8 术语表失败态演示", status: "active", parsed: true,
    page_count: 1, arxiv_id: "", doc_type: "paper" };
  let addStatus: number | null = null;   // null = 放行真实 POST（隔离库可写）
  let addPosts = 0;
  await page.route(`**/api/papers/${pid}/docir?outline=1`, (route) => json(route, outline));
  await page.route(`**/api/papers/${pid}/docir?page=*`, (route) => json(route, pageData));
  await page.route(`**/api/papers/${pid}/translation?**`, (route) => json(route, { blocks: {} }));
  await page.route(`**/api/papers/${pid}`, (route) => json(route, paper));
  // 划词翻译会调真实 LLM：一律拦桩为固定命中结果（0 外呼）
  await page.route("**/api/translate/selection**", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await json(route, {
      translation: "注意力机制是全部所需",
      term_hit: { term: termName, translation: "注意力机制" }, ok: true,
    });
  });
  await page.route("**/api/terminology**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace(/\/+$/, "");
    if (req.method() !== "POST" || !path.endsWith("/api/terminology")) return route.fallback();
    addPosts += 1;
    if (addStatus === null) return route.fallback();   // 对照：真实请求
    const detail = addStatus === 400 ? "term/translation 均不能为空"
      : addStatus === 413 ? "术语表已达上限" : "internal error";
    await route.fulfill({
      status: addStatus, contentType: "application/json", body: JSON.stringify({ detail }),
    });
  });

  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=1`);
  await expect(page.getByRole("button", { name: "DocIR", exact: true })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "DocIR", exact: true }).click();
  await expect(page.locator('[data-bid="b1"]')).toBeVisible({ timeout: 20_000 });

  // 程序化划选首词 "attention" 并派发 mouseup → 真实 selection 捕获 → 弹出划词浮窗
  await page.evaluate(() => {
    const block = document.querySelector('[data-bid="b1"] p')!;
    const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
    const textNode = walker.nextNode()!;
    const range = document.createRange();
    range.setStart(textNode, 0);
    range.setEnd(textNode, 9);
    const sel = window.getSelection()!;
    sel.removeAllRanges();
    sel.addRange(range);
    block.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  });
  const popup = page.locator(".rd-pop");
  await expect(popup).toBeVisible({ timeout: 15_000 });
  await expect(popup).toContainText(`术语表命中：${termName} → 注意力机制`);
  const addBtn = popup.locator(".rd-pop-acts button").first();
  await expect(addBtn).toHaveText("加入术语表");
  await expect(addBtn).toBeEnabled();

  // 三次失败：后端 400 / 413 / 500 → 按钮保持「加入术语表」，不出现「已加入」
  for (const status of [400, 413, 500]) {
    addStatus = status;
    const before = addPosts;
    const respP = page.waitForResponse((r) =>
      new URL(r.url()).pathname.replace(/\/+$/, "").endsWith("/api/terminology")
      && r.request().method() === "POST");
    await addBtn.click();
    const resp = await respP;
    expect(resp.status(), `POST /api/terminology 应返回 ${status}`).toBe(status);
    await expect.poll(() => addPosts).toBe(before + 1);
    await page.waitForTimeout(150);   // 等 reject → catch → setAdded(false) 落定
    await expect(addBtn, `HTTP ${status} 不得显示「已加入」`).toHaveText("加入术语表");
    await expect(addBtn).toBeEnabled();
    await expect(popup).not.toContainText("已加入");
  }

  // 对照：放行真实 POST /api/terminology（隔离库可写）→ 显示「已加入」且确实落库；结束后清掉测试术语
  addStatus = null;
  await request.delete(`${API}/api/terminology/${encodeURIComponent(termName)}`).catch(() => {});
  try {
    const respP = page.waitForResponse((r) =>
      new URL(r.url()).pathname.replace(/\/+$/, "").endsWith("/api/terminology")
      && r.request().method() === "POST");
    await addBtn.click();
    const resp = await respP;
    expect(resp.status()).toBe(200);
    await expect(addBtn).toContainText("已加入");
    await expect(popup).toContainText("已加入");
    const listed = await (await request.get(`${API}/api/terminology`)).json();
    expect((listed.terms as Array<{ term: string }>).some((t) => t.term === termName),
      "成功分支：术语应真实落库").toBe(true);
  } finally {
    await request.delete(`${API}/api/terminology/${encodeURIComponent(termName)}`).catch(() => {});
  }
});

// ---------------- 第三波：译文缓存新鲜度（隔离库种子 + 真实后端 + 阅读器） ----------------

const E2E_API_DIR = resolvePath(import.meta.dirname, "../../api");
const E2E_PYTHON = process.env.E2E_PYTHON ?? resolvePath(E2E_API_DIR, ".venv/Scripts/python.exe");

/** 用与 acceptance.spec 相同的方式跑短 Python 种子脚本：继承 SCHOLAR_DATA_DIR（隔离演练=sim 库）。 */
function runPyJson(script: string): Record<string, unknown> {
  const env = { ...process.env };
  delete env.PYTHONHOME;
  delete env.PYTHONPATH;
  const out = spawnSync(E2E_PYTHON, ["-c", script], {
    cwd: E2E_API_DIR, encoding: "utf8", timeout: 60_000, env,
  });
  if (out.error || out.status !== 0) {
    throw new Error(`Python 种子脚本失败：${out.error ?? (out.stderr || out.stdout || "").slice(0, 500)}`);
  }
  const line = (out.stdout || "").trim().split("\n").pop() || "{}";
  return JSON.parse(line);
}

/** 找一篇带至少 2 个未缓存正文块（paragraph、非公式）的论文页；找不到则抛错（不加 skip）。 */
async function pickFreshnessTarget(): Promise<{
  pid: string; pageNo: number; b1: { id: string; text: string }; b2: { id: string; text: string };
}> {
  const pj = await (await fetch(`${API}/api/papers`)).json();
  for (const p of (pj.papers ?? []) as Array<{ id: string }>) {
    for (let p0 = 0; p0 < 8; p0++) {
      const r = await fetch(`${API}/api/papers/${p.id}/docir?page=${p0}`);
      if (!r.ok) continue;
      const j = await r.json();
      const blocks = (j.blocks ?? []) as Array<{ id: string; type?: string; text?: string }>;
      const tr = await (await fetch(`${API}/api/papers/${p.id}/translation?lang=zh`)).json();
      const have = new Set(Object.keys(tr.blocks ?? {}));
      const picks = blocks.filter((b) =>
        b.type === "paragraph" && !have.has(b.id) && (b.text ?? "").trim().length >= 24
        && !(b.text ?? "").includes("$"));
      if (picks.length >= 2) {
        return {
          pid: p.id, pageNo: p0 + 1,
          b1: { id: picks[0].id, text: picks[0].text! },
          b2: { id: picks[1].id, text: picks[1].text! },
        };
      }
    }
  }
  throw new Error("快照库未找到含两个未译正文块的论文页");
}

test("72 过期译文不下发：API 只返回新鲜行，阅读器双语显示新鲜译文 + b2 原文、不显示过期译文", async ({ page }) => {
  test.setTimeout(120_000);
  const { pid, pageNo, b1, b2 } = await pickFreshnessTarget();
  const b64 = (s: string) => Buffer.from(s, "utf8").toString("base64");

  // 种子：直接写隔离库 translations 表（复合键 zh|academic）
  // b1 新鲜 = app.translate.src_hash(当前原文)；b2 过期 = 故意写错 "stale"
  const seedArgs = b64(JSON.stringify({ pid, b1_id: b1.id, b1_text: b1.text, b2_id: b2.id }));
  const seedScript = `
import base64, json, time
from app import db, translate
a = json.loads(base64.b64decode("${seedArgs}"))
now = time.time()
h1 = translate.src_hash(a["b1_text"])
with db.tx() as c:
    for bid, text, h in ((a["b1_id"], "新鲜译文甲", h1), (a["b2_id"], "过期译文乙", "stale")):
        c.execute(
            "INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,created_at) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(paper_id,block_id,lang) DO UPDATE SET "
            "text=excluded.text, src_hash=excluded.src_hash, format_ok=excluded.format_ok, "
            "created_at=excluded.created_at",
            (a["pid"], bid, "zh|academic", text, h, 1, now))
    ids = [r["id"] for r in c.execute(
        "SELECT id FROM translations WHERE paper_id=? AND lang='zh|academic' "
        "AND block_id IN (?,?)", (a["pid"], a["b1_id"], a["b2_id"]))]
print(json.dumps({"ids": ids, "b1_hash": h1}))
`;
  const cleanArgs = b64(JSON.stringify({ pid, b1_id: b1.id, b2_id: b2.id }));
  const cleanScript = `
import base64, json
from app import db
a = json.loads(base64.b64decode("${cleanArgs}"))
with db.tx() as c:
    cur = c.execute(
        "DELETE FROM translations WHERE paper_id=? AND lang='zh|academic' AND block_id IN (?,?)",
        (a["pid"], a["b1_id"], a["b2_id"]))
    deleted = cur.rowcount
    remaining = c.execute(
        "SELECT COUNT(*) AS n FROM translations WHERE paper_id=? AND block_id IN (?,?)",
        (a["pid"], a["b1_id"], a["b2_id"])).fetchone()["n"]
print(json.dumps({"deleted": deleted, "remaining": remaining}))
`;

  let seedIds: number[] = [];
  try {
    const seeded = runPyJson(seedScript);
    seedIds = seeded.ids as number[];
    expect(seedIds, "两行种子译文应写入隔离库").toHaveLength(2);

    // 断言接口：GET /api/papers/{id}/translation?lang=zh 走真实后端 —— 有 b1、无 b2
    const apiResp = await (await fetch(`${API}/api/papers/${pid}/translation?lang=zh`)).json();
    expect(apiResp.blocks?.[b1.id]?.text, "接口应下发新鲜译文").toBe("新鲜译文甲");
    expect(Object.prototype.hasOwnProperty.call(apiResp.blocks ?? {}, b2.id),
      "接口不得下发过期译文 b2").toBe(false);

    // 断言界面：真实阅读器「双语」视图（译文显示在 block 级对齐栏）
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(`/reader/${pid}?page=${pageNo}`);
    await expect(page.getByRole("button", { name: "双语", exact: true })).toBeVisible({ timeout: 30_000 });
    await page.getByRole("button", { name: "双语", exact: true }).click();
    await expect(page.getByText("译文（block 级对齐）", { exact: true })).toBeVisible({ timeout: 20_000 });
    const zhPane = page.getByText("译文（block 级对齐）", { exact: true }).locator("..");
    const freshBlock = zhPane.locator(`[data-bid="${b1.id}"]`);
    await expect(freshBlock).toBeVisible({ timeout: 20_000 });
    await expect(freshBlock).toContainText("新鲜译文甲");
    await expect(page.getByText("新鲜译文甲")).toBeVisible();

    // b2 过期译文被过滤 → 右栏回落「暂显原文」，页面无「过期译文乙」
    const staleBlock = zhPane.locator(`[data-bid="${b2.id}"]`);
    await expect(staleBlock).toBeVisible();
    await expect(staleBlock.locator('p[title*="暂显原文"]')).toBeVisible();
    const b2Norm = b2.text.replace(/\s+/g, " ").trim();
    const staleText = (await staleBlock.innerText()).replace(/\s+/g, " ");
    expect(staleText, "b2 应显示当前原文而非过期译文").toContain(b2Norm.slice(0, 24));
    await expect(page.locator("body")).not.toContainText("过期译文乙");
  } finally {
    // 精确按复合键删除两行种子，并断言隔离库无残留
    const cleaned = runPyJson(cleanScript);
    if (seedIds.length) expect(cleaned.deleted, "清理应删除两行种子").toBe(2);
    expect(cleaned.remaining, "清理后隔离库不应残留种子译文").toBe(0);
  }
});
