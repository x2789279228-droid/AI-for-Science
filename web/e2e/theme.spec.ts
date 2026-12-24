/**
 * 主题切换 E2E（月之亮面 / 月之暗面，v5 月面设计系统）：
 * ㊱ 点月相钮 → <html data-theme="dark">、body 底色换成夜色；再点回亮面
 * ㊲ 选择被记住：刷新后仍是暗面
 * ㊳ 没有存储偏好时跟随系统 colorScheme
 * ㊴ 系统要求「减少动态效果」时仍能切换，且不调用圆形揭示
 * ㊵ 常规设置下切换走 View Transition（圆形揭示），结束后页面恢复可点
 * ㊶ 暗面下画布页无页面错误；图谱切回亮面后重建，可见节点数不变
 * 每条用例的浏览器上下文独立，localStorage 互不影响。
 */
import { expect, test, type Page } from "@playwright/test";
import { API } from "./preflight";

const LIGHT = "rgb(255, 255, 255)";   // --surface 亮面
const DARK = "rgb(18, 18, 18)";       // --surface 暗面 #121212

const html = (page: Page) => page.locator("html");
const body = (page: Page) => page.locator("body");
const toggle = (page: Page) => page.getByTestId("theme-toggle");

/** 等圆形揭示结束：页面上的 ::view-transition-* 动画全部走完（其间页面不响应指针）。 */
const revealDone = (page: Page) => page.waitForFunction(
  () => !document.getAnimations().some((a) =>
    (a.effect as { pseudoElement?: string } | null)?.pseudoElement?.startsWith("::view-transition")),
  undefined, { timeout: 10_000 });

/** 统计页面调用 startViewTransition 的次数（在任何页面脚本之前装上）。 */
const countViewTransitions = (page: Page) => page.addInitScript(() => {
  const w = window as unknown as { __vt: number };
  w.__vt = 0;
  const proto = Document.prototype as unknown as {
    startViewTransition?: (this: Document, cb: () => void) => unknown;
  };
  if (!proto.startViewTransition) return;
  const orig = proto.startViewTransition;
  proto.startViewTransition = function (this: Document, cb) {
    w.__vt += 1;
    return orig.call(this, cb);
  };
});

test("㊱ 月相钮切换亮暗两面", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 30_000 });
  await expect(html(page)).toHaveAttribute("data-theme", "light");
  await expect(body(page)).toHaveCSS("background-color", LIGHT);

  await toggle(page).click();
  await expect(html(page)).toHaveAttribute("data-theme", "dark");
  await expect(body(page)).toHaveCSS("background-color", DARK);
  await revealDone(page);
  // 月相图标换成残月：暗影圆滑到月面上（亮面时移出画面 15px, -15px）
  await expect(page.locator(".theme-btn .moon-sh")).toHaveCSS("transform", "matrix(1, 0, 0, 1, 3, -3)");

  await toggle(page).click();
  await expect(html(page)).toHaveAttribute("data-theme", "light");
  await expect(body(page)).toHaveCSS("background-color", LIGHT);
  await revealDone(page);
});

test("㊲ 选择被记住：刷新后仍是暗面", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 30_000 });
  await toggle(page).click();
  await expect(html(page)).toHaveAttribute("data-theme", "dark");
  await revealDone(page);
  expect(await page.evaluate(() => localStorage.getItem("meridian:theme"))).toBe("dark");

  await page.reload();
  await expect(html(page)).toHaveAttribute("data-theme", "dark");
  await expect(body(page)).toHaveCSS("background-color", DARK);
});

test("㊳ 没有存储偏好时跟随系统", async ({ browser }) => {
  for (const [scheme, theme] of [["dark", "dark"], ["light", "light"]] as const) {
    const ctx = await browser.newContext({ colorScheme: scheme });
    const page = await ctx.newPage();
    await page.goto("/");
    await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 30_000 });
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    expect(await page.evaluate(() => localStorage.getItem("meridian:theme"))).toBeNull();
    await ctx.close();
  }
});

test("㊴ 减少动态效果时直接切换，不走圆形揭示", async ({ browser }) => {
  const ctx = await browser.newContext({ reducedMotion: "reduce" });
  const page = await ctx.newPage();
  await countViewTransitions(page);
  await page.goto("/");
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 30_000 });
  await toggle(page).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(body(page)).toHaveCSS("background-color", DARK);
  expect(await page.evaluate(() => (window as unknown as { __vt: number }).__vt)).toBe(0);
  await ctx.close();
});

test("㊵ 常规设置下切换走圆形揭示，结束后页面恢复可点", async ({ page }) => {
  await countViewTransitions(page);
  await page.goto("/");
  await expect(page.getByTestId("chat-empty")).toBeVisible({ timeout: 30_000 });
  await toggle(page).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await revealDone(page);
  expect(await page.evaluate(() => (window as unknown as { __vt: number }).__vt)).toBe(1);
  // 揭示期间页面不响应指针；结束后月相钮可以再次点下
  await toggle(page).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await revealDone(page);
});

test("㊶ 暗面下画布页无页面错误；图谱换面后重建、节点数不变", async ({ page }) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    // 只看脚本错误；资源加载失败由各自的用例负责
    if (m.type() === "error" && !m.text().includes("Failed to load resource")) errors.push(m.text());
  });
  await page.addInitScript(() => { try { localStorage.setItem("meridian:theme", "dark"); } catch { /* 忽略 */ } });

  // 先把图谱缓存预热好再开页面：/api/graph 缓存只有 300s，本用例排在整套末尾，那时多半已
  // 过期，重建要走 LLM 引用分类——慢的时候页面等满 90s 也拿不到画布（停在「加载图谱中…」）
  // 走 preflight 的 API 基址：E2E_API_BASE 换端口复跑时，预热必须打在被测的那套接口上
  await fetch(`${API}/api/graph`, { signal: AbortSignal.timeout(150_000) })
    .catch(() => { /* 预热失败不在这里判：页面断言会如实暴露 */ });
  await page.goto("/graph");
  const graph = page.getByTestId("graph-2d");
  await expect(graph).toHaveAttribute("data-visible-nodes", /^\d+$/, { timeout: 90_000 });
  await expect(graph.locator("canvas").first()).toBeVisible({ timeout: 90_000 });
  const nodes = await graph.getAttribute("data-visible-nodes");
  await toggle(page).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await revealDone(page);
  await expect(graph.locator("canvas").first()).toBeVisible({ timeout: 60_000 });
  await expect(graph).toHaveAttribute("data-visible-nodes", nodes ?? "");

  // 记忆 / 写作 Copilot：按预置偏好以暗面加载（画布按暗面色板建图），再切回亮面触发重建
  for (const path of ["/memory", "/copilot"]) {
    await page.goto(path);
    await expect(html(page)).toHaveAttribute("data-theme", "dark", { timeout: 60_000 });
    await expect(toggle(page)).toBeVisible({ timeout: 60_000 });
    await toggle(page).click();
    await expect(html(page)).toHaveAttribute("data-theme", "light");
    await revealDone(page);
    await page.waitForTimeout(800);
  }
  expect(errors).toEqual([]);
});
