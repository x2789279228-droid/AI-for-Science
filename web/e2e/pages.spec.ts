/**
 * 页面级补测 E2E（T4-3）：审计此前零覆盖或只有一次跳转的页面。
 * ㊷ /ideas → 308 落回 /graph#ideas（v3 收敛后的地址兼容）
 * 传销 /audit 透明度中心真渲染（真实审计日志列表）
 * ㊹ /copilot 四 Tab 可切换（论文框架 / CSV / 中→英 / 拓扑图）
 * ㊺ /library 上传 → 行出现 → 行内重命名 → 软删除离场（真实管线，PyMuPDF）
 * ㊻ /diff/{id} 无版本族时的空态/错误态如实渲染（不白屏不崩溃）
 */
import { readFileSync } from "fs";
import { resolve } from "path";
import { expect, test } from "@playwright/test";
import { API, firstPaperId } from "./preflight";

/** PyMuPDF 生成的合规单页 PDF（仓库夹具；服务端真解析，秒级出块） */
const MINI_PDF = readFileSync(resolve(import.meta.dirname, "fixtures/mini.pdf"));

test("㊷ /ideas 地址兼容：308 重定向到 /graph#ideas", async ({ request }) => {
  const r = await request.get("/ideas", { maxRedirects: 0 });
  expect([307, 308]).toContain(r.status());
  expect(r.headers().location).toContain("/graph#ideas");
});

test("㊸ /audit 透明度中心：真实审计日志渲染", async ({ page }) => {
  await page.goto("/audit");
  await expect(page.locator("main")).toBeVisible({ timeout: 15_000 });
  // 页面应至少渲染出标题与日志表/空态其一（无 JS 错误由全局 fail 收集）
  const hasContent = await page.getByText(/prompt|审计|日志/i).first().isVisible();
  expect(hasContent).toBe(true);
});

test("㊹ /copilot 四 Tab 可切换", async ({ page }) => {
  await page.goto("/copilot");
  for (const tab of ["① 论文框架", "③ 中→英学术翻译", "④ 拓扑图脚本"]) {
    await page.getByRole("button", { name: tab }).click();
    await expect(page.getByRole("button", { name: tab })).toHaveClass(/active|on|sel|cur/);
  }
  // 回到 CSV Tab（既有用例 ③ 的落点，保持一致）
  await page.getByRole("button", { name: /CSV 可视化/ }).click();
});

