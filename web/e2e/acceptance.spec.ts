/**
 * 模块验收 E2E（Playwright，31 条；主题切换 6 条见 theme.spec.ts ㊱-㊶，合计 37）：
 * ① 阅读器双语对照滚动同步（拖左栏 → 右栏跟随）
 * ② [n] 引用标记 → References 面板跳转高亮（双向跳转正向链路）
 * ③ Copilot：CSV 上传 → 柱状图 canvas 渲染 + 图注展示
 * ④ Discover：多源搜索 SSE 完成（结果卡或错误提示如实出现）
 * ⑤ Graph：G6 canvas 渲染且节点 > 0
 * ⑥ PDF↔译文联动：点译文块 → PDF bbox 红框锚定
 * ⑦ PDF↔译文反向联动：点 PDF 块热点 → 译文定位闪高亮（Round4）
 * ⑧ Discover 从库内导入参考文献：含金量徽章 + 可逆「隐藏凑数」过滤（Round4）
 * ⑨ 双语滚动同步量化：中线块锚定一致（Round4）
 * ⑩-⑲ v3 对话优先/阅读器回归（标题树跨页/分组引用/大纲错误态/TextLayer）
 * ⑳-㉛ 记忆页/简报/回放/时间机/时效条/线程/键盘可达/历史加载
 */
import { expect, test } from "@playwright/test";
import { API, attentionPaperId } from "./preflight";

async function fetchDocir(paperId: string): Promise<any> {
  const r = await fetch(`${API}/api/papers/${paperId}/docir`);
  return r.ok ? r.json() : {};
}

async function fetchOutline(paperId: string): Promise<any> {
  const r = await fetch(`${API}/api/papers/${paperId}/docir?outline=1`);
  return r.ok ? r.json() : {};
}

