/**
 * lib/format.ts 共享格式化助手单测：阈值口径与边界（0 / 负数 / 极大 / null / undefined）。
 * 健康中心阈值：≥0.9 达标绿 / ≥0.75 中性墨 / ≥0.6 琥珀 / 更低红。
 */
import { describe, expect, it } from "vitest";
import { pct, scoreSegClass, scoreValClass, valClass } from "@/lib/format";

describe("pct 百分数展示", () => {
  it("null / undefined → 暂无数据（不假装 0%）", () => {
    expect(pct(null)).toBe("暂无数据");
    expect(pct(undefined)).toBe("暂无数据");
    expect(pct(null, 0)).toBe("暂无数据");
    expect(pct(null, 3)).toBe("暂无数据");
  });

  it("常规值按默认 1 位小数与自定义位数格式化", () => {
    expect(pct(0)).toBe("0.0%");
    expect(pct(1)).toBe("100.0%");
    expect(pct(0.1234)).toBe("12.3%");
    expect(pct(0.1234, 2)).toBe("12.34%");
    expect(pct(0.1234, 0)).toBe("12%");
    expect(pct(0.5, 3)).toBe("50.000%");
  });

  it("负值 / 极大值 / 非有限值如实格式化", () => {
    expect(pct(-0.5)).toBe("-50.0%");
    expect(pct(123.456)).toBe("12345.6%");
    expect(pct(Number.NaN)).toBe("NaN%");
    expect(pct(Number.POSITIVE_INFINITY)).toBe("Infinity%");
  });
});

describe("scoreValClass 分数文字色", () => {
  it("四档阈值边界：0.9 / 0.75 / 0.6", () => {
    expect(scoreValClass(1)).toBe("hl-text-ok");
    expect(scoreValClass(0.9)).toBe("hl-text-ok");
    expect(scoreValClass(0.8999)).toBe("hl-text-ink");
    expect(scoreValClass(0.75)).toBe("hl-text-ink");
    expect(scoreValClass(0.7499)).toBe("hl-text-warn");
    expect(scoreValClass(0.6)).toBe("hl-text-warn");
    expect(scoreValClass(0.5999)).toBe("hl-text-danger");
    expect(scoreValClass(0)).toBe("hl-text-danger");
  });

  it("负数与极低分落红", () => {
    expect(scoreValClass(-1)).toBe("hl-text-danger");
    expect(scoreValClass(-0.001)).toBe("hl-text-danger");
  });

  it("高于 1 仍按达标绿（不做上界裁剪）", () => {
    expect(scoreValClass(1.5)).toBe("hl-text-ok");
  });
});

describe("scoreSegClass 总分分段条色", () => {
  const seg = (value: number) => scoreSegClass({ value, weight: 1, formula: "f" });

  it("缺失分项 → 中性分隔线色", () => {
    expect(scoreSegClass()).toBe("hl-bg-line");
    expect(scoreSegClass(undefined)).toBe("hl-bg-line");
  });

  it("四档阈值边界：0.9 / 0.75 / 0.6", () => {
    expect(seg(1)).toBe("hl-bg-ok");
    expect(seg(0.9)).toBe("hl-bg-ok");
    expect(seg(0.8999)).toBe("hl-bg-accent");
    expect(seg(0.75)).toBe("hl-bg-accent");
    expect(seg(0.7499)).toBe("hl-bg-warn");
    expect(seg(0.6)).toBe("hl-bg-warn");
    expect(seg(0.5999)).toBe("hl-bg-danger");
    expect(seg(0)).toBe("hl-bg-danger");
    expect(seg(-0.2)).toBe("hl-bg-danger");
  });

  it("仅读 value，忽略其余字段", () => {
    expect(scoreSegClass({ value: 0.95, weight: 9, formula: "x", state: "degraded" })).toBe("hl-bg-ok");
  });
});

describe("valClass 单卡大数色", () => {
  it("null / undefined → 三级墨灰弱化", () => {
    expect(valClass(null)).toBe("hl-text-muted");
    expect(valClass(undefined as unknown as null)).toBe("hl-text-muted");
  });

  it("有值时委托 scoreValClass 同阈值", () => {
    expect(valClass(0.95)).toBe("hl-text-ok");
    expect(valClass(0.8)).toBe("hl-text-ink");
    expect(valClass(0.65)).toBe("hl-text-warn");
    expect(valClass(0.3)).toBe("hl-text-danger");
    expect(valClass(0)).toBe("hl-text-danger");
    expect(valClass(-0.1)).toBe("hl-text-danger");
  });
});
