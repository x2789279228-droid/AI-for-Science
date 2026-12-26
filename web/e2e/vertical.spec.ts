/**
 * 纵向拓展的界面落点（修复一轮 S3，2026-12-25）：V1 证据清单导出、V3 / V8 冲突徽标。
 *
 * 55 冲突徽标（拦桩，0 次 LLM）：final 带 conflicts → 「数值不一致 ×1（并列呈现，待核对）」；
 *    带 memory_conflicts → 「记忆与论文不一致 ×1」；都没有 → 一枚徽标都不冒出来。
 *    场景 A 故意不带 guardrails、不带 artifact_id：徽标不能依赖「恰好同时有护栏串」才渲染。
 * 56 证据清单导出（拦桩）：final 带 artifact_id → 「导出证据清单」可点，下载到的
 *    .evidence.json 就是 manifest 接口的返回（含 64 位十六进制 manifest_sha256）。
 * 57 真实后端契约（不拦桩，要库内有论文 + LLM 可用，否则如实跳过）：
 *    POST /api/chat 带 eval_run=true → SSE 正常收尾，final 带 artifact_id；
 *    GET /api/artifacts/{id}/manifest 200 且带指纹。
 * 58 阅读器译文保真「待核对」小标 / 59 V6 写作页（拦桩）。
 * 60-62（方针 V7/V9/V8，2026-12-25，拦桩，0 次 LLM）：
 *    60 证据卡来源标签（图注/模型读数/表格/公式/正文）+ 含读数醒目标记 + 表格格子定位行；
 *    61 阅读器句级悬停/点击联动（alignment 区间 → 组对整组高亮 / 低置信更淡 / 未对齐弱化 /
 *       无 alignment 静默关闭，且不打扰既有「待核对」小标）；
 *    62 记忆冲突徽标展开 → 逐条点击跳 /memory?event= 深链（滚动定位 + 约 2s 高亮）。
 */
import { expect, test, type Route } from "@playwright/test";
import { readFileSync } from "fs";
import { API, attentionPaperId } from "./preflight";

const ANSWER = "Transformer（big）在 WMT 2014 英译法上取得 41.0 BLEU [E1]。";
const ANCHORS = {
  E1: { page: 5, section_path: "s", paper_id: "p1", paper_label: "P1", bbox: [],
        chunk_id: "c1", block_ids: [] },
};

function finalFrame(extra: Record<string, unknown>): string {
  return `event: final\ndata: ${JSON.stringify({
    answer: ANSWER, claims: [], mode: "generative", guardrails: [], anchors: ANCHORS,
    thread_id: `t-vfix-${Math.random().toString(36).slice(2, 8)}`,
    conversation_id: `c-vfix-${Math.random().toString(36).slice(2, 8)}`,
    ...extra,
  })}\n\n`;
}

/** 只拦 POST /api/chat 本体；history 等 GET 放行（同 acceptance.spec.ts 的 routeChatPost）。 */
function routeChat(extra: Record<string, unknown>) {
  return async (route: Route) => {
    const req = route.request();
    if (req.method() !== "POST" || new URL(req.url()).pathname.replace(/\/+$/, "") !== "/api/chat") {
      return route.fallback();
    }
    const frames = [
      `event: delta\ndata: ${JSON.stringify({ text: ANSWER })}\n\n`,
      finalFrame(extra),
      "event: done\ndata: {}\n\n",
    ].join("");
    await route.fulfill({ status: 200,
      headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" },
      body: frames });
  };
}

/** 点首页演示卡提问（后端已被拦桩），等回答正文渲染完。 */
async function askViaDemoCard(page: import("@playwright/test").Page) {
  const first = page.getByTestId("demo-q-0");
  await expect(first).toBeVisible({ timeout: 20_000 });
  await first.click();
  await expect(page.locator(".answer-card .md-body").first())
    .toContainText("41.0 BLEU", { timeout: 20_000 });
}

