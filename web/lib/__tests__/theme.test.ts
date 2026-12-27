/**
 * lib/theme.ts 主题单测：初始主题解析（存储偏好 > 系统 prefers-color-scheme）、
 * 首屏内联脚本 THEME_INIT 行为、localStorage 不可用时静默、matchMedia 缺失回落，
 * 以及圆形揭示 revealTheme 的分支（无坐标 / 不支持 / 减少动态效果 / 正常揭示 / 转场被跳过）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  currentTheme, isTheme, prefersReducedMotion, readStoredTheme, revealTheme,
  systemTheme, THEME_INIT, THEME_KEY,
} from "@/lib/theme";

/** 可控 matchMedia：按查询串返回 matches；matcher 返回 undefined 模拟 missing。 */
function stubMatchMedia(matcher: (query: string) => boolean | undefined): void {
  vi.stubGlobal("matchMedia", vi.fn((query: string) => {
    const m = matcher(query);
    if (m === undefined) return undefined;
    return { matches: m, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn() };
  }));
}

/** 执行首屏前的内联主题脚本（与 layout.tsx 同一条字符串）。 */
function runThemeInit(): void {
  // eslint-disable-next-line no-new-func
  new Function(THEME_INIT)();
}

describe("theme 基础取值与判定", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("isTheme 只接受 light / dark 两个字面量", () => {
    expect(THEME_KEY).toBe("meridian:theme");
    expect(isTheme("light")).toBe(true);
    expect(isTheme("dark")).toBe(true);
    expect(isTheme("auto")).toBe(false);
    expect(isTheme("")).toBe(false);
    expect(isTheme(null)).toBe(false);
    expect(isTheme(undefined)).toBe(false);
    expect(isTheme(1)).toBe(false);
    expect(isTheme({})).toBe(false);
  });

  it("readStoredTheme：合法偏好直接返回，非法值 / 缺失回落 null", () => {
    localStorage.setItem(THEME_KEY, "dark");
    expect(readStoredTheme()).toBe("dark");
    localStorage.setItem(THEME_KEY, "light");
    expect(readStoredTheme()).toBe("light");
    localStorage.setItem(THEME_KEY, "solarized");
    expect(readStoredTheme()).toBeNull();
    localStorage.removeItem(THEME_KEY);
    expect(readStoredTheme()).toBeNull();
  });

  it("readStoredTheme：localStorage.getItem 抛错（隐私模式）时静默返回 null", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("SecurityError");
    });
    expect(readStoredTheme()).toBeNull();
  });

  it("readStoredTheme：localStorage 不存在时返回 null", () => {
    vi.stubGlobal("localStorage", undefined);
    expect(readStoredTheme()).toBeNull();
  });

  it("systemTheme：matchMedia 缺失回落 light；matches 决定 dark / light", () => {
    vi.stubGlobal("matchMedia", undefined);
    expect(systemTheme()).toBe("light");

    stubMatchMedia((q) => q === "(prefers-color-scheme: dark)");
    expect(systemTheme()).toBe("dark");
    expect(window.matchMedia).toHaveBeenCalledWith("(prefers-color-scheme: dark)");

    stubMatchMedia(() => false);
    expect(systemTheme()).toBe("light");
  });

  it("currentTheme：以 <html data-theme> 为准，缺失 / 非法回落 light", () => {
    expect(currentTheme()).toBe("light");
    document.documentElement.setAttribute("data-theme", "dark");
    expect(currentTheme()).toBe("dark");
    document.documentElement.setAttribute("data-theme", "light");
    expect(currentTheme()).toBe("light");
    document.documentElement.setAttribute("data-theme", "weird");
    expect(currentTheme()).toBe("light");
  });

  it("prefersReducedMotion：matchMedia 缺失 / reduce 未命中 / 命中", () => {
    vi.stubGlobal("matchMedia", undefined);
    expect(prefersReducedMotion()).toBe(false);

    stubMatchMedia((q) => q === "(prefers-reduced-motion: reduce)");
    expect(prefersReducedMotion()).toBe(true);
    expect(window.matchMedia).toHaveBeenCalledWith("(prefers-reduced-motion: reduce)");

    stubMatchMedia(() => false);
    expect(prefersReducedMotion()).toBe(false);
  });
});

