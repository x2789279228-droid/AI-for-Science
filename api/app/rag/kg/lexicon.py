"""文献实体图（GraphRAG 层 2）的词表与匹配基座：纯函数、零 LLM、不依赖 app 内其它模块。

- 种子词表 SEED：面向 NLP/DL 语料的领域实体（canonical / 类型 / 别名，别名含常见中文名）。
- 类型提示语 CUES：未知候选的上下文里各类型线索词，按票数定类型。
- 停用词 STOP / 出处词 VENUE：论文版式词与会议、机构、厂商——是出处不是文献实体。
- norm / entity_id：归一键与稳定 id（同一实体重算得到同一 id，重建幂等）。

与记忆层（模块七）的 `entities` 表无关：那是用户记忆的作用域实体，这里是文献层的
方法 / 数据集 / 任务 / 指标 / 模型。
"""
from __future__ import annotations

import hashlib
import re

TYPES = ("method", "model", "dataset", "task", "metric", "other")

# (canonical, type, aliases)
SEED: list[tuple[str, str, list[str]]] = [
    # ---- 模型 ----
    ("Transformer", "model", ["transformer", "变换器"]),
    ("BERT", "model", ["Bidirectional Encoder Representations from Transformers"]),
    ("GPT", "model", ["Generative Pre-trained Transformer", "生成式预训练变换器"]),
    ("GPT-2", "model", ["gpt2"]),
    ("GPT-3", "model", ["gpt3"]),
    ("RoBERTa", "model", ["Robustly Optimized BERT Pretraining Approach"]),
    ("ALBERT", "model", ["A Lite BERT"]),
    ("ELECTRA", "model", []),
    ("XLNet", "model", ["Generalized Autoregressive Pretraining"]),
    ("BART", "model", ["Denoising Sequence-to-Sequence Pre-training"]),
    ("Longformer", "model", ["The Long-Document Transformer"]),
    ("BigBird", "model", ["Big Bird"]),
    ("Reformer", "model", ["The Efficient Transformer"]),
    ("DeBERTa", "model", ["Decoding-enhanced BERT"]),
    ("ViT", "model", ["Vision Transformer", "An Image is Worth 16x16 Words", "视觉 Transformer"]),
    ("Megatron-LM", "model", ["megatron"]),
    ("T5", "model", ["Text-to-Text Transfer Transformer", "Unified Text-to-Text"]),
    ("Pre-LN Transformer", "model", ["Pre-LN", "pre-ln", "preln"]),
    ("Linformer", "model", []),
    ("Performer", "model", []),
    ("Sparse Transformer", "model", []),
    ("Transformer-XL", "model", ["Transformer XL"]),
    ("Compressive Transformer", "model", []),
    ("ELMo", "model", ["Embeddings from Language Models"]),
    ("ResNet", "model", ["Residual Network"]),
    ("LSTM", "model", ["Long Short-Term Memory", "长短期记忆网络"]),
    ("CNN", "model", ["convolutional neural network", "卷积神经网络"]),
    ("Word2Vec", "method", ["word2vec", "CBOW", "Skip-gram"]),
    ("GloVe", "method", ["Global Vectors"]),
    ("fastText", "method", []),
    # ---- 方法 ----
    ("self-attention", "method", ["self attention", "自注意力", "注意力机制", "注意力"]),
    ("multi-head attention", "method", ["multihead attention", "multi-head self-attention", "多头注意力"]),
    ("scaled dot-product attention", "method", ["scaled dot product attention", "缩放点积注意力",
                                                 "点积注意力"]),
    ("masked language modeling", "method", ["masked language model", "MLM", "掩码语言模型", "掩码语言建模"]),
    ("next sentence prediction", "method", ["NSP", "next-sentence prediction", "下一句预测"]),
    ("sentence-order prediction", "method", ["SOP", "sentence order prediction", "句序预测"]),
    ("replaced token detection", "method", ["RTD", "替换词检测"]),
    ("permutation language modeling", "method", ["permutation language model", "排列语言建模"]),
    ("autoregressive language modeling", "method", ["autoregressive language model", "自回归语言建模",
                                                    "自回归"]),
    ("denoising", "method", ["denoising autoencoding", "去噪"]),
    ("layer normalization", "method", ["LayerNorm", "layer norm", "层归一化"]),
    ("batch normalization", "method", ["BatchNorm", "batch norm", "批归一化"]),
    ("RMSNorm", "method", ["RMSNorm", "rms norm", "均方根归一化"]),
    ("dropout", "method", ["drop out", "丢弃法", "随机失活"]),
    ("residual connection", "method", ["residual connections", "skip connection", "skip connections",
                                       "残差连接"]),
    ("positional encoding", "method", ["positional embeddings", "positional embedding",
                                       "position embedding", "位置编码", "位置嵌入"]),
    ("beam search", "method", ["束搜索"]),
    ("label smoothing", "method", ["标签平滑"]),
    ("learning rate warmup", "method", ["warmup", "warm-up", "warm up steps", "学习率预热", "预热"]),
    ("inverse square root schedule", "method", ["inverse sqrt", "inverse-square-root", "反平方根调度"]),
    ("weight decay", "method", ["权重衰减"]),
    ("Adam", "method", ["adam optimizer", "adam 优化器"]),
    ("AdamW", "method", ["adam with weight decay"]),
    ("Adafactor", "method", []),
    ("SGD", "method", ["stochastic gradient descent", "随机梯度下降"]),
    ("mixed precision training", "method", ["mixed precision", "fp16 training", "混合精度训练",
                                            "混合精度"]),
    ("activation checkpointing", "method", ["activation checkpoint", "gradient checkpointing",
                                            "激活检查点"]),
    ("gradient accumulation", "method", ["梯度累积"]),
    ("sliding window attention", "method", ["sliding window", "滑动窗口注意力", "滑动窗口"]),
    ("global attention", "method", ["全局注意力"]),
    ("sparse attention", "method", ["稀疏注意力"]),
    ("axial attention", "method", ["轴注意力"]),
    ("tiling", "method", ["IO-Aware", "IO-aware tiling", "分块计算"]),
    ("parameter sharing", "method", ["cross-layer parameter sharing", "cross-layer sharing", "参数共享"]),
    ("factorized embedding parameterization", "method", ["factorized embedding",
                                                         "因式分解的词嵌入参数化"]),
    ("knowledge distillation", "method", ["distillation", "蒸馏", "知识蒸馏"]),
    ("quantization", "method", ["量化", "quantize"]),
    ("pruning", "method", ["剪枝"]),
    ("tensor parallelism", "method", ["张量并行", "tensor parallel"]),
    ("pipeline parallelism", "method", ["流水线并行", "pipeline parallel"]),
    ("data parallelism", "method", ["数据并行", "data parallel"]),
    ("in-context learning", "method", ["ICL", "few-shot learning", "few-shot", "上下文学习", "情境学习",
                                       "少样本学习"]),
    ("zero-shot learning", "method", ["zero-shot", "零样本学习", "零样本"]),
    ("fine-tuning", "method", ["fine-tune", "finetuning", "fine tuning", "微调"]),
    ("pre-training", "method", ["pretraining", "pre train", "预训练"]),
    ("transfer learning", "method", ["迁移学习"]),
    ("text-to-text", "method", ["text to text", "文本到文本"]),
    ("SentencePiece", "method", []),
    ("WordPiece", "method", []),
    ("byte pair encoding", "method", ["BPE", "byte-pair encoding", "字节对编码"]),
    ("dynamic convolution", "method", ["动态卷积"]),
    ("locality-sensitive hashing", "method", ["LSH attention", "hashed attention", "局部敏感哈希"]),
    ("reversible layers", "method", ["reversible layer", "reversible residual", "可逆层"]),
    ("LoRA", "method", ["Low-Rank Adaptation", "低秩适配"]),
    ("FlashAttention", "method", ["flash attention", "IO-Aware Exact Attention"]),
    ("regularization", "method", ["regularisation", "regularizer", "regularizers", "正则化"]),
    ("optimizer", "method", ["optimizers", "优化器"]),
    ("learning rate schedule", "method", ["learning rate scheduling", "lr schedule", "学习率调度",
                                          "学习率衰减"]),
    ("attention mechanism", "method", ["attention mechanisms"]),
    ("backpropagation", "method", ["back-propagation", "反向传播"]),
    ("momentum", "method", ["动量"]),
    ("cross-entropy loss", "method", ["cross entropy loss", "交叉熵损失", "交叉熵"]),
    ("negative log-likelihood", "method", ["negative log likelihood", "NLL", "负对数似然"]),
    # ---- 数据集 ----
    ("WMT 2014 EN-DE", "dataset", ["wmt14 en-de", "wmt 2014 en-de", "wmt14 english-to-german",
                                   "wmt14 英德", "wmt 2014 english to german", "WMT14",
                                   "WMT 2014 English-German", "WMT 2014 英德"]),
    ("WMT 2014 EN-FR", "dataset", ["wmt14 en-fr", "wmt 2014 en-fr", "wmt 2014 english to french",
                                   "wmt14 英法"]),
    ("WMT 2016 EN-DE", "dataset", ["wmt16 en-de", "wmt 2016 en-de"]),
    ("WMT 2017 EN-DE", "dataset", ["wmt17 en-de", "wmt 2017 en-de"]),
    ("SQuAD", "dataset", ["stanford question answering dataset"]),
    ("GLUE", "dataset", ["general language understanding evaluation", "通用语言理解评测"]),
    ("SuperGLUE", "dataset", ["super-glue"]),
    ("MNLI", "dataset", ["MultiNLI", "multi-nli", "multi genre nli"]),
    ("SST-2", "dataset", ["SST2", "sst 2"]),
    ("QQP", "dataset", ["quora question pairs"]),
    ("QNLI", "dataset", ["question natural language inference"]),
    ("CoNLL-2003", "dataset", ["conll 2003", "CoNLL"]),
    ("LAMBADA", "dataset", []),
    ("C4", "dataset", ["Colossal Clean Crawled Corpus"]),
    ("ImageNet", "dataset", ["image net", "图像网"]),
    ("BooksCorpus", "dataset", ["books corpus", "BooksTest"]),
    ("WikiText-103", "dataset", ["wikitext 103", "WikiText", "wikitext-2"]),
    ("Penn Treebank", "dataset", ["PTB"]),
    ("Common Crawl", "dataset", []),
    ("RACE", "dataset", ["RACE dataset"]),
    ("SNLI", "dataset", ["stanford natural language inference"]),
    ("ANLI", "dataset", ["adversarial nli"]),
    ("BoolQ", "dataset", ["boolean questions"]),
    ("SQuAD 2.0", "dataset", ["squad2", "squad 2"]),
    ("XNLI", "dataset", ["cross-lingual nli"]),
    ("One Billion Word Benchmark", "dataset", ["one billion word", "1 billion words"]),
    # ---- 任务 ----
    ("machine translation", "task", ["机器翻译", "翻译任务", "translation"]),
    ("natural language inference", "task", ["NLI", "自然语言推理"]),
    ("text classification", "task", ["文本分类", "text categorization"]),
    ("question answering", "task", ["问答", "reading comprehension", "machine reading comprehension",
                                    "阅读理解", "机器阅读理解"]),
    ("named entity recognition", "task", ["NER", "命名实体识别"]),
    ("summarization", "task", ["text summarization", "摘要"]),
    ("language modeling", "task", ["language modelling", "语言建模", "语言模型"]),
    ("sentiment analysis", "task", ["情感分析", "sentiment classification"]),
    ("image classification", "task", ["图像分类", "image recognition"]),
    ("semantic segmentation", "task", ["语义分割"]),
    ("object detection", "task", ["目标检测"]),
    ("coreference resolution", "task", ["指代消解"]),
    ("document classification", "task", ["文档分类"]),
    ("speech recognition", "task", ["语音识别"]),
    # ---- 指标 ----
    ("BLEU", "metric", ["BLEU score"]),
    ("perplexity", "metric", ["ppl", "困惑度"]),
    ("accuracy", "metric", ["准确率", "正确率"]),
    ("F1", "metric", ["f1 score", "f1-score", "F1 值"]),
    ("ROUGE", "metric", ["rouge-l"]),
    ("WER", "metric", ["word error rate", "词错误率"]),
    ("exact match", "metric", ["exact match score", "精确匹配"]),
    ("precision", "metric", ["精确率"]),
    ("recall", "metric", ["召回率"]),
    ("latency", "metric", ["延迟"]),
    ("throughput", "metric", ["吞吐", "吞吐量"]),
    ("speedup", "metric", ["speed-up", "加速比"]),
    ("parameter count", "metric", ["number of parameters", "参数量", "参数个数", "参数数量",
                                   "模型大小", "模型规模"]),
    ("FLOPs", "metric", ["flops", "floating point operations", "浮点运算量"]),
    ("bits per byte", "metric", ["bpb", "bits-per-byte", "每字节比特数"]),
    ("AUROC", "metric", ["auc"]),
    # ---- 其他 ----
    ("GPU", "other", ["gpus", "图形处理器", "显卡"]),
    ("TPU", "other", ["tpus", "张量处理器"]),
    ("P100", "other", ["nvidia p100", "p100 gpu"]),
    ("V100", "other", ["nvidia v100", "v100 gpu", "volta"]),
    ("float16", "other", ["fp16", "half precision", "半精度"]),
    ("tensor core", "other", ["tensor cores", "张量核心"]),
    ("EN-DE", "other", ["english-german", "english to german", "英德"]),
    ("EN-FR", "other", ["english-french", "english to french", "英法"]),
]

