import { describe, expect, it } from "vitest";
import { innerContentWidth, shouldUpdateFitWidth } from "../useFitWidth";

describe("PDF 自适应宽度纯计算", () => {
  it("innerContentWidth：扣除左右 padding 并向下取整；0 宽返回 0", () => {
    expect(innerContentWidth(534.8, 8)).toBe(526);
    expect(innerContentWidth(534, 0)).toBe(534);
    expect(innerContentWidth(0, 8)).toBe(0);
  });

  it("shouldUpdateFitWidth：首次必更新，差值 <2px 不更新避免连续重渲，0 宽忽略", () => {
    expect(shouldUpdateFitWidth(null, 480)).toBe(true);
    expect(shouldUpdateFitWidth(480, 481)).toBe(false);
    expect(shouldUpdateFitWidth(480, 482)).toBe(true);
    expect(shouldUpdateFitWidth(480, 0)).toBe(false);
  });
});