describe("THEME_INIT 首屏内联脚本", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    document.documentElement.removeAttribute("data-theme");
  });

  it("存储偏好优先于系统 prefers-color-scheme", () => {
    localStorage.setItem(THEME_KEY, "light");
    stubMatchMedia(() => true);   // 系统暗，但用户存了亮
    runThemeInit();
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");

    document.documentElement.removeAttribute("data-theme");
    localStorage.setItem(THEME_KEY, "dark");
    stubMatchMedia(() => false);  // 系统亮，但用户存了暗
    runThemeInit();
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("无存储偏好时跟随系统：暗 / 亮", () => {
    stubMatchMedia((q) => q === "(prefers-color-scheme: dark)");
    runThemeInit();
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");

    document.documentElement.removeAttribute("data-theme");
    stubMatchMedia(() => false);
    runThemeInit();
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });

  it("无存储且 matchMedia 缺失 → light", () => {
    vi.stubGlobal("matchMedia", undefined);
    runThemeInit();
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });

  it("localStorage 抛错时脚本静默、不改 data-theme", () => {
    document.documentElement.setAttribute("data-theme", "light");
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("SecurityError");
    });
    expect(() => runThemeInit()).not.toThrow();
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });
});

describe("revealTheme 圆形揭示", () => {
  type DocWithVT = { startViewTransition?: unknown };
  type ElWithAnimate = { animate?: unknown };
  let startVT: ReturnType<typeof vi.fn>;
  let animate: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.stubGlobal("matchMedia", vi.fn((q: string) => ({ matches: false, media: q })));
    Object.defineProperty(window, "innerWidth", { value: 800, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 600, configurable: true });
    startVT = vi.fn((update: () => void) => {
      update();
      return { ready: Promise.resolve() };
    });
    animate = vi.fn();
    (document as unknown as DocWithVT).startViewTransition = startVT;
    (document.documentElement as unknown as ElWithAnimate).animate = animate;
  });

  afterEach(() => {
    delete (document as unknown as DocWithVT).startViewTransition;
    delete (document.documentElement as unknown as ElWithAnimate).animate;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("没有坐标时直接 apply，不触发 View Transition", () => {
    const apply = vi.fn();
    revealTheme(apply);
    expect(apply).toHaveBeenCalledTimes(1);
    expect(startVT).not.toHaveBeenCalled();
    revealTheme(apply, 10);
    expect(apply).toHaveBeenCalledTimes(2);
    expect(startVT).not.toHaveBeenCalled();
  });

  it("浏览器不支持 startViewTransition → 直接 apply", () => {
    delete (document as unknown as DocWithVT).startViewTransition;
    const apply = vi.fn();
    revealTheme(apply, 100, 100);
    expect(apply).toHaveBeenCalledTimes(1);
    expect(animate).not.toHaveBeenCalled();
  });

  it("系统要求减少动态效果 → 直接 apply，不启动转场", () => {
    (window.matchMedia as ReturnType<typeof vi.fn>).mockImplementation((q: string) => ({
      matches: q === "(prefers-reduced-motion: reduce)", media: q,
    }));
    const apply = vi.fn();
    revealTheme(apply, 100, 100);
    expect(apply).toHaveBeenCalledTimes(1);
    expect(startVT).not.toHaveBeenCalled();
    expect(animate).not.toHaveBeenCalled();
  });

  it("支持时以 (x,y) 为圆心做圆形揭示：半径取到最远边角，动画参数与伪元素正确", async () => {
    const apply = vi.fn();
    revealTheme(apply, 100, 50);
    expect(startVT).toHaveBeenCalledTimes(1);
    expect(apply).toHaveBeenCalledTimes(1);      // startViewTransition 的 update 回调执行
    expect(animate).not.toHaveBeenCalled();      // 等 vt.ready 后才启动动画
    await Promise.resolve();
    await Promise.resolve();
    expect(animate).toHaveBeenCalledTimes(1);
    // 半径 = hypot(max(100, 800-100)=700, max(50, 600-50)=550)
    const r = Math.hypot(700, 550);
    expect(animate).toHaveBeenCalledWith(
      { clipPath: [`circle(0px at 100px 50px)`, `circle(${r}px at 100px 50px)`] },
      expect.objectContaining({
        duration: 620, easing: "cubic-bezier(.4, 0, .2, 1)",
        pseudoElement: "::view-transition-new(root)",
      }),
    );
  });

  it("转场被跳过（vt.ready reject）时主题已切换且不抛未处理拒绝", async () => {
    startVT = vi.fn((update: () => void) => {
      update();
      return { ready: Promise.reject(new Error("skipped")) };
    });
    (document as unknown as DocWithVT).startViewTransition = startVT;
    const apply = vi.fn();
    expect(() => revealTheme(apply, 10, 10)).not.toThrow();
    expect(apply).toHaveBeenCalledTimes(1);
    await new Promise((r) => setTimeout(r, 0));   // 让 catch 分支落地
    expect(animate).not.toHaveBeenCalled();
  });
});
