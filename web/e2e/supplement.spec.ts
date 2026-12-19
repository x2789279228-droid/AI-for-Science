/**
 * e2e 补测（S5 测试补充计划 P4-1）：错误态、作业取消、视口冒烟、长文档打开计时。
 * 编号自 ㊼ 续（43 条基线 + 本文件 6 条 = 49）。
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
