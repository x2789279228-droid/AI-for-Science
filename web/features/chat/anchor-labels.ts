/**
 * V7 方针：证据卡来源标签 + 表格格子定位（纯映射层，可独立单测）。
 *
 * 后端在每个 anchor 上下发 source_label（caption/vlm_readout/table/formula/text）与
 * has_readout；旧会话回放的锚点没有这些键——此时按 kind 兜底推断（figure→图注，
 * table→表格，formula→公式），其余不出标签（界面不假装知道来源）。
 */

/** 证据来源的最小形状（Anchor 的相关子集，便于单测构造）。 */
export interface AnchorLabelLike {
  source_label?: string;
  has_readout?: boolean;
  kind?: string;
  cell_row?: number;
  cell_col?: number;
  cell_text?: string;
  cell_anchor_fallback?: boolean;
}

/** source_label → 人读标签（后端口径：caption/vlm_readout/table/formula/text）。 */
const SOURCE_LABELS: Record<string, string> = {
  caption: "图注",
  vlm_readout: "模型读数",
  table: "表格",
  formula: "公式",
  text: "正文",
};

/** 旧锚点（无 source_label）按 kind 兜底推断的标签；推不出返回 ""（不出芯片）。 */
const KIND_LABELS: Record<string, string> = {
  figure: "图注",
  table: "表格",
  formula: "公式",
};

/** 证据卡的来源标签：显式 source_label 优先，旧锚点按 kind 兜底，都无则空串。 */
export function sourceLabelOf(a: AnchorLabelLike | null | undefined): string {
  if (!a) return "";
  const explicit = SOURCE_LABELS[a.source_label ?? ""];
  if (explicit) return explicit;
  return KIND_LABELS[a.kind ?? ""] ?? "";
}

/** 含模型读数标记的悬停提示（方针原文口径：读数不作数值依据）。 */
export const READOUT_TIP =
  "含模型读数：数值由模型从图上读出，未经图注或正文佐证时不作数值依据";

/**
 * 表格格子定位行文本；非表格锚点 / 缺格子字段返回 null（不渲染该行）。
 * cell_row/cell_col 是后端 0 基下标（数据行不含表头）→ 界面按人读习惯 +1
 * （「第 1 行」= 第一条数据行）。cell_anchor_fallback 为真时如实改说「格子未精确」。
 */
export function cellLocText(a: AnchorLabelLike | null | undefined): string | null {
  if (!a) return null;
  if (a.cell_anchor_fallback) return "已定位到表格区域（格子未精确）";
  if (a.cell_row == null || a.cell_col == null) return null;
  const where = `第 ${a.cell_row + 1} 行 · 第 ${a.cell_col + 1} 列`;
  return a.cell_text ? `${where}：${a.cell_text}` : where;
}

/** 格子定位行的悬停说明：格子级命中 vs 回退到表格区域，两种口径都要说清。 */
export function cellLocTip(a: AnchorLabelLike | null | undefined): string | undefined {
  if (!a) return undefined;
  return a.cell_anchor_fallback
    ? "后端无格子级坐标：只定位到表格区域，格子未精确"
    : "表格格子级定位（行/列由 compare 解析下发；高亮为表格所在区域）";
}
