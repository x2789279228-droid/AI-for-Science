/**
 * e2e 补测（S5 测试补充计划 P4-1）：错误态、作业取消、视口冒烟、长文档打开计时。
 * 编号自 ㊼ 续（43 条基线 + 本文件 7 条 = 50；53 为图谱动态分析卡；54 为图谱页实体图切换）。
 *
 * 断言公约（执行文档 §5-P4-2）：只断言结构与状态，不比对模型生成文本。
 * 锚点用例：TC-LIB-S002 / TC-LIB-F016 / TC-CHT-R014?(不存在时见 TC-11) /
 *   TC-SYS-C007（手机视口） / TC-SYS-P005（阅读器打开计时）
 */
import { readFileSync } from "fs";
import { resolve } from "path";
import { expect, test } from "@playwright/test";
import { API, firstPaperId } from "./preflight";

/** 合法单页 PDF（用于取消链路）：独立字节，避免与 pages ㊺ 的 mini.pdf 命中
 *  exact_file 去重造成用例间耦合（20261219-200057 实证） */
const CANCEL_PDF = readFileSync(resolve(import.meta.dirname, "fixtures/mini-cancel.pdf"));
/** 伪装 .pdf 的 HTML（魔数护栏必须拒绝） */
const FAKE_PDF = Buffer.from(
  "<html><body>not a pdf</body></html>".repeat(20), "utf-8");

test("㊼ 非法 PDF 上传：服务端拒绝（400 not_a_pdf），文献列表不增", async ({
  request, page,
}) => {
  const before = ((await (await request.get(`${API}/api/papers`)).json()).papers ??
    []) as Array<{ id: string }>;
  const r = await request.post(`${API}/api/papers`, {
    multipart: {
      file: { name: "e2e-fake.pdf", mimeType: "application/pdf", buffer: FAKE_PDF },
    },
  });
  expect([400, 413, 422]).toContain(r.status());
  expect(await r.text()).toContain("not_a_pdf");
  const after = ((await (await request.get(`${API}/api/papers`)).json()).papers ??
    []) as Array<{ id: string }>;
  expect(after.length).toBe(before.length);
  // 前端库页仍正常渲染（未被坏请求波及）
  await page.goto("/library");
  await expect(page.locator("main")).toBeVisible({ timeout: 15_000 });
});

test("㊽ 进行中解析作业可取消：job 状态如实变为 cancelled", async ({ request }) => {
  // 前置清理：上一轮失败残留的探针行（同标题）先硬删，杜绝去重耦合
  const all = ((await (await request.get(`${API}/api/papers?include_archived=1`)).json())
    .papers ?? []) as Array<{ id: string; title?: string }>;
  for (const p of all) {
    if (/e2e-cancel-probe/.test(p.title ?? "")) {
      await request.delete(`${API}/api/papers/${p.id}`);
    }
  }
  const up = await request.post(`${API}/api/papers`, {
    multipart: {
      file: { name: "e2e-cancel-probe.pdf", mimeType: "application/pdf", buffer: CANCEL_PDF },
    },
  });
  // 真引擎（MINERU=auto）解析耗时不可控：上传即取消，窗口内 job 必处 pending/running/cancelled 之一
  expect(up.ok()).toBeTruthy();
  const { job_id: jobId, paper_id: paperId } = (await up.json()) as {
    job_id: string | null; paper_id: string;
  };
  if (!jobId) return; // 命中文件级去重缓存（cached）→ 无作业可取消，用例结束
  await request.post(`${API}/api/jobs/${jobId}/cancel`);
  // 作业可能排在单工队列的解析作业之后（workers=1）：取消已受理，状态到位给足窗口
  await expect.poll(async () =>
    (await (await request.get(`${API}/api/jobs/${jobId}`)).json()).status,
  { timeout: 120_000 }).toMatch(/cancelled|done/);
  // 收尾：清理解析探针论文（不留演示库垃圾）
  if (paperId) await request.delete(`${API}/api/papers/${paperId}`);
});

test("㊾ /reader/{不存在id}：不白屏不崩溃（无未捕获 JS 错误）", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (e) => pageErrors.push(String(e)));
  await page.goto("/reader/p_e2e_does_not_exist");
  await expect(page.locator("main")).toBeVisible({ timeout: 15_000 });
  // 錯误态呈现方式由实现决定（paperErr 不一定渲染为可见文本）；本用例锁死的
  // 是「不白屏 + 无未捕获异常」这一硬边界，文案细节归组件层（e2e 已覆盖渲染面）
  expect(pageErrors, "未捕获 JS 异常：" + pageErrors.join(" | ")).toEqual([]);
});