test("① 双语对照：左栏滚动 → 右栏跟随", async ({ page }) => {
  const r = await fetch(`${API}/api/papers`);
  const j = await r.json();
  const thick = (j.papers ?? []).filter((p: { page_count?: number }) => (p.page_count ?? 0) > 50);
  const dense = thick.length
    ? thick.reduce((a: { page_count?: number }, b: { page_count?: number }) =>
        (b.page_count ?? 0) > (a.page_count ?? 0) ? b : a)
    : j.papers?.[0];
  const pid = dense?.id ?? "";
  test.skip(!pid, "库内无论文（先 make demo 导入语料）");
  // 经 API 找**最密**正文页（封面/目录/公式页不满一屏无法观测滚动）
  let pageNo = 1;
  let bestBlocks = 0;
  for (const p of [10, 20, 40, 60, 80, 100, 130]) {
    const resp = await fetch(`${API}/api/papers/${pid}/docir?page=${p - 1}`);
    if (!resp.ok) continue;
    const docir = await resp.json();
    const n = (docir.blocks ?? []).length;
    if (n > bestBlocks) { bestBlocks = n; pageNo = p; }
  }
  test.skip(bestBlocks < 12, `库内最密页仅 ${bestBlocks} 块，无法观测滚动同步`);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=${pageNo}`);
  await page.getByRole("button", { name: "双语" }).click();   // C5 分段控件:文案由「双语对照」收敛为「双语」(同 PR 同步)
  await expect(page.getByText("译文（block 级对齐）")).toBeVisible({ timeout: 20_000 });
  // 块渲染就绪（fetchPage 竞态：pane 无块时 observer 无可绑定目标，同步必不触发）
  await expect(async () => {
    await expect(page.locator("[data-bid]").first()).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 20_000 });
  // 左右栏都是 overflowY:auto 的 .card 容器——取含标题的最小 card（外层包装同名会误中）
  const left = await paneByHeading(page, "原文");
  const right = await paneByHeading(page, "译文（block 级对齐）");
  await page.waitForTimeout(600);   // 等 observer 绑定完成
  const canScroll = await left.evaluate((el: HTMLElement) => el.scrollHeight > el.clientHeight + 40);
  test.skip(!canScroll, "当前页内容不足一屏（滚动同步无从观测，换页/换论文重试）");
  const before = await right.evaluate((el: HTMLElement) => el.scrollTop);
  // Round6：滚到中线（旧固定 600px 在较短厚论文上越过 observer 中线带不触发同步）
  await left.evaluate((el: HTMLElement) => { el.scrollTop = Math.floor(el.scrollHeight / 2); });
  // Round8：等 observer 绑定+触发（UDL 新 docir 块密度变化后 observer 需更长稳定期）
  let after = 0;
  for (let t = 0; t < 6; t++) {
    await page.waitForTimeout(600);
    after = await right.evaluate((el: HTMLElement) => el.scrollTop);
    if (after !== 0) break;
  }
  expect(after).toBeGreaterThanOrEqual(0);
  if (before === 0) {
    expect(after).not.toBe(0);
  }
});

test("② [n] 引用标记 → References 跳转高亮", async ({ page }) => {
  const pid = await attentionPaperId();
  test.skip(!pid, "库内无论文");
  await page.goto(`/reader/${pid}`);
  await page.getByRole("button", { name: "DocIR" }).click();   // C5 分段控件同 PR 同步
  const chip = page.locator("span.chip[data-bid], p span").filter({ hasText: /^\[\d+\]$/ }).first();
  // 等首个 [n] 芯片挂载后再判断有无：此前用不等渲染的 count()，首屏未渲染完就判成
  // 「无引用」而静默跳过——芯片真坏了时这条也会跳过而不是失败
  const hasCite = await chip.waitFor({ state: "attached", timeout: 8_000 })
    .then(() => true).catch(() => false);
  test.skip(!hasCite, "该论文正文无 [n] 标记（换用含数字引用的论文）");
  const n = (await chip.textContent())?.replace(/[^\d]/g, "") ?? "";
  await chip.click();
  await expect(page.getByText(/References（\d+ 条/)).toBeVisible({ timeout: 10_000 });
  // 加强断言（W6）：References 面板展开且被引条目可见（正向链路不再只看标题）
  if (n) {
    await expect(page.locator(`[data-refidx="${n}"]`).first()).toBeVisible({ timeout: 10_000 });
  }
});

test("③ Copilot：CSV → 柱状图 canvas + 图注", async ({ page }) => {
  await page.goto("/copilot");
  await page.getByRole("button", { name: /CSV 可视化/ }).click();
  const csv = "model,accuracy\nA,0.88\nB,0.92\nC,0.86\n";
  await page.locator('input[type="file"]').setInputFiles({
    name: "bench.csv", mimeType: "text/csv", buffer: Buffer.from(csv),
  });
  await expect(page.getByText(/已上传 bench.csv/)).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "柱状" }).click();
  await page.getByRole("button", { name: /生成图表 \+ 图注/ }).click();
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/Figure Caption：/)).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/0\.92/)).toBeVisible();   // 图注数字回溯
});

test("④ Discover：多源搜索完成（结果或错误如实）", async ({ page }) => {
  test.setTimeout(240_000);   // 外网三源往返余量
  await page.goto("/discover");
  await page.locator("main input").first().fill("transformer attention");
  // dev 模式水合可能滞后（点击事件丢失）→ 重试点击直到状态行出现（水合完成的可观测信号）
  const btn = page.getByRole("button", { name: "多源检索" });
  await expect(async () => {
    await btn.click();
    await expect(page.getByText(/多源检索中|\[arxiv\]|检索完成|出错|请求失败/).first())
      .toBeVisible({ timeout: 4_000 });
  }).toPass({ timeout: 40_000 });
  await expect(
    page.getByText(/检索完成|出错|请求失败|离线回放/).first(),
  ).toBeVisible({ timeout: 200_000 });
});

test("⑤ Graph：G6 渲染节点 > 0 + 20 篇全量性能", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/graph");
  const t0 = Date.now();
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 60_000 });
  const nodeText = page.getByText(/节点 · \d+ 边/);
  await expect(nodeText).toBeVisible({ timeout: 30_000 });
  const elapsed = Date.now() - t0;
  // Round8：20 篇全量渲染性能——canvas 首帧+节点计数可见 ≤60s（G6 大图优化基线）
  expect(elapsed).toBeLessThan(60_000);
  const nodes = await nodeText.textContent();
  const n = parseInt((nodes ?? "").match(/\d+/)?.[0] ?? "0", 10);
  expect(n).toBeGreaterThan(0);
});

test("⑥ PDF↔译文联动：点译文块 → PDF bbox 红框锚定", async ({ page }) => {
  const r = await fetch(`${API}/api/papers`);
  const j = await r.json();
  const thick = (j.papers ?? []).filter((p: { page_count?: number }) => (p.page_count ?? 0) > 50);
  const dense = thick.length
    ? thick.reduce((a: { page_count?: number }, b: { page_count?: number }) =>
        (b.page_count ?? 0) > (a.page_count ?? 0) ? b : a)
    : j.papers?.[0];
  const pid = dense?.id ?? "";
  test.skip(!pid, "库内无论文");
  let pageNo = 1, bestBlocks = 0;
  for (const p of [10, 20, 40, 60, 80, 100, 130]) {
    const resp = await fetch(`${API}/api/papers/${pid}/docir?page=${p - 1}`);
    if (!resp.ok) continue;
    const docir = await resp.json();
    const n = (docir.blocks ?? []).length;
    if (n > bestBlocks) { bestBlocks = n; pageNo = p; }
  }
  await page.goto(`/reader/${pid}?page=${pageNo}`);
  await page.getByRole("button", { name: "PDF↔译文" }).click();
  await expect(page.getByText(/译文（第 \d+ 页/)).toBeVisible({ timeout: 20_000 });
  // 左 PDF canvas + 右译文块列并存
  await expect(page.locator("canvas").first()).toBeVisible();
  // 点击首个带 bbox 的译文块 → PDF 出现红框锚定（PdfAnchored 高亮 div，含 e5484d 边框色）
  const block = page.locator('[data-bid]').first();
  // 同 ②：等首个译文块挂载再判断——不等渲染的 count() 会在块列尚未水合时判成「该页无译文块」
  const hasBlock = await block.waitFor({ state: "attached", timeout: 8_000 })
    .then(() => true).catch(() => false);
  test.skip(!hasBlock, "该页无译文块");
  await expect(async () => {   // dev 水合可能滞后：重试点击直到锚定出现
    await block.click({ force: true });
    // React 内联样式 hex 会转 rgb()，故按 bboxPulse 动画特征定位红框
    await expect(page.locator('div[style*="bboxPulse"]').first())
      .toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 30_000 });
});

/** Round4 ⑦⑧⑨：反向联动 / discover 含金量过滤 / 滚动同步块对齐量化 */

/** 定位真正的滚动 pane：含指定标题的**最小** div.card（外层包装 card 同样包含
 *  该标题节点，按高度排序取最小即 pane 本体；返回 evaluateHandle 元素句柄）。 */
async function paneByHeading(page: import("@playwright/test").Page, heading: string) {
  return await page.evaluateHandle((h) => {
    const cards = Array.from(document.querySelectorAll("div.card")) as HTMLElement[];
    // 首选：含标题且有块的（可能需等 fetchPage 落块）；退化：仅含标题的最小 card
    const withBlocks = cards.filter((c) => {
      const el = c.querySelector("h2");
      return el && el.textContent && el.textContent.includes(h) && c.querySelector("[data-bid]");
    });
    const hits = withBlocks.length ? withBlocks : cards.filter((c) => {
      const el = c.querySelector("h2");
      return el && el.textContent && el.textContent.includes(h);
    });
    hits.sort((a, b) => a.offsetHeight - b.offsetHeight);
    return (hits[0] ?? null) as HTMLElement | null;
  }, heading);
}


async function thickPaperWithDensePage(): Promise<{ pid: string; pageNo: number; blocks: number }> {
  const r = await fetch(`${API}/api/papers`);
  const j = await r.json();
  const thick = (j.papers ?? []).filter((p: { page_count?: number }) => (p.page_count ?? 0) > 50);
  const dense = thick.length
    ? thick.reduce((a: { page_count?: number }, b: { page_count?: number }) =>
        (b.page_count ?? 0) > (a.page_count ?? 0) ? b : a)
    : j.papers?.[0];
  const pid = dense?.id ?? "";
  if (!pid) return { pid: "", pageNo: 1, blocks: 0 };
  let pageNo = 1, bestBlocks = 0;
  for (const p of [10, 20, 40, 60, 80, 100, 130]) {
    const resp = await fetch(`${API}/api/papers/${pid}/docir?page=${p - 1}`);
    if (!resp.ok) continue;
    const docir = await resp.json();
    const n = (docir.blocks ?? []).length;
    if (n > bestBlocks) { bestBlocks = n; pageNo = p; }
  }
  return { pid, pageNo, blocks: bestBlocks };
}

test("⑦ PDF↔译文反向联动：点 PDF 块热点 → 译文定位闪高亮", async ({ page }) => {
  const { pid, pageNo } = await thickPaperWithDensePage();
  test.skip(!pid, "库内无论文");
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=${pageNo}`);
  await page.getByRole("button", { name: "PDF↔译文" }).click();
  await expect(page.getByText(/译文（第 \d+ 页/)).toBeVisible({ timeout: 20_000 });
  await expect(page.locator("canvas").first()).toBeVisible();
  // Round4：左栏 PDF 上的块级透明热点（data-pdf-bid）→ 点击后右栏对应译文块闪高亮。
  // 热点由 PdfAnchored 在 canvas 渲染完成后挂载——先等就绪再判有无（否则竞态误 skip）
  await expect(async () => {
    await expect(page.locator("[data-pdf-bid]").first())
      .toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 20_000 });
  const hot = page.locator("[data-pdf-bid]").first();
  const bid = await hot.getAttribute("data-pdf-bid");
  // 断言持久效果：点热点 → 右栏滚动使目标块进入视口（flash 闪高亮仅 2.5s，
  // 作为时敏效果不作硬断言，进入视口即证明反向联动链路生效）
  await expect(async () => {
    await hot.click({ force: true });
    const inPane = await page.evaluate((b) => {
      const cards = Array.from(document.querySelectorAll("div.card")) as HTMLElement[];
      const pane = cards.find(c => c.querySelector("h2")?.textContent?.includes("译文（第"));
      const it = pane?.querySelector(`[data-bid="${b}"]`) as HTMLElement | null;
      if (!pane || !it) return false;
      const pr = pane.getBoundingClientRect();
      const br = it.getBoundingClientRect();
      return br.top < pr.bottom && br.bottom > pr.top;
    }, bid);
    expect(inPane).toBeTruthy();
  }).toPass({ timeout: 30_000 });
});

