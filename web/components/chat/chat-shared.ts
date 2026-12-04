/**
 * 对话页共享常量与小工具（ChatScreen / Composer / AnswerParts 共用，无 React 依赖）。
 */

const GUARD_LABEL: Record<string, string> = {   // 死导出清理（R15）：仅 guardLabel 内部消费
  no_citation_found: "回答无引用锚点",
  invalid_citation_removed: "无效引用已剔除",
  llm_unavailable_fallback: "LLM 不可用，已降级为抽取式",
  empty_index: "索引为空",
  compare_scope_refusal: "Compare 范围校验：单篇拒绝转介",
  reader_scope_locked: "Reader 范围锁定：仅精读首篇",
  writer_insufficient_evidence: "Writer 证据池不足，拒写（Evidence-First）",
  viz_scope_refusal: "Viz 范围校验：无选中论文拒绝",
  viz_no_tables: "Viz 数据校验：论文无表格拒绝出图",
  viz_no_numeric_columns: "Viz 数据校验：表格无数值列拒绝出图",
  tool_failure_degraded: "工具失败，已降级为抽取式",
  rerank_degraded: "Rerank 精排失败，降级为融合排序",
  quote_unverified: "部分引文未通过原文比对",
  number_not_in_evidence: "部分数值未在证据中命中",
  semantic_judge_skipped: "语义 judge 跳过（LLM 不可用）",
  semantic_judge_off: "语义 judge 关闭，论断仅过 L1-L3",
  user_stopped: "已手动停止生成",
  aspect_judge_applied: "检索面可答性复核（LLM judge 修正覆盖判定）",
  rerank_not_configured: "Rerank 未配置，融合排序后截断",
};

/** guardrail 标签：精确匹配 + 前缀匹配（graph_error:* / quote_unverified:2 等动态键）。 */
export const guardLabel = (g: string): string => {
  if (GUARD_LABEL[g]) return GUARD_LABEL[g];
  if (g.startsWith("graph_error:")) return `图执行异常：${g.slice("graph_error:".length)}`;
  if (g.startsWith("agent_unready:")) return `Agent 未实装降级：${g.slice("agent_unready:".length)}`;
  if (g.startsWith("quote_unverified:")) return `${g.slice("quote_unverified:".length)} 条引文未通过原文比对`;
  if (g.startsWith("number_not_in_evidence:")) return `${g.slice("number_not_in_evidence:".length)} 条论断数值待核对`;
  if (g.startsWith("compare_coverage_low:"))
    return `对比表命中不足：${g.slice("compare_coverage_low:".length)} 格`;
  if (g.startsWith("compare_conflict:")) return `${g.slice("compare_conflict:".length)} 个维度双侧数值冲突`;
  if (g.startsWith("compare_one_sided:"))
    return `对比单侧风险：叙述仅覆盖 ${g.slice("compare_one_sided:".length)} 篇`;
  if (g.startsWith("partial_answer:"))
    return `部分回答：${g.slice("partial_answer:".length)} 个子问题有据可答，其余如实标注未明确说明`;
  if (g.startsWith("doc_scope_pruned"))
    return "未指定文档：已按相关度自动收窄检索范围";
  return "";
};

export const AGENT_LABEL: Record<string, string> = {
  reader: "Reader · 单篇精读",
  compare: "Compare · 跨文对比",
  graph: "Graph · 图谱综述",
  writer: "Writer · 写作",
  viz: "Viz · 数据出图",
  none: "闲聊应答",
};

/** Agent 选择器项：value 与后端 FORCED_AGENT_VALUES 对齐（五 Agent 全实装）。 */
export const AGENT_OPTIONS: { value: string; label: string; ready: boolean; note?: string }[] = [
  { value: "auto", label: "自动路由", ready: true, note: "按问题类型分派" },
  { value: "reader", label: "Reader", ready: true, note: "单篇精读" },
  { value: "compare", label: "Compare", ready: true, note: "跨文对比" },
  { value: "graph", label: "Graph", ready: true, note: "图谱综述" },
  { value: "writer", label: "Writer", ready: true, note: "写作" },
  { value: "viz", label: "Viz", ready: true, note: "数据出图" },
];

/** 图级失败判定：runner 兜底文本或 graph_error 前缀。 */
export const isFailedFinal = (d: { answer: string; guardrails: string[] }): boolean =>
  d.answer.startsWith("[执行失败") || d.guardrails.some((g) => g.startsWith("graph_error:"));

export const secName = (s: string) => (s === "_front" || !s ? "前言" : s);
