import { defineConfig } from "vitest/config";
import { resolve } from "path";

/**
 * Vitest 单元测试配置（R0 引入，仅开发期依赖）。
 * - environment=jsdom：组件/Hook 可挂载；纯函数测试不受影响
 * - 不引 @vitejs/plugin-react：其 6.x d.ts 需要 TS≥5.9，与项目 TS 5.5 冲突；
 *   vitest run 模式也不需要 fast-refresh。首个 tsx 测试落地（R11）时若 esbuild
 *   按 tsconfig jsx=preserve 无法转换，再引入 plugin-react@4 或独立测试 tsconfig
 * - 别名 @ → 仓库根：与 tsconfig paths 一致
 * - 测试文件：全仓 *.test.{ts,tsx}（lib/__tests__ 与各 feature 的 __tests__）
 * - coverage：v8，仅统计业务码（测试文件/生成物除外）
 */
export default defineConfig({
  resolve: { alias: { "@": resolve(import.meta.dirname, ".") } },
  // JSX 转换（T4-1 实测记录）：vite8 用 oxc 读项目 tsconfig（jsx=preserve），
  // esbuild/oxc 转换选项在此都调不动 tsx——hook 测试因此 mock 掉全部 tsx 依赖
  // （island 等）；组件级 tsx 单测待 tsconfig 拆分或升级 oxc 选项后再落地。
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./lib/__tests__/setup.ts"],
    include: ["lib/**/*.test.{ts,tsx}", "components/**/*.test.{ts,tsx}", "features/**/*.test.{ts,tsx}"],
    coverage: {
      provider: "v8",
      include: ["lib/**/*.ts", "components/**/*.{ts,tsx}", "features/**/*.{ts,tsx}"],
      exclude: ["lib/__tests__/**", "**/*.test.*", "lib/evidence.ts"],
    },
  },
});