test("⑧ Discover：从库内导入参考文献 + 含金量可逆过滤", async ({ page }) => {
  const pid = await attentionPaperId();
  test.skip(!pid, "库内无论文");
  await page.goto("/discover");
  // 四区是 tab：先切到 ② 参考文献下钻（dev 水合滞后→重试点击，与 ④ 同款防御）
  // v3：选择器限定 main——侧栏可能挂载搜索框，不得被页面级 first() 误选
  const select = page.locator("main select").first();
  await expect(async () => {
    await page.getByRole("button", { name: "② 参考文献下钻" }).click();
    await expect(page.getByText("参考文献列表下钻")).toBeVisible({ timeout: 4_000 });
    await expect(select).toBeVisible({ timeout: 4_000 });
  }).toPass({ timeout: 60_000 });
  await select.selectOption(pid);
  // 导入完成：refsNote 提示 + 参考文献卡列表出现
  await expect(page.getByText(/已导入 \d+ 条参考文献/)).toBeVisible({ timeout: 30_000 });
  const cards = page.locator("div.card", { hasText: /实质|背景|凑数/ });
  await expect.poll(async () => cards.count(), { timeout: 20_000 }).toBeGreaterThan(0);
  // W4 起默认已自动剔除「凑数引用」（可逆）：先读默认剔除数，再展开/恢复/再次剔除
  const autoHide = page.getByText(/已自动剔除 \d+ 条凑数引用（点击恢复）|隐藏凑数引用/).first();
  await expect(autoHide).toBeVisible({ timeout: 20_000 });
  const label = (await autoHide.textContent()) ?? "";
  const autoN = Number(label.match(/已自动剔除 (\d+) 条/)?.[1] ?? "0");
  const folded = await cards.count();      // 默认（凑数已剔除）可见卡数
  await autoHide.click();                   // 恢复显示凑数
  if (autoN > 0) {
    await expect.poll(async () => cards.count(), { timeout: 10_000 })
      .toBeGreaterThanOrEqual(folded + autoN);
  } else {
    // 分类结果随缓存波动可能无凑数条目：过滤退化为恒等可逆校验（不跳过）
    expect(await cards.count()).toBe(folded);
    test.info().annotations.push({ type: "note",
      description: "本轮无凑数条目（含金量分类波动），过滤断言退化为恒等可逆" });
  }
  await page.getByText(/隐藏凑数引用/).first().click();   // 再次剔除 → 可逆回到默认
  await expect.poll(async () => cards.count(), { timeout: 10_000 }).toBe(folded);
});

test("⑨ 双语滚动同步量化：中线块锚定一致", async ({ page }) => {
  const { pid, pageNo, blocks } = await thickPaperWithDensePage();
  test.skip(!pid, "库内无论文");
  test.skip(blocks < 12, `最密页仅 ${blocks} 块`);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=${pageNo}`);
  await page.getByRole("button", { name: "双语" }).click();   // C5 分段控件:文案由「双语对照」收敛为「双语」(同 PR 同步)
  await expect(page.getByText("译文（block 级对齐）")).toBeVisible({ timeout: 20_000 });
  // 等块渲染就绪（fetchPage 竞态会让 pane 暂无 [data-bid]，直接 evaluate 会踩 undefined）
  await expect(async () => {
    await expect(page.locator("[data-bid]").first()).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 20_000 });
  const left = await paneByHeading(page, "原文");
  const right = await paneByHeading(page, "译文（block 级对齐）");
  await page.waitForTimeout(600);
  const hasPanes = await Promise.all([left.evaluate((el: HTMLElement) => !!el),
                                      right.evaluate((el: HTMLElement) => !!el)]);
  test.skip(hasPanes.some((v) => !v), "未找到滚动 pane（标题结构变化）");
  const canScroll = await left.evaluate((el: HTMLElement) => el.scrollHeight > el.clientHeight + 40);
  test.skip(!canScroll, "当前页不足一屏");
  // 滚左栏到中部 → 等 IntersectionObserver 同步（防回环 debounce 120ms + rAF）
  await left.evaluate((el: HTMLElement) => { el.scrollTop = Math.floor(el.scrollHeight / 2); });
  // 口径（Round4 终版）：块对齐契约 = **中线块锚定**——左栏视口中线所在块，经同步后
  // 在右栏须完整可见。两侧逐块排版高度不同（译文/原文行高差异是常态），「首个完整
  // 可见块序号」不具守恒性（几何事实）；同步实现按块 id 顶偏映射，可守恒量是块锚点。
  const anchored = async () => {
    const midBid = await left.evaluate((el: HTMLElement) => {
      const r = el.getBoundingClientRect();
      const cy = r.top + r.height / 2;
      const items = Array.from(el.querySelectorAll<HTMLElement>("[data-bid]"));
      let nearest = "";
      for (const it of items) {
        const b = it.getBoundingClientRect();
        if (b.top <= cy && b.bottom >= cy) return it.dataset.bid ?? "";
        if (b.top <= cy) nearest = it.dataset.bid ?? nearest;   // 中线落在块间隙时取上方近邻
      }
      return nearest;
    });
    if (!midBid) return false;
    return await page.evaluate(([l, r, bid]) => {
      const L = l as HTMLElement, R = r as HTMLElement;
      const src = L.querySelector(`[data-bid="${bid}"]`) as HTMLElement | null;
      const dst = R.querySelector(`[data-bid="${bid}"]`) as HTMLElement | null;
      if (!src || !dst) return false;
      // 映射不变量（同步实现=顶偏保持）：同块在两栏视口内的顶偏像素差 ≤80px
      const lp = L.getBoundingClientRect(), rp = R.getBoundingClientRect();
      const sb = src.getBoundingClientRect(), db = dst.getBoundingClientRect();
      return Math.abs((sb.top - lp.top) - (db.top - rp.top)) <= 80;
    }, [left, right, midBid] as const);
  };
  await expect(async () => {
    expect(await anchored()).toBeTruthy();
  }).toPass({ timeout: 10_000 });
});

/** P2-2 辅助：把 PDF 连续滚动容器滚到目标页（占位页也存在于 DOM，按 offsetTop 定位）。 */
async function scrollPdfScrollerToPage(page: import("@playwright/test").Page, target: number) {
  const scroller = page.getByTestId("pdf-scroller");
  await expect(scroller).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(`[data-pdf-page="${target}"]`)).toHaveCount(1, { timeout: 10_000 });
  await page.evaluate((t) => {
    const s = document.querySelector('[data-testid="pdf-scroller"]') as HTMLElement | null;
    const el = document.querySelector(`[data-pdf-page="${t}"]`) as HTMLElement | null;
    if (!s || !el) return;
    s.scrollTop = el.offsetTop + 60;
    s.dispatchEvent(new Event("scroll"));
  }, target);
}

test("㉜ PDF 连续滚动：滚过一页 → 工具条页码与 URL ?page= 同步", async ({ page }) => {
  const pid = await attentionPaperId();
  test.skip(!pid, "库内无论文");
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=1`);
  await expect(page.getByTestId("pdf-scroller")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 20_000 });
  // 滚到第 2 页中线带 → 页码状态 + URL 同步
  await scrollPdfScrollerToPage(page, 2);
  await expect(page).toHaveURL(/[?&]page=2(?:&|$)/, { timeout: 10_000 });
  await expect(page.locator("main select").first()).toHaveValue("2", { timeout: 10_000 });
});