test("55 冲突徽标：conflicts → 数值不一致 ×1；memory_conflicts → 记忆徽标；都没有 → 无徽标", async ({ page }) => {
  test.setTimeout(180_000);
  const conflicts = [{
    text_a: "Transformer（big）在 WMT 2014 英译法上取得 41.0 BLEU",
    text_b: "Transformer（big）在 WMT 2014 英译法上取得 41.8 BLEU",
    evidence_a: { eid: "E1", chunk_id: "c1", page: 5 },
    evidence_b: { eid: "E2", chunk_id: "c2", page: 8 },
    confidence: 1.0, source: "rule",
  }];

  // A：只有 conflicts——没有护栏串、没有 artifact_id，徽标也要出来
  await page.route("**/api/chat**", routeChat({ conflicts }));
  await page.goto("/chat");
  await askViaDemoCard(page);
  const meta = page.locator(".final-meta").first();
  await expect(meta).toBeVisible({ timeout: 10_000 });
  await expect(meta).toContainText("数值不一致 ×1（并列呈现，待核对）");
  await expect(meta).not.toContainText("记忆与论文不一致");
  await expect(meta).not.toContainText("导出证据清单");
  await expect(page.locator(".md-body .anchor-chip").first()).toBeVisible();

  // B：只有 memory_conflicts
  await page.unroute("**/api/chat**");
  await page.route("**/api/chat**", routeChat({
    memory_conflicts: [{
      memory_id: "M1", memory_text: "我记录英译法 BLEU 为 41.8。", memory_origin: "user",
      memory_time: "2026-12-01", claim_index: 0, claim_text: "…取得 41.0 BLEU",
      evidence: { eid: "E1", chunk_id: "c1", page: 5 }, relation: "contradicts",
      confidence: 1.0, source: "rule",
    }],
  }));
  await page.reload();
  await askViaDemoCard(page);
  const metaB = page.locator(".final-meta").first();
  await expect(metaB).toBeVisible({ timeout: 10_000 });
  await expect(metaB).toContainText("记忆与论文不一致 ×1");
  await expect(metaB).not.toContainText("数值不一致 ×");

  // C：旧回答形态（无任何纵向拓展字段）→ 不冒出空徽标行
  await page.unroute("**/api/chat**");
  await page.route("**/api/chat**", routeChat({}));
  await page.reload();
  await askViaDemoCard(page);
  await expect(page.locator(".answer-card").first()).toContainText("41.0 BLEU", { timeout: 20_000 });
  await expect(page.locator(".final-meta")).toHaveCount(0);
});

test("56 证据清单导出：final 带 artifact_id → 点徽标拿到 .evidence.json（manifest + 指纹）", async ({ page }) => {
  test.setTimeout(120_000);
  const artifactId = "art_e2e_vfix_demo";
  const manifest = {
    artifact_id: artifactId, artifact_type: "answer",
    manifest: { claims: [{ text_sha256: "a".repeat(64), status: "supported" }],
      evidence: [{ eid: "E1", chunk_id: "c1", page: 5 }] },
    manifest_sha256: "b".repeat(64),
  };
  await page.route("**/api/chat**", routeChat({ artifact_id: artifactId }));
  let manifestHits = 0;
  await page.route(`**/api/artifacts/${artifactId}/manifest`, async (route) => {
    manifestHits += 1;
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(manifest) });
  });
  await page.goto("/chat");
  await askViaDemoCard(page);
  const badge = page.locator(".final-meta .badge", { hasText: "导出证据清单" }).first();
  await expect(badge).toBeVisible({ timeout: 10_000 });
  await expect(badge).toHaveAttribute("title", new RegExp(artifactId));
  const [download] = await Promise.all([page.waitForEvent("download", { timeout: 15_000 }), badge.click()]);
  expect(download.suggestedFilename()).toBe(`${artifactId}.evidence.json`);
  const saved = readFileSync((await download.path()) as string, "utf8");
  expect(JSON.parse(saved)).toEqual(manifest);
  expect(manifestHits).toBe(1);
  // V1 开关关掉时后端不发 artifact_id → 徽标不出现（旧回答不冒出可点的空入口）
  await page.unroute("**/api/chat**");
  await page.route("**/api/chat**", routeChat({}));
  await page.reload();
  await askViaDemoCard(page);
  await expect(page.locator(".answer-card").first()).toContainText("41.0 BLEU", { timeout: 20_000 });
  await expect(page.getByText("导出证据清单")).toHaveCount(0);
});

/** 从 SSE 文本里取第一个 `event: final` 帧的 JSON（多行 data 按 SSE 规范以 \n 连接）。 */
function finalFromSse(text: string): Record<string, unknown> | null {
  for (const frame of text.split(/\r?\n\r?\n/)) {
    const lines = frame.split(/\r?\n/);
    if (!lines.some((l) => l.trim() === "event: final")) continue;
    const data = lines.filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trimStart()).join("\n");
    if (data) return JSON.parse(data);
  }
  return null;
}

