/**
 * v4 清言式设计系统 · 阶段一交付截图（一次性工具）。
 * 用法：先起 api(8100) + web dev(3005)，再
 *   node scripts/v4-shots.mjs
 * 产物：
 *   docs/acceptance/redesign-v4/after/*.png            1440×900（与 baseline/ 同名，可逐张对比）
 *   docs/acceptance/redesign-v4/after-1280x800/*.png   1280×800（首页 / 对话 / 文献库）
 * 对话态用 route 拦截 POST /api/chat 注入富回答（标题/公式/代码/表格/引用/深度思考/
 * 时间线），不触达后端、不产生会话数据；其余请求放行。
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

// ---------- 富回答 mock（协议见 lib/api.ts SSEHandlers） ----------
const P = "p1";
const LABEL = "Vaswani et al., 2017";
const anchor = (page, section_path, chunk_id) =>
  ({ page, section_path, paper_id: P, paper_label: LABEL, bbox: [], chunk_id, block_ids: [] });
const anchors = {
  E1: anchor(3, "3.2", "c1"),
  E2: anchor(5, "4.1", "c2"),
  E3: anchor(8, "6.1", "c3"),
};
const hits = [
  { chunk_id: "c1", paper_id: P, page: 3, section_path: "3.2", score: 0.82, rerank: 0.91, kind: "detail",
    text: "Multi-head attention allows the model to jointly attend to information from different representation subspaces at different positions." },
  { chunk_id: "c2", paper_id: P, page: 5, section_path: "4.1", score: 0.78, rerank: 0.88, kind: "detail",
    text: "Self-attention connects all positions with a constant number of operations, shortening the maximum path length." },
  { chunk_id: "c3", paper_id: P, page: 8, section_path: "6.1", score: 0.71, rerank: 0.84, kind: "table",
    text: "Table 2: variations on base/big models; BLEU on WMT14 EN-DE." },
];
const answer = [
  "## 核心结论",
  "",
  "多头自注意力在多数任务上稳定优于卷积基线 [E1]，优势主要来自**全局感受野**与**更短的路径长度** [E2]。",
  "",
  "### 关键机制",
  "",
  "1. 缩放点积注意力：$\\mathrm{Attention}(Q,K,V)=\\mathrm{softmax}\\!\\left(\\dfrac{QK^{\\top}}{\\sqrt{d_k}}\\right)V$",
  "2. 多头并行：把 Q/K/V 投影到 $h$ 个子空间，再拼接输出",
  "3. 位置编码：正弦/余弦编码注入序列顺序信息",
  "",
  "> 原文指出：模型不依赖循环与卷积，仅靠注意力即可建模全局依赖 [E1]。",
  "",
  "```python",
  "def attention(q, k, v, mask=None):",
  "    scores = q @ k.transpose(-2, -1) / math.sqrt(q.size(-1))",
  "    if mask is not None:",
  "        scores = scores.masked_fill(mask == 0, -1e9)",
  "    return torch.softmax(scores, dim=-1) @ v",
  "```",
  "",
  "| 模型 | 参数量 | BLEU（WMT14 EN-DE） |",
  "| --- | --- | --- |",
  "| Transformer (base) | 65M | 27.3 |",
  "| Transformer (big) | 213M | 28.4 |",
  "| ConvS2S | 216M | 25.2 |",
  "",
  "实验数据见第 6.1 节 [E3]。",
].join("\n");
const thinking = [
  "先拆解问题：要对比注意力机制与卷积基线的三个维度——感受野、路径长度、并行度。",
  "检索面 1：缩放点积注意力的定义（3.2 节）；检索面 2：与卷积的结构对比（4.1 节）；检索面 3：实验数据（6.1 节）。",
  "已命中 3 块高相关证据，rerank 均 > 0.8；其中 6.1 节的 BLEU 数值需要核对是否为原文数字。",
  "证据充分，开始组织回答。",
].join("");
const frame = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const chunks = (s, n) => { const size = Math.ceil(s.length / n); return Array.from({ length: n }, (_, i) => s.slice(i * size, (i + 1) * size)); };
const FRAMES = [
  frame("meta", { thread_id: "t-shot", conversation_id: "c-shot" }),
  frame("memory_brief", { empty: true }),
  frame("plan", { round: 1, mode: "generative", steps: [
    { step_id: "s1-1", title: "注意力机制定义", aspect: "method", paper_id: P, query: "scaled dot-product attention" },
    { step_id: "s1-2", title: "与卷积的结构对比", aspect: "comparison", paper_id: P, query: "attention versus convolution path length" },
    { step_id: "s1-3", title: "实验数据", aspect: "result", paper_id: P, query: "BLEU WMT14 results table" },
  ] }),
  frame("tool_call", { step_id: "s1-1", tool: "hybrid_retrieve", agent: "reader", args: { query: "scaled dot-product attention", top_k: 8 } }),
  frame("tool_result", { step_id: "s1-1", tool: "hybrid_retrieve", agent: "reader", ok: true,
    summary: "BM25 5 + dense 5 → RRF 融合，rerank 保留 3 块", refs: ["c1", "c2", "c3"], elapsed_ms: 412 }),
  frame("evidence", { channels: ["bm25", "dense"], bm25_count: 5, dense_count: 5, hits }),
  frame("verifier", { verdict: "pass", missing: [], evidence_count: 3, action: "respond" }),
  frame("trace", { node: "retrieve", title: "混合检索", summary: "BM25 + dense → RRF → rerank，3 块", payload: {} }),
  frame("trace", { node: "verify", title: "证据核验", summary: "3/3 块通过 L2 引文子串校验", payload: {} }),
  ...chunks(thinking, 6).map((t) => frame("reasoning_delta", { text: t })),
  frame("retrieval", { channels: ["bm25", "dense"], hits }),
  ...chunks(answer, 5).map((text) => frame("delta", { text })),
  frame("final", {
    answer, agent: "reader", mode: "generative", guardrails: [], anchors,
    thread_id: "t-shot", conversation_id: "c-shot", elapsed: 6.8,
    claims: [
      { text: "多头自注意力在多数任务上优于卷积基线", status: "supported",
        support: [{ eid: "E1", page: 3, section_path: "3.2", chunk_id: "c1", quote: "jointly attend to information from different representation subspaces" }],
        quote_status: "verified", quote_coverage: 0.92 },
      { text: "全局感受野与更短路径长度是主要优势来源", status: "supported",
        support: [{ eid: "E2", page: 5, section_path: "4.1", chunk_id: "c2", quote: "shortening the maximum path length" }],
        quote_status: "verified", quote_coverage: 0.88 },
      { text: "WMT14 上 BLEU 相对卷积基线提升约 3.2", status: "needs_check",
        support: [{ eid: "E3", page: 8, section_path: "6.1", chunk_id: "c3", quote: "Table 2: variations on base/big models" }],
        quote_status: "unverified", unverified_numbers: ["3.2"] },
    ],
  }),
  frame("done", {}),
].join("");

/** 与 e2e routeChatPost 同款：仅拦 POST /api/chat，其余放行 */
async function chatMock(route) {
  const req = route.request();
  if (req.method() !== "POST" || new URL(req.url()).pathname.replace(/\/+$/, "") !== "/api/chat") {
    return route.fallback();
  }
  await route.fulfill({ status: 200,
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" },
    body: FRAMES });
}
const shot = (page, dir, name) => page.screenshot({ path: resolve(dir, name), animations: "disabled" });
const settle = async (page, ms = 1200) => {
  await page.locator("main").waitFor({ state: "visible", timeout: 30_000 });
  await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => {});
  await page.waitForTimeout(ms);
};

