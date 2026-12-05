/**
 * v5 月面设计系统（方向 C）· 交付截图（一次性工具）。
 * 用法：先起 api(8100) + web dev(3005)，再
 *   node scripts/v5-shots.mjs [--themes=light,dark] [--only=home,chat,pages,phone,reveal]
 * 产物：
 *   docs/acceptance/redesign-v5/{light,dark}/*.png      1440×900，亮 / 暗两面同名
 *   docs/acceptance/redesign-v5/phone-390/*.png         390×844（首页 / 对话）
 *   docs/acceptance/redesign-v5/transition/*.png        月相切换的圆形揭示中间帧
 * 对话态用 route 拦截 POST /api/chat 注入富回答（scripts/chat-mock.mjs），不产生会话数据；
 * 其余页面走真实后端（只读）。主题经 localStorage 的 meridian:theme 预置（与首屏初始化脚本同一入口）。
 */
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { chatMock } from "./chat-mock.mjs";

const BASE = "http://localhost:3005";
const ROOT = resolve(import.meta.dirname, "../../docs/acceptance/redesign-v5");
const arg = (k, d) => (process.argv.find((a) => a.startsWith(`--${k}=`)) ?? `=${d}`).split("=")[1].split(",");
const THEMES = arg("themes", "light,dark");
const ONLY = new Set(arg("only", "home,chat,overlays,pages,phone,reveal"));
const want = (k) => ONLY.has(k) || ONLY.has("all");
for (const d of ["light", "dark", "phone-390", "transition"]) mkdirSync(resolve(ROOT, d), { recursive: true });

const DOC = "/reader/p_94db928f9476";
const DIFF = "/diff/p_94db928f9476?base=p_4b97031c9294";
/** 内页清单：[文件名, 路径, 附加等待 ms] */
const PAGES = [
  ["10-library.png", "/library", 1200],
  ["11-reader-shelf.png", "/reader", 1500],
  ["12-reader-doc.png", DOC, 7000],
  ["13-graph.png", "/graph", 8000],
  ["14-discover.png", "/discover", 2000],
  ["15-copilot.png", "/copilot", 2000],
  ["16-memory.png", "/memory", 3500],
  ["17-health.png", "/health", 5000],
  ["18-audit.png", "/audit", 2000],
  ["19-judge.png", "/judge", 2000],
  ["20-diff.png", DIFF, 5000],
  ["21-not-found.png", "/no-such-page", 1200],
];

const shot = (page, dir, name) => page.screenshot({ path: resolve(ROOT, dir, name), animations: "disabled" });
const settle = async (page, ms = 800) => {
  await page.waitForLoadState("networkidle", { timeout: 30_000 }).catch(() => {});
  await page.evaluate(async () => { await document.fonts.ready; });
  await page.waitForTimeout(ms);
};
const open = async (page, path, ms = 800) => {
  await page.goto(BASE + path, { waitUntil: "domcontentloaded", timeout: 180_000 });
  await settle(page, ms);
};

const browser = await chromium.launch();

