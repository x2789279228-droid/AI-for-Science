// 临时配置：平板视口 768×1024 冒烟（TC-SYS-C006）。用完即归档/删除，不作常规 e2e 配置。
import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

export default defineConfig({
  ...base,
  use: { ...base.use, viewport: { width: 768, height: 1024 } },
});