# 类型提示语：候选名 ±CUE_WINDOW 字符窗内各类型线索词计数取多者；并列按 数据集 > 指标 > 模型 > 任务 > 方法
CUES: dict[str, str] = {
    "dataset": r"\b(datasets?|benchmarks?|corpus|corpora|test set|dev set|development set|held-out|"
               r"evaluated? on|trained on|wmt|squad|glue|superglue|mnli|sst|qqp|qnli|lambada|conll|"
               r"imagenet|bookscorpus|wikitext|common crawl|c4)\b",
    "metric": r"\b(scores?|accuracy|bleu|perplexity|f1|rouge|wer|precision|recall|auroc|auc|metric|"
              r"metrics|evaluat\w*|achiev\w*|latency|throughput|speed-?up|nats|bpb)\b",
    "model": r"\b(models?|architectures?|encoders?|decoders?|we propose|we present|we introduce|"
             r"our approach|outperform\w*|state[- ]of[- ]the[- ]art|sota|baselines?|backbones?|"
             r"networks?)\b",
    "task": r"\b(tasks?|translation|classification|inference|question answering|summarization|"
            r"comprehension|recognition|generation|modell?ing|segmentation|detection|retrieval|"
            r"objectives?|downstream)\b",
    "method": r"\b(methods?|mechanisms?|techniques?|algorithms?|attention|layers?|norm\w*|"
              r"regulari[sz]\w*|optimi[sz]\w*|schedules?|dropout|training|fine-?tun\w*|pre-?train\w*|"
              r"loss|objective|initiali[sz]\w*|activation|embedding|positional|reversib\w*|"
              r"parallel\w*|tiling|distill\w*)\b",
}
CUE_PRIORITY = ("dataset", "metric", "model", "task", "method")
CUE_WINDOW = 60
CUE_RX = {k: re.compile(v) for k, v in CUES.items()}

