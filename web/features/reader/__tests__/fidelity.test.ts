/** O2（修复三轮）：译文保真「待核对」小标纯函数单测。 */
import { describe, expect, it } from "vitest";

import { fidelityTip, needsFidelityCheck } from "../fidelity";

describe("needsFidelityCheck", () => {
  it("fidelity_ok=false（有 high 级警告）→ true", () => {
    expect(needsFidelityCheck({ fidelity_ok: false })).toBe(true);
  });

  it("fidelity_ok=true → false；旧行/开关关（null 或 undefined）→ false（不误报）", () => {
    expect(needsFidelityCheck({ fidelity_ok: true })).toBe(false);
    expect(needsFidelityCheck({ fidelity_ok: null })).toBe(false);
    expect(needsFidelityCheck({})).toBe(false);
    expect(needsFidelityCheck(undefined)).toBe(false);
  });
});

describe("fidelityTip", () => {
  it("优先列 high 级警告的 detail；没有 high 时退回全部警告", () => {
    const tip = fidelityTip({
      fidelity_ok: false,
      fidelity_warnings: [
        { code: "citation_count", detail: "引用键数量不一致", severity: "medium" },
        { code: "number_missing", detail: "110M（源出现 1 次）", severity: "high" },
      ],
    });
    expect(tip).toContain("110M");
    expect(tip).not.toContain("引用键数量不一致");
    const medOnly = fidelityTip({
      fidelity_ok: false,
      fidelity_warnings: [{ code: "citation_count", detail: "引用键数量不一致", severity: "medium" }],
    });
    expect(medOnly).toContain("引用键数量不一致");
  });

  it("没有警告明细时给通用说明；空/异常输入不抛", () => {
    expect(fidelityTip({ fidelity_ok: false })).toContain("保真检查未通过");
    expect(fidelityTip({ fidelity_ok: false, fidelity_warnings: null })).toContain("保真检查未通过");
    expect(fidelityTip(null)).toContain("保真检查未通过");
  });
});
