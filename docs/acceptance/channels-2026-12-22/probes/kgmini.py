"""探针用最小规则抽取器（后续移植进 app/rag/kg/lexicon.py + extract.py）。

- 种子词表 → 实体（canonical / type / aliases 含中文）。
- 匹配：文本切 token（字母数字段 / CJK 连续段），1..N-gram 归一后查表；最长匹配优先。
  缩写 / 驼峰名大小写敏感（BERT ≠ Bert 人名），短语大小写不敏感。
- 未知候选：缩写 / 驼峰 / 技术连字符词；类型看上下文提示语。
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

TYPES = ("method", "model", "dataset", "task", "metric", "other")

# (canonical, type, aliases) —— 面向 NLP/DL 语料的领域种子词表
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
    ("scaled dot-product attention", "method", ["scaled dot product attention", "缩放点积注意力", "点积注意力"]),
    ("masked language modeling", "method", ["masked language model", "MLM", "掩码语言模型", "掩码语言建模"]),
    ("next sentence prediction", "method", ["NSP", "next-sentence prediction", "下一句预测"]),
    ("sentence-order prediction", "method", ["SOP", "sentence order prediction", "句序预测"]),
    ("replaced token detection", "method", ["RTD", "替换词检测"]),
    ("permutation language modeling", "method", ["permutation language model", "排列语言建模"]),
    ("autoregressive language modeling", "method", ["autoregressive language model", "自回归语言建模", "自回归"]),
    ("denoising", "method", ["denoising autoencoding", "去噪"]),
    ("layer normalization", "method", ["LayerNorm", "layer norm", "层归一化"]),
    ("batch normalization", "method", ["BatchNorm", "batch norm", "批归一化"]),
    ("RMSNorm", "method", ["RMSNorm", "rms norm", "均方根归一化"]),
    ("dropout", "method", ["drop out", "丢弃法", "随机失活"]),
    ("residual connection", "method", ["residual connections", "skip connection", "skip connections", "残差连接"]),
    ("positional encoding", "method", ["positional embeddings", "positional embedding", "position embedding",
                                       "位置编码", "位置嵌入"]),
    ("beam search", "method", ["束搜索"]),
    ("label smoothing", "method", ["标签平滑"]),
    ("learning rate warmup", "method", ["warmup", "warm-up", "warm up steps", "学习率预热", "预热"]),
    ("inverse square root schedule", "method", ["inverse sqrt", "inverse-square-root", "反平方根调度"]),
    ("weight decay", "method", ["权重衰减"]),
    ("Adam", "method", ["adam optimizer", "adam 优化器"]),
    ("AdamW", "method", ["adam with weight decay"]),
    ("Adafactor", "method", []),
    ("SGD", "method", ["stochastic gradient descent", "随机梯度下降"]),
    ("mixed precision training", "method", ["mixed precision", "fp16 training", "混合精度训练", "混合精度"]),
    ("activation checkpointing", "method", ["activation checkpoint", "gradient checkpointing", "激活检查点"]),
    ("gradient accumulation", "method", ["梯度累积"]),
    ("sliding window attention", "method", ["sliding window", "滑动窗口注意力", "滑动窗口"]),
    ("global attention", "method", ["全局注意力"]),
    ("sparse attention", "method", ["稀疏注意力"]),
    ("axial attention", "method", ["轴注意力"]),
    ("tiling", "method", ["IO-Aware", "IO-aware tiling", "分块计算"]),
    ("parameter sharing", "method", ["cross-layer parameter sharing", "cross-layer sharing", "参数共享"]),
    ("factorized embedding parameterization", "method", ["factorized embedding", "因式分解的词嵌入参数化"]),
    ("knowledge distillation", "method", ["distillation", "蒸馏", "知识蒸馏"]),
    ("quantization", "method", ["量化", "quantize"]),
    ("pruning", "method", ["剪枝"]),
    ("tensor parallelism", "method", ["张量并行", "tensor parallel"]),
    ("pipeline parallelism", "method", ["流水线并行", "pipeline parallel"]),
    ("data parallelism", "method", ["数据并行", "data parallel"]),
    ("in-context learning", "method", ["ICL", "few-shot learning", "few-shot", "上下文学习", "情境学习", "少样本学习"]),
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
    ("learning rate schedule", "method", ["learning rate scheduling", "lr schedule", "学习率调度", "学习率衰减"]),
    ("attention mechanism", "method", ["attention mechanisms"]),
    ("backpropagation", "method", ["back-propagation", "反向传播"]),
    ("momentum", "method", ["动量"]),
    ("cross-entropy loss", "method", ["cross entropy loss", "交叉熵损失", "交叉熵"]),
    ("negative log-likelihood", "method", ["negative log likelihood", "NLL", "负对数似然"]),
    # ---- 数据集 ----
    ("WMT 2014 EN-DE", "dataset", ["wmt14 en-de", "wmt 2014 en-de", "wmt14 english-to-german", "wmt14 英德",
                                   "wmt 2014 english to german", "WMT14", "WMT 2014 English-German",
                                   "WMT 2014 英德"]),
    ("WMT 2014 EN-FR", "dataset", ["wmt14 en-fr", "wmt 2014 en-fr", "wmt 2014 english to french", "wmt14 英法"]),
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
    ("question answering", "task", ["问答", "reading comprehension", "machine reading comprehension", "阅读理解",
                                    "机器阅读理解"]),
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
    ("parameter count", "metric", ["number of parameters", "参数量", "参数个数", "参数数量", "模型大小", "模型规模"]),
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

# 类型提示语（±窗内计数取多者；并列按 数据集 > 指标 > 模型 > 任务 > 方法）
CUES = {
    "dataset": r"\b(datasets?|benchmarks?|corpus|corpora|test set|dev set|development set|held-out|"
               r"evaluated? on|trained on|wmt|squad|glue|superglue|mnli|sst|qqp|qnli|lambada|conll|imagenet|"
               r"bookscorpus|wikitext|common crawl|c4)\b",
    "metric": r"\b(scores?|accuracy|bleu|perplexity|f1|rouge|wer|precision|recall|auroc|auc|metric|metrics|"
              r"evaluat\w*|achiev\w*|latency|throughput|speed-?up|nats|bpb)\b",
    "model": r"\b(models?|architectures?|encoders?|decoders?|we propose|we present|we introduce|our approach|"
             r"outperform\w*|state[- ]of[- ]the[- ]art|sota|baselines?|backbones?|networks?)\b",
    "task": r"\b(tasks?|translation|classification|inference|question answering|summarization|comprehension|"
            r"recognition|generation|modell?ing|segmentation|detection|retrieval|objectives?|downstream)\b",
    "method": r"\b(methods?|mechanisms?|techniques?|algorithms?|attention|layers?|norm\w*|regulari[sz]\w*|"
              r"optimi[sz]\w*|schedules?|dropout|training|fine-?tun\w*|pre-?train\w*|loss|objective|"
              r"initiali[sz]\w*|activation|embedding|positional|reversib\w*|parallel\w*|tiling|distill\w*)\b",
}
_CUE_PRIORITY = ("dataset", "metric", "model", "task", "method")
_CUE_RX = {k: re.compile(v) for k, v in CUES.items()}

# 候选名过滤：英文常用词 / 论文版式词（小写比较）
STOP = frozenset("""
a an the and or of in on for to with by from as at via into over under between among through without
within toward towards upon per vs versus its their our his her we you they it this that these those is are
was were be been being can could may might will would shall should must have has had do does did not no nor
but if then than so such very more most less least also only just both each all any some other others same
one two three first second third well how what when where which who why non about beyond across behind
using use used based novel note notes letter short preliminary extended version paper
january february march april may june july august september october november december
proceedings conference journal international annual workshop symposium advances chapter transactions
association press university technical report preprint arxiv doi pp vol ed eds edition series volume number
issue part inc springer elsevier ieee acm natural processing information
table tables figure figures fig section sections appendix algorithm equation eq abstract
introduction related conclusions conclusion references results experiments experimental acknowledgments
acknowledgements supplementary overview background discussion limitations future
english german french chinese germanic european american western eastern asian
however moreover furthermore additionally specifically respectively namely therefore thus hence
since while whereas although though despite unless until whenever wherever
i ii iii iv vi vii viii ix xi xii xiii xiv xv xvi xvii xviii xix xx
et al
""".split())

MAX_NGRAM = 7

_RE_TOKEN = re.compile(r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|[\u4e00-\u9fff]+")
_RE_ACRONYM = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Za-z0-9]{1,11}(?:-[A-Za-z0-9.]+)*)(?![A-Za-z0-9])")
_RE_CAMEL = re.compile(r"(?<![A-Za-z0-9-])([a-z]+[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)*)(?![A-Za-z0-9])")
_RE_HYPHEN_TECH = re.compile(
    r"(?<![A-Za-z0-9])((?:self|cross|multi|pre|fine|zero|few|one|two|in|low|token|word|sentence|"
    r"layer|head|mixed|long|open|sub|non|co|bi|piece|rank|shot|point|step|task|time|weight|mask|beam|heat|"
    r"sparse|dense|auto|state)-[a-z][a-z0-9]*(?:-[a-z0-9]+)*)"
    r"(?![A-Za-z0-9])")
# 会议 / 出版物 / 机构 / 厂商：是出处不是文献实体
VENUE = frozenset("""
acl emnlp naacl iclr icml neurips nips aaai cvpr iccv eccv ijcai coling corr arxiv jmlr tacl pascal cvf
wsdm sigir kdd www usenix usenix atc osdi sosp eurosys isca micro asplos hpca sc chan icassp interspeech
colm uai aistats accv bmvc wacv tip tpami nature science ieee elsevier springer acm morgan claypool
openai nvidia google deepmind microsoft facebook meta amazon alibaba tencent baidu huawei
tensorflow pytorch jax huggingface hugging face
""".split())
_RE_NOTATION = re.compile(r"^[A-Z]{1,2}\d*$|^[A-Z]\d+[a-z]?$|^[A-Za-z]\d[A-Za-z]?$")


def norm(name: str) -> str:
    """归一键：小写、去分隔符；CJK 原样。"""
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (name or "").strip().lower())


def is_sensitive(name: str) -> bool:
    """缩写 / 驼峰名大小写敏感（BERT ≠ Bert 人名、ALBERT ≠ Albert）。"""
    letters = [c for c in name if c.isalpha()]
    return len(letters) >= 2 and sum(1 for c in letters if c.isupper()) >= 2


def entity_id(name: str) -> str:
    return "kge_" + hashlib.sha1(norm(name).encode("utf-8")).hexdigest()[:16]


def tokens_of(text: str) -> list[tuple[str, int, int]]:
    """→ [(token 文本, 起, 止)]；字母数字段（含内部 - .）与 CJK 连续段。"""
    return [(m.group(0), m.start(), m.end()) for m in _RE_TOKEN.finditer(text or "")]


@dataclass
class Entity:
    eid: str
    name: str
    type: str
    aliases: list[str] = field(default_factory=list)
    source: str = "seed"


class Lexicon:
    def __init__(self) -> None:
        self.ents: dict[str, Entity] = {}
        self._ci: dict[str, str] = {}      # 归一键 → eid（大小写不敏感）
        self._cs: dict[str, str] = {}      # 原样去分隔符 → eid（大小写敏感）
        self._zh: list[tuple[str, str]] = []   # (中文别名, eid)
        self._n = 0

    def add(self, name: str, etype: str, aliases: list[str] | None = None, source: str = "seed") -> str:
        eid = entity_id(name)
        e = self.ents.get(eid)
        if e is None:
            e = Entity(eid=eid, name=name, type=etype, source=source)
            self.ents[eid] = e
        for a in [name, *(aliases or [])]:
            a = (a or "").strip()
            if not a:
                continue
            if a not in e.aliases and a != e.name:
                e.aliases.append(a)
            if re.search(r"[\u4e00-\u9fff]", a):
                self._zh.append((a, eid))
                continue
            raw = re.sub(r"[\s\-_.]+", "", a)
            if is_sensitive(a):
                self._cs.setdefault(raw, eid)
            else:
                self._ci.setdefault(raw.lower(), eid)
            self._n = max(self._n, len(tokens_of(a)))
        return eid

    def build(self) -> "Lexicon":
        self._zh.sort(key=lambda kv: -len(kv[0]))
        return self

    def find(self, text: str) -> list[tuple[str, int, int, str]]:
        """文本 → [(eid, 起, 止, 表面形式)]；最长匹配优先、不重叠。"""
        toks = tokens_of(text)
        claimed = [False] * len(toks)
        out: list[tuple[str, int, int, str]] = []
        nmax = min(self._n, MAX_NGRAM)
        for n in range(nmax, 0, -1):
            for s in range(0, len(toks) - n + 1):
                if any(claimed[s:s + n]):
                    continue
                t0, a = toks[s][1], toks[s][2]
                raw = re.sub(r"[\s\-_.]+", "", "".join(t[0] for t in toks[s:s + n]))
                eid = self._cs.get(raw) or self._ci.get(raw.lower())
                if eid:
                    for k in range(s, s + n):
                        claimed[k] = True
                    out.append((eid, a, toks[s + n - 1][2], text[a:toks[s + n - 1][2]]))
        # CJK 段内的中文别名（子串匹配）
        for tok, a, b in toks:
            if not re.search(r"[\u4e00-\u9fff]", tok):
                continue
            taken: list[tuple[int, int]] = []
            for alias, eid in self._zh:
                for m in re.finditer(re.escape(alias), tok):
                    if any(not (m.end() <= x or m.start() >= y) for x, y in taken):
                        continue
                    taken.append((m.start(), m.end()))
                    out.append((eid, a + m.start(), a + m.end(), m.group(0)))
        out.sort(key=lambda h: h[1])
        return out

    def link(self, text: str) -> list[tuple[str, str]]:
        """查询 → [(eid, 表面形式)]（去重，保序）。"""
        seen: set[str] = set()
        out = []
        for eid, _a, _b, surf in self.find(text):
            if eid not in seen:
                seen.add(eid)
                out.append((eid, surf))
        return out


def seed_lexicon() -> Lexicon:
    lx = Lexicon()
    for name, etype, aliases in SEED:
        lx.add(name, etype, aliases)
    return lx.build()


def cue_type(window: str, default: str = "other") -> str:
    """±窗上下文 → 类型（提示语计数取多者）。"""
    w = window.lower()
    best, best_n = default, 0
    for t in _CUE_PRIORITY:
        n = len(_CUE_RX[t].findall(w))
        if n > best_n:
            best, best_n = t, n
    return best


def rule_candidates(texts: list[str], known: Lexicon, window: int = 60
                    ) -> dict[str, tuple[str, Counter, int]]:
    """未知候选：形态正则 → {表面形式: (类型, 形态计数, 提示语票数)}。

    过滤：STOP、已是种子、全大写但小写形态在语料里更常见（标题全大写时的普通词）。
    """
    cand: Counter = Counter()
    lower_cnt: Counter = Counter()
    votes: dict[str, Counter] = defaultdict(Counter)
    forms: dict[str, Counter] = defaultdict(Counter)
    for t in texts:
        toks = tokens_of(t)
        for tok, _a, _b in toks:
            if tok.islower() and len(tok) > 1:
                lower_cnt[tok] += 1
        for m in _RE_ACRONYM.finditer(t):
            w = m.group(1)
            letters = [c for c in w if c.isalpha()]
            caps = sum(1 for c in letters if c.isupper())
            if len(letters) < 3 or w.lower() in STOP or w.lower() in VENUE or _RE_NOTATION.match(w):
                continue   # ≤2 字母的是记号（L1 / QK / XL）；出处类不是文献实体
            if not (caps >= 2 or any(ch.isdigit() for ch in w)):
                continue
            if w.isupper() and lower_cnt.get(w.lower(), 0) >= 3 * (cand.get(w, 0) + 1):
                continue   # WITH / AND 这类：小写形态常见 → 普通词
            cand[w] += 1
            forms[w]["acronym"] += 1
            votes[w][cue_type(t[max(0, m.start() - window):m.end() + window])] += 1
        for m in _RE_CAMEL.finditer(t):
            w = m.group(1)
            if len(w) < 6 or w.lower() in STOP or w.lower() in VENUE:
                continue
            cand[w] += 1
            forms[w]["camel"] += 1
            votes[w][cue_type(t[max(0, m.start() - window):m.end() + window])] += 1
        for m in _RE_HYPHEN_TECH.finditer(t):
            w = m.group(1)
            if w in STOP or "-" not in w:
                continue
            cand[w] += 1
            forms[w]["hyphen"] += 1
            votes[w][cue_type(t[max(0, m.start() - window):m.end() + window])] += 1
    known_keys = {norm(s) for s in list(known._ci) + list(k.lower() for k in known._cs)}
    out = {}
    for w, n in cand.items():
        if norm(w) in known_keys:
            continue
        etype = votes[w].most_common(1)[0][0] if votes[w] else "other"
        out[w] = (etype, forms[w], n)
    return out