# 候选名过滤：英文常用词 / 论文版式词（小写比较）
STOP = frozenset({"a", "an", "the", "and", "or", "of", "in", "on", "for", "to", "with", "by",
                   "from", "as", "at", "via", "into", "over", "under", "between", "among",
                   "through", "without", "within", "toward", "towards", "upon", "per", "vs",
                   "versus", "its", "their", "our", "his", "her", "we", "you", "they", "it",
                   "this", "that", "these", "those", "is", "are", "was", "were", "be", "been",
                   "being", "can", "could", "may", "might", "will", "would", "shall", "should",
                   "must", "have", "has", "had", "do", "does", "did", "not", "no", "nor",
                   "but", "if", "then", "than", "so", "such", "very", "more", "most", "less",
                   "least", "also", "only", "just", "both", "each", "all", "any", "some",
                   "other", "others", "same", "one", "two", "three", "first", "second",
                   "third", "well", "how", "what", "when", "where", "which", "who", "why",
                   "non", "about", "beyond", "across", "behind", "using", "use", "used",
                   "based", "novel", "note", "notes", "letter", "short", "preliminary",
                   "extended", "version", "paper", "january", "february", "march", "april",
                   "june", "july", "august", "september", "october", "november",
                   "december", "proceedings", "conference", "journal", "international",
                   "annual", "workshop", "symposium", "advances", "chapter", "transactions",
                   "association", "press", "university", "technical", "report", "preprint",
                   "arxiv", "doi", "pp", "vol", "ed", "eds", "edition", "series", "volume",
                   "number", "issue", "part", "inc", "springer", "elsevier", "ieee", "acm",
                   "natural", "processing", "information", "table", "tables", "figure",
                   "figures", "fig", "section", "sections", "appendix", "algorithm",
                   "equation", "eq", "abstract", "introduction", "related", "conclusions",
                   "conclusion", "references", "results", "experiments", "experimental",
                   "acknowledgments", "acknowledgements", "supplementary", "overview",
                   "background", "discussion", "limitations", "future", "english", "german",
                   "french", "chinese", "germanic", "european", "american", "western",
                   "eastern", "asian", "however", "moreover", "furthermore", "additionally",
                   "specifically", "respectively", "namely", "therefore", "thus", "hence",
                   "since", "while", "whereas", "although", "though", "despite", "unless",
                   "until", "whenever", "wherever", "i", "ii", "iii", "iv", "v", "vi", "vii",
                   "viii", "ix", "x", "xi", "xii", "xiii", "xiv", "xv", "xvi", "xvii", "xviii",
                   "xix", "xx", "et", "al", "cls", "sep", "unk", "pad", "mask",})
