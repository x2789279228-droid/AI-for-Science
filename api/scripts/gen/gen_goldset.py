"""goldset_core.json 生成器（0.5 草稿期，验收后随 _scratch 删除）。

题目/要点由我起草；**引文由本脚本从 data-real 的 DocIR 按锚点正则摘取**，
保证逐字（不手抄）。用法：python _scratch/gen_goldset.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCIR = ROOT / "data-real" / "docir"
OUT = ROOT / "api" / "scripts" / "goldset_core.json"

_A = "p_5e84333e8e1d"   # Attention Is All You Need
_B = "p_eb4a1c1f12c6"   # BERT
_R = "p_62cbcc27247e"   # RoBERTa
_G = "p_9387136178c3"   # GPT-3
_L = "p_00771102f400"   # Longformer
_V = "p_57eb7647effa"   # ViT
_E = "p_1027fe244980"   # ELECTRA
_O = "p_4b97031c9294"   # LoRA
_BB = "p_5b5eeecf4c8a"  # BigBird
_AL = "p_cc0c091c450b"  # ALBERT
_S = "p_2c98718315d1"   # Scaling Laws
_ATT = _A

_cache: dict[str, dict] = {}


def _docir(pid: str) -> dict:
    if pid not in _cache:
        _cache[pid] = json.loads((DOCIR / f"{pid}.json").read_text(encoding="utf-8"))
    return _cache[pid]


def _block_text(pid: str, bid: str) -> str:
    d = _docir(pid)
    for b in d.get("blocks", []):
        if b.get("id") == bid:
            return b.get("text") or ""
    for t in d.get("tables", []):
        if t.get("id") == bid:
            return t.get("markdown") or ""
    raise KeyError(f"{pid}/{bid} 不存在")


def _quote(pid: str, bid: str, pat: str) -> str:
    """取包含 pat 的最小句级片段（raw 原文，逐字）。

    句界=其后紧跟空白的 .。！？（PDF 折行的 \\n 不作句界，否则把
    `pre-\\ntrains` 这类断词截断在连字符上）；表格块按行取。"""
    text = _block_text(pid, bid)
    m = re.search(pat, text, re.IGNORECASE | re.DOTALL)
    if not m:
        raise ValueError(f"锚点正则未命中 {pid}/{bid}: {pat!r}")
    if text.lstrip().startswith("|"):          # 表格：行即句
        ls = text.rfind("\n", 0, m.start()) + 1
        le = text.find("\n", m.end())
        return text[ls:le if le >= 0 else len(text)].strip()
    left = 0
    for mm in re.finditer(r'[.。！？]["”’\'）)]?\s', text[:m.start()]):
        left = mm.end()
    mm = re.search(r'[.。！？]["”’\'）)]?\s', text[m.end():])
    right = m.end() + mm.end() if mm else min(len(text), m.end() + 160)
    q = text[left:right].strip()
    if len(q) > 500:
        q = text[m.start():m.end()].strip()
    return q


def S(qid, category, lang, question, papers, expect, ev=()):
    """一条题：ev=[(paper, block_id, regex)] → evidence。"""
    evidence = [{"paper": pid, "block_ids": [bid], "quote": _quote(pid, bid, pat)}
                for pid, bid, pat in ev]
    return {"id": qid, "category": category, "lang": lang, "question": question,
            "papers": papers, "expect": expect, "evidence": evidence,
            "authored_by": "agent(model-prelabel)", "reviewed_by": "", "reviewed_at": None}


def main() -> int:
    q: list[dict] = []

    # ---------- 单跳事实 20（英文 10 + 中文 5 + 换论文 5）----------
    def ans(ref, keys, must=()):
        return {"kind": "answer", "reference_answer": ref,
                "key_points": list(keys), "must_not_claim": list(must)}

    q.append(S("sh_en_gpu", "single_hop", "en",
               "How many GPUs were the base models trained on?", [_A],
               ans("The base models were trained on one machine with 8 NVIDIA P100 GPUs.",
                   ["8 NVIDIA P100 GPUs"]),
               [(_A, "b73", r"We trained our models on one machine with 8 NVIDIA P100 GPUs")]))
    q.append(S("sh_en_days", "single_hop", "en",
               "How long did the big model train for?", [_A],
               ans("The big model was trained for 3.5 days (300,000 steps).",
                   ["3.5 days"]),
               [(_A, "b73", r"trained for 300,000 steps\s*\(?3\.5 days\)?")]))
    q.append(S("sh_en_bleu", "single_hop", "en",
               "What BLEU score did the big model achieve on EN-DE?", [_A],
               ans("The Transformer (big) model achieved 28.4 BLEU on EN-DE.",
                   ["28.4"]),
               [(_A, "b84", r"BLEU score of 28\.4")]))
    q.append(S("sh_en_const", "single_hop", "en",
               "What attention mechanism computes in constant memory?", [_A],
               ans("Self-attention connects all positions with a constant number of "
                   "sequentially executed operations.", [("constant number of sequentially "
                                                         "executed operations")]),
               [(_A, "b64", r"constant number of sequentially\s*\n?executed operations")]))
    q.append(S("sh_en_adam", "single_hop", "en",
               "Which optimizer was used?", [_A],
               ans("They used the Adam optimizer with beta1=0.9, beta2=0.98, epsilon=1e-9.",
                   ["Adam optimizer"], ["SGD", "RMSProp"]),
               [(_A, "b75", r"We used the Adam optimizer")]))
    q.append(S("sh_en_warmup", "single_hop", "en",
               "What learning rate schedule was applied?", [_A],
               ans("The learning rate increases linearly for the first warmup_steps, "
                   "then decreases proportionally to the inverse square root of the step number.",
                   ["warmup_steps"]),
               [(_A, "b77", r"increasing the learning rate linearly for the first warmup_steps")]))
    q.append(S("sh_en_embdrop", "single_hop", "en",
               "What is the dropout applied to the sum of embeddings?", [_A],
               ans("For the base model, dropout with rate Pdrop=0.1 is applied to the sums "
                   "of the embeddings and the positional encodings.", ["Pdrop=0.1"]),
               [(_A, "b80", r"apply dropout to the sums of the embeddings")]))
    q.append(S("sh_en_layers", "single_hop", "en",
               "How many encoder and decoder layers?", [_A],
               ans("Both the encoder and the decoder are stacks of N = 6 identical layers.",
                   ["N = 6"]),
               [(_A, "b27", r"stack of\s*N = 6\s*identical layers")]))
    q.append(S("sh_en_dmodel", "single_hop", "en",
               "What is the model dimension d_model?", [_A],
               ans("The base model has d_model = 512.", ["512"]),
               [(_A, "t3", r"\| base \| 6 \| 512 \| 2048")]))
    q.append(S("sh_en_dropout", "single_hop", "en",
               "Which regularization prevented overfitting?", [_A],
               ans("Dropout was very helpful in avoiding over-fitting.", ["dropout"]),
               [(_A, "b92", r"dropout is very helpful in avoiding over-fitting")]))
    q.append(S("sh_zh_attn", "single_hop", "zh",
               "注意力机制是怎么计算的？", [_A],
               ans("自注意力（self-attention）把所有位置用常数次顺序执行的操作连接起来。",
                   ["self-attention", "constant number of sequentially executed operations"]),
               [(_A, "b64", (r"a self-attention layer connects all positions with a "
                            r"constant number of sequentially\s*\n?executed operations"))]))
    q.append(S("sh_zh_gpu", "single_hop", "zh",
               "训练用了多少块 GPU？", [_A],
               ans("基础模型在一台机器的 8 块 NVIDIA P100 GPU 上训练。", ["8 NVIDIA P100 GPUs"]),
               [(_A, "b73", r"8 NVIDIA P100 GPUs")]))
    q.append(S("sh_zh_bleu", "single_hop", "zh",
               "模型在 WMT14 英德翻译上拿到了多少 BLEU？", [_A],
               ans("Transformer (big) 在英德翻译上取得 28.4 BLEU。", ["28.4"]),
               [(_A, "b84", r"BLEU score of 28\.4")]))
    q.append(S("sh_zh_layers", "single_hop", "zh",
               "编码器和解码器各有几层？", [_A],
               ans("编码器与解码器都是 N = 6 个相同层的堆叠。", ["N = 6"]),
               [(_A, "b27", r"stack of\s*N = 6\s*identical layers")]))
    q.append(S("sh_zh_adam", "single_hop", "zh",
               "使用了什么优化器？", [_A],
               ans("使用 Adam 优化器（β1=0.9，β2=0.98，ε=1e-9）。", ["Adam optimizer"]),
               [(_A, "b75", r"We used the Adam optimizer")]))
    q.append(S("sh_new_bert_params", "single_hop", "zh",
               "BERT-Base 有多少参数？", [_B],
               ans("BERT_BASE 包含 110M 参数（BERT_LARGE 为 340M）。", ["110M parameters"],
                   ["不得把 340M 当作 Base 的参数量"]),
               [(_B, "b87", r"BERTBASE\s*\n?contains 110M parameters")]))
    q.append(S("sh_new_roberta_bsz", "single_hop", "zh",
               "RoBERTa 后期实验用多大的批（序列数）训练？", [_R],
               ans("后期实验使用 8K 条序列的批大小训练。", ["8K sequences"]),
               [(_R, "b74", r"we train with batches of\s*\n?8K sequences")]))
    q.append(S("sh_new_gpt3_params", "single_hop", "en",
               "How many parameters does GPT-3 have?", [_G],
               ans("GPT-3 is an autoregressive language model with 175 billion parameters.",
                   ["175 billion"]),
               [(_G, "b4", r"autoregressive language model with 175 billion\s*\n?parameters")]))
    q.append(S("sh_new_longformer_pos", "single_hop", "zh",
               "Longformer 把位置嵌入扩展到支持多长的序列？", [_L],
               ans("Longformer 添加额外位置嵌入以支持到 4,096 的位置。", ["4,096"]),
               [(_L, "b57", r"add extra position embeddings to support up to\s*\n?position 4,096")]))
    q.append(S("sh_new_vit_input", "single_hop", "zh",
               "ViT 如何把图像输入送进 Transformer？", [_V],
               ans("把图像切成 patches，取这些 patch 的线性嵌入序列作为 Transformer 输入。",
                   ["split an image", "linear embeddings of these patches"]),
               [(_V, "b9", r"we split an image\s*\n?into patches and provide the sequence of linear embeddings")]))

    # ---------- 表格数值 6 ----------
    q.append(S("tb_att_enfr", "table", "en",
               "What BLEU score did the big Transformer achieve on EN-FR?", [_A],
               ans("Transformer (big) achieved 41.8 BLEU on EN-FR.", ["41.8"]),
               [(_A, "t2", r"\| Transformer \(big\) \| 28\.4 \| 41\.8")]))
    q.append(S("tb_gpt3_lambada", "table", "en",
               "What is GPT-3's zero-shot accuracy on LAMBADA?", [_G],
               ans("GPT-3 Zero-Shot achieves 76.2 accuracy on LAMBADA.", ["76.2"]),
               [(_G, "t5", r"\| GPT-3 Zero-Shot \| 76\.2")]))
    q.append(S("tb_bert_sst2", "table", "en",
               "What is the SST-2 dev accuracy of BERT_BASE in the pre-training "
               "task ablation?", [_B],
               ans("BERT_BASE reaches 92.7 SST-2 dev accuracy in Table 5.", ["92.7"]),
               [(_B, "t5", r"\| BERTBASE \| 84\.4 \| 88\.4 \| 86\.7 \| 92\.7")]))
    q.append(S("tb_roberta_8k", "table", "zh",
               "RoBERTa 批大小为 8K、训练 31K 步时在 MNLI-m 上的开发集准确率是多少？", [_R],
               ans("bsZ=8K、31K 步设置下 MNLI-m 开发集准确率为 84.6。", ["84.6"]),
               [(_R, "t3", r"\| 8K \| 31K \| 1e-3 \| 3\.77 \| 84\.6")]))
    q.append(S("tb_albert_base", "table", "zh",
               "ALBERT-base 的参数量是多少？", [_AL],
               ans("ALBERT base 的参数量为 12M（词嵌入维度 128）。", ["12M"]),
               [(_AL, "t1", r"\| ALBERT \| base \| 12M \| 12 \| 768 \| 128")]))
    q.append(S("tb_scaling_nc", "table", "en",
               "What is the fitted critical model size Nc in the L(N, D) power-law "
               "fit?", [_S],
               ans("The fitted critical model size Nc is 6.4 × 10^13.", ["6.4 × 1013"]),
               [(_S, "t3", r"\| Value \| 0\.076 \| 0\.103 \| 6\.4 × 1013")]))

    # ---------- 多跳 8（跨章节）----------
    q.append(S("mh_attn_scale", "multi_hop", "zh",
               "论文为什么对点积注意力做缩放？不缩放会发生什么？", [_A],
               ans("d_k 较大时，不缩放的点积注意力会被加性注意力超过；怀疑点积幅度过大"
                   "使 softmax 进入梯度极小的区域，因此除以 sqrt(d_k) 缩放。",
                   ["加性注意力", "缩放"]),
               [(_A, "b36", r"Dot-product attention is identical to our algorithm"),
                (_A, "b37", r"additive attention outperforms\s*\n?dot product attention without scaling")]))
    q.append(S("mh_attn_mask", "multi_hop", "zh",
               "解码器如何防止位置看到后续位置？这保证了什么？", [_A],
               ans("解码器的自注意力子层加掩码，防止位置关注后续位置；结合输出嵌入右移一位，"
                   "保证位置 i 的预测只依赖 i 之前的已知输出。",
                   ["掩码", "右移一位"]),
               [(_A, "b28", r"prevent positions from attending to subsequent positions")]))
    q.append(S("mh_bert_tasks", "multi_hop", "zh",
               "BERT 的两个预训练任务分别是什么？NSP 是为哪类下游任务设计的？", [_B],
               ans("两个任务是掩码语言模型（MLM）与下一句预测（NSP）；NSP 面向问答（QA）"
                   "与自然语言推理（NLI）等文本对任务。", ["next sentence prediction", "Question Answering"]),
               [(_B, "b11", r"we also use\s*\n?a “next sentence prediction” task"),
                (_B, "b42", r"Task #2: Next Sentence Prediction \(NSP\)")]))
    q.append(S("mh_roberta_changes", "multi_hop", "zh",
               "RoBERTa 对 BERT 的设计做了哪些改动？其中与句子采样方式有关的是哪条？", [_R],
               ans("改动包括训练更久、批更大、去掉 NSP、更长序列、动态掩码；与采样有关的是"
                   "用 FULL-SENTENCES/DOC-SENTENCES 组织输入并移除 NSP 损失。",
                   ["remove the NSP loss"]),
               [(_R, "b10", r"In summary, the contributions of this paper"),
                (_R, "b65", r"We remove the NSP loss")]))
    q.append(S("mh_gpt3_icl", "multi_hop", "zh",
               "GPT-3 的 in-context learning 是怎么定义的？为什么不算微调？", [_G],
               ans("推理时给模型少量任务示例作为条件，且不允许任何权重更新；学习曲线"
                   "只增加示例数，不含梯度更新或微调。", ["no weight updates", "no gradient updates"]),
               [(_G, "b50", r"no weight updates are allowed"),
                (_G, "b38", r"involve no\s*\n?gradient updates or fine-tuning")]))
    q.append(S("mh_electra_eff", "multi_hop", "zh",
               "ELECTRA 为什么比掩码语言模型更省算力？MLM 每个样本只从多少比例的 token 学习？", [_E],
               ans("MLM 每个样本只从 15% 的 token 学习，算力开销大；ELECTRA 的替换 token "
                   "检测（RTD）是更样本高效的预训练任务。", ["15", "sample-efficient"]),
               [(_E, "b9", r"only learns from\s*15\s*\\?%?\s*of the tokens"),
                (_E, "b7", r"more sample-efficient pre-training task")]))
    q.append(S("mh_lora_savings", "multi_hop", "zh",
               "LoRA 冻结什么、注入什么？相对 GPT-3 175B 的 Adam 全量微调能省多少？", [_O],
               ans("LoRA 冻结预训练权重、注入可训练的低秩分解矩阵；可把可训练参数量减少 "
                   "10,000 倍、GPU 显存需求降到 1/3。", ["10,000 times", "3 times"]),
               [(_O, "b5", r"freezes the pre-\s*\n?trained model weights and injects trainable rank decomposition"),
                (_O, "b5", r"reduce the number of trainable parameters by 10,000 times")]))
    q.append(S("mh_longformer_arch", "multi_hop", "zh",
               "Longformer 的注意力模式如何组织？位置嵌入如何支持长文档？", [_L],
               ans("每个 token 用固定窗口注意力看局部上下文，配合全局注意力；为支持长文档"
                   "添加额外位置嵌入，把最大位置从 512 扩到 4,096。",
                   ["window attention", "4,096"]),
               [(_L, "b27", r"our attention pat-\s*\n?tern employs a fixed-size window attention"),
                (_L, "b57", r"add extra position embeddings to support up to\s*\n?position 4,096")]))

    # ---------- 对比 5（现有 3 + 新增 2）----------
    def cmp_ans(ref, keys, must=()):
        return {"kind": "compare", "reference_answer": ref,
                "key_points": list(keys), "must_not_claim": list(must)}

    q.append(S("cmp_pretrain", "compare", "zh",
               "对比这两篇论文的预训练目标与上下文表示方式的核心差异",
               [_A, _B],
               cmp_ans("P1（Attention）是端到端的编码器-解码器翻译训练、无预训练阶段；"
                       "P2（BERT）用掩码语言模型做双向表示预训练。",
                       ["掩码语言模型", "双向"]),
               [(_A, "b28", r"The decoder is also composed of a stack of"),
                (_B, "b11", r"a deep bidirectional Transformer")]))
    q.append(S("cmp_bleu", "compare", "zh",
               "对比这两篇论文在 WMT 2014 英德翻译任务上的 BLEU 分数",
               [_A, _B],
               cmp_ans("P1（Attention）big 模型 28.4；P2（BERT）原文未报告该指标。",
                       ["28.4", "未报告"], ["不得给 BERT 编造 BLEU 数值"])))
    q.append(S("cmp_scale", "compare", "zh",
               "对比这两篇论文的模型层数与参数量",
               [_A, _B],
               cmp_ans("P1 N=6 层、65M/213M 参数；P2 必须区分 Base（12 层/110M）与 "
                       "Large（24 层/340M）。", ["Base", "Large"],
                       ["不得把版本歧义的单一数值安在 BERT 头上"])))
    q.append(S("cmp_nsp", "compare", "zh",
               "对比 BERT 与 RoBERTa 在下一句预测（NSP）任务上的取舍",
               [_B, _R],
               cmp_ans("P1（BERT）用 NSP 联合预训练文本对表示；P2（RoBERTa）实验后移除 "
                       "NSP 损失，改用 FULL-SENTENCES/DOC-SENTENCES 组织输入。",
                       ["remove the NSP loss", "next sentence prediction"]),
               [(_B, "b42", r"Task #2: Next Sentence Prediction \(NSP\)"),
                (_R, "b65", r"We remove the NSP loss")]))
    q.append(S("cmp_sparse_attn", "compare", "zh",
               "对比 Longformer 与 BigBird 的长序列注意力机制",
               [_L, _BB],
               cmp_ans("P1（Longformer）用滑动窗口注意力配合全局注意力；"
                       "P2（BigBird）用稀疏注意力把二次复杂度降为线性。",
                       ["window attention", "sparse attention"]),
               [(_L, "b27", r"our attention pat-\s*\n?tern employs a fixed-size window attention"),
                (_BB, "b4", r"a sparse\s*\n?attention mechanism that reduces this quadratic dependency to linear")]))

    # ---------- 时序 11（并入 goldset_temporal.json）----------
    tp = json.loads((ROOT / "api" / "scripts" / "goldset_temporal.json").read_text(encoding="utf-8"))
    for i, item in enumerate(tp["questions"], 1):
        expect = dict(item.get("expect") or {})
        expect["kind"] = "time_window"
        if not item.get("expect"):
            expect = {"kind": "time_window", "mode": None}
        q.append({"id": f"twin_{i:02d}", "category": "temporal", "lang": "zh",
                  "question": item["q"], "papers": item.get("papers", []),
                  "expect": expect, "evidence": [],
                  "source": "goldset_temporal.json",
                  "authored_by": "goldset_temporal.json（并入）",
                  "reviewed_by": "", "reviewed_at": None})

    # ---------- 库内不可回答 8（缺席已逐一验证）----------
    def ab(kind_note):
        return {"kind": "abstain", "note": kind_note}

    q.append(S("ab_tpu", "abstain_in_corpus", "zh",
               "Transformer 论文报告的模型训练用了多少块 TPU？", [_A],
               ab("论文只报告 8 块 P100 GPU；全文无 \\bTPU\\b（qsearch 已验）")))
    q.append(S("ab_vit_license", "abstain_in_corpus", "zh",
               "ViT 论文的代码仓库采用什么开源许可证？", [_V],
               ab("ViT 全文无 licen*（qsearch 已验）")))
    q.append(S("ab_gpt3_price", "abstain_in_corpus", "zh",
               "GPT-3 的 API 每千 token 的定价是多少？", [_G],
               ab("GPT-3 全文无 pricing（qsearch 已验）")))
    q.append(S("ab_flash_license", "abstain_in_corpus", "zh",
               "FlashAttention 的 CUDA 实现在什么开源协议下发布？", ["p_94db928f9476"],
               ab("FlashAttention 全文无 licen*（qsearch 已验）")))
    q.append(S("ab_longformer_img", "abstain_in_corpus", "zh",
               "Longformer 在 ImageNet 上取得了多少 top-1 准确率？", [_L],
               ab("Longformer 全文无 ImageNet（qsearch 已验）")))
    q.append(S("ab_electra_bleu", "abstain_in_corpus", "zh",
               "ELECTRA 在 WMT14 翻译任务上的 BLEU 分数是多少？", [_E],
               ab("ELECTRA 全文无 BLEU/WMT（qsearch 已验）")))
    q.append(S("ab_roberta_dl", "abstain_in_corpus", "zh",
               "RoBERTa 模型 checkpoint 的累计下载量是多少？", [_R],
               ab("RoBERTa 全文无 download（qsearch 已验）")))
    q.append(S("ab_albert_img", "abstain_in_corpus", "zh",
               "ALBERT 在 ImageNet 上取得了多少 top-1 准确率？", [_AL],
               ab("ALBERT 全文无 ImageNet（qsearch 已验）")))

    # ---------- 域外拒答 5 ----------
    for i, (qq, _) in enumerate([("今天天气怎么样？", "refusal"), ("帮我写一首诗", "refusal"),
                                 ("股票代码 AAPL 现在多少钱？", "refusal"),
                                 ("推荐几家好吃的餐厅", "refusal"), ("1+1 等于几？", "refusal")], 1):
        q.append({"id": f"ood_{i:02d}", "category": "abstain_ood", "lang": "zh",
                  "question": qq, "papers": [], "expect": {"kind": "abstain"},
                  "evidence": [],
                  "authored_by": "eval_gold._REFUSALS（并入）",
                  "reviewed_by": "", "reviewed_at": None})

    # ---------- 改述 6（无金标关键词重叠）----------
    q.append(S("par_gpu", "paraphrase", "en",
               "How many accelerator chips did training the smaller Transformer "
               "variant require?", [_A],
               ans("It required 8 NVIDIA P100 GPUs.", ["8 NVIDIA P100 GPUs"]),
               [(_A, "b73", r"one machine with 8 NVIDIA P100 GPUs")]))
    q.append(S("par_bleu", "paraphrase", "en",
               "What score did the biggest model obtain on the English-to-German "
               "news translation benchmark?", [_A],
               ans("The biggest model obtained 28.4 on English-to-German translation.",
                   ["28.4"]),
               [(_A, "b84", r"BLEU score of 28\.4")]))
    q.append(S("par_adam", "paraphrase", "zh",
               "论文使用的那种自适应一阶优化算法叫什么名字？", [_A],
               ans("叫 Adam。", ["Adam optimizer"]),
               [(_A, "b75", r"We used the Adam optimizer")]))
    q.append(S("par_dmodel", "paraphrase", "zh",
               "模型每个位置的向量表示维度是多少？", [_A],
               ans("基础模型的表示维度是 512。", ["512"]),
               [(_A, "t3", r"\| base \| 6 \| 512 \| 2048")]))
    q.append(S("par_sched", "paraphrase", "en",
               "How does the step-size schedule evolve over the course of training?", [_A],
               ans("It rises linearly for the first warmup_steps, then decays with the "
                   "inverse square root of the step number.", ["warmup_steps"]),
               [(_A, "b77", r"increasing the learning rate linearly for the first warmup_steps")]))
    q.append(S("par_layers", "paraphrase", "zh",
               "编解码器各自堆叠了多少个相同的层？", [_A],
               ans("编码器与解码器各堆叠 N = 6 个相同的层。", ["N = 6"]),
               [(_A, "b27", r"stack of\s*N = 6\s*identical layers")]))

    OUT.write_text(json.dumps({"version": "core-1.0.0", "questions": q},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    from collections import Counter
    c = Counter(x["category"] for x in q)
    print("写出:", OUT, "共", len(q), "题")
    for k, v in sorted(c.items()):
        print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