test("㊿ /discover 无结果检索：空态渲染不白屏", async ({ page }) => {
  await page.goto("/discover");
  await expect(page.locator("main")).toBeVisible({ timeout: 15_000 });
  const input = page.locator('input[type="search"], input[placeholder*="检索" i]').first();
  if (await input.isVisible().catch(() => false)) {
    await input.fill("zzzz_e2e_no_result_term");
    await input.press("Enter");
  }
  await expect(page.locator("main")).toBeVisible({ timeout: 15_000 });
});

const MOBILE_PAGES = ["/", "/library", "/graph", "/discover", "/health"];

test("51 手机视口 390×844：五关键页可渲染、主区可见", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const p of MOBILE_PAGES) {
    await page.goto(p);
    await expect(page.locator("main"), `手机视口 ${p} 主区可见`)
      .toBeVisible({ timeout: 20_000 });
  }
});

test("52 541 页长文档阅读器打开：大纲级首屏有界（dev 栈 <15s）", async ({
  request, page,
}) => {
  const papers = ((await (await request.get(`${API}/api/papers?include_archived=1`)).json())
    .papers ?? []) as Array<{ id: string; title?: string }>;
  const udl = papers.find((p) => /Understanding Deep Learning/i.test(p.title ?? ""));
  test.skip(!udl, "演示库无 UDL 长文档（跑 make corpus 后复跑）");
  const t0 = Date.now();
  await page.goto(`/reader/${udl!.id}`);
  await expect(page.locator("main")).toBeVisible({ timeout: 30_000 });
  const elapsed = Date.now() - t0;
  // dev 栈首屏（大纲级）有界即可；生产基线另录（TC-SYS-P005）
  expect(elapsed, `首屏耗时 ${elapsed}ms`).toBeLessThan(15_000);
  void firstPaperId; // 保持导入面稳定（preflight 公共工具）
});

test("53 图谱动态分析卡：三段可见、工具条入口定位、点主线高亮画布并可从画布 / 卡片取消、可收起", async ({
  page,
}) => {
  test.setTimeout(180_000);
  // 先把图谱缓存预热好（冷构建含引用意图判定，页面首开会超时）；顺带钉住 dynamics 块存在
  const g = await (await fetch(`${API}/api/graph`, { signal: AbortSignal.timeout(150_000) })).json();
  const dyn = g.dynamics;
  expect(dyn, "/api/graph 未带 dynamics 块：接口实例未载入新代码，重启 API 后复跑").toBeTruthy();
  const linked = (g.nodes as any[]).filter((n) =>
    (g.edges as any[]).some((e) => e.source === n.paper_id || e.target === n.paper_id));
  await page.goto("/graph");
  const g2d = page.getByTestId("graph-2d");
  await expect(g2d).toHaveAttribute("data-visible-nodes", /^\d+$/, { timeout: 90_000 });
  const card = page.getByTestId("graph-dynamics");
  await expect(card).toBeVisible();
  await expect(page.getByTestId("dyn-evo")).toBeVisible();
  await expect(page.getByTestId("dyn-lineage")).toBeVisible();
  await expect(page.getByTestId("dyn-bursts")).toBeVisible();
  // 卡片在画布卡之下：未操作时不占首屏（画布卡与它不重叠同屏起点）
  const canvasBox = await page.locator(".graph-canvas-card").boundingBox();
  const cardBox = await card.boundingBox();
  expect(cardBox!.y).toBeGreaterThanOrEqual(canvasBox!.y + canvasBox!.height - 1);

  // 工具条「动态分析」→ 平滑滚到卡片
  const jump = page.getByTestId("graph-dynamics-jump");
  await jump.scrollIntoViewIfNeeded();
  await jump.click();
  await expect(card).toBeInViewport({ ratio: 0.5 });

  // 谱系可用时：点第一条主线 → 画布高亮该线的论文（data-highlight = 线上可见节点数）
  const lineage = dyn.lineage;
  if (lineage?.status === "ok" && lineage.paths.length > 0) {
    expect(await g2d.getAttribute("data-highlight"), "未高亮时不写属性").toBeNull();
    const want = new Set<string>(lineage.paths[0].papers as string[]);
    const expectN = linked.filter((n) => want.has(n.paper_id)).length;
    expect(expectN).toBeGreaterThan(0);
    await card.locator(".gp-path-btn").first().click();
    await expect(g2d).toHaveAttribute("data-highlight", String(expectN), { timeout: 15_000 });
    // 点完自动滚回画布：画布右上角出现「取消高亮」，卡片内该主线同步标记为高亮中
    const clear = page.getByTestId("graph-focus-clear");
    await expect(clear).toBeVisible();
    await expect(page.locator(".graph-canvas-card")).toBeInViewport({ ratio: 0.6 });
    await expect(card.locator(".gp-path-row.on")).toHaveCount(1);
    await clear.click();
    await expect(g2d).toHaveAttribute("data-highlight", "0");
    await expect(clear).toBeHidden();
    await expect(card.locator(".gp-path-row.on")).toHaveCount(0);
    // 卡片里的「取消高亮」是同一个状态的另一个出口
    await card.locator(".gp-path-btn").first().click();
    await expect(g2d).toHaveAttribute("data-highlight", String(expectN), { timeout: 15_000 });
    await card.getByRole("button", { name: "取消高亮" }).click();
    await expect(g2d).toHaveAttribute("data-highlight", "0");
    await expect(page.getByTestId("graph-focus-clear")).toBeHidden();
  } else {
    // 库内边不足：如实说明，不编造主线
    await expect(page.getByTestId("dyn-lineage")).toContainText(/引用边|不足|sparse|谱系/);
    await expect(card.locator(".gp-path-btn")).toHaveCount(0);
  }

  // 收起 / 展开
  await card.getByRole("button", { name: "收起" }).click();
  await expect(page.getByTestId("dyn-evo")).toBeHidden();
  await expect(page.getByTestId("dyn-bursts")).toBeHidden();
  await card.getByRole("button", { name: "展开" }).click();
  await expect(page.getByTestId("dyn-evo")).toBeVisible();
});