# 领域 / 泛称缩写：满篇都是，不是某个方法 / 数据集（审计抽样实证：NLP 曾是规则档度数最高的「实体」，
# SOTA / PLMs / NLU 同类）——和 prompt 里「泛词不是实体」同口径
STOP = STOP | frozenset({"nlp", "nlu", "nlg", "ml", "ai", "cv", "asr", "dl", "sota", "plm", "plms",
                        "lm", "llm", "llms", "nmt", "nmts", "iot", "sdk", "api", "cpu", "ram"})

# 出处类（会议 / 出版物 / 机构 / 厂商 / 框架）：出现在论文里但不是文献实体
VENUE = frozenset({"acl", "emnlp", "naacl", "iclr", "icml", "neurips", "nips", "aaai", "cvpr",
                    "iccv", "eccv", "ijcai", "coling", "corr", "arxiv", "jmlr", "tacl",
                    "pascal", "cvf", "wsdm", "sigir", "kdd", "www", "usenix", "atc", "osdi",
                    "sosp", "eurosys", "isca", "micro", "asplos", "hpca", "sc", "chan",
                    "icassp", "interspeech", "colm", "uai", "aistats", "accv", "bmvc", "wacv",
                    "tip", "tpami", "nature", "science", "ieee", "elsevier", "springer", "acm",
                    "claypool", "openai", "nvidia", "google", "deepmind", "microsoft",
                    "facebook", "meta", "amazon", "alibaba", "tencent", "baidu", "huawei",
                    "tensorflow", "pytorch", "jax", "huggingface",})