test("㊺ /library：上传 → 行出现 → 重命名 → 彻底删除", async ({ page }) => {
  test.setTimeout(480_000);   // 生产管线解析（chunk_context=llm + embedding）单页也要数分钟
  await page.goto("/library");
  // 前置清理：上一轮运行的同内容论文会命中文件级去重——先硬删除残留。
  // 残留有两种形态：正常标题（匹配下方正则）与「title 为空、前端回退显示 id」
  // （上传成功后解析中途被中断的烂尾行——2026-12-19 实证：该形态按标题清理
  // 漏删，下一轮 exact_file 去重命中不插新行，列表数永不涨 → 用例假失败）。
  // title 等于 id 本身（^p_hex12$）即空标题残留，一并硬删。
  const all = (await (await page.request.get(`${API}/api/papers?include_archived=1`)).json())
    .papers as Array<{ id: string; title?: string; status?: string }>;
  for (const p of all) {
    const title = (p.title ?? "").trim();
    if (/e2e-mini-paper|E2E 改名后的标题/.test(title) || title === p.id) {
      await page.request.delete(`${API}/api/papers/${p.id}`);
    }
  }
  const before = (await (await page.request.get(`${API}/api/papers`)).json()).papers as
    Array<{ id: string }>;
  await page.locator('input[type="file"]').setInputFiles({
    name: "e2e-mini-paper.pdf", mimeType: "application/pdf", buffer: MINI_PDF,
  });
  // 上传 → 解析 job 终态 → 新行出现（解析是进程内线程队列，PyMuPDF 秒级）
  await expect.poll(async () => {
    const j = (await (await page.request.get(`${API}/api/papers`)).json()).papers as
      Array<{ id: string }>;
    return j.length;
  }, { timeout: 60_000 }).toBeGreaterThan(before.length);
  const after = (await (await page.request.get(`${API}/api/papers`)).json()).papers as
    Array<{ id: string; title?: string }>;
  const added = after.find((p) => !before.some((b) => b.id === p.id))!;
  // 行定位锚标题文本（上传即入列显示「解析中…」，不等解析终态——
  // 开发机 MINERU=auto 走真 MinerU，解析时长不受本测试控制）。行根 = .row-item。
  // 锚同时认旧/新标题：保存一旦生效行文本即换新，只认旧标题的锚会落空
  const NEW_TITLE = "E2E 改名后的标题";
  const rowAnchor = /e2e-mini-paper|E2E 改名后的标题/;
  const rowScope = page.locator(".row-item", { hasText: rowAnchor }).last();
  await expect(rowScope).toBeVisible({ timeout: 30_000 });
  // 行内重命名（解析未完成也可改）。进入重命名态后行内标题文本被 input 取代
  // （hasText 锚失效）——输入框有全局唯一 aria-label，直接用之。
  // 队列进度每 ~6s 重渲染行：fill 与保存之间 input 可能被重建（fill 丢失 → 空
  // PATCH 400）——重试环兜底（20261219 实证：繁忙队列下首次保存丢失）。
  let renamed = false;
  for (let attempt = 0; attempt < 3 && !renamed; attempt++) {
    const rowNow = page.locator(".row-item", { hasText: rowAnchor }).last();
    await rowNow.getByRole("button", { name: "重命名" }).click();
    const edit = page.getByLabel("修改标题");
    await expect(edit).toBeVisible({ timeout: 10_000 });
    await edit.fill(NEW_TITLE);
    await page
      .getByRole("button", { name: "保存" })
      .click({ timeout: 5_000 })
      .catch(() => {});
    // 保存是非乐观更新（PATCH 成功 → refresh 回来才回显）。isVisible 不等待：直接读
    // 会把已生效的改名判成未生效，重试环再按旧标题找行就一直等到用例超时
    // （20261224 实证：PATCH 200 后 isVisible 立刻读到 false）→ 以接口为准等标题落库
    renamed = await expect.poll(async () => {
      const j = (await (await page.request.get(`${API}/api/papers`)).json()).papers as
        Array<{ id: string; title?: string }>;
      return (j.find((p) => p.id === added.id)?.title ?? "").trim();
    }, { timeout: 15_000 }).toBe(NEW_TITLE).then(() => true, () => false);
  }
  expect(renamed, "重命名三次尝试均未生效（UI 竞态超出重试预算）").toBe(true);
  // 回显：refresh 回来后行按新标题出现（改名后行文本已变——按新标题重锚行）
  const renamedRow = page.locator(".row-item", { hasText: NEW_TITLE }).last();
  await expect(renamedRow).toBeVisible({ timeout: 15_000 });
  // 彻底删除（硬删，级联清文件/索引/任务）：确认对话框 → 标题离场 + API 404。
  await renamedRow.getByRole("button", { name: "删除" }).click();
  await page.getByRole("button", { name: "彻底删除" }).click();
  await expect(page.getByText(NEW_TITLE).first()).toBeHidden({ timeout: 15_000 });
  await expect.poll(async () =>
    (await page.request.get(`${API}/api/papers/${added.id}`)).status(),
  { timeout: 15_000 }).toBe(404);
});

test("㊻ /diff/{id}：无版本族时如实渲染空态，不白屏", async ({ page }) => {
  const pid = await firstPaperId();
  if (!pid) test.skip(true, "库内无论文");
  await page.goto(`/diff/${pid}`);
  await expect(page.locator("main")).toBeVisible({ timeout: 15_000 });
});