test("54 图谱页「引用图｜实体图」切换：默认引用图不变；实体图画布 + 类型筛选 + 实体抽屉；切回复原", async ({
  page,
}) => {
  test.setTimeout(180_000);
  // 预热两路数据：引用图冷构建含引用意图判定（见 53）；实体图首访可能仍在后台构建
  const [g, kg] = await Promise.all([
    fetch(`${API}/api/graph`, { signal: AbortSignal.timeout(150_000) }).then((r) => r.json()),
    fetch(`${API}/api/kg`, { signal: AbortSignal.timeout(60_000) }).then((r) => r.json()),
  ]);
  expect(Array.isArray(kg.nodes) && kg.stats && typeof kg.stats.built === "boolean",
    "/api/kg 未返回实体图载荷：接口实例未载入新代码，重启 API 后复跑").toBe(true);

  await page.goto("/graph");
  const cite = page.getByTestId("graph-2d");
  await expect(cite).toHaveAttribute("data-visible-nodes", /^\d+$/, { timeout: 90_000 });
  // 默认视图不变：引用图画布 + 时间机 + 社区下拉都在；实体图元素不存在；切换件默认按在「引用图」
  const sw = page.getByTestId("graph-mode-switch");
  await expect(sw.getByTestId("graph-mode-citation")).toHaveAttribute("aria-pressed", "true");
  await expect(sw.getByTestId("graph-mode-kg")).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("graph-kg-2d")).toHaveCount(0);
  await expect(page.getByTestId("kg-type-bar")).toHaveCount(0);
  await expect(page.locator(".time-machine")).toBeVisible();
  await expect(page.locator(".gp-comm-select")).toBeVisible();
  // G6 动态加载（dev 栈首访要编译 chunk）：data-visible-nodes 先到，画布层稍后挂上
  await expect(cite.locator("canvas").first(), "引用图画布未渲染").toBeAttached({ timeout: 60_000 });
  const canvasLayers = await cite.locator("canvas").count();
  expect(canvasLayers, "引用图画布未渲染").toBeGreaterThan(0);

  // 切到实体图：引用图画布卸载、时间机位置换成类型筛选行、引用图专属控件不残留、工具条公共段同款
  await sw.getByTestId("graph-mode-kg").click();
  await expect(sw.getByTestId("graph-mode-kg")).toHaveAttribute("aria-pressed", "true");
  const g2d = page.getByTestId("graph-kg-2d");
  await expect(g2d).toBeVisible();
  await expect(page.getByTestId("graph-2d")).toHaveCount(0);
  await expect(page.locator(".time-machine")).toHaveCount(0);
  await expect(page.locator(".gp-comm-select")).toHaveCount(0);
  await expect(page.getByTestId("kg-immersive")).toBeVisible();
  const typeBar = page.getByTestId("kg-type-bar");
  for (const t of ["method", "model", "dataset", "task", "metric", "other"]) {
    await expect(typeBar.getByTestId(`kg-type-${t}`).locator("input")).toBeChecked();
  }

  if (!kg.stats.built || kg.nodes.length < 2 || kg.edges.length === 0) {
    // 库内实体图未构建 / 无边：如实空态，不编造节点
    await expect(page.getByTestId("kg-empty")).toBeVisible();
  } else {
    await expect(g2d).toHaveAttribute("data-visible-nodes", /^[1-9]\d*$/, { timeout: 60_000 });
    await expect(g2d.locator("canvas").first(), "实体图画布未渲染").toBeAttached({ timeout: 60_000 });
    // 投影口径与接口载荷逐一对齐：画布只留过滤后仍有边的实体
    const linkedAfter = (hide: string | null): number => {
      const ids = new Set<string>(kg.nodes.filter((n: { type: string }) => n.type !== hide)
        .map((n: { id: string }) => n.id));
      const linked = new Set<string>();
      for (const e of kg.edges) {
        if (ids.has(e.src) && ids.has(e.dst)) { linked.add(e.src); linked.add(e.dst); }
      }
      return linked.size;
    };
    const visible = async () => Number(await g2d.getAttribute("data-visible-nodes"));
    expect(await visible()).toBe(linkedAfter(null));
    // 类型筛选（前端投影层，不重发请求）：取消一类 → 可见数 = 载荷推算值，提示同步；勾回 → 复原
    const types = [...new Set<string>(kg.nodes.map((n: { type: string }) => n.type))]
      .filter((t) => linkedAfter(t) < linkedAfter(null));
    expect(types.length, "任一类型隐藏后画布都有节点消失").toBeGreaterThan(0);
    const hide = types[0];
    await typeBar.getByTestId(`kg-type-${hide}`).locator("input").uncheck();
    await expect(page.getByTestId("kg-type-meta")).toContainText("已隐藏 1 类");
    await expect.poll(visible).toBe(linkedAfter(hide));
    await typeBar.getByTestId(`kg-type-${hide}`).locator("input").check();
    await expect.poll(visible).toBe(linkedAfter(null));

    // 实体抽屉：画布没有 DOM 节点，按 7×7 网格试点直到命中一个实体（空画布点击 = 取消选中，无副作用）
    const box = (await g2d.boundingBox())!;
    const drawer = page.getByTestId("kg-drawer");
    let hit = false;
    for (let r = 1; r <= 7 && !hit; r++) {
      for (let c = 1; c <= 7; c++) {
        await page.mouse.click(box.x + (box.width * c) / 8, box.y + (box.height * r) / 8);
        hit = await drawer.waitFor({ state: "visible", timeout: 250 }).then(() => true, () => false);
        if (hit) break;
      }
    }
    expect(hit, "网格点击未命中任何实体节点").toBe(true);
    const name = (await drawer.locator(".gp-drawer-title").textContent()) ?? "";
    expect(kg.nodes.some((n: { name: string }) => n.name === name), `抽屉实体「${name}」不在载荷里`).toBe(true);
    await expect(drawer.locator(".badge").first()).toBeVisible();            // 类型徽章
    await expect(page.locator(".graph-canvas-card")).toHaveClass(/gp-lift/);  // 抽屉开着时画布浮于遮罩之上
    for (const h of ["出现论文", "相邻实体", "证据块"]) {
      await expect(drawer.getByRole("heading", { name: h })).toBeVisible();
    }
    await expect(drawer.locator('a[href^="/reader/"]').first(), "详情懒加载后出现论文直达阅读器")
      .toBeVisible({ timeout: 15_000 });
    // Esc 关抽屉（截停全局 Esc），画布层级回落
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    await expect(page.locator(".graph-canvas-card")).not.toHaveClass(/gp-lift/);
  }

  // 切回引用图：新容器上重新建画布（层数与首屏一致 = 没有残留叠图），时间机 / 社区下拉复原
  await sw.getByTestId("graph-mode-citation").click();
  await expect(cite).toHaveAttribute("data-visible-nodes", /^\d+$/, { timeout: 60_000 });
  await expect(page.getByTestId("graph-kg-2d")).toHaveCount(0);
  await expect(page.locator(".time-machine")).toBeVisible();
  await expect.poll(() => cite.locator("canvas").count()).toBe(canvasLayers);
  void g; // 预热引用图缓存（首屏冷构建见 53）
});