test("57 真实后端：/api/chat 带 eval_run=true → final 带 artifact_id，manifest 接口 200 且带指纹", async ({ request }) => {
  test.setTimeout(300_000);
  const health = await (await request.get(`${API}/api/health`)).json();
  const papers = (await (await request.get(`${API}/api/papers`)).json()).papers ?? [];
  test.skip(papers.length === 0, "库内无论文（e2e 数据目录为空）");
  test.skip(health?.llm?.available !== true, `LLM 不可用（health.llm=${JSON.stringify(health?.llm)}）`);
  // 先认《Attention Is All You Need》——preflight 的 attentionPaperId() 是「标题含 Attention 取第一个」，
  // 库里排在前面的是 FlashAttention，拿英译法 BLEU 去问它只会得到拒答
  const want = papers.find((p: { title?: string }) => /Attention Is All You Need/i.test(p.title ?? ""));
  const pid = want?.id ?? await attentionPaperId();
  test.skip(!pid, "取不到目标论文 id");

  // 问题带一个短随机后缀：库是从开发库拷来的，原题可能命中旧答案缓存——缓存里的 final
  // 是 V1 之前存的，没有 artifact_id，验不了这一条
  // 限流按 X-User-Id / 对端地址分桶（默认 30 次 / 分钟）：前面六十来个用例的聊天请求都在 127.0.0.1
  // 这一个桶里，轮到这里常常已经被限成 429——直连后端的这一发单独占一个桶（限流本身照常生效）
  const res = await request.post(`${API}/api/chat`, {
    data: { question: `What BLEU score did the big Transformer achieve on EN-FR? (e2e ${Date.now().toString(36)})`,
      paper_ids: [pid], agent: "auto", doc_mode: "paper", eval_run: true },
    headers: { "X-User-Id": `e2e-manifest-${Date.now().toString(36)}` },
    timeout: 280_000,
  });
  expect(res.status(), await res.text().catch(() => "")).toBe(200);
  const body = await res.text();
  const final = finalFromSse(body);
  expect(final, `SSE 里没有 final 帧；前 400 字：${body.slice(0, 400)}`).not.toBeNull();
  const artifactId = (final as { artifact_id?: unknown }).artifact_id;
  if (typeof artifactId !== "string"
    && /未找到依据|无法回答|not found/i.test(String((final as { answer?: unknown }).answer ?? ""))) {
    test.skip(true, "该题被拒答——拒答路径不 seal 产物，没有 artifact_id 可验；换题或换论文复跑");
  }
  expect(typeof artifactId, "final 缺 artifact_id（VERIFICATION_MANIFEST 关着？）").toBe("string");
  const m = await request.get(`${API}/api/artifacts/${artifactId}/manifest`);
  expect(m.status()).toBe(200);
  const manifest = await m.json();
  expect(manifest.manifest_sha256).toMatch(/^[0-9a-f]{64}$/);
  expect(manifest.artifact_id).toBe(artifactId);
});

/** O2（修复三轮）：阅读器译文保真「待核对」小标（拦桩，0 次 LLM）。
 *  只拦 translation 缓存与 docir 接口，不拦真实后端：
 *  - fidelity_ok=false 的块 → 双语视图出现「待核对」小标，title 带具体警告；
 *  - fidelity_ok=true / null（旧行、开关关）→ 不出现小标（不误报）。 */
