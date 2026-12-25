/** V9 译文保真小标（O2）：读 translation 接口 / t_delta 的 fidelity_ok / fidelity_warnings。
 *
 * 口径：
 * - fidelity_ok === false（有 high 级警告：数字/专名/否定丢失）→ 显示「待核对」小标；
 * - fidelity_ok === true 或 null/undefined（旧行 / 开关关）→ 不显示（不假装检查过，也不误报）。
 * - 警告不阻断交付：小标只是提示，format_ok（占位符校验）仍管译文是否回退原文。 */
import type { FidelityWarning, TranslationEntry } from "@/lib/api";

type FidelityView = Pick<TranslationEntry, "fidelity_ok" | "fidelity_warnings">;

/** 这块译文是否需要「待核对」小标（只看 high 级；fidelity_ok 为 null/undefined 不报）。 */
export function needsFidelityCheck(entry: FidelityView | null | undefined): boolean {
  return entry?.fidelity_ok === false;
}

/** 小标悬浮说明：列出 high 级警告的 detail（没有具体警告时给通用说明）。 */
export function fidelityTip(entry: FidelityView | null | undefined): string {
  const warnings: FidelityWarning[] = (entry?.fidelity_warnings ?? [])
    .filter((w) => w && typeof w === "object");
  const high = warnings.filter((w) => w.severity === "high");
  const picked = high.length ? high : warnings;
  if (!picked.length) return "保真检查未通过：数字/专名/否定可能有丢失或改写，请核对原文";
  return "待核对：" + picked.map((w) => w.detail || w.code).join("；");
}