# 技术连字符词的前缀白名单（探针实证：泛前缀会把 auto-regressive / state-of-the-art 这类形容词收进来）
_HYPHEN_PREFIXES = (
    "self|cross|multi|pre|fine|zero|few|one|two|in|low|token|word|sentence|layer|head|mixed|long|open|"
    "sub|non|co|bi|piece|rank|shot|point|step|task|time|weight|mask|beam|heat|sparse|dense|auto|state")

RE_TOKEN = re.compile(r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|[\u4e00-\u9fff]+")
RE_CJK = re.compile(r"[\u4e00-\u9fff]")
RE_ACRONYM = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Za-z0-9]{1,11}(?:-[A-Za-z0-9]+)*)(?![A-Za-z0-9])")
RE_CAMEL = re.compile(r"(?<![A-Za-z0-9-])([a-z]+[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)*)(?![A-Za-z0-9])")
RE_HYPHEN_TECH = re.compile(
    rf"(?<![A-Za-z0-9])((?:{_HYPHEN_PREFIXES})-[a-z][a-z0-9]*(?:-[a-z0-9]+)*)(?![A-Za-z0-9])")
# ≤2 个字母的大写串是公式记号（L1 / QK / XL），不是实体
RE_NOTATION = re.compile(r"^[A-Z]{1,2}\d*$|^[A-Z]\d+[a-z]?$|^[A-Za-z]\d[A-Za-z]?$")
# 引用上下文：「Name et al」「(Name, 2019)」「Name et al., 2017」——命中多为作者名 / 引用键
RE_CITE_CTX = re.compile(r"\s+et\s+al\.?|,\s*\(?\d{4}\)?|\(\d{4}\)")
# 引用键形态：MKAT18 / Kom19 / Devlin19 / RCM19 / SDSE19 / LHCG19a
RE_CITE_KEY = re.compile(r"^[A-Z][a-z]{2,}\d{2}[a-z]?$|^[A-Z]{2,}\d{2}[a-z]?$")
# 方括号引用标记：[12] / [13, 14] / [RWC+19] / [LHCG19a] / [Devlin et al., 2019]——含数字的方括号段。
# 落在其中的大写串是引用键的碎片（[RWC+19] 切出 RWC），按引用上下文计（隔离快照实证：RWC 曾靠
# 引用次数成了社区标签的头一名）。
RE_BRACKET_CITE = re.compile(r"\[[^\[\]\n]{1,60}?\d[^\[\]\n]{0,60}?\]")
# 尾随两位年份的缩写几乎都是引用键或版本年份（RCM19 / IDCBE19），不是实体（IWSLT14 这类少数误伤
# 由 LLM 二档补回）
RE_YEAR_SUFFIX = re.compile(r"^[A-Za-z]{3,}\d{2}$")
# 连字符词里的形容词 / 分词后缀：pre-trained / state-of-the-art / task-specific ——是修饰语不是实体
RE_HYPHEN_BAD_SUFFIX = re.compile(
    r"(ed|of-the-art|specific|based|wise|like|free|parallel|task|layer|range|data|word|term|step|scale)$")