// ---------- 1440×900：每个主题一套 ----------
for (const theme of THEMES) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await ctx.addInitScript((t) => { try { localStorage.setItem("meridian:theme", t); } catch { /* 忽略 */ } }, theme);
  const page = await ctx.newPage();
  page.on("pageerror", (e) => console.error(`[pageerror ${theme}]`, e.message));
  page.on("console", (m) => { if (m.type() === "error") console.error(`[console ${theme}]`, m.text().slice(0, 200)); });

  if (want("home")) {
    await open(page, "/", 1000);
    await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 60_000 });
    await settle(page, 600);
    await shot(page, theme, "01-home.png");
    console.log("✓", theme, "01-home.png");
    // 收起轨
    await page.keyboard.press("[");
    await page.locator(".app.nav-collapsed").waitFor({ state: "visible", timeout: 5_000 });
    await settle(page, 600);
    await shot(page, theme, "07-collapsed.png");
    await page.keyboard.press("[");
    console.log("✓", theme, "07-collapsed.png");
  }

  if (want("overlays")) {
    await open(page, "/", 800);
    await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 60_000 });
    await page.getByTestId("scope-toggle").click();
    await page.waitForTimeout(500);
    await shot(page, theme, "08-scope-pop.png");
    await page.getByTestId("scope-toggle").click();
    // 删除会话确认框（菜单 → 删除；不点确认，不产生数据变更）
    await page.getByTestId("conv-item").first().hover();
    await page.getByTestId("conv-item").first().getByRole("button", { name: "更多操作" }).click();
    await page.waitForTimeout(400);
    await shot(page, theme, "09a-conv-menu.png");
    await page.getByRole("menuitem", { name: /删除/ }).click();
    await page.locator(".ui-dialog").waitFor({ state: "visible", timeout: 5_000 });
    await page.waitForTimeout(500);
    await shot(page, theme, "09b-confirm-dialog.png");
    await page.keyboard.press("Escape");
    console.log("✓", theme, "08 / 09 overlays");
  }

  if (want("chat")) {
    await page.route("**/api/chat**", chatMock);
    await open(page, "/", 800);
    await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 60_000 });
    await page.getByTestId("demo-q-0").click();
    await page.locator(".msg-actions").first().waitFor({ state: "visible", timeout: 60_000 });
    await page.waitForTimeout(3800);   // 等「问答完成」Toast 按 ttl 收起
    await page.locator(".msg.bot").first().hover();
    await page.evaluate(() => { const el = document.querySelector(".msgs"); if (el) el.scrollTop = 0; });
    await page.waitForTimeout(400);
    await shot(page, theme, "02-chat-top.png");
    await page.evaluate(() => { const el = document.querySelector(".msgs"); if (el) el.scrollTop = el.scrollHeight; });
    await page.locator(".msg.bot").last().hover();
    await page.waitForTimeout(400);
    await shot(page, theme, "03-chat-tail.png");
    await page.getByTestId("trace-toggle").click();
    await page.locator(".trace-drawer.open").waitFor({ state: "visible", timeout: 5_000 });
    await page.waitForTimeout(600);
    await shot(page, theme, "04-chat-trace.png");
    // 深度思考展开（等抽屉收起后的重新布局结束再滚到顶，否则会被贴底跟随拉回去）
    await page.getByTestId("trace-toggle").click();
    await page.waitForTimeout(800);
    await page.getByTestId("think-toggle").first().click();
    await page.waitForTimeout(500);
    await page.evaluate(() => { const el = document.querySelector(".msgs"); if (el) el.scrollTop = 0; });
    await page.locator(".msg.bot").first().hover();
    await page.waitForTimeout(500);
    await shot(page, theme, "05-chat-thinking.png");
    await page.unroute("**/api/chat**");
    console.log("✓", theme, "02–05 chat");
  }

  if (want("pages")) {
    for (const [name, path, extra] of PAGES) {
      await open(page, path, extra);
      if (path === "/graph") await page.getByTestId("graph-2d").locator("canvas").first().waitFor({ timeout: 90_000 }).catch(() => {});
      await shot(page, theme, name);
      console.log("✓", theme, name);
    }
  }
  await ctx.close();
}

// ---------- 圆形揭示：从亮面点月相钮，抓中间帧 ----------
if (want("reveal") && THEMES.includes("light")) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await ctx.addInitScript(() => { try { localStorage.setItem("meridian:theme", "light"); } catch { /* 忽略 */ } });
  const page = await ctx.newPage();
  await open(page, "/", 1000);
  await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 60_000 });
  await page.getByTestId("theme-toggle").click();
  await page.waitForTimeout(280);
  // 把进行到一半的揭示动画暂停下来再截，截完继续
  await page.evaluate(() => document.getAnimations().forEach((a) => a.pause()));
  await page.screenshot({ path: resolve(ROOT, "transition", "reveal-mid.png") });
  await page.evaluate(() => document.getAnimations().forEach((a) => a.play()));
  await page.waitForTimeout(1200);
  await page.screenshot({ path: resolve(ROOT, "transition", "reveal-done.png") });
  console.log("✓ transition/reveal-mid.png, reveal-done.png");
  await ctx.close();
}

// ---------- 390×844：首页 / 对话 ----------
if (want("phone")) {
  for (const theme of THEMES) {
    const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
    await ctx.addInitScript((t) => { try { localStorage.setItem("meridian:theme", t); } catch { /* 忽略 */ } }, theme);
    const page = await ctx.newPage();
    page.on("pageerror", (e) => console.error(`[pageerror phone ${theme}]`, e.message));
    await page.route("**/api/chat**", chatMock);
    await open(page, "/", 1200);
    await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 60_000 });
    await shot(page, "phone-390", `${theme}-home.png`);
    await page.getByTestId("demo-q-0").click();
    await page.locator(".msg-actions").first().waitFor({ state: "visible", timeout: 60_000 });
    await page.waitForTimeout(3800);
    await page.evaluate(() => { const el = document.querySelector(".msgs"); if (el) el.scrollTop = 0; });
    await page.waitForTimeout(400);
    await shot(page, "phone-390", `${theme}-chat.png`);
    console.log("✓ phone-390", theme);
    await ctx.close();
  }
}

await browser.close();
console.log("shots ->", ROOT);