test("58 阅读器译文保真：fidelity_ok=false 出现「待核对」小标；true/null 不出现", async ({ page }) => {
  test.setTimeout(120_000);
  const pid = "p_o2_demo";
  const outline = {
    meta: { title: "O2 保真演示论文", arxiv_id: "", page_count: 1, parse_engine: "pymupdf" },
    toc: [{ level: 1, title: "Intro", page: 0 }],
    references: [], figures: [], pages: [0], block_count: 3, tables_count: 0,
  };
  const pageData = { blocks: [
    { id: "b1", type: "paragraph", text: "The model has 110M parameters.", page: 0, bbox: [], section_path: "1 Intro" },
    { id: "b2", type: "paragraph", text: "Clean block.", page: 0, bbox: [], section_path: "1 Intro" },
    { id: "b3", type: "paragraph", text: "Old cached block.", page: 0, bbox: [], section_path: "1 Intro" },
  ], tables: [], figures: [] };
  const translations = { blocks: {
    b1: { text: "该模型有参数。", format_ok: true, fidelity_ok: false,
          fidelity_warnings: [{ code: "number_missing", detail: "110M（源出现 1 次）", severity: "high" }] },
    b2: { text: "干净的块。", format_ok: true, fidelity_ok: true, fidelity_warnings: [] },
    b3: { text: "旧缓存块。", format_ok: true, fidelity_ok: null, fidelity_warnings: null },
  } };
  const paper = { id: pid, title: "O2 保真演示论文", status: "active", parsed: true,
    page_count: 1, arxiv_id: "", doc_type: "paper" };
  await page.route(`**/api/papers/${pid}/docir?outline=1`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(outline) }));
  await page.route(`**/api/papers/${pid}/docir?page=*`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(pageData) }));
  await page.route(`**/api/papers/${pid}/translation?**`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(translations) }));
  await page.route(`**/api/papers/${pid}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(paper) }));

  await page.goto(`/reader/${pid}?page=1`);
  await page.getByRole("button", { name: "双语" }).click();
  await expect(page.getByText("译文（block 级对齐）")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator("[data-bid]").first()).toBeVisible({ timeout: 15_000 });

  const badges = page.locator(".rd-fidelity-badge");
  await expect(badges).toHaveCount(1, { timeout: 15_000 });
  await expect(badges.first()).toContainText("待核对");
  await expect(badges.first()).toHaveAttribute("title", /110M/);
  // 不误报：干净块与旧行（fidelity_ok=true/null）旁边没有小标
  await expect(page.locator('[data-bid="b2"] .rd-fidelity-badge')).toHaveCount(0);
  await expect(page.locator('[data-bid="b3"] .rd-fidelity-badge')).toHaveCount(0);
});

/** O1（修复三轮）：V6 写作页前端（拦桩，0 次 LLM）。
 *  提纲生成 → 确认起草 → 每节状态与覆盖 → 导出 MD。 */
test("59 V6 写作页：提纲 → 确认起草 → 每节状态/覆盖 → 导出 MD", async ({ page }) => {
  test.setTimeout(120_000);
  const papers = [{ id: "p_v6_a", title: "V6 演示论文", status: "active", parsed: true,
    page_count: 1, arxiv_id: "", doc_type: "paper" }];
  const plan = {
    draft_id: "wd_e2e_o1", status: "planned", idea: "证据可信度",
    sections: [
      { title: "Abstract", questions: ["q1"], evidence: [], evidence_count: 3 },
      { title: "Method", questions: ["q2"], evidence: [], evidence_count: 1 },
    ],
    perspectives: ["视角 A"], guardrails: [],
  };
  const draft = {
    outline: {}, prompt_version: "v6",
    sections: [
      { title: "Abstract", content: "摘要正文 [E1]。", cited_refs: [1], evidence_count: 3,
        status: "done", coverage: { claims_n: 4, supported_n: 3, unsupported_n: 1, needs_check_n: 0 } },
      { title: "Method", content: "待补：证据不足（库内相关证据 < 3 条）", cited_refs: [],
        evidence_count: 1, status: "no_evidence" },
      { title: "References", content: "[R1] 演示文献", cited_refs: [1], deterministic: true },
    ],
    references: { used: [{ ref_id: 1, title: "演示文献", authors: "A", year: 2024, venue: "V",
      arxiv_id: "", doi: "" }], unused_count: 0, whitelist_size: 1 },
    guardrails: [], content_md: "# 证据可信度\n\n## Abstract\n\n摘要正文 [E1]。",
  };
  const draftFrames = [
    `event: status\ndata: ${JSON.stringify({ stage: "section", note: "起草：Abstract" })}\n\n`,
    `event: final\ndata: ${JSON.stringify(draft)}\n\n`,
    "event: done\ndata: {}\n\n",
  ].join("");

  await page.route("**/api/papers**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json",
      body: JSON.stringify({ papers }) }));
  await page.route("**/api/copilot/writing/plan", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(plan) }));
  await page.route("**/api/copilot/writing/wd_e2e_o1/draft", (route) =>
    route.fulfill({ status: 200, contentType: "text/event-stream",
      headers: { "Cache-Control": "no-cache", "X-Accel-Buffering": "no" }, body: draftFrames }));

  await page.goto("/copilot");
  const v6 = page.getByTestId("writing-v6");
  await expect(v6).toBeVisible({ timeout: 20_000 });
  await v6.getByLabel("研究主题（V6）").fill("证据可信度");
  await v6.locator(".check-chip").first().click();
  await v6.getByRole("button", { name: "生成提纲" }).click();
  await expect(page.getByTestId("writing-plan")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("writing-plan")).toContainText("提纲：2 节");
  await expect(page.getByTestId("writing-plan")).toContainText("Method · 证据 1");

  await page.getByTestId("writing-confirm-draft").click();
  await expect(page.getByTestId("writing-section")).toHaveCount(3, { timeout: 15_000 });
  const sections = page.getByTestId("writing-section");
  await expect(sections.nth(0)).toContainText("已校验");
  await expect(sections.nth(0)).toContainText("支持 3 / 未支持 1（共 4 条论断）");
  await expect(sections.nth(1)).toContainText("证据不足");

  const [download] = await Promise.all([
    page.waitForEvent("download", { timeout: 15_000 }),
    v6.getByRole("button", { name: "导出 MD" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("draft.md");
});

/** 60（方针 V7，拦桩）：证据卡来源标签 + 表格格子定位。
 *  - 表格锚点（source_label=table + cell_row/cell_col/cell_text）→ 卡片出「表格」标签与
 *    「第 3 行 · 第 2 列：41.0」定位行（0 基行列按人读 +1，与单测口径一致）；
 *  - 含模型读数（vlm_readout + has_readout）→ 醒目标记 + 方针口径悬停提示；
 *  - 普通锚点不冒出读数标记与格子行（不假装精确）。 */
test("60 证据卡来源标签：表格锚点出格子定位；vlm_readout 出含读数标记；普通锚点无新元素", async ({ page }) => {
  test.setTimeout(120_000);
  const tableAnchor = {
    page: 5, section_path: "3 Results", paper_id: "p1", paper_label: "P1",
    bbox: [0.1, 0.2, 0.6, 0.4], chunk_id: "c1", block_ids: ["b1"],
    kind: "table", source_label: "table", cell_row: 2, cell_col: 1, cell_text: "41.0",
  };
  await page.route("**/api/chat**", routeChat({ anchors: { E1: tableAnchor } }));
  // 证据卡的标签/格子行不依赖 PDF 画布：拉不到就让 404 快速失败（旧行为本就有失败文案）
  await page.route("**/api/papers/p1/pdf**", (route) =>
    route.fulfill({ status: 404, contentType: "text/plain", body: "no pdf in stub" }));

  await page.goto("/chat");
  await askViaDemoCard(page);
  await page.locator(".md-body .anchor-chip", { hasText: "[E1]" }).first().click();
  const modal = page.locator(".ev-modal");
  await expect(modal).toBeVisible({ timeout: 10_000 });
  await expect(modal.getByTestId("ev-source-label")).toHaveText("表格");
  await expect(modal.getByTestId("ev-cell-loc")).toContainText("第 3 行 · 第 2 列：41.0");
  await expect(modal.getByTestId("ev-readout-mark")).toHaveCount(0);

  // 含模型读数的图块锚点：来源标签「模型读数」+ 醒目标记（title 带方针原文口径）
  await page.unroute("**/api/chat**");
  await page.route("**/api/chat**", routeChat({ anchors: { E1: {
    page: 4, section_path: "2 Method", paper_id: "p1", paper_label: "P1",
    bbox: [0.1, 0.1, 0.5, 0.4], chunk_id: "c2", block_ids: ["b2"],
    kind: "figure", source_label: "vlm_readout", has_readout: true,
  } } }));
  await page.reload();
  await askViaDemoCard(page);
  await page.locator(".md-body .anchor-chip", { hasText: "[E1]" }).first().click();
  const modal2 = page.locator(".ev-modal");
  await expect(modal2).toBeVisible({ timeout: 10_000 });
  await expect(modal2.getByTestId("ev-source-label")).toHaveText("模型读数");
  const mark = modal2.getByTestId("ev-readout-mark");
  await expect(mark).toBeVisible();
  await expect(mark).toHaveAttribute("title", /含模型读数：数值由模型从图上读出/);
  await expect(modal2.getByTestId("ev-cell-loc")).toHaveCount(0);   // 非表格锚点不出格子行
});

/** 61（方针 V9，拦桩 docir + 带 alignment 的译文）：双语视图句级悬停/点击联动。
 *  悬停原文句 → 组对译文句整组高亮（反之亦然）；置信度 <0.5 更淡；未对齐句悬停弱化；
 *  无 alignment 的旧行不冒句段（静默关闭），且不打扰既有「待核对」小标。 */
test("61 阅读器句级联动：悬停组对高亮、低置信更淡、未对齐弱化、旧行静默关闭", async ({ page }) => {
  test.setTimeout(120_000);
  const pid = "p_v9_demo";
  const s1 = "The model has 110M parameters.";
  const s2 = " It was trained on 8 GPUs.";
  const d1 = "该模型有110M参数。";
  const d2 = "它在8块GPU上训练。";
  const outline = {
    meta: { title: "V9 对齐演示论文", arxiv_id: "", page_count: 1, parse_engine: "pymupdf" },
    toc: [{ level: 1, title: "Intro", page: 0 }],
    references: [], figures: [], pages: [0], block_count: 4, tables_count: 0,
  };
  const pageData = { blocks: [
    { id: "b1", type: "paragraph", text: s1 + s2, page: 0, bbox: [], section_path: "1 Intro" },
    { id: "b2", type: "paragraph", text: "Orphan sentence here.", page: 0, bbox: [], section_path: "1 Intro" },
    { id: "b3", type: "paragraph", text: "Low confidence pair.", page: 0, bbox: [], section_path: "1 Intro" },
    { id: "b4", type: "paragraph", text: "No alignment block.", page: 0, bbox: [], section_path: "1 Intro" },
  ], tables: [], figures: [] };
  const pair = (src: string, dst: string, sSpan: [number, number], dSpan: [number, number],
    confidence: number) => ({
    src, dst, confidence, src_span: sSpan, dst_span: dSpan, n_src: 1, n_dst: 1 });
  const translations = { blocks: {
    b1: { text: d1 + d2, format_ok: true,
      fidelity_ok: false,  // 与句级联动共存：小标必须照常出现
      fidelity_warnings: [{ code: "number_missing", detail: "8（源出现 1 次）", severity: "high" }],
      alignment: {
        pairs: [
          pair(s1, d1, [0, s1.length], [0, d1.length], 0.9),
          pair(s2, d2, [s1.length, s1.length + s2.length], [d1.length, d1.length + d2.length], 0.3),
        ],
        unmatched_src: [], unmatched_dst: [],
        unmatched_src_spans: [], unmatched_dst_spans: [],
        n_src: 2, n_dst: 2, method: "dp",
      } },
    b2: { text: "没有对齐的句子。", format_ok: true, alignment: {
      pairs: [],
      unmatched_src: ["Orphan sentence here."], unmatched_dst: ["没有对齐的句子。"],
      unmatched_src_spans: [[0, "Orphan sentence here.".length]],
      unmatched_dst_spans: [[0, "没有对齐的句子。".length]],
      n_src: 1, n_dst: 1, method: "dp",
    } },
    b3: { text: "低置信配对。", format_ok: true, alignment: {
      pairs: [pair("Low confidence pair.", "低置信配对。", [0, 21], [0, 6], 0.3)],
      unmatched_src: [], unmatched_dst: [], unmatched_src_spans: [], unmatched_dst_spans: [],
      n_src: 1, n_dst: 1, method: "dp",
    } },
    // b4 不带 alignment 键（旧行/开关关口径）→ 句级联动静默关闭
    b4: { text: "无对齐载荷的旧行。", format_ok: true },
  } };
  const paper = { id: pid, title: "V9 对齐演示论文", status: "active", parsed: true,
    page_count: 1, arxiv_id: "", doc_type: "paper" };
  await page.route(`**/api/papers/${pid}/docir?outline=1`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(outline) }));
  await page.route(`**/api/papers/${pid}/docir?page=*`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(pageData) }));
  await page.route(`**/api/papers/${pid}/translation?**`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(translations) }));
  await page.route(`**/api/papers/${pid}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(paper) }));

  await page.goto(`/reader/${pid}?page=1`);
  await page.getByRole("button", { name: "双语" }).click();
  await expect(page.getByText("译文（block 级对齐）")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('[data-bid="b1"] [data-align-seg]')).toHaveCount(4, { timeout: 15_000 });

  // 悬停原文第一句 → 组 0 两侧同亮；第二组不受牵连
  await page.locator('[data-bid="b1"] [data-align-seg="src0"]').hover();
  await expect(page.locator('[data-bid="b1"] [data-align-seg="src0"]')).toHaveClass(/rd-align-on/);
  await expect(page.locator('[data-bid="b1"] [data-align-seg="dst0"]')).toHaveClass(/rd-align-on/);
  await expect(page.locator('[data-bid="b1"] [data-align-seg="dst1"]')).not.toHaveClass(/rd-align-on/);
  // 悬停译文第二句（置信度 0.3 → 更淡档），反之亦然
  await page.locator('[data-bid="b1"] [data-align-seg="dst1"]').hover();
  await expect(page.locator('[data-bid="b1"] [data-align-seg="src1"]')).toHaveClass(/rd-align-low/);
  // 「待核对」小标与句段共存（V9 渲染不得破坏 O2 小标）
  const fid = page.locator('[data-bid="b1"] .rd-fidelity-badge');
  await expect(fid).toHaveCount(1);
  await expect(fid).toContainText("待核对");
  await expect(fid).toHaveAttribute("title", /8（源出现 1 次）/);

  // 未对齐句：悬停只弱化它自己，另一侧不连带
  await page.locator('[data-bid="b2"] [data-align-seg="src0"]').hover();
  await expect(page.locator('[data-bid="b2"] [data-align-seg="src0"]')).toHaveClass(/rd-align-unmatched/);
  await expect(page.locator('[data-bid="b2"] [data-align-seg="dst0"]')).not.toHaveClass(/rd-align-unmatched/);
  // 低置信块单独落在淡档
  await page.locator('[data-bid="b3"] [data-align-seg="src0"]').hover();
  await expect(page.locator('[data-bid="b3"] [data-align-seg="dst0"]')).toHaveClass(/rd-align-low/);
  // 旧行（无 alignment 键）：不冒句段
  await expect(page.locator('[data-bid="b4"] [data-align-seg]')).toHaveCount(0);
});

