/**
 * v4 清言式设计系统 · 阶段二交付截图（一次性工具）。
 * 用法：先起 api(8100) + web dev(3005)，再
 *   node scripts/v4-pages.mjs
 * 产物：
 *   docs/acceptance/redesign-v4/after/*.png            1440×900（内页；03–11 与 baseline/ 同名）
 *   docs/acceptance/redesign-v4/after-1280x800/*.png   1280×800（内页首屏）
 *   docs/acceptance/redesign-v4/after/08b-memory-graph.png  2× 特写（记忆因果图卡片）
 * 全部走真实后端（只读页面），不产生会话数据。
 */
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

const BASE = "http://localhost:3005";
// 输出根可用 SHOTS_DIR 覆盖（相对 docs/acceptance/）；默认维持 redesign-v4 不变
const ROOT = resolve(import.meta.dirname, "../../docs/acceptance", process.env.SHOTS_DIR || "redesign-v4");
const OUT_1440 = resolve(ROOT, "after");
const OUT_1280 = resolve(ROOT, "after-1280x800");
mkdirSync(OUT_1440, { recursive: true });
mkdirSync(OUT_1280, { recursive: true });

const DOC = "/reader/p_94db928f9476";
const DIFF = "/diff/p_94db928f9476?base=p_4b97031c9294";

/** 首屏截图清单：[文件名, 路径, 附加等待 ms] */
const PAGES = [
  ["03-library.png", "/library", 1000],
  ["04-reader.png", "/reader", 1500],
  ["05-graph.png", "/graph", 7000],
  ["06-discover.png", "/discover", 2000],
  ["07-copilot.png", "/copilot", 2000],
  ["08-memory.png", "/memory", 3000],
  ["09-health.png", "/health", 5000],
  ["10-audit.png", "/audit", 2000],
  ["11-judge.png", "/judge", 2000],
  ["14-diff.png", DIFF, 5000],
  ["15-not-found.png", "/no-such-page", 1200],
];

async function settle(page, ms = 800) {
  await page.waitForLoadState("networkidle", { timeout: 20_000 }).catch(() => {});
  await page.waitForTimeout(ms);
}
const shot = (page, dir, name) => page.screenshot({ path: resolve(dir, name) });

const browser = await chromium.launch();

// ---------- 1440×900 ----------
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await ctx.newPage();
page.on("pageerror", (e) => console.error("[pageerror]", e.message));
for (const [name, path, extra] of PAGES) {
  await page.goto(BASE + path);
  await settle(page, extra);
  await shot(page, OUT_1440, name);
  console.log("✓", name);
}

// 阅读器三视图 + 右栏收起
await page.goto(BASE + DOC);
await settle(page, 6000);
await shot(page, OUT_1440, "04a-reader-bilingual.png");
for (const [testid, name] of [
  ["view-text", "04b-reader-docir.png"],
  ["view-pdf-bilingual", "04c-reader-pdf-bilingual.png"],
  ["view-pdf", "04d-reader-pdf.png"],
]) {
  await page.getByTestId(testid).click();
  await page.waitForTimeout(3500);
  await shot(page, OUT_1440, name);
  console.log("✓", name);
}
await page.getByTestId("view-bilingual").click();
await page.getByTestId("side-toggle").click();
await page.waitForTimeout(800);
await shot(page, OUT_1440, "04e-reader-noside.png");
console.log("✓ 04e-reader-noside.png");

// 检索发现：② 参考文献下钻
await page.goto(BASE + "/discover");
await settle(page, 1500);
await page.getByRole("button", { name: /② 参考文献下钻/ }).click();
await page.waitForTimeout(1500);
await shot(page, OUT_1440, "06b-discover-refs.png");
console.log("✓ 06b-discover-refs.png");

// Copilot：④ 拓扑图脚本
await page.goto(BASE + "/copilot");
await settle(page, 1500);
await page.getByRole("button", { name: /④ 拓扑图脚本/ }).click();
await page.waitForTimeout(1500);
await shot(page, OUT_1440, "07b-copilot-topo.png");
console.log("✓ 07b-copilot-topo.png");

// 记忆因果图 2× 特写
const ctx2 = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
const page2 = await ctx2.newPage();
await page2.goto(BASE + "/memory");
await page2.getByTestId("memory-graph").locator("canvas").first().waitFor({ timeout: 30_000 });
await page2.waitForTimeout(900);
await page2.getByTestId("memory-graph").locator("xpath=..").screenshot({ path: resolve(OUT_1440, "08b-memory-graph.png") });
console.log("✓ 08b-memory-graph.png");

// ---------- 1280×800 ----------
const page3 = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
page3.on("pageerror", (e) => console.error("[pageerror 1280]", e.message));
for (const [name, path, extra] of PAGES.filter(([n]) => n !== "15-not-found.png")) {
  await page3.goto(BASE + path);
  await settle(page3, extra);
  await shot(page3, OUT_1280, name);
  console.log("✓ 1280", name);
}
await page3.goto(BASE + DOC);
await settle(page3, 6000);
await shot(page3, OUT_1280, "04a-reader-bilingual.png");
console.log("✓ 1280 04a-reader-bilingual.png");

await browser.close();
console.log("shots ->", ROOT);
