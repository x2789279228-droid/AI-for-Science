/**
 * E2E 语料体检（T2-4，文件名 0- 前缀保证最先跑）。
 *
 * 宽松模式（默认）：只报告，不拦——各用例原有的条件 skip 语义不变；
 * E2E_STRICT=1（验收/演示前）：任何一项不满足直接 FAIL，把「19 处静默跳过」
 * 收敛成一个有明确原因的红灯。演示前跑一遍 `E2E_STRICT=1 pnpm e2e` 即可确认
 * 全部用例会真跑而非跳过。
 */
import { test } from "@playwright/test";
import { applyPreflight, corpusChecks } from "./preflight";

test("⓪ E2E 语料体检（API 健康 / 语料 / 密页 / 缓存译文）", async () => {
  const checks = await corpusChecks();
  for (const [k, v] of Object.entries(checks)) {
    console.log(`[preflight] ${v.ok ? "✓" : "✗"} ${k}: ${v.note}`);
  }
  applyPreflight(checks);
});
