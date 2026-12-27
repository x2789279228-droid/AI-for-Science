import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { CANVAS_FONT, CANVAS_TOKENS, canvasTheme, mermaidConfig } from "@/lib/canvas-palette";
import type { Theme } from "@/lib/theme";

/**
 * 画布色板是令牌的唯一例外（画布里读不到 CSS 变量）：这里逐项核对
 * lib/canvas-palette.ts 的两套常量与 app/tokens.css 的对应令牌一致，
 * 透明色先压在该主题的 --surface 上。改令牌而没改色板（或反之）会在这里失败。
 * vitest 在 web/ 下运行，tokens.css 按工作目录定位（jsdom 环境里 import.meta.url 不是 file 协议）。
 */
const css = readFileSync(join(process.cwd(), "app", "tokens.css"), "utf8")
  .replace(/\/\*[\s\S]*?\*\//g, "");
const parse = (body: string) => Object.fromEntries(
  [...body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
const block = (re: RegExp) => {
  const m = css.match(re);
  if (!m) throw new Error(`tokens.css 里找不到块：${re}`);
  return parse(m[1]);
};
const TOKENS: Record<Theme, Record<string, string>> = {
  light: block(/:root, \[data-theme="light"\]\s*\{([\s\S]*?)\n\}/),
  dark: block(/\[data-theme="dark"\]\s*\{([\s\S]*?)\n\}/),
};

type Rgba = [number, number, number, number];
const parseColor = (s: string): Rgba => {
  const hex = s.match(/^#([0-9a-f]{6})$/i);
  if (hex) return [0, 2, 4].map((i) => parseInt(hex[1].slice(i, i + 2), 16)).concat(1) as Rgba;
  const n = s.match(/[\d.]+/g)!.map(Number);
  return [n[0], n[1], n[2], n[3] ?? 1];
};
/** 透明度按十进制串做分数运算（0.9 → 9/10），避免 255×0.1 的浮点误差把 25.5 舍成 25 */
const over = (fg: Rgba, bg: Rgba): Rgba => {
  const [, frac = ""] = String(fg[3]).split(".");
  const den = 10 ** frac.length;
  const num = Number(frac || "0");
  return [0, 1, 2].map((i) => Math.round((fg[i] * num + bg[i] * (den - num)) / den)).concat(1) as Rgba;
};
const toHex = (c: Rgba) => "#" + c.slice(0, 3).map((v) => v.toString(16).padStart(2, "0")).join("");
const flat = (t: Record<string, string>, name: string) => {
  if (!(name in t)) throw new Error(`tokens.css 里没有令牌 ${name}`);
  const c = parseColor(t[name]);
  return toHex(c[3] >= 1 ? c : over(c, parseColor(t["--surface"])));
};

describe("canvas-palette 与 tokens.css 同步", () => {
  for (const theme of ["light", "dark"] as Theme[]) {
    it(`${theme}：每个字段都等于对应令牌`, () => {
      const pal = canvasTheme(theme);
      for (const [field, token] of Object.entries(CANVAS_TOKENS) as [keyof typeof CANVAS_TOKENS, string | string[]][]) {
        const expected = Array.isArray(token) ? token.map((n) => flat(TOKENS[theme], n)) : flat(TOKENS[theme], token);
        expect(pal[field], `${theme}.${field}`).toEqual(expected);
      }
    });
  }

  it("未知主题回落到亮面；两套色板不同", () => {
    expect(canvasTheme()).toBe(canvasTheme("light"));
    expect(canvasTheme("dark")).not.toEqual(canvasTheme("light"));
  });

  it("Mermaid 字体栈与 --font 同值", () => {
    const root = css.match(/\n:root \{([\s\S]*?)\n\}/);
    expect(root, "tokens.css 的别名 / 组件层块").not.toBeNull();
    const font = parse(root![1])["--font"];
    expect(CANVAS_FONT.split(/\s*,\s*/)).toEqual(font.split(/\s*,\s*/));
  });
});

describe("mermaidConfig 主题变量映射", () => {
  for (const theme of ["light", "dark"] as Theme[]) {
    it(`${theme}：base 主题 + 色板字段逐项映射到 themeVariables`, () => {
      const pal = canvasTheme(theme);
      const cfg = mermaidConfig(theme);
      expect(cfg.startOnLoad).toBe(false);
      expect(cfg.theme).toBe("base");
      expect(cfg.themeVariables).toEqual({
        background: pal.surface,
        fontFamily: CANVAS_FONT,
        fontSize: "14px",
        primaryColor: pal.fill2, primaryTextColor: pal.ink, primaryBorderColor: pal.edgeMid,
        secondaryColor: pal.fill2, secondaryTextColor: pal.ink,
        tertiaryColor: pal.surface3, tertiaryTextColor: pal.ink,
        lineColor: pal.text,
        noteBkgColor: pal.noteBkg, noteTextColor: pal.ink, noteBorderColor: pal.edgeMid,
        actorBkgColor: pal.fill2, actorTextColor: pal.ink, actorLineColor: pal.edgeMid,
        signalColor: pal.text, signalTextColor: pal.ink,
        labelBoxBkgColor: pal.fill2, labelBoxBorderColor: pal.edgeMid, labelTextColor: pal.ink,
        loopTextColor: pal.ink,
      });
    });
  }

  it("亮 / 暗两套主题变量确实随主题切换（不是常量）", () => {
    expect(mermaidConfig("dark").themeVariables).not.toEqual(mermaidConfig("light").themeVariables);
    expect(mermaidConfig("dark").themeVariables.background).toBe(canvasTheme("dark").surface);
    expect(mermaidConfig("dark").themeVariables.background).not.toBe(canvasTheme("light").surface);
  });
});
