/**
 * v3 阶段1 交付截图（一次性工具）：hero / 对话中+追溯抽屉 / 文献库 / 折叠态。
 * 用法：先起 api(8100) + web dev(3005)，再
 *   node scripts/v3-shots.mjs
 * 产物：docs/acceptance/v3-shell/*.png（1440×900）
 */
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

const BASE = "http://localhost:3005";
const OUT = resolve(import.meta.dirname, "../../docs/acceptance/v3-shell");
mkdirSync(OUT, { recursive: true });

/** 与 e2e routeChatPost 同款：仅拦 POST /api/chat，其余放行 */
function chatMock() {
  return async (route) => {
    const req = route.request();
    if (req.method() !== "POST" || new URL(req.url()).pathname.replace(/\/+$/, "") !== "/api/chat") {
      return route.fallback();
    }
    const answer = "Attention 机制由先前工作 [E1] 提出，后续改进见 [E2]。本文结论：多头自注意力在不同任务上均稳定优于卷积基线 [E3]。";
    const frames = [
      `event: delta\ndata: ${JSON.stringify({ text: answer })}\n\n`,
      `event: final\ndata: ${JSON.stringify({
        answer, claims: [], mode: "generative", guardrails: [],
        anchors: {
          E1: { page: 2, section_path: "3.2", paper_id: "p1", paper_label: "Attention", bbox: [], chunk_id: "c1", block_ids: [] },
          E2: { page: 5, section_path: "4.1", paper_id: "p1", paper_label: "Attention", bbox: [], chunk_id: "c2", block_ids: [] },
        },
        thread_id: "t-shot", conversation_id: "c-shot",
      })}\n\n`,
      "event: done\ndata: {}\n\n",
    ].join("");
    await route.fulfill({ status: 200,
      headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" },
      body: frames });
  };
}

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

// ① hero（空态首页）
await page.goto(BASE + "/");
await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 30_000 });
await page.waitForTimeout(600);
await page.screenshot({ path: resolve(OUT, "01-home-hero.png") });

// ② 对话中 + 追溯抽屉
await page.route("**/api/chat**", chatMock());
await page.getByTestId("demo-q-0").click();
await page.locator(".answer-card .md-body").first().waitFor({ state: "visible", timeout: 20_000 });
await page.getByTestId("trace-toggle").click();
await page.locator(".trace-drawer.open").waitFor({ state: "visible", timeout: 5_000 }).catch(() => {});
await page.waitForTimeout(500);
await page.screenshot({ path: resolve(OUT, "02-chat-thread-trace.png") });

// ③ 文献库
await page.goto(BASE + "/library");
await page.getByText(/上传论文 PDF|上传文档 PDF/).first().waitFor({ state: "visible", timeout: 20_000 });
await page.waitForTimeout(800);
await page.screenshot({ path: resolve(OUT, "03-library.png") });

// ④ 侧栏折叠态（对话页）
await page.goto(BASE + "/");
await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 20_000 });
await page.keyboard.press("[");
await page.locator(".app.nav-collapsed").waitFor({ state: "visible", timeout: 5_000 });
await page.waitForTimeout(400);
await page.screenshot({ path: resolve(OUT, "04-home-collapsed.png") });

await browser.close();
console.log("shots ->", OUT);
