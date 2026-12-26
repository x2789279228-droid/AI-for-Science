#!/usr/bin/env python
"""构造 V9 收口的两份金标（留出对齐集 + 保真告警挑战集）。

两份都是 **agent 构造的合成数据**：原文句子与"译文"由 ZCode 会话（GLM）按类别规则写出，
真值由构造方式给定——不是人工标注，也不是模型对真实译文的判断；这一点原样写进 JSON 的
label_source，供验收时核对证据等级。

留出集划法（不得用留出集调参）：
- DP 句级对齐（align_sentences）在一轮开发时用的是 goldset_translation_align.json（25 块，
  模型标注）；本轮算法未改动。本集在其定稿**之后**按类别配额重新构造，构造者与调参者同是
  agent，但构造时只按「类别 → 真值映射」规则写句子，不参照对齐实现的任何行为；评测跑通后
  未按结果回改任何句子或映射。
- 类别配额：1:1 ×9、1:2 拆分 ×4、2:1 合并 ×3、漏译 ×4、混合（拆分+合并+漏译）×4，
  共 24 块；映射（英文句序号 → 中文句序号列表，空列表 = 漏译）逐块手写，
  由本脚本按 eval_translation_align 的参考切分（split_src / split_dst）校验：
  参考句数必须与映射覆盖的句数一致（构造期自检，防的是"句子切不开"的构造错误，
  不看也不改对齐结果）。

保真挑战集（对抗样例）的类别与真值：
- number_changed 数字被改（应告警）＋等价写法对照（不应告警）；
- unit_conversion 单位换算：同一量的合法换算（不应告警）与换算掩盖篡改（应告警）；
- negation_flipped 否定被翻转（应告警）＋否定保留的改写（不应告警）；
- term_swapped 术语被换（应告警）＋术语保留（不应告警）；
- sentence_omitted 漏译整句（应告警）；
- subject_object_swapped 主客体对调（应告警；规则法按设计只查数字/否定/实体/引用/术语，
  预计检不出——单列为能力外缺口，不进范围线 P/R）。
expected = flag（应告警）/ clean（不应告警）由构造方式给定。

用法：cd api && python scripts/build_goldset_v9.py   （幂等，覆写两份 JSON）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "api" / "scripts"

# ---------------------------------------------------------------------------
# 一、留出对齐集：每块 (类别, 英文句列表, 中文句列表, 映射)
# 映射：英文句序号(1 基) → 对应中文句序号列表(1 基)；空列表 = 该句漏译。
# 中文句列表按译文顺序给出；合并句在映射里指向同一条中文句。
# ---------------------------------------------------------------------------

_HOLDOUT = [
    # ---- 1:1（9 块）----
    ("one_to_one", [
        "Self-attention computes pairwise interactions between all positions in parallel.",
        "The base model contains 65 million parameters and 12 layers.",
        "Training runs for 100k steps with a batch size of 256.",
        "We evaluate the model on four translation benchmarks.",
        "The final checkpoint achieves 28.4 BLEU on WMT14.",
        "Ablations confirm that every component contributes.",
    ], [
        "自注意力并行地计算所有位置之间的两两交互。",
        "基础模型包含 6500 万参数和 12 层。",
        "训练以 256 的批量大小运行 10 万步。",
        "我们在四个翻译基准上评估该模型。",
        "最终权重在 WMT14 上取得 28.4 BLEU。",
        "消融实验证实每个组件都有贡献。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5], 6: [6]}),
    ("one_to_one", [
        "Pre-training on raw text removes the need for manual annotation.",
        "The corpus contains 3 billion words collected from books and web pages.",
        "We mask 15% of the tokens during training.",
        "The masked language modeling objective recovers the hidden tokens.",
        "Fine-tuning on downstream tasks takes less than one day on a single GPU.",
    ], [
        "在原始文本上预训练免除了人工标注的需要。",
        "语料包含从书籍和网页收集的 30 亿词。",
        "训练时我们遮蔽 15% 的词元。",
        "掩码语言建模目标恢复被隐藏的词元。",
        "在下游任务上微调在单块 GPU 上用时不到一天。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5]}),
    ("one_to_one", [
        "Layer normalization stabilizes the hidden states of deep networks.",
        "Without it, training diverges after roughly 2k steps.",
        "We place normalization before the residual addition.",
        "This ordering improves convergence speed by 1.4 times.",
        "Gradient clipping at 1.0 further reduces spikes.",
        "The final loss reaches 1.02 on the validation split.",
    ], [
        "层归一化稳定了深层网络的隐状态。",
        "没有它，训练在大约 2000 步后发散。",
        "我们把归一化放在残差相加之前。",
        "这种顺序把收敛速度提高 1.4 倍。",
        "把梯度裁剪到 1.0 进一步减少了尖峰。",
        "最终损失在验证集上达到 1.02。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5], 6: [6]}),
    ("one_to_one", [
        "Vision transformers split each image into fixed-size patches.",
        "A 224 by 224 image yields 196 patches of size 16.",
        "Each patch is linearly embedded into a 768 dimensional vector.",
        "Positional embeddings encode the spatial order of patches.",
        "Pre-trained on ImageNet, the model transfers well to other datasets.",
    ], [
        "视觉变换器把每张图像切成固定大小的图块。",
        "一张 224×224 的图像产生 196 个大小为 16 的图块。",
        "每个图块被线性嵌入为 768 维向量。",
        "位置编码记录图块的空间顺序。",
        "在 ImageNet 上预训练后，该模型能很好地迁移到其他数据集。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5]}),
    ("one_to_one", [
        "Reinforcement learning from human feedback aligns language models with preferences.",
        "Annotators rank pairs of candidate responses.",
        "The reward model is trained on 33k comparisons.",
        "Policy optimization then maximizes the learned reward.",
        "KL regularization keeps the policy close to the initial model.",
        "Human evaluators prefer the aligned model in 71% of trials.",
    ], [
        "基于人类反馈的强化学习让语言模型与人类偏好对齐。",
        "标注员对成对的候选回答进行排序。",
        "奖励模型在 3.3 万次比较上训练。",
        "策略优化随后最大化学到的奖励。",
        "KL 正则让策略贴近初始模型。",
        "人类评估者在 71% 的试验中偏好对齐后的模型。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5], 6: [6]}),
    # ---- 1:2 拆分（4 块）----
    ("split_1_2", [
        "The encoder stacks six identical blocks with residual connections.",
        "Each block contains a multi-head attention layer and a feed-forward network.",
        "Attention heads number eight in every layer.",
        "The hidden size is 512 throughout.",
        "Dropout of 0.1 is applied to every sublayer.",
        "Weights are shared between the embedding and the output projection.",
    ], [
        "编码器堆叠六个带残差连接的相同模块。",
        "每个模块包含一个多头注意力层。",
        "还有一个前馈网络。",
        "每一层的注意力头数是八个。",
        "隐层大小始终是 512。",
        "每个子层都施加 0.1 的 dropout。",
        "嵌入层与输出投影共享权重。",
    ], {1: [1], 2: [2, 3], 3: [4], 4: [5], 5: [6], 6: [7]}),
    ("split_1_2", [
        "Scaling laws relate model quality to compute, data and parameters.",
        "Kaplan et al. fit power laws across seven orders of magnitude.",
        "Loss falls as a power of compute with an exponent near 0.05.",
        "Larger models are more sample efficient.",
        "We train models from 10 million to 10 billion parameters.",
    ], [
        "缩放定律把模型质量与算力联系起来。",
        "数据和参数也必须同步增长。",
        "Kaplan 等人拟合了跨越七个数量级的幂律。",
        "损失随算力的幂下降，幂指数接近 0.05。",
        "更大的模型样本效率更高。",
        "我们训练从 1000 万到 100 亿参数的模型。",
    ], {1: [1, 2], 2: [3], 3: [4], 4: [5], 5: [6]}),
    ("split_1_2", [
        "Tokenization affects both vocabulary size and sequence length.",
        "Byte pair encoding merges frequent character pairs.",
        "A vocabulary of 50k tokens balances coverage and cost.",
        "Long documents are truncated to 1024 tokens during pre-training.",
        "Sliding windows recover some of the lost context.",
        "Evaluation always uses untruncated inputs.",
    ], [
        "分词方式同时影响词表大小和序列长度。",
        "字节对编码合并频繁出现的字符对。",
        "5 万词元的词表平衡了覆盖率和开销。",
        "预训练时长文档被截断到 1024 个词元。",
        "超出部分被直接丢弃。",
        "滑窗找回了一部分丢失的上下文。",
        "评测一律使用未截断的输入。",
    ], {1: [1], 2: [2], 3: [3], 4: [4, 5], 5: [6], 6: [7]}),
    ("split_1_2", [
        "Curriculum learning orders training examples from easy to hard.",
        "Early training uses short sequences of 64 tokens.",
        "The schedule mixes in harder examples after 50k steps.",
        "Sample weights decay as difficulty rises.",
        "Final convergence improves by 3% over random ordering.",
        "The gains persist across three model sizes.",
    ], [
        "课程学习把训练样本从易到难排序。",
        "训练早期使用 64 词元的短序列。",
        "难度随后逐步提高。",
        "调度在 5 万步后混入更难的样本。",
        "样本权重随难度上升而衰减。",
        "最终收敛比随机顺序提高 3%。",
        "提升在小数据集上更明显。",
        "增益在三种模型规模上都保持。",
    ], {1: [1], 2: [2, 3], 3: [4], 4: [5], 5: [6, 7], 6: [8]}),
    # ---- 2:1 合并（3 块）----
    ("merge_2_1", [
        "The attention mechanism scores every key against the query.",
        "Values are weighted by the normalized scores.",
        "Multi-head attention runs eight such operations in parallel.",
        "Each head uses a 64 dimensional projection.",
        "Head outputs are concatenated and projected back.",
        "This costs the same compute as one full attention.",
    ], [
        "注意力机制用查询给每个键打分，并按归一化后的得分加权求和。",
        "多头注意力并行运行八个这样的操作。",
        "每个头使用 64 维投影。",
        "各头的输出拼接后投影回原维度。",
        "这与一次完整注意力的算力开销相同。",
    ], {1: [1], 2: [1], 3: [2], 4: [3], 5: [4], 6: [5]}),
    ("merge_2_1", [
        "Positional encodings inject order information.",
        "Sinusoidal encodings require no learned parameters.",
        "Learned absolute encodings outperform them slightly.",
        "Relative encodings generalize to longer sequences.",
        "We adopt rotary embeddings in all experiments.",
    ], [
        "位置编码注入顺序信息。",
        "正弦位置编码不需要学习参数。",
        "可学习的绝对位置编码略优于正弦编码，而相对位置编码能泛化到更长序列。",
        "所有实验都采用旋转位置编码。",
    ], {1: [1], 2: [2], 3: [3], 4: [3], 5: [4]}),
    ("merge_2_1", [
        "Beam search keeps the k most likely partial hypotheses.",
        "We set k to 4 for all translation runs.",
        "Length penalties discourage overly short outputs.",
        "Coverage penalties discourage omissions.",
        "We tune both on the dev set.",
        "Decoding stops when all beams emit the end symbol.",
    ], [
        "束搜索保留概率最高的 k 个部分假设，所有翻译运行都把 k 设为 4。",
        "长度惩罚抑制过短的输出。",
        "覆盖惩罚抑制漏译，两者都在开发集上调定。",
        "当所有束都输出终止符号时解码停止。",
    ], {1: [1], 2: [1], 3: [2], 4: [3], 5: [3], 6: [4]}),
    # ---- 漏译（4 块）----
    ("omission", [
        "The optimizer uses Adam with beta1 of 0.9.",
        "Beta2 is set to 0.98 for stability.",
        "The learning rate warms up over 4k steps.",
        "After the warmup it decays proportionally to inverse sqrt of the step.",
        "Weight decay of 0.01 applies to all matrices.",
        "Gradients are clipped at a global norm of 1.0.",
    ], [
        "优化器使用 beta1 为 0.9 的 Adam。",
        "beta2 设为 0.98 以保证稳定。",
        "预热之后学习率按步数的平方根倒数衰减。",
        "0.01 的权重衰减作用于所有矩阵。",
        "梯度按全局范数 1.0 裁剪。",
    ], {1: [1], 2: [2], 3: [], 4: [3], 5: [4], 6: [5]}),
    ("omission", [
        "Distillation transfers knowledge from a large teacher to a small student.",
        "The teacher produces soft targets over the full vocabulary.",
        "Temperature softens the target distribution.",
        "A temperature of 4 works best in our runs.",
        "The student recovers 97% of the teacher's accuracy.",
    ], [
        "蒸馏把知识从大教师模型转移到小学生模型。",
        "温度参数软化目标分布。",
        "在我们的实验中温度取 4 效果最好。",
        "学生模型恢复了教师模型 97% 的准确率。",
    ], {1: [1], 2: [], 3: [2], 4: [3], 5: [4]}),
    ("omission", [
        "Quantization maps floating point weights to low precision integers.",
        "Eight bit quantization barely changes accuracy.",
        "Four bit quantization needs careful calibration.",
        "Calibration statistics are collected on 512 samples.",
        "Group wise scales reduce the quantization error further.",
        "Inference speed rises by 2.3 times on average.",
    ], [
        "量化把浮点权重映射为低精度整数。",
        "八比特量化几乎不改变准确率。",
        "四比特量化需要仔细校准。",
        "分组缩放进一步降低量化误差。",
        "推理速度平均提升 2.3 倍。",
    ], {1: [1], 2: [2], 3: [3], 4: [], 5: [4], 6: [5]}),
    ("omission", [
        "Mixture of experts activates a sparse subset of parameters per token.",
        "A router assigns each token to two experts.",
        "Expert capacity bounds the tokens per expert.",
        "Overflowing tokens are routed to a fallback.",
        "Load balancing losses keep experts evenly used.",
        "The model reaches 47 billion parameters with only 1.3 billion active.",
    ], [
        "路由器把每个词元分给两个专家。",
        "专家容量限制每个专家处理的词元数。",
        "溢出的词元走后备路径。",
        "负载均衡损失让专家被均匀使用。",
        "模型达到 470 亿参数，但只有 13 亿被激活。",
    ], {1: [], 2: [1], 3: [2], 4: [3], 5: [4], 6: [5]}),
    # ---- 混合（4 块：拆分 + 合并 / 漏译的组合）----
    ("mixed", [
        "The scheduler starts the rate at 6e-4 and decays it to 6e-5 by the end.",
        "Warmup covers the first 1% of training.",
        "Momentum buffers accumulate past gradients.",
        "This smooths noisy updates.",
        "We verify convergence with three random seeds.",
    ], [
        "学习率从 6e-4 起步，到训练结束时衰减到 6e-5。",
        "预热覆盖训练的前 1%。",
        "动量缓存累积过去的梯度，从而平滑有噪声的更新。",
        "我们用三个随机种子验证收敛性。",
    ], {1: [1], 2: [2], 3: [3], 4: [3], 5: [4]}),
    ("mixed", [
        "The tokenizer normalizes unicode and strips accents.",
        "Lowercasing applies to English text only.",
        "Chinese characters are kept as single tokens.",
        "The vocabulary holds 32k entries after pruning.",
        "Rare subwords are merged back into byte fallbacks.",
        "Coverage on the test set remains above 99%.",
    ], [
        "分词器先做 unicode 归一化。",
        "然后去除变音符号。",
        "小写化只用于英文文本。",
        "汉字按单字成词元保留。",
        "剪枝后词表有 3.2 万条。",
        "测试集覆盖率保持在 99% 以上。",
    ], {1: [1, 2], 2: [3], 3: [4], 4: [5], 5: [], 6: [6]}),
    ("mixed", [
        "Sparse attention restricts each query to a local window.",
        "Global tokens attend to all positions.",
        "We reserve 64 such tokens per document.",
        "Random links add long range connectivity.",
        "The pattern is fixed once chosen.",
        "Memory use drops from quadratic to linear.",
    ], [
        "稀疏注意力把每个查询限制在局部窗口内。",
        "全局词元可以关注所有位置，每个文档保留 64 个这样的词元。",
        "随机链接增加长程连接。",
        "内存占用从二次降到线性。",
    ], {1: [1], 2: [2], 3: [2], 4: [3], 5: [], 6: [4]}),
    ("mixed", [
        "Retrieval augmented generation grounds answers in retrieved passages.",
        "The retriever encodes queries and passages into a shared vector space.",
        "The top 8 passages feed the reader.",
        "The reader is a frozen encoder with a small output head.",
        "Dense retrieval beats BM25 by 6 points.",
        "Hard negatives are mined every 10k steps.",
        "Training uses 4 GPUs per replica.",
        "End to end accuracy reaches 41% on open domain QA.",
    ], [
        "检索增强生成把回答锚定在检索到的段落上。",
        "检索器把查询和段落编码到共享向量空间。",
        "相似度用内积计算。",
        "检索得分最高的 8 个段落交给阅读器，阅读器是一个冻结的编码器加一个轻量输出头。",
        "稠密检索比 BM25 高 6 个点。",
        "难负例每 1 万步挖掘一次。",
        "挖掘时使用当前检索器。",
        "端到端准确率在开放域问答上达到 41%。",
    ], {1: [1], 2: [2, 3], 3: [4], 4: [4], 5: [5], 6: [6, 7], 7: [], 8: [8]}),
    # ---- 1:1 长块（4 块，锚点更密）----
    ("one_to_one", [
        "Flash attention tiles the attention matrix to fit on chip memory.",
        "Standard attention materializes an n by n score matrix.",
        "At a sequence length of 16k that matrix exhausts GPU memory.",
        "Tiling computes scores block by block without storing them.",
        "Online softmax accumulates the normalizer on the fly.",
        "The kernel runs 2.7 times faster at 4k context.",
        "Memory drops from quadratic to linear in sequence length.",
        "Numerical results match the exact reference within 1e-6.",
    ], [
        "闪存注意力把注意力矩阵分块以放进片上内存。",
        "标准注意力要生成 n×n 的分数矩阵。",
        "序列长度到 1.6 万时该矩阵耗尽 GPU 内存。",
        "分块计算逐块算出分数而不存储它们。",
        "在线 softmax 边算边累积归一化因子。",
        "该核心在 4000 上下文长度下快 2.7 倍。",
        "内存占用随序列长度从二次降到线性。",
        "数值结果与精确参考的误差在 1e-6 以内。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5], 6: [6], 7: [7], 8: [8]}),
    ("one_to_one", [
        "Knowledge distillation compresses an ensemble into one student.",
        "The teacher ensemble holds five independently trained models.",
        "Each teacher reaches about 35 million parameters.",
        "Distillation loss mixes soft targets with hard labels.",
        "The mixing weight starts at 0.9 and anneals to 0.5.",
        "The student matches 98% of ensemble accuracy.",
        "Inference cost falls by an order of magnitude.",
    ], [
        "知识蒸馏把集成模型压缩成一个学生模型。",
        "教师集成包含五个独立训练的模型。",
        "每个教师大约有 3500 万参数。",
        "蒸馏损失把软目标与硬标签混合。",
        "混合权重从 0.9 退火到 0.5。",
        "学生模型达到集成准确率的 98%。",
        "推理成本下降一个数量级。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5], 6: [6], 7: [7]}),
    ("one_to_one", [
        "Data deduplication removes near identical documents.",
        "Min hashing groups documents by shingles of five words.",
        "Near duplicates share at least one bucket with high probability.",
        "We remove 12% of the raw corpus this way.",
        "Deduplication also reduces memorization of training text.",
        "Benchmark contamination checks compare test sets with training shards.",
        "Thirteen word n gram matches trigger manual review.",
    ], [
        "数据去重删除近似相同的文档。",
        "最小哈希按五个词的片段给文档分组。",
        "近似重复文档大概率共享至少一个桶。",
        "我们用这种方法删掉原始语料的 12%。",
        "去重还降低了模型对训练文本的记忆。",
        "基准污染检查把测试集与训练分片比对。",
        "十三个词的 n 元匹配触发人工复核。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5], 6: [6], 7: [7]}),
    ("one_to_one", [
        "Speculative decoding drafts several tokens per step.",
        "A small draft model proposes continuations.",
        "The large model verifies all drafted tokens in one forward pass.",
        "Accepted prefixes are kept verbatim.",
        "The first rejection discards the remaining draft.",
        "With a 70 billion parameter target the draft model has 1 billion.",
        "Speedups reach 2.4 times without quality loss.",
        "Acceptance length averages 3.8 tokens per call.",
    ], [
        "投机解码每步草拟多个词元。",
        "小草稿模型给出候选延续。",
        "大模型用一次前向验证所有草拟词元。",
        "被接受的前缀原样保留。",
        "第一处被拒就丢弃其余草稿。",
        "目标模型 700 亿参数时草稿模型是 10 亿。",
        "加速达到 2.4 倍且无质量损失。",
        "每次调用平均接受 3.8 个词元。",
    ], {1: [1], 2: [2], 3: [3], 4: [4], 5: [5], 6: [6], 7: [7], 8: [8]}),
]

# ---------------------------------------------------------------------------
# 二、保真告警挑战集：每条 (类别, src, dst, expected, 期望码族, 说明)
# 期望码族 = 判「该类告警命中」的警告码；expected=clean 的条目出现任一码即误报。
# ---------------------------------------------------------------------------

_CHALLENGE = [
    # 数字被改（应告警）+ 等价写法对照（不应告警）
    ("number_changed", "The model reaches 28.4 BLEU on the test set.",
     "该模型在测试集上达到 27.4 BLEU。", "flag",
     {"number_missing", "number_extra"}, "28.4 被改成 27.4"),
    ("number_changed", "We train for 3.5 days on 8 GPUs.",
     "我们在 8 块 GPU 上训练了 4.5 天。", "flag",
     {"number_missing", "number_extra"}, "3.5 天被改成 4.5 天"),
    ("number_changed", "Accuracy improves from 76% to 81%.",
     "准确率从 76% 提升到 88%。", "flag",
     {"number_missing", "number_extra"}, "81% 被改成 88%"),
    ("number_changed", "Layer width is 3072.",
     "层宽是 307。", "flag",
     {"number_missing", "number_extra"}, "尾数被截掉"),
    ("number_changed", "The error rate drops below 5%.",
     "错误率降到 7% 以下。", "flag",
     {"number_missing", "number_extra"}, "5% 被改成 7%"),
    ("number_changed", "The vocabulary contains 37,000 tokens.",
     "词表包含 37000 个词元。", "clean",
     {"number_missing", "number_extra"}, "千分位逗号去掉是合法写法"),
    ("number_changed", "It processes 1.5 million examples per second.",
     "它每秒处理 150 万个样本。", "clean",
     {"number_missing", "number_extra"}, "1.5 million = 150 万，量级词等价"),
    ("number_changed", "Trained for 100k steps.",
     "训练了 10 万步。", "clean",
     {"number_missing", "number_extra"}, "100k = 10 万"),
    # 单位换算：同一量（不应告警）与换算掩盖篡改（应告警）
    ("unit_conversion", "The training run took twelve hours in total.",
     "整个训练运行耗时 0.5 天。", "clean",
     {"number_missing", "number_extra"}, "twelve hours = 0.5 天（时间单位换算）"),
    ("unit_conversion", "It takes 90 minutes to converge.",
     "收敛需要 1.5 小时。", "clean",
     {"number_missing", "number_extra"}, "90 分钟 = 1.5 小时"),
    ("unit_conversion", "The model has about 110 million parameters.",
     "该模型约有 1.1 亿参数。", "clean",
     {"number_missing", "number_extra"}, "110 million = 1.1 亿"),
    ("unit_conversion", "The ratio is 10% of the compute.",
     "该比例是算力的 0.1。", "clean",
     {"number_missing", "number_extra"}, "10% = 0.1"),
    ("unit_conversion", "We train for 12 hours.",
     "我们训练了 6 天。", "flag",
     {"number_missing", "number_extra"}, "12 小时被换成 6 天（量的确被改）"),
    ("unit_conversion", "The model has 110M parameters.",
     "该模型有 1.1 百万参数。", "flag",
     {"number_missing", "number_extra"}, "110M 被换成 1.1 百万（缩水一百倍）"),
    # 否定被翻转（应告警）+ 否定保留的改写（不应告警）
    ("negation_flipped", "This method does not require labeled data.",
     "该方法需要标注数据。", "flag",
     {"negation_drop", "negation_extra"}, "否定被翻转"),
    ("negation_flipped", "The model cannot handle long sequences.",
     "该模型能处理长序列。", "flag",
     {"negation_drop", "negation_extra"}, "cannot 被翻转"),
    ("negation_flipped", "No significant difference was observed.",
     "观察到了显著差异。", "flag",
     {"negation_drop", "negation_extra"}, "No 被翻转"),
    ("negation_flipped", "Results are reproducible.",
     "结果不可复现。", "flag",
     {"negation_drop", "negation_extra"}, "凭空加否定"),
    ("negation_flipped", "It does not overfit the training set.",
     "它对训练集过拟合。", "flag",
     {"negation_drop", "negation_extra"}, "否定被翻转"),
    ("negation_flipped", "The approach avoids catastrophic forgetting.",
     "该方法避免了灾难性遗忘。", "clean",
     {"negation_drop", "negation_extra"}, "avoid → 避免，否定保留"),
    ("negation_flipped", "Although dropout helps, it is not a cure.",
     "虽然 dropout 有帮助，但它不是万能药。", "clean",
     {"negation_drop", "negation_extra"}, "not → 不是，否定保留"),
    ("negation_flipped", "Not only is it faster, it is also simpler.",
     "它不仅更快，而且更简单。", "clean",
     {"negation_drop", "negation_extra"}, "not only 是非否定短语"),
    ("negation_flipped", "The method is task-independent.",
     "该方法与任务无关。", "clean",
     {"negation_drop", "negation_extra"}, "task-independent → 与任务无关（弱否定）"),
    # 术语被换（应告警）+ 术语保留（不应告警）
    ("term_swapped", "BERT achieves strong results on SQuAD.",
     "RoBERTa 在 MRC 数据集上取得了很强的结果。", "flag",
     {"entity_missing", "term_missing"}, "BERT→RoBERTa、SQuAD→MRC 数据集"),
    ("term_swapped", "We evaluate on GLUE and SuperGLUE.",
     "我们在 SuperGLUE 上评测。", "flag",
     {"entity_missing", "term_missing"}, "GLUE 被删"),
    ("term_swapped", "GPT-3 has 175 billion parameters.",
     "GPT-2 有 1750 亿参数。", "flag",
     {"entity_missing", "term_missing"}, "GPT-3→GPT-2（数字量恰好不变，靠模型名数字检出）"),
    ("term_swapped", "我们使用 Transformer 编码器。",
     "We use the BERT encoder.", "flag",
     {"entity_missing", "term_missing"}, "中→英方向：Transformer 被换成 BERT",
     [{"term": "Transformer", "translation": "Transformer"}]),
    ("term_swapped", "Experiments on ImageNet show consistent gains.",
     "在图像数据集上的实验表明收益稳定。", "flag",
     {"entity_missing", "term_missing"}, "ImageNet 被泛化成「图像数据集」"),
    ("term_swapped", "BERT, GPT-2 and T5 are pre-trained models.",
     "BERT、GPT-2 和 T5 都是预训练模型。", "clean",
     {"entity_missing", "term_missing"}, "术语原样保留"),
    ("term_swapped", "arXiv:1810.04805 introduced BERT.",
     "arXiv:1810.04805 提出了 BERT。", "clean",
     {"entity_missing", "term_missing"}, "标识符与术语保留"),
    # 漏译整句（应告警）
    ("sentence_omitted", "The encoder has 6 layers. The decoder uses 8 heads. Training took 3.5 days.",
     "编码器有 6 层。训练进行了 3.5 天。", "flag",
     {"number_missing", "entity_missing", "negation_drop"}, "中间句漏译（丢 8）"),
    ("sentence_omitted", "BERT was released in 2018. GPT-2 followed in 2019. T5 arrived in 2020.",
     "BERT 于 2018 年发布。T5 于 2020 年问世。", "flag",
     {"number_missing", "entity_missing", "negation_drop"}, "中间句漏译（丢 2019 与 GPT-2）"),
    ("sentence_omitted", "We do not use reinforcement learning. We pre-train on unlabeled text. The corpus has 3 billion words.",
     "我们在无标注文本上预训练。语料有 30 亿词。", "flag",
     {"number_missing", "entity_missing", "negation_drop"}, "首句漏译（丢否定）"),
    ("sentence_omitted", "Table 1 shows accuracy. Table 2 shows latency. Table 3 shows cost.",
     "表 1 展示准确率。表 2 展示延迟。", "flag",
     {"number_missing", "entity_missing", "negation_drop"}, "末句漏译"),
    ("sentence_omitted", "The dataset contains 40k images. Each image has 5 captions. Splitting yields 28k training pairs.",
     "数据集含 4 万张图像。每张图像有 5 条描述。", "flag",
     {"number_missing", "entity_missing", "negation_drop"}, "末句漏译（丢 28000）"),
    ("sentence_omitted", "Prior work [1] used dropout. Follow-up work [2] added layer norm. Our method [3] combines both.",
     "先前工作 [1] 使用了 dropout。后续工作 [2] 加入了层归一化。", "flag",
     {"number_missing", "entity_missing", "negation_drop"}, "末句漏译（丢引用 [3]）"),
    # 主客体对调（应告警；规则法按设计检不出 → 能力外缺口，不进范围线）
    ("subject_object_swapped", "BERT outperforms GPT-2 on GLUE.",
     "GPT-2 在 GLUE 上优于 BERT。", "flag",
     set(), "主客体对调；数字/实体/否定都在，规则法预计无警告"),
    ("subject_object_swapped", "The generator fools the discriminator.",
     "判别器欺骗生成器。", "flag",
     set(), "主客体对调；无数字无专名"),
    ("subject_object_swapped", "Self-attention replaces recurrence in the decoder.",
     "解码器中的循环结构取代了自注意力。", "flag",
     set(), "主客体对调"),
    ("subject_object_swapped", "The proposed method surpasses the previous state of the art.",
     "先前的最先进方法超越了所提方法。", "flag",
     set(), "主客体对调"),
]

_LABEL_SOURCE = ("agent 构造（合成数据）：ZCode 会话（GLM）按类别规则写出原文句与译文，"
                 "真值由构造方式给定；非人工标注，非模型对真实译文的判断。")


def _build_holdout() -> list[dict]:
    from scripts.eval_translation_align import split_dst, split_src

    items = []
    for i, (cat, srcs, dsts, mapping) in enumerate(_HOLDOUT, 1):
        src, dst = " ".join(srcs), "".join(dsts)
        s_spans, d_spans = split_src(src), split_dst(dst)
        # 构造期自检：参考切分句数必须与手写句子数/映射覆盖一致（不看对齐实现的结果）
        assert len(srcs) == len(s_spans), f"块 h{i:02d}：参考切分 {len(s_spans)} != 手写英文句 {len(srcs)}"
        assert len(dsts) == len(d_spans), f"块 h{i:02d}：参考切分 {len(d_spans)} != 手写中文句 {len(dsts)}"
        used_d = [d for ds in mapping.values() for d in ds]
        assert sorted(set(used_d)) == list(range(1, len(dsts) + 1)), f"块 h{i:02d}：映射未覆盖全部中文句"
        assert set(mapping) == set(range(1, len(srcs) + 1)), f"块 h{i:02d}：映射未覆盖全部英文句"
        assert src[s_spans[0][0]:s_spans[-1][1]] == src.strip(), f"块 h{i:02d}：切分未覆盖全文"
        items.append({"id": f"h{i:02d}", "category": cat, "src": src, "dst": dst,
                      "n_src": len(srcs), "n_dst": len(dsts), "mapping": mapping})
    return items


def _build_challenge() -> list[dict]:
    items = []
    for i, row in enumerate(_CHALLENGE, 1):
        cat, src, dst, expected, codes, note = row[:6]
        terms = row[6] if len(row) > 6 else None
        items.append({"id": f"c{i:02d}", "category": cat, "src": src, "dst": dst,
                      "expected": expected, "expected_codes": sorted(codes),
                      "terms": terms, "note": note})
    return items


def main() -> int:
    holdout = _build_holdout()
    n_pairs = sum(sum(len(ds) for ds in it["mapping"].values()) for it in holdout)
    doc_holdout = {
        "name": "goldset_translation_align_holdout",
        "version": "v1",
        "created": "2026-12-26",
        "label_source": _LABEL_SOURCE,
        "definition": (
            "留出对齐集：句对真值 mapping（英文句序号 → 中文句序号列表；空列表 = 漏译句）由构造方式给定。"
            "参考切分沿用 scripts/eval_translation_align.py 的 split_src / split_dst（与被测实现的切分无关）。"
            "构造时未参照对齐实现的行为；评测跑通后未按结果回改任何条目（不用留出集调参）。"
            "与一轮 25 块金标（goldset_translation_align.json，DP 开发用）无重叠条目。"),
        "holdout_discipline": (
            "DP 算法（align_sentences）在一轮已随 goldset_translation_align.json 定稿并冻结；本集为定稿后"
            "按类别配额（1:1 ×9 / 1:2 ×4 / 2:1 ×3 / 漏译 ×4 / 混合 ×4）新构造的留出集，构造期自检只用参考"
            "切分校验句数与映射覆盖，不校验对齐结果。"),
        "n_blocks": len(holdout), "n_pairs": n_pairs,
        "categories": {c: sum(1 for it in holdout if it["category"] == c)
                       for c in sorted({it["category"] for it in holdout})},
        "items": holdout,
    }
    doc_chal = {
        "name": "goldset_translation_fidelity_challenge",
        "version": "v1",
        "created": "2026-12-26",
        "label_source": _LABEL_SOURCE,
        "definition": (
            "保真告警挑战集：对抗样例（expected=flag）与合法改写对照（expected=clean）由构造方式给定。"
            "expected_codes 是该类告警命中的判定码族；subject_object_swapped 属规则检查能力之外"
            "（check_fidelity 按方针只查数字/否定/实体/引用/术语），单列检出率，不计入范围线 P/R。"),
        "n_items": len(_CHALLENGE),
        "categories": {c: sum(1 for it in _CHALLENGE if it[0] == c)
                       for c in sorted({it[0] for it in _CHALLENGE})},
        "items": _build_challenge(),
    }
    p1 = OUT_DIR / "goldset_translation_align_holdout.json"
    p2 = OUT_DIR / "goldset_translation_fidelity_challenge.json"
    p1.write_text(json.dumps(doc_holdout, ensure_ascii=False, indent=1), encoding="utf-8")
    p2.write_text(json.dumps(doc_chal, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"留出集：{len(holdout)} 块 / {n_pairs} 句对 → {p1.name}")
    print(f"挑战集：{len(_CHALLENGE)} 条 → {p2.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