# 不参与实体词表发现、也不作为实体提及证据块的段落：参考文献 / 索引 / 致谢 / 前置页
REF_SECTION_RE = re.compile(r"Bibliography|References|^Index|Acknowledg|_front", re.IGNORECASE)
# 样板段：许可证 / 版权 / 链接堆（探针实证：MIT / CC-BY-NC-ND / URL 曾是最高频「实体」）
BOILERPLATE_RE = re.compile(
    r"creativecommons\.org|licensed under|CC[- ]BY|all rights reserved|copyright ©|©\s*20\d\d", re.IGNORECASE)


def norm(name: str) -> str:
    """归一键：小写、去分隔符；CJK 原样。"""
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (name or "").strip().lower())


def is_sensitive(name: str) -> bool:
    """单 token 的缩写 / 驼峰名大小写敏感（BERT ≠ Bert 人名、ALBERT ≠ Albert、RoBERTa ≠ Roberta）。
    多词短语不敏感：语料里同一短语的大小写随句位变（句首 Title Case / 句中小写），隔离快照实证
    LLM 给的「Top-1 Accuracy」因按敏感匹配，在正文「top-1 accuracy」上零提及被当作未接地丢弃。"""
    n = (name or "").strip()
    letters = [c for c in n if c.isalpha()]
    return len(letters) >= 2 and sum(1 for c in letters if c.isupper()) >= 2 and " " not in n


def entity_id(name: str) -> str:
    """稳定 id：归一键的 sha1 前 16 位——同一实体重算得到同一 id，重建幂等。"""
    return "kge_" + hashlib.sha1(norm(name).encode("utf-8")).hexdigest()[:16]


def tokens_of(text: str) -> list[tuple[str, int, int]]:
    """→ [(token 文本, 起, 止)]：字母数字段（含内部 - .）与 CJK 连续段。"""
    return [(m.group(0), m.start(), m.end()) for m in RE_TOKEN.finditer(text or "")]


def is_reference_section(section_path: str) -> bool:
    return bool(REF_SECTION_RE.search(section_path or ""))


def is_boilerplate(text: str) -> bool:
    """样板段判定：命中样板词且正文很短（长段里出现一次版权声明仍是正文）。"""
    t = text or ""
    if not BOILERPLATE_RE.search(t):
        return False
    return len(t) < 1200 or len(BOILERPLATE_RE.findall(t)) >= 2
