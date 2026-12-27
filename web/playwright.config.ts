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
 * webServer 自起 api(默认 8100) + web(默认 3005)，复用已有进程（reuseExistingServer）。
 *
 * 隔离演练用环境变量覆盖（不设时与历史行为完全一致）：
 * - E2E_API_PORT：API 端口（默认 8100）；e2e/preflight.ts 的 API 同步读取它
 * - E2E_WEB_PORT：前端 dev 端口（默认 3005）与 baseURL
 * - E2E_DATA_DIR：传给 API 的 SCHOLAR_DATA_DIR（默认沿用仓库根 data/）
 * - NEXT_DIST_DIR：next.config.mjs 已支持；隔离演练设 .next-e2e-sim 避免共用 .next
 */
const API_DIR = resolve(__dirname, "../api");

const API_PORT = process.env.E2E_API_PORT || "8100";
const WEB_PORT = process.env.E2E_WEB_PORT || "3005";
const DATA_DIR = process.env.E2E_DATA_DIR;
const API_BASE = process.env.E2E_API_BASE || `http://localhost:${API_PORT}`;
// 隔离数据目录时同步给测试进程环境：acceptance.spec 的记忆种子脚本（spawnSync python）
// 据此直写与 API 相同的 SQLite；不设时保持默认（仓库根 data/），行为不变。
if (DATA_DIR) process.env.SCHOLAR_DATA_DIR = DATA_DIR;

// 跨平台启动 API：Windows 本地用 api/.venv 的 python；其它平台（CI=ubuntu-latest，
// 已装 uv 且 uv sync --frozen 建好环境）用 uv run 走项目环境。
const API_CMD = process.platform === "win32"
  ? `"${resolve(API_DIR, ".venv/Scripts/python.exe")}" -m uvicorn app.main:app --port ${API_PORT}`
  : `uv run --no-sync uvicorn app.main:app --port ${API_PORT}`;

export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  workers: 1,
  retries: 0,
  // trace：失败留痕（旧口径 off——失败只剩 .last-run.json 一行状态，无从排查）
  use: { baseURL: `http://localhost:${WEB_PORT}`, trace: "retain-on-failure" },
  webServer: [
    {
      command: API_CMD,
      cwd: API_DIR,
      // 显式传 SCHOLAR_DATA_DIR 只在隔离演练时出现；不设时走 API 默认（仓库根 data/）
      env: DATA_DIR ? { SCHOLAR_DATA_DIR: DATA_DIR } : undefined,
      url: `http://localhost:${API_PORT}/api/health`,
      reuseExistingServer: true,
      timeout: 90_000,
    },
    {
      // 不用 package.json 的 dev（写死 -p 3005）：端口要能被 E2E_WEB_PORT 覆盖
      command: `pnpm exec next dev -p ${WEB_PORT}`,
      // 前端客户端 API 基址（lib/api/client.ts 的 NEXT_PUBLIC_API_BASE）；默认值与历史一致
      env: { NEXT_PUBLIC_API_BASE: API_BASE },
      url: `http://localhost:${WEB_PORT}`,
      reuseExistingServer: true,
      timeout: 120_000,
    },
  ],
});