// ---------- 1440×900 ----------
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.on("pageerror", (e) => console.error("[pageerror]", e.message));

// ① 对话态（富回答：上/下两屏；先等「问答完成」Toast 按 ttl 收起，避免遮住首条消息）
await page.route("**/api/chat**", chatMock);
await page.goto(BASE + "/");
await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 30_000 });
await page.getByTestId("demo-q-0").click();
await page.locator(".msg-actions").first().waitFor({ state: "visible", timeout: 30_000 });
await page.waitForTimeout(3600);
await page.evaluate(() => { const el = document.querySelector(".msgs"); if (el) el.scrollTop = 0; });
await page.waitForTimeout(300);
await shot(page, OUT_1440, "01-conversation.png");
await page.evaluate(() => { const el = document.querySelector(".msgs"); if (el) el.scrollTop = el.scrollHeight; });
await page.waitForTimeout(300);
await shot(page, OUT_1440, "01b-conversation-tail.png");

// ①c 对话态 + Trace 抽屉
await page.evaluate(() => { const el = document.querySelector(".msgs"); if (el) el.scrollTop = 0; });
await page.getByTestId("trace-toggle").click();
await page.locator(".trace-drawer.open").waitFor({ state: "visible", timeout: 5_000 });
await page.waitForTimeout(500);
await shot(page, OUT_1440, "12-conversation-trace.png");
await page.unroute("**/api/chat**");

// ② 首页空态
await page.goto(BASE + "/");
await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 30_000 });
await page.waitForTimeout(600);
await shot(page, OUT_1440, "02-home-empty.png");

// ③–⑪ 内页（与 baseline/ 同名）
for (const [name, path, extra] of [
  ["03-library.png", "/library", 800],
  ["04-reader.png", "/reader", 1000],
  ["05-graph.png", "/graph", 4000],
  ["06-discover.png", "/discover", 1000],
  ["07-copilot.png", "/copilot", 1500],
  ["08-memory.png", "/memory", 1500],
  ["09-health.png", "/health", 2500],
  ["10-audit.png", "/audit", 1500],
  ["11-judge.png", "/judge", 1500],
]) {
  await page.goto(BASE + path);
  await settle(page, extra);
  await shot(page, OUT_1440, name);
  console.log("✓", name);
}

// ⑫ 侧栏收起轨（对话页）
await page.goto(BASE + "/");
await page.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 30_000 });
await page.keyboard.press("[");
await page.locator(".app.nav-collapsed").waitFor({ state: "visible", timeout: 5_000 });
await page.waitForTimeout(500);
await shot(page, OUT_1440, "13-sidebar-collapsed.png");

// ---------- 1280×800 ----------
const page2 = await browser.newPage({ viewport: { width: 1280, height: 800 } });
page2.on("pageerror", (e) => console.error("[pageerror 1280]", e.message));
await page2.route("**/api/chat**", chatMock);
await page2.goto(BASE + "/");
await page2.getByTestId("chat-empty").waitFor({ state: "visible", timeout: 30_000 });
await page2.waitForTimeout(600);
await shot(page2, OUT_1280, "02-home-empty.png");
await page2.getByTestId("demo-q-0").click();
await page2.locator(".msg-actions").first().waitFor({ state: "visible", timeout: 30_000 });
await page2.waitForTimeout(3600);
await page2.evaluate(() => { const el = document.querySelector(".msgs"); if (el) el.scrollTop = 0; });
await page2.waitForTimeout(300);
await shot(page2, OUT_1280, "01-conversation.png");
await page2.unroute("**/api/chat**");
await page2.goto(BASE + "/library");
await settle(page2, 800);
await shot(page2, OUT_1280, "03-library.png");

await browser.close();
console.log("shots ->", ROOT);
