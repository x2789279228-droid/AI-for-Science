import { describe, expect, it } from "vitest";
import {
  findInlineMathRanges, normalizeInlineTex, splitInlineMath, truncateInlineMathSafe,
} from "../inline-math";

describe("inline-math 行内公式拆分", () => {
  it("普通 $...$ 拆成文本与公式片段，公式 value 不含定界符", () => {
    expect(splitInlineMath("其中 $x_t$ 是噪声样本")).toEqual([
      { type: "text", value: "其中 " },
      { type: "math", value: "x_t" },
      { type: "text", value: " 是噪声样本" },
    ]);
  });

  it("MinerU 多空格 TeX 与 \\scriptstyle 前缀：范围含 $，展示时去 scriptstyle", () => {
    const src = "video $\\scriptstyle { \\hat { x } } _ { 0 }$ from noisy pixels $x _ { t }$:";
    const ranges = findInlineMathRanges(src);
    expect(ranges.map(([s, e]) => src.slice(s, e))).toEqual([
      "$\\scriptstyle { \\hat { x } } _ { 0 }$", "$x _ { t }$",
    ]);
    const maths = splitInlineMath(src).filter((p) => p.type === "math").map((p) => p.value);
    expect(maths).toEqual(["{ \\hat { x } } _ { 0 }", "x _ { t }"]);
    expect(src.slice(ranges[1][1])).toBe(":");
  });

  it("规范化只去行首 \\scriptstyle 命令，不影响普通公式", () => {
    expect(normalizeInlineTex(" \\scriptstyle { x } ")).toBe("{ x }");
    expect(normalizeInlineTex("\\scriptstyle{x}")).toBe("{x}");
    expect(normalizeInlineTex("x_t")).toBe("x_t");
  });

  it("金额 $5 and $10 与转义 \\$ 不误判为公式", () => {
    expect(splitInlineMath("It costs $5 and $10 total.")).toEqual([
      { type: "text", value: "It costs $5 and $10 total." },
    ]);
    expect(findInlineMathRanges("price \\$100 or \\$5")).toEqual([]);
    // 前文有金额，后面紧跟真正的公式仍识别
    const s = "cost $5 is $x$";
    expect(splitInlineMath(s).filter((p) => p.type === "math").map((p) => p.value)).toEqual(["x"]);
  });

  it("不跨换行、不吞未闭合 $、支持单行 $$...$$", () => {
    expect(splitInlineMath("a $x\ny$ b")).toEqual([{ type: "text", value: "a $x\ny$ b" }]);
    expect(splitInlineMath("unclosed $alpha")).toEqual([{ type: "text", value: "unclosed $alpha" }]);
    expect(splitInlineMath("see $$x_1 + x_2$$ here")).toEqual([
      { type: "text", value: "see " },
      { type: "math", value: "x_1 + x_2" },
      { type: "text", value: " here" },
    ]);
  });

  it("公式内部的方括号数字不作为普通文本引用片段拆出", () => {
    const parts = splitInlineMath("数组 $[1, 2]$ 与文献 [12]");
    expect(parts).toEqual([
      { type: "text", value: "数组 " },
      { type: "math", value: "[1, 2]" },
      { type: "text", value: " 与文献 [12]" },
    ]);
  });

  it("truncateInlineMathSafe 不在公式中间切出半个未闭合 $", () => {
    const s = "a".repeat(55) + " $" + "x".repeat(20) + "$ end";
    const cut = truncateInlineMathSafe(s, 60);
    expect(cut.endsWith("$")).toBe(false);
    expect(splitInlineMath(cut).some((p) => p.type === "math")).toBe(false);
    expect(truncateInlineMathSafe("短图注 $x_t$", 60)).toBe("短图注 $x_t$");
  });
});
