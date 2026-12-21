// 临时配置：Firefox / WebKit 冒烟（TC-SYS-C003 / C004）。用完即归档/删除，不作常规 e2e 配置。
import { defineConfig, devices } from "@playwright/test";
import base from "./playwright.config";

export default defineConfig({
  ...base,
  projects: [
    { name: "firefox-smoke", use: { ...base.use, ...devices["Desktop Firefox"] } },
    { name: "webkit-smoke", use: { ...base.use, ...devices["Desktop WebKit"] } },
  ],
});
