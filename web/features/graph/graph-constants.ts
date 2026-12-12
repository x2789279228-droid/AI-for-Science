/** 图谱展示常量（R14 自 app/graph/page.tsx 逐字迁出）。 */
export const ROLE_BADGE: Record<string, string> = { cornerstone: "基石", peripheral: "边缘衍生" };

/** 节点标签词典（§5.2,可按语料扩充） */
export const LABEL_ABBR = ["LoRA", "GPT-3", "GPT-2", "ViT", "T5", "XLNet", "BERT", "RoBERTa",
  "DeBERTa", "ALBERT", "ELECTRA", "BART", "Longformer", "Big Bird", "Reformer",
  "FlashAttention", "Megatron-LM", "Scaling Laws"];

/** 标题特征 → 通用简称：简称不出现在标题里、LABEL_ABBR 的子串命中够不着的篇目
 *  （ViT / GPT-3 / T5 / UDL / PreLN / Attention），否则只能退化成「前 3 个词」。 */
export const TITLE_LABELS: [RegExp, string][] = [
  [/image is worth 16x16 words/i, "ViT"],
  [/language models are few-shot learners/i, "GPT-3"],
  [/unified text-to-text transformer/i, "T5"],
  [/understanding deep learning/i, "UDL"],
  [/layer normalization in the transformer architecture/i, "PreLN"],
  [/attention is all you need/i, "Attention"],
];

/** 英文标签收尾时剔除的虚词：「Language Models are」不如「Language Models」 */
export const LABEL_TAIL_STOP = new Set(["are", "is", "of", "the", "and", "for", "in", "on", "with",
  "to", "a", "an", "by", "via"]);