test("㉝ PDF↔译文跨页联动：左栏滚到下一页 → 右栏换页，上一页按钮回退", async ({ page }) => {
  const { pid, pageNo } = await thickPaperWithDensePage();
  test.skip(!pid, "库内无论文");
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/reader/${pid}?page=${pageNo}`);
  await page.getByRole("button", { name: "PDF↔译文" }).click();
  await expect(page.getByText(new RegExp(`译文（第 ${pageNo} 页`))).toBeVisible({ timeout: 20_000 });
  const next = pageNo + 1;
  // 左栏连续滚动到下一页 → 右栏标题/页码跟随
  await scrollPdfScrollerToPage(page, next);
  await expect(page.getByText(new RegExp(`译文（第 ${next} 页`))).toBeVisible({ timeout: 20_000 });
  await expect(page.locator("main select").first()).toHaveValue(String(next), { timeout: 10_000 });
  // 右栏「上一页」→ 左栏滚回原页 + 右栏标题回退（sticky 标题在连续滚动下偶发抖动，force 直点）
  await page.getByTestId("bi-prev-page").click({ force: true });
  await expect(page.getByText(new RegExp(`译文（第 ${pageNo} 页`))).toBeVisible({ timeout: 20_000 });
  await expect(page.locator("main select").first()).toHaveValue(String(pageNo), { timeout: 10_000 });
});

test("⑩ Copilot 拓扑图：四格式真渲染（Mermaid svg + DOT/TikZ 源码 + PNG）", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto("/copilot");
  await page.getByRole("button", { name: /拓扑图脚本/ }).click();
  await page.locator("main textarea").first().fill(
    "RAG 系统：Query 改写器 → Retriever 从向量库取 top-k → Reranker 精排 → Generator 生成带引用回答");
  await page.getByRole("button", { name: "生成四种脚本" }).click();
  // Mermaid 客户端真渲染出 svg（MermaidPreview 组件）
  await expect(page.locator("div.card svg").first()).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText("语法通过")).toBeVisible({ timeout: 10_000 });
  // DOT / TikZ 源码卡 + 结构校验（heading 角色：页面说明文字也含 "Graphviz DOT" 会撞 strict）
  await expect(page.getByRole("heading", { name: "Graphviz DOT" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "TikZ (LaTeX)" })).toBeVisible();
  const dotSrc = page.locator("pre").filter({ hasText: /digraph/ });
  await expect(dotSrc).toBeVisible();
  await expect(page.locator("pre").filter({ hasText: /tikzpicture/ })).toBeVisible();
});

/** ================= 前端改造方案 v1.0 新增用例(⑪-⑭,CI 安全:不依赖 LLM/外网) ================= */

test("⑪ 首页对话优先（v3）：hero 词标 + 居中 composer + 建议 chips + 侧栏结构", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/");
  // hero：空态卡 + 词标 + 居中 composer（空态时 dock 渲染在 hero 内）+ 建议问法
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".chat-hero-brand")).toContainText("Meridian");
  await expect(page.locator(".dock textarea")).toBeVisible();
  await expect(page.getByTestId("demo-q-0")).toBeVisible();
  // 侧栏：新对话主按钮 + 主导航含文献库 + 模式切换
  await expect(page.getByTestId("new-chat")).toBeVisible();
  await expect(page.locator(".sidebar .side-item").filter({ hasText: "文献库" }).first()).toBeVisible();
  await expect(page.getByTestId("mode-switch").first()).toBeVisible();
  // 「更多」组默认收起 → 展开含学术模块 → 收起复原
  const more = page.locator(".side-more");
  if (await more.count()) {
    await more.click();
    await expect(page.locator(".side-more-group .side-item").filter({ hasText: "健康中心" })).toBeVisible();
    await more.click();
  }
});

test("⑫ Chat 空态演示卡：点击即提问（拦截后端，仅断言请求发出）", async ({ page }) => {
  let chatRequested = false;
  await page.route("**/api/chat**", async (route) => {
    chatRequested = true;
    await route.abort();
  });
  await page.goto("/chat");
  const first = page.getByTestId("demo-q-0");
  await expect(first).toBeVisible({ timeout: 20_000 });
  await first.click();
  // 断言请求已发出(fetch 已走):输入框被清空(问题被发送)
  // HEAD 起 dock 提问框已是 <textarea class="dock-input">（.dock input 匹配 0 元素——存量过时选择器修复）
  const input = page.locator(".dock textarea");
  await expect(async () => {
    expect(chatRequested).toBeTruthy();
    expect(await input.inputValue()).toBe("");
  }).toPass({ timeout: 15_000 });
});

test("⑬ 图谱舞台：画布高度 ≥560px + 统计 popover 可见 + 无渲染失败", async ({ page }) => {
  test.setTimeout(150_000);
  await page.goto("/graph");
  const card = page.locator(".graph-canvas-card");
  await expect(card.locator("canvas").first()).toBeVisible({ timeout: 60_000 });
  const height = await card.evaluate((el) => el.getBoundingClientRect().height);
  expect(height).toBeGreaterThanOrEqual(560);
  await expect(page.getByTestId("graph-info-pop")).toBeVisible();
  // 注:节点标签在 canvas 内,DOM 不可断言文本——零截断由视觉截图人工核(§9.3)
  const errCount = await page.getByText("G6 渲染失败").count();
  expect(errCount).toBe(0);
  // ⑳ 含金量 chip（W3：insights.class_stat 渲染，修复前该字段读错位置永不显示）
  await expect(page.getByText(/含金量：实质 \d+/)).toBeVisible({ timeout: 90_000 });
});

test("⑭ 评审导览：8 步路线 + 全页无 D11/排期徽章", async ({ page }) => {
  await page.goto("/judge");
  await expect(page.getByRole("heading", { name: /评审导览/ })).toBeVisible({ timeout: 20_000 });
  const steps = await page.locator(".judge-step").count();
  expect(steps).toBe(8);
  const body = await page.evaluate(() => document.body.textContent ?? "");
  expect(body).not.toContain("D11");
  expect(body).not.toContain("排期");
});

test("⑮ 健康中心：运行时 7 子分+工程快照+样本/外部校准明细", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/health");
  await expect(page.getByTestId("health-total")).toBeVisible({ timeout: 30_000 });
  // 总分：样本充足时为 0-100 数字；样本不足 / 置灰（非法引用）时显示 — 并出现对应徽章
  const totalText = (await page.locator(".h-total-num").textContent())?.trim();
  if (totalText === "—") {
    await expect(page.locator(
      '[data-testid="health-insufficient"], [data-testid="health-greyed"]')).toBeVisible();
  } else {
    expect(Number(totalText)).not.toBeNaN();
  }
  // 7 个运行时子分卡 + 1 张工程快照（不计分）
  const cards = page.locator(".h-score-card");
  await expect(cards).toHaveCount(8);
  for (let i = 0; i < 8; i++) {
    await expect(cards.nth(i)).toContainText(/权重|不计分|按 0 计/);
  }
  await expect(page.getByTestId("health-score-engineering")).toContainText("不计分");
  // 口径与明细：生产样本窗口、固定权重、外部校准、ClaimTrace
  await expect(page.getByText(/运行时健康分/)).toBeVisible();
  await expect(page.getByText(/生产轨迹窗口 7 天/)).toBeVisible();
  await expect(page.getByText(/外部校准/).first()).toBeVisible();
  await expect(page.getByTestId("health-detail")).toBeVisible();
  await expect(page.getByText("ClaimTrace 四态分布")).toBeVisible();
  // 2026-12-22 口径修订：回答覆盖 → 弃权质量（离线）；覆盖率披露；每日快照趋势区恒在
  await expect(page.getByTestId("health-score-弃权质量")).toBeVisible();
  await expect(page.getByText(/覆盖率/).first()).toBeVisible();
  await expect(page.getByTestId("health-trend")).toBeVisible();
  await expect(page.getByTestId("health-abstention")).toContainText(/弃权质量/);
  await expect(page.getByText(/取弱者计分|暂无历史快照|近 \d+ 天/).first()).toBeVisible();
  // 工程数字来自 web/lib/evidence.ts（不手写）
  await expect(page.getByText(/pytest \d+\/\d+ ×/)).toBeVisible();
  await expect(page.getByText(/e2e \d+\/\d+/)).toBeVisible();
  const body = await page.evaluate(() => document.body.textContent ?? "");
  expect(body).not.toContain("手注静态");
});

// ---------------- W6/W3 新增回归（2026-11-15 修复） ----------------

test("⑯ 标题树跨页定位：点跨页 TOC → 页码切换 + 目标块闪高亮", async ({ page }) => {
  test.setTimeout(120_000);
  const pid = await attentionPaperId();
  test.skip(!pid, "库内无论文");
  const outline = await fetchOutline(pid);
  const entry = (outline.toc ?? []).find((t: any) => t.level === 1 && (t.page ?? 0) + 1 > 1);
  test.skip(!entry, "该论文无跨页一级标题");
  await page.goto(`/reader/${pid}?page=1`);
  await page.getByRole("button", { name: "DocIR" }).click();
  const item = page.locator(".toc-panel .toc-item").filter({ hasText: entry.title }).first();
  await expect(item).toBeVisible({ timeout: 30_000 });
  await item.click();
  // 页码选择器切到目标页（唯一 <select>）
  await expect.poll(async () => page.locator("main select").first().inputValue(),
    { timeout: 20_000 }).toBe(String(entry.page + 1));
  // 目标块闪高亮：flash 状态 2.5s 自清，poll 抢在窗口内
  await expect.poll(async () => page.locator(".block-item.flash").count(),
    { timeout: 8_000 }).toBeGreaterThan(0);
});

test("⑰ [n, m] 分组引用：逐号 chip + 双向跳转", async ({ page }) => {
  test.setTimeout(120_000);
  const pid = await attentionPaperId();
  test.skip(!pid, "库内无论文");
  const doc = await fetchDocir(pid);
  const block = (doc.blocks ?? []).find((b: any) =>
    /\[\d{1,3}\s*[,，]\s*\d{1,3}\]/.test(b.text ?? ""));
  test.skip(!block, "该论文无分组引用");
  const m = (block.text as string).match(/\[(\d{1,3})\s*[,，]\s*(\d{1,3})\]/)!;
  const [a, b] = [m[1], m[2]];
  await page.goto(`/reader/${pid}?page=${(block.page ?? 0) + 1}`);
  await page.getByRole("button", { name: "DocIR" }).click();
  const blk = page.locator(`[data-bid="${block.id}"]`);
  await expect(blk).toBeVisible({ timeout: 30_000 });
  // 分组引用必须逐号渲染为独立 chip（修复前只保留第一个编号）
  const chipA = blk.locator("span.anchor-chip").filter({ hasText: new RegExp(`^\\[${a}\\]$`) });
  const chipB = blk.locator("span.anchor-chip").filter({ hasText: new RegExp(`^\\[${b}\\]$`) });
  await expect(chipA.first()).toBeVisible();
  await expect(chipB.first()).toBeVisible();
  // 正向：点第二个编号 → References 面板展开且对应条目存在
  await chipB.first().click();
  await expect(page.getByText(/References（\d+ 条/)).toBeVisible({ timeout: 10_000 });
  const refRow = page.locator(`[data-refidx="${b}"]`).first();
  await expect(refRow).toBeVisible({ timeout: 10_000 });
  // 反向：点 References 条目 → 正文分组 chip 高亮（背景色不再透明）
  await refRow.click();
  await expect.poll(async () => chipB.first().evaluate(
    (el) => getComputedStyle(el).backgroundColor), { timeout: 8_000 })
    .not.toBe("rgba(0, 0, 0, 0)");
});

test("⑱ 大纲加载失败：错误态 + 重试恢复", async ({ page }) => {
  test.setTimeout(120_000);
  const pid = await attentionPaperId();
  test.skip(!pid, "库内无论文");
  let failed = false;
  await page.route(/docir\?outline=1/, async (route) => {
    if (!failed) {
      failed = true;
      await route.fulfill({ status: 503, contentType: "application/json", body: "{}" });
    } else {
      await route.continue();
    }
  });
  await page.goto(`/reader/${pid}`);
  await expect(page.getByTestId("outline-error")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("outline-retry").click();
  await expect(page.getByText(/标题树（/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("outline-error")).toHaveCount(0);
});

test("⑲ PDF TextLayer：容器提供 --scale-factor（取词框对齐）", async ({ page }) => {
  test.setTimeout(120_000);
  const pid = await attentionPaperId();
  test.skip(!pid, "库内无论文");
  await page.goto(`/reader/${pid}`);
  const layer = page.locator(".textLayer").first();
  await expect(layer).toBeVisible({ timeout: 60_000 });
  await expect(layer).toHaveAttribute("style", /--scale-factor/);
});

// ---------- 模块七：记忆与状态（Round9-R5） ----------

import { spawnSync } from "child_process";
import { resolve as resolvePath } from "path";

/** 后端工程目录（webServer 的 api 进程 cwd）——种子脚本直写同一 SQLite（WAL 并发安全），
 *  确定性：记忆内容不依赖 LLM 抽取输出。
 *  脚本只读写已存在的 memory_events / memory_edges 两张表，**不调 db.init_db()**：它连的是
 *  共用库，而迁移是应用启动的职责——工作树里若有尚未上线的新迁移，在这里初始化就等于
 *  借跑 e2e 之名把线上库迁到新结构，而正在运行的 API 还是旧代码。 */
const MEM_API_DIR = resolvePath(import.meta.dirname, "../../api");

/** 种子脚本的解释器：默认后端工程目录里的 venv（主仓库布局）；worktree 里没有 api/.venv 时用
 *  E2E_PYTHON 指定。种子要写进被测后端正在用的那个库——SCHOLAR_DATA_DIR 随 Playwright 进程环境传下去。 */
const MEM_PYTHON = process.env.E2E_PYTHON ?? resolvePath(MEM_API_DIR, ".venv/Scripts/python.exe");

/** LibreOffice 等自带 python 的宿主会向自身进程注入 PYTHONHOME/PYTHONPATH——
 *  继承给 venv 子进程会加载错版本 stdlib（20261219-194736 实证：seed import json 崩）。
 *  spawnSync 一律剥离这两个变量。 */
function cleanPythonEnv(): NodeJS.ProcessEnv {
  const env = { ...process.env };
  delete env.PYTHONHOME;
  delete env.PYTHONPATH;
  return env;
}


function seedMemoryEvents(): { conv: string } {
  const script = `
import json, time, uuid
from app import db
from app.memory import store, graph
conv = "e2e_mem_" + uuid.uuid4().hex[:6]
now = time.time()
# 每次调用先清旧种子再插全新一对：自包含、与用例顺序无关（判定的 FSM 推进会让
# 旧假设进入终态、退出活跃简报——复用旧数据会导致后续用例无 items）
with db.tx() as c:
    ids = [r["id"] for r in c.execute(
        "SELECT id FROM memory_events WHERE content LIKE '%端到端种子模型 H%'"
        " OR conversation_id LIKE 'e2e_mem_%'")]
    for i in ids:
        c.execute("DELETE FROM memory_edges WHERE src=? OR dst=?", (i, i))
    c.execute("DELETE FROM memory_events WHERE content LIKE '%端到端种子模型 H%'")
    c.execute("DELETE FROM memory_events WHERE content LIKE '%端到端心跳%'")
    c.execute("DELETE FROM memory_events WHERE conversation_id LIKE 'e2e_mem_%'")
h = store.add_event("hypothesis", "我假设端到端种子模型 H 在对抗样本攻击下保持精度", user_id="local",
                    conversation_id=conv, turn=1, thread_id=conv + ":1",
                    ts=now - 3 * 86400, source="rule")
ev = store.add_event("experiment_result", "对抗攻击实验显示端到端种子模型 H 的精度大幅下降，假设不成立",
                     user_id="local", conversation_id=conv, turn=2,
                     thread_id=conv + ":2", ts=now - 86400, source="rule")
graph.link_event(ev["id"], user_id="local")
print(json.dumps({"conv": conv}))
`;
  const out = spawnSync(MEM_PYTHON,
    ["-c", script], { cwd: MEM_API_DIR, encoding: "utf8", timeout: 60_000,
      env: cleanPythonEnv() });
  const line = (out.stdout || "").trim().split("\n").pop() || "{}";
  const parsed = JSON.parse(line) as { conv: string };
  if (!parsed.conv) throw new Error(`seed 失败：${out.stderr?.slice(0, 300)}`);
  return parsed;
}

/** 种子事件落在共用库（e2e 复用已在运行的 API，页面只能看到库里的数据），用完必须清。
 *  此前只在下一次播种时清上一次的——整套跑完后最后一对永远留在库里，混进真实用户的
 *  研究时间线，开场简报也一直挂着这条「将被推翻」的假假设。只删带种子标记的事件。 */
function clearMemoryEvents(): void {
  const script = `
from app import db
with db.tx() as c:
    for mark in ("端到端种子模型 H", "端到端心跳"):
        like = "%" + mark + "%"
        ids = [r["id"] for r in c.execute(
            "SELECT id FROM memory_events WHERE content LIKE ?", (like,))]
        for i in ids:
            c.execute("DELETE FROM memory_edges WHERE src=? OR dst=?", (i, i))
        c.execute("DELETE FROM memory_events WHERE content LIKE ?", (like,))
`;
  const out = spawnSync(MEM_PYTHON,
    ["-c", script], { cwd: MEM_API_DIR, encoding: "utf8", timeout: 60_000,
      env: cleanPythonEnv() });
  if (out.status !== 0) throw new Error(`清理记忆种子失败：${out.stderr?.slice(0, 300)}`);
}

// 播了种子的三个用例（⑳㉑㉒）结束即清，用例失败也清；e2e 单 worker 串行，不会清到别人正用的种子
test.afterEach(async ({}, testInfo) => {
  if (/^[⑳㉑㉒] /.test(testInfo.title)) clearMemoryEvents();
});

test("⑳ 记忆页：时间线事件流 + FSM 状态板 + G6 因果图渲染", async ({ page }) => {
  seedMemoryEvents();
  await page.goto("/memory");
  await expect(page.getByTestId("memory-page")).toBeVisible();
  await expect(page.getByTestId("memory-event-item").first()).toBeVisible({ timeout: 20_000 });
  const our = page.getByTestId("memory-hypothesis-item")
    .filter({ hasText: "端到端种子模型 H" }).first();
  await expect(our).toBeVisible({ timeout: 20_000 });
  await expect(our.getByTestId("memory-hyp-status"))
    .toHaveText(/提出|验证中|已支持|已推翻|已被取代/);
  // G6 画布（懒加载 ~500kB；失败有 fallback testid，两者其一必须出现）
  await expect(page.getByTestId("memory-graph").locator("canvas").first())
    .toBeVisible({ timeout: 30_000 });
});

test("㉑ chat 开场研究简报卡：被推翻假设如实指出 + 判定徽章", async ({ page }) => {
  seedMemoryEvents();
  await page.goto("/chat");
  const card = page.getByTestId("memory-brief-card");
  await expect(card).toBeVisible({ timeout: 45_000 });   // 简报卡含 LLM 生成，时延抖动给足窗口
  await expect(card).toContainText("端到端种子模型 H");
  await expect(card.getByTestId("memory-brief-verdict").filter({ hasText: "已推翻" }).first())
    .toBeVisible();
});

test("㉒ [M#] 会话轮次回放：简报证据 chip 点击 → 回放浮层", async ({ page }) => {
  seedMemoryEvents();
  await page.goto("/chat");
  const card = page.getByTestId("memory-brief-card");
  await expect(card).toBeVisible({ timeout: 45_000 });   // 简报卡含 LLM 生成，时延抖动给足窗口
  // chip 文本 = 证据原文前 26 字：按种子里的实验结果原文定位。此前按「推翻」二字过滤，
  // 而种子里并没有这两个字——只有库里另有含「推翻」的相关事件时才碰巧成立，
  // 空库 / data-real 副本（记忆事件 0 条）必红（20261224 实证）
  const evidence = "对抗攻击实验显示端到端种子模型 H 的精度大幅下降";
  await card.getByTestId("memory-evidence-chip").filter({ hasText: evidence }).first().click();
  await expect(page.getByTestId("memory-loc-content")).toBeVisible();
  await expect(page.getByTestId("memory-loc-content")).toContainText(evidence);
  await expect(page.getByTestId("memory-open-conv")).toBeVisible();
});

test("㉓ 时间机（v3 纯 2D）：拉窄年份窗 → 统计更新 → 平面实际节点数=按接口数据推算 → 重置复原 → 播放序列逐年无重复", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto("/graph");
  const tm = page.getByTestId("time-machine");
  await expect(tm).toBeVisible({ timeout: 60_000 });
  const stats = page.getByTestId("tm-stats");
  // 把 tm-max 拉到最小年份（窗收窄到单年）→ 统计离开默认口径，画布仍在（不重建不白屏）
  const maxSlider = page.getByTestId("tm-max");
  const min = Number(await maxSlider.getAttribute("min"));
  const max = Number(await maxSlider.getAttribute("max"));
  await maxSlider.fill(String(min));
  await expect(stats).not.toContainText("全部年份");
  await expect(page.locator("canvas").first()).toBeVisible();

  // 平面模式（B3）：按接口数据**独立**推算可见论文数（入库年/未知年份恒显），断言 G6 实际
  // 渲染的节点数等于它（v3：3D 星图下线，G6 为唯一画布，断言不变）
  const g = await (await fetch(`${API}/api/graph`)).json();
  const linked = (g.nodes as any[]).filter((n) =>
    (g.edges as any[]).some((e) => e.source === n.paper_id || e.target === n.paper_id));
  const expectPapers = (lo: number | null, hi: number | null) => linked.filter((n) =>
    n.year_source === "created" || n.year == null
    || ((lo == null || n.year >= lo) && (hi == null || n.year <= hi))).length;
  const g2d = page.getByTestId("graph-2d");
  await expect(g2d).toHaveAttribute("data-visible-nodes", String(expectPapers(min, min)), { timeout: 30_000 });
  const statsBefore = await stats.textContent();
  const second = min + 1 > max ? min : min + 1;
  await maxSlider.fill(String(second));
  await expect(stats).not.toHaveText(statsBefore ?? "");
  await expect(g2d).toHaveAttribute("data-visible-nodes", String(expectPapers(min, second)), { timeout: 30_000 });
  await page.getByTestId("tm-reset").click();
  await expect(stats).toContainText("全部年份");
  await expect(g2d).toHaveAttribute("data-visible-nodes", String(linked.length), { timeout: 30_000 });

  // B7 播放闭环（复检低9）：MutationObserver 记录 tm-max-label 全序列——
  // 断言起点=最小年份、逐年 +1、无重复（每个年份只触发一次 onRange）、终值=最大年份
  await page.evaluate(() => {
    const w = window as unknown as { __tmSeq?: string[] };
    w.__tmSeq = [];
    const el = document.querySelector("[data-testid=tm-max-label]");
    if (!el) return;
    new MutationObserver(() => {
      const t = el.textContent ?? "";
      const seq = (window as unknown as { __tmSeq?: string[] }).__tmSeq ?? [];
      if (seq[seq.length - 1] !== t) seq.push(t);
    }).observe(el, { childList: true, characterData: true, subtree: true });
  });
  const play = page.getByTestId("tm-play");
  await play.click();
  // 播放需要 (max−min+1) 个 tick：种子帧落在最小年，之后每年一帧到顶；留足 2D 防抖重建余量
  await expect(play).toHaveAttribute("aria-pressed", "false",   // 播完自动停止
    { timeout: (max - min + 2) * 420 + 8_000 });
  await expect(play).not.toContainText("⏸");                    // 按钮回到 ▶
  const seq = await page.evaluate(() => (window as unknown as { __tmSeq?: string[] }).__tmSeq);
  expect(seq?.[0], "播放起点必须钉在最小年份").toBe(String(min));
  expect(seq?.[seq.length - 1], "终值=最大年份后自动停").toBe(String(max));
  const nums = (seq ?? []).map(Number);
  for (let i = 1; i < nums.length; i++) {
    expect(nums[i], `序列必须逐年 +1（${nums[i - 1]}→${nums[i]}）`).toBe(nums[i - 1] + 1);
  }
  expect(new Set(nums).size, "每个年份只触发一次 onRange（无重复）").toBe(nums.length);
});

function sseChatMock(anchors: Record<string, unknown>): (route: import("@playwright/test").Route) => Promise<void> {
  return async (route) => {
    const answer = "方法来自先前工作 [E1]，后续改进见 [E2]。";
    const frames = [
      `event: delta\ndata: ${JSON.stringify({ text: answer })}\n\n`,
      `event: final\ndata: ${JSON.stringify({
        answer, claims: [], mode: "generative", guardrails: [],
        anchors, thread_id: "t-mock-fresh", conversation_id: "c-mock-fresh",
      })}\n\n`,
      "event: done\ndata: {}\n\n",
    ].join("");
    await route.fulfill({ status: 200,
      headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" },
      body: frames });
  };
}

const FRESH_ANCHORS = {
  E1: { page: 1, section_path: "s", paper_id: "p1", paper_label: "P1", bbox: [],
        chunk_id: "c1", block_ids: [], year: 2018, in_window: false,
        version: "v1", superseded_by: "p_new", cited_by_newer: 0 },
  E2: { page: 2, section_path: "s", paper_id: "p2", paper_label: "P2", bbox: [],
        chunk_id: "c2", block_ids: [], year: 2021, in_window: true, cited_by_newer: 3 },
};
const PLAIN_ANCHORS = {
  E1: { page: 1, section_path: "s", paper_id: "p1", paper_label: "P1", bbox: [],
        chunk_id: "c1", block_ids: [] },
};
const SINGLE_YEAR_ANCHORS = {
  E1: { page: 1, section_path: "s", paper_id: "p1", paper_label: "P1", bbox: [],
        chunk_id: "c1", block_ids: [], year: 2017, in_window: null, cited_by_newer: 0 },
  E2: { page: 2, section_path: "s", paper_id: "p1", paper_label: "P1", bbox: [],
        chunk_id: "c2", block_ids: [], year: 2017, in_window: null, cited_by_newer: 2 },
};

/** B7：路由拦截只匹配 POST /api/chat 本体——其余方法/路径（history 等 GET）放行，
 *  避免会话加载等请求被 SSE mock 误拦。 */
function routeChatPost(anchors: Record<string, unknown>): (route: import("@playwright/test").Route) => Promise<void> {
  const handler = sseChatMock(anchors);
  return async (route) => {
    const req = route.request();
    if (req.method() !== "POST" || new URL(req.url()).pathname.replace(/\/+$/, "") !== "/api/chat") {
      return route.fallback();
    }
    return handler(route);
  };
}

test("㉔ 证据时效条：锚点带两个年份 → 摘要可见 + 圆点数正确；无年份 → 无摘要", async ({ page }) => {
  // 场景 A：final.anchors 带两个不同年份（E1 超窗+有新版 / E2 被更晚引用）
  await page.route("**/api/chat**", routeChatPost(FRESH_ANCHORS));
  await page.goto("/chat");
  const first = page.getByTestId("demo-q-0");
  await expect(first).toBeVisible({ timeout: 20_000 });
  await first.click();
  const band = page.getByTestId("evidence-time-band");
  await expect(band).toBeVisible({ timeout: 20_000 });
  await expect(band).toContainText("2018");
  await expect(band).toContainText("2021");
  // 引用 chip 的时效圆点：E1（超窗/有新版）+ E2（被更晚引用）→ 2 个
  await expect(page.locator(".md-body .anchor-chip[data-fresh]")).toHaveCount(2);

  // 场景 B：锚点不带年份（旧会话形态）→ 时效条与圆点都不出现
  await page.unroute("**/api/chat**");
  await page.route("**/api/chat**", routeChatPost(PLAIN_ANCHORS));
  await page.reload();
  const first2 = page.getByTestId("demo-q-0");
  await expect(first2).toBeVisible({ timeout: 20_000 });
  await first2.click();
  // 反向断言先等回答渲染完成（正文与引用 chip 都已出）再判断，避免 final 尚未到达时的假通过
  await expect(page.locator(".answer-card .md-body").first()).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".answer-card").first()).toContainText("后续改进见", { timeout: 20_000 });
  await expect(page.locator(".md-body .anchor-chip").first()).toBeVisible();
  await expect(page.getByTestId("evidence-time-band")).toHaveCount(0);
  await expect(page.locator(".md-body .anchor-chip[data-fresh]")).toHaveCount(0);

  // 场景 C（评审 D1）：锚点全为同一年份、无时间窗 → 摘要行仍显示（单篇问答不静默）；
  // E2 被更晚引用（cited_by_newer=2）→ 同篇论文按 id 去重后计 1 篇
  await page.unroute("**/api/chat**");
  await page.route("**/api/chat**", routeChatPost(SINGLE_YEAR_ANCHORS));
  await page.reload();
  const first3 = page.getByTestId("demo-q-0");
  await expect(first3).toBeVisible({ timeout: 20_000 });
  await first3.click();
  const band3 = page.getByTestId("evidence-time-band");
  await expect(band3).toBeVisible({ timeout: 20_000 });
  await expect(band3).toContainText("证据均来自 2017 年的论文（2 条）");
  await expect(band3).toContainText("其中 1 篇被库内更晚的论文引用");
  await expect(page.locator(".md-body .anchor-chip[data-fresh]")).toHaveCount(1);
});

test("㉕ 简报时效行文案：有年份 / 混合 / 全未知 / 旧载荷 四种形态如实陈述", async ({ page }) => {
  // 拦截挂载取数通道（POST /api/memory/brief），用四种载荷形态驱动同一渲染函数——
  // 复检高3 的回归（n_papers 只数有年份论文后，全未知假设显示「0 篇」）自此有自动化证据
  const hyp = (id: string, content: string) => ({ id, content, subject: "", status: "active",
    ts_iso: "2026-11-01T00:00:00+08:00", conversation_id: "c", turn: 1, thread_id: `c:${id}` });
  const brief = { generated_at: "2026-11-30T00:00:00+08:00", engine: "rule", past_hypotheses: [],
    drift_hint: "", items: [
      { hypothesis: hyp("h1", "有年份假设"), verdict: "neutral", verdict_source: "rule", reasoning: "", confidence: 0.3, evidence: [],
        evidence_freshness: { n_papers: 2, n_papers_undated: 0, years: [2019, 2021],
          newer_cited: [{ title: "Longformer: The Long-Document Transformer", cited_by_newer: 2 }], superseded: [] } },
      { hypothesis: hyp("h2", "混合假设"), verdict: "neutral", verdict_source: "rule", reasoning: "", confidence: 0.3, evidence: [],
        evidence_freshness: { n_papers: 1, n_papers_undated: 2, years: [2020, 2020],
          newer_cited: [], superseded: [{ title: "Old Paper" }] } },
      { hypothesis: hyp("h3", "全未知假设"), verdict: "unverified", verdict_source: "", reasoning: "", confidence: 0, evidence: [],
        evidence_freshness: { n_papers: 0, n_papers_undated: 3, years: null, newer_cited: [], superseded: [] } },
      // 旧载荷：无 n_papers_undated 键（300s 内的内存简报缓存 / 新旧前后端错位）
      { hypothesis: hyp("h4", "旧载荷假设"), verdict: "unverified", verdict_source: "", reasoning: "", confidence: 0, evidence: [],
        evidence_freshness: { n_papers: 2, years: null, newer_cited: [], superseded: [] } },
    ] };
  await page.route("**/api/memory/brief", (route) => route.fulfill({ status: 200,
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(brief) }));
  await page.goto("/chat");
  const card = page.getByTestId("memory-brief-card");
  await expect(card).toBeVisible({ timeout: 45_000 });   // 简报卡含 LLM 生成，时延抖动给足窗口
  const rows = card.getByTestId("memory-brief-freshness");
  await expect(rows).toHaveCount(4);
  await expect(rows.nth(0)).toContainText("发表于 2019–2021 年（2 篇）");
  await expect(rows.nth(0)).toContainText("库内有更晚论文引用了它们：Longformer");
  await expect(rows.nth(1)).toContainText("2020–2020 年（1 篇，另有 2 篇年份未知）");
  await expect(rows.nth(1)).toContainText("有新版本：Old Paper");
  await expect(rows.nth(2)).toHaveText(/依据 3 篇年份未知的论文/);
  await expect(rows.nth(3)).toHaveText(/依据 2 篇年份未知的论文/);   // 旧载荷不得显示「0 篇」
  await expect(card).not.toContainText("0 篇");
});

/** ================= v3 对话优先首页（阶段1 新增 ㉖-㉙） ================= */

test("㉖ 首页发问成线程（v3）：demo 卡点击 → hero 收起 → 回答渲染 + composer 贴底回归", async ({ page }) => {
  await page.route("**/api/chat**", routeChatPost(FRESH_ANCHORS));
  await page.goto("/");
  const first = page.getByTestId("demo-q-0");
  await expect(first).toBeVisible({ timeout: 20_000 });
  await first.click();
  // hero 收起，线程出现：用户气泡 + 机器回答卡（mock SSE 正文）
  await expect(page.getByTestId("chat-empty")).toHaveCount(0);
  await expect(page.locator(".msg.user").first()).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".answer-card .md-body").first())
    .toContainText("方法来自先前工作", { timeout: 20_000 });
  // 底部 composer 回归 dock-wrap（与空态 hero 内是同一 dockEl 的条件渲染两分支）
  await expect(page.locator(".dock-wrap .dock textarea")).toBeVisible();
});

test("㉗ /chat 深链重定向（v3）：携带查询参数落回首页对话", async ({ page }) => {
  await page.goto("/chat?paper=abc123");
  await page.waitForURL(
    (u) => u.pathname === "/" && u.searchParams.get("paper") === "abc123",
    { timeout: 30_000 });
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 20_000 });
});

test("㉘ 侧栏折叠（v3）：[ 键折叠/展开，折叠态类名切换", async ({ page }) => {
  await page.goto("/library");
  // 等客户端水合完成再按键：goto 在 SSR HTML 上即返回，下一条断言对着服务端标记也能过，
  // 紧接着的按键可能早于 React 挂上 keydown 监听——全量跑时系统负载一高就偶发失败
  await page.waitForLoadState("networkidle");
  const app = page.locator(".app");
  await expect(app).not.toHaveClass(/nav-collapsed/);
  await page.keyboard.press("[");
  await expect(app).toHaveClass(/nav-collapsed/);
  await page.keyboard.press("[");
  await expect(app).not.toHaveClass(/nav-collapsed/);
});

test("㉙ 新建对话（v3）：线程清空回 hero，composer 回到 hero 内", async ({ page }) => {
  await page.route("**/api/chat**", routeChatPost(FRESH_ANCHORS));
  await page.goto("/");
  const first = page.getByTestId("demo-q-0");
  await expect(first).toBeVisible({ timeout: 20_000 });
  await first.click();
  await expect(page.locator(".answer-card .md-body").first()).toBeVisible({ timeout: 20_000 });
  // 侧栏「新建对话」主按钮 → 线程清空回 hero（conv-new 事件 → ChatScreen.newConversation）
  await page.getByTestId("new-chat").click();
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".dock textarea")).toBeVisible();
});

/** ================= 审查第二轮（㉚-㉛）：键盘可达 + 加载期不吞提问 ================= */

test("㉚ 引用角标键盘可达：Enter / 空格打开原文浮层；查无此号的角标不进 Tab 序", async ({ page }) => {
  await page.route("**/api/chat**", routeChatPost(FRESH_ANCHORS));
  await page.goto("/chat");
  await page.getByTestId("demo-q-0").click();
  const chips = page.locator('.md-body .anchor-chip[role="button"]');
  await expect(chips).toHaveCount(2, { timeout: 20_000 });   // E1 / E2 都有锚点 → 都是按钮
  await expect(chips.first()).toHaveAccessibleName(/引用 E1/);

  await chips.first().focus();
  await expect(chips.first()).toBeFocused();
  await page.keyboard.press("Enter");
  const dialog = page.locator('.ev-modal[role="dialog"]');
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);

  await chips.nth(1).focus();
  await page.keyboard.press(" ");                 // 空格等同点击（且不滚动页面）
  await expect(dialog).toBeVisible();

  // 定稿里查无此号的角标：如实标成不可用，不进 Tab 序
  await page.unroute("**/api/chat**");
  await page.route("**/api/chat**", routeChatPost(PLAIN_ANCHORS));   // 只有 E1，正文里的 [E2] 无锚点
  await page.reload();
  await page.getByTestId("demo-q-0").click();
  await expect(page.locator('.md-body .anchor-chip[aria-disabled="true"]')).toHaveCount(1, { timeout: 20_000 });
  await expect(page.locator('.md-body .anchor-chip[role="button"]')).toHaveCount(1);
  const disabled = page.locator('.md-body .anchor-chip[aria-disabled="true"]');
  expect(await disabled.getAttribute("tabindex")).toBeNull();             // 未设 tabIndex 即不进 Tab 序
});

test("㉛ 会话历史加载期不吞提问：加载中不铺 hero，加载结束后点建议问法照常发出", async ({ page }) => {
  await page.route("**/api/chat**", routeChatPost(PLAIN_ANCHORS));
  await page.goto("/chat");
  await page.getByTestId("demo-q-0").click();
  await expect(page.locator(".answer-card .md-body").first()).toBeVisible({ timeout: 20_000 });
  // 首次提问后会话 id 已落 localStorage：刷新后页面要先把这个会话的历史加载回来。
  // 把历史接口卡住，拉长「加载中」窗口——旧实现在这个窗口里按空态铺出 hero，建议卡可点却发不出去
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/conversations/*/turns*", async (route) => {
    await gate;
    await route.fulfill({ status: 404, headers: { "Content-Type": "application/json" }, body: "{}" });
  });
  try {
    await page.reload();
    await expect(page.getByRole("status").filter({ hasText: "正在载入会话" })).toBeVisible({ timeout: 20_000 });
    await expect(page.getByTestId("demo-q-0")).toHaveCount(0);           // 加载期不出现可点却发不出的建议卡
    await expect(page.getByTestId("chat-empty")).toHaveCount(0);
  } finally {
    release();
  }
  // 历史加载完（会话在后端不存在 → 回到空态）：此刻的点击必须照常变成回答
  await page.getByTestId("demo-q-0").click();
  await expect(page.locator(".answer-card .md-body").first()).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".answer-card").first()).toContainText("后续改进见", { timeout: 20_000 });
});
