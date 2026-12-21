// 临时配置：Edge channel 冒烟（TC-SYS-C002）。
// 用完即归档到 docs/acceptance/test-round-20261221/compat/，不作为常规 e2e 配置入库。
import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

export default defineConfig({
  ...base,
  use: { ...base.use, channel: "msedge" },
});