/** 62（方针 V8，拦桩）：记忆冲突徽标展开 → 逐条点击跳 /memory?event= 深链定位。
 *  默认收起；展开后每条冲突可点；目标事件行滚动定位并高亮约 2s 后自清。 */
test("62 记忆冲突点击跳时间线：徽标展开逐条可点 → /memory?event= 定位 + 2s 高亮", async ({ page }) => {
  test.setTimeout(180_000);
  await page.route("**/api/chat**", routeChat({
    memory_conflicts: [{
      memory_id: "M62", memory_text: "我记录英译法 BLEU 为 41.8。", memory_origin: "user",
      memory_time: "2026-12-01", claim_index: 0, claim_text: "…取得 41.0 BLEU",
      evidence: { eid: "E1", chunk_id: "c1", page: 5 }, relation: "contradicts",
      confidence: 1.0, source: "rule",
    }],
  }));
  const timeline = { events: [{
    id: "M62", kind: "preference", content: "我记录英译法 BLEU 为 41.8。", subject: "BLEU",
    conversation_id: "c62", turn: 1, thread_id: "c62:1", ts_iso: "2026-12-01T00:00:00Z",
    status: "active", importance: 1, strength: 1, layer: "SML", source: "llm", origin: "user",
    entities: [], meta: {}, t_valid_from_iso: null, t_valid_to_iso: null,
  }], edges: [], meta: { n_events: 1, n_edges: 0, time_range: null } };
  await page.route("**/api/memory/timeline**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(timeline) }));
  await page.route("**/api/memory/hypotheses**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json",
      body: JSON.stringify({ hypotheses: [] }) }));

  await page.goto("/chat");
  await askViaDemoCard(page);
  const badge = page.getByTestId("mc-conflict-badge");
  await expect(badge).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId("mc-conflict-list")).toHaveCount(0);   // 默认收起：不冒清单

  await badge.click();
  const item = page.getByTestId("mc-conflict-item");
  await expect(item).toBeVisible();
  await expect(item).toContainText("41.8");
  await item.click();
  await expect(page).toHaveURL(/\/memory\?event=M62$/);

  // 事件流到达后：目标行滚动定位 + 高亮，约 2s 自清（与 reader flash 同口径）
  const row = page.locator('[data-event-id="M62"]');
  await expect(row).toBeVisible({ timeout: 20_000 });
  await expect(row).toHaveClass(/mm-event-flash/, { timeout: 5_000 });
  await expect(row).not.toHaveClass(/mm-event-flash/, { timeout: 6_000 });
});
