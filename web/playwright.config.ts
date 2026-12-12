import { defineConfig } from "@playwright/test";
import { resolve } from "path";
import { fileURLToPath } from "url";
// R0 起 package.json 为 ESM（"type": "module"）——本配置以 ESM 加载，__dirname 不可用。
// 必须经 fileURLToPath 解码：此前手工取 URL 的 .pathname，仓库路径含中文时它是百分号编码的
// （D:/%E4%BC%A0…/api），webServer 的 cwd 指向一个不存在的目录——8100 没在跑、需要自起
// API 时直接 spawn ENOENT（8100 已在跑时走复用分支，所以一直没暴露）
const __dirname = fileURLToPath(new URL(".", import.meta.url));

/**
 * E2E（模块验收）：并发 1（后端 SQLite 单写者 + LLM 限流友好）；
 * webServer 自起 api(8100) + web(3005)，复用已有进程（reuseExistingServer）。
 */
const API_DIR = resolve(__dirname, "../api");

export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  workers: 1,
  retries: 0,
  // trace：失败留痕（旧口径 off——失败只剩 .last-run.json 一行状态，无从排查）
  use: { baseURL: "http://localhost:3005", trace: "retain-on-failure" },
  webServer: [
    {
      command: `"${resolve(API_DIR, ".venv/Scripts/python.exe")}" -m uvicorn app.main:app --port 8100`,
      cwd: API_DIR,
      url: "http://localhost:8100/api/health",
      reuseExistingServer: true,
      timeout: 90_000,
    },
    {
      command: "pnpm dev",
      url: "http://localhost:3005",
      reuseExistingServer: true,
      timeout: 120_000,
    },
  ],
});
