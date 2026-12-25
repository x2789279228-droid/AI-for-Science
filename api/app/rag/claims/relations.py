"""V2 · claim 关系判定（规则优先，保守版）：同论文池内的 contradicts / replicates 候选。

规则口径（修复一轮 F1：用召回换精确率，徽标给用户看，误报比漏报伤）：
- 极性不同 → 不产出任何关系（否定句和肯定句不走规则）；
- 取「数值位」：数字不与英文字母粘连才算数值（紧挨字母的是型号、版本号，留在模板里），
  量级后缀 k/m/b/g 和百分号随数值一起取；
- 数值位换成占位符得「模板」：两条论断**模板完全相同**（同主体、同指标、同条件）且
  数值序列等长、恰好只有一个位置不同 → contradicts（其余位置数值是条件，条件变了不冲突）；
- 模板相同、数值全等 → 不产出（那是同一条论断）；数值等价按 F5 数值归一（小数尾零、
  千分位、百分号换算：88.55% ≡ 0.8855）；
- 模板不同时的改述（修复二轮）：去掉虚词、指标词按中英词表归一后，内容词多重集相同
  （不分语序），除最后一个数值外其余数值相同、最后一个数值不同 → contradicts（置信 0.9）。
  内容词多一个少一个都不算——限定词（「集成模型」「（base 模型）」）差一个就是不同论断；
- 模板不同、数值相同、相似度 ≥0.9 的改述 → replicates（原规则保留，极性不同除外）；
- sim_conflict 参数保留但不再用于 contradicts（兼容旧调用签名）；V8 记忆域阈值改回默认。
extends/supports 语义判定留给 LLM 档（未启用，不产出假关系）。
只对共享论文池的候选对判定——全图两两比对成本不可控（V2 注意事项）。
"""
from __future__ import annotations

import re
from collections import Counter

from .extract import (
    _WIDTH,
    canonical_number,
    normalize_claim_text,
    polarity_of,
    text_similarity,
)

_SIM_CONFLICT = 0.80
_SIM_REPLICATE = 0.90

# 数值位（在保留空白的轻归一文本上定位）：数字（可带小数、千分位）不能紧挨字母/数字/连字符/下划线
# （P100 / GPT-3 / BERT-large / h_dim 内的数字留在模板里）；量级后缀 k/m/b/g 与百分号
# 随数值一起取；其后同样不能紧跟字母数字/连字符/下划线，也不能是「. 数字」——否则正则会
# 回溯成只取整数部分（'0.02s' 曾被取成 0）。
_MEASURE_RE = re.compile(
    r"(?<![a-z0-9\-_.])((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[kmbg])?%?)(?![a-z0-9\-_]|\.\d)")
_PLACEHOLDER = "#"

# ---- 修复二轮：模板不同、但「内容相同只换一个值」的改述 ----
# 「…的 M 为 V」↔「…取得 V 的 M」、语序调换、中英指标词互换。判据：去掉虚词后的内容词
# 多重集相同（不分语序），除最后一个数值外其余数值相同，最后一个数值不同。内容词多一个
# 少一个都不算冲突——「集成模型」「（base 模型）」这类限定词只差一个，放进容差就会误报。
_FRAME_TOKEN_RE = re.compile(r"\x00\d+\x00|[a-z0-9][a-z0-9_+\-./@]*|[\u4e00-\u9fff]+")
# 中文虚词与系动词/取得类动词：不承载「主体 / 指标 / 条件」
_FRAME_STOP_CJK = ("取得", "达到", "以及", "或者", "以上", "以下", "之间", "关于", "其中", "在该", "在这",
                   "在", "上", "下", "的", "为", "是", "有", "了", "中", "时", "和", "与", "就", "都", "也",
                   "其", "该", "约", "共", "于", "至", "到", "从", "对", "把", "被", "里", "内", "仅", "只",
                   "等", "并", "而", "则", "又", "还", "更", "最", "较", "个", "项", "次", "种", "所",
                   # 情态 / 使役
                   "能", "会", "可", "可以", "使", "让", "将",
                   # 泛称尾巴：「KiTS19 数据集」「Dice 分数」「HalfCheetah 环境」「GPT-3 模型」= 本名本身
                   "数据集", "分数", "得分", "指标", "基准", "任务", "模型", "方法", "环境", "结果")
_FRAME_STOP_EN = frozenset(
    ("the", "a", "an", "of", "on", "in", "at", "is", "are", "was", "were", "be", "been", "has", "have",
     "had", "with", "for", "to", "by", "and", "or", "its", "it", "that", "which", "as", "achieves",
     "achieved", "achieve", "reaches", "reached", "reach", "obtains", "obtained", "obtain", "gets",
     "got", "yields", "yielded", "over", "into", "from", "per", "than"))
# 中英指标词归到同一概念（改述常把「准确率」换成 accuracy）。只在词表内的互换才算同一个词。
_METRIC_LEXICON: tuple[tuple[str, ...], ...] = (
    ("acc", "准确率", "accuracy", "正确率"),
    ("ppl", "困惑度", "perplexity"),
    ("precision", "精确率", "精准率", "precision"),
    ("recall", "召回率", "recall"),
    ("em", "精确匹配率", "精确匹配", "em"),
    ("f1", "f1"),
    ("params", "参数量", "参数个数", "parameters", "params"),
    ("layers", "层数", "layers"),
    ("mae", "mae"),
    ("wer", "词错误率", "wer"),
)
_METRIC_CANON = {w: group[0] for group in _METRIC_LEXICON for w in group}
# 分词用的中文词表 = 指标词 + 虚词（最长优先）；表外连续汉字并成一个词
_FRAME_CJK_LEXICON = tuple(sorted(
    {w for group in _METRIC_LEXICON for w in group if "\u4e00" <= w[0] <= "\u9fff"}
    | set(_FRAME_STOP_CJK), key=len, reverse=True))
# 尾部从句里的评价词：多出来的部分是对值的评价（「新最优成绩」），不是在限定主体或条件
_EVAL_MARKERS = ("最优", "最佳", "最好", "新优", "领先", "超过", "优于", "胜过", "提升", "改进", "表明",
                 "说明", "意味着", "成绩", "纪录", "记录", "水平", "表现", "突出", "显著",
                 "sota", "best", "record", "outperform", "surpass", "improve", "gain", "leading")


def _light(text: str) -> str:
    """轻归一：全角→半角 + 小写，保留空白与标点（数值位需要词边界信息）。"""
    return str(text or "").translate(_WIDTH).lower()


def _template_and_numbers(text: str) -> tuple[str, list[str]]:
    """返回 (模板, 归一后的数值序列)。模板 = 数值位替换 # 后再走常规归一化。"""
    light = _light(text)
    nums: list[str] = []

    def _sub(m: re.Match) -> str:
        if m.start() and light[m.start() - 1] == "@":
            return m.group(0)      # Recall@20 / NDCG@10：数字是指标名的一部分，不是值
        nums.append(canonical_number(m.group(1)))
        return _PLACEHOLDER

    replaced = _MEASURE_RE.sub(_sub, light)
    return normalize_claim_text(replaced), nums


def _split_cjk(run: str) -> list[str]:
    """连续汉字按词表切分（最长优先）；表外的连续汉字并成一个词。"""
    out: list[str] = []
    buf = ""
    i = 0
    while i < len(run):
        key = next((k for k in _FRAME_CJK_LEXICON if run.startswith(k, i)), "")
        if key:
            if buf:
                out.append(buf)
                buf = ""
            out.append(key)
            i += len(key)
        else:
            buf += run[i]
            i += 1
    if buf:
        out.append(buf)
    return out


def _frame_tokens(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """论断的「框架」→ ([('slot', 序号) | ('w', 内容词)…], 按出现顺序的数值序列)。
    内容词 = 去掉虚词、指标词按词表归一后的词。"""
    light = _light(text)
    nums: list[str] = []

    def _sub(m: re.Match) -> str:
        if m.start() and light[m.start() - 1] == "@":
            return m.group(0)      # 指标名里的数字（见 _template_and_numbers）
        nums.append(canonical_number(m.group(1)))
        return f" \x00{len(nums) - 1}\x00 "

    tokens: list[tuple[str, str]] = []
    for m in _FRAME_TOKEN_RE.finditer(_MEASURE_RE.sub(_sub, light)):
        tok = m.group(0).rstrip(".@")
        if tok.startswith("\x00"):
            tokens.append(("slot", tok[1:-1]))
            continue
        if "\u4e00" <= tok[0] <= "\u9fff":
            words = _split_cjk(tok)
        else:
            words = [tok]
        for w in words:
            if w in _FRAME_STOP_CJK or w in _FRAME_STOP_EN:
                continue
            tokens.append(("w", _METRIC_CANON.get(w, w)))
    return tokens, nums


def _frame_conflict(text_a: str, text_b: str) -> dict | None:
    """模板不同的改述 → contradicts。两档：

    - frame_equal（置信 0.9）：内容词多重集相同、只换了一个值（最后一个数值）；
    - trailing_eval（置信 0.8）：一方多出的内容词全在它的值之后，且含评价词（「为单模型维度的
      新最优成绩」）——多出来的限定词如果在值之前（「集成模型」「（base 模型）」），不是冲突。

    最后一个数值当「值」：条件数字（batch size、年份、层数）通常在值之前，它们必须相同；
    值不是最后一个数值的论断（值后面还有数字）按不冲突处理——宁可漏，不误报。"""
    toks_a, nums_a = _frame_tokens(str(text_a or ""))
    toks_b, nums_b = _frame_tokens(str(text_b or ""))
    frame_a = [v for k, v in toks_a if k == "w"]
    frame_b = [v for k, v in toks_b if k == "w"]
    if not frame_a or not frame_b or not nums_a or not nums_b:
        return None
    if nums_a[-1] == nums_b[-1] or Counter(nums_a[:-1]) != Counter(nums_b[:-1]):
        return None
    ev = {"numbers_a": nums_a, "numbers_b": nums_b}

    def _out(rule: str, conf: float, words: list[str]) -> dict:
        return {"relation": "contradicts", "confidence": conf, "relation_source": "rule",
                "evidence": ev | {"frame": sorted(set(words)), "rule": rule}}

    cnt_a, cnt_b = Counter(frame_a), Counter(frame_b)
    if cnt_a == cnt_b:
        return _out("frame_equal", 0.9, frame_a)
    (toks_l, cnt_l, frame_l), (_, cnt_s, _) = (
        ((toks_a, cnt_a, frame_a), (toks_b, cnt_b, frame_b)) if len(frame_a) >= len(frame_b)
        else ((toks_b, cnt_b, frame_b), (toks_a, cnt_a, frame_a)))
    extra = cnt_l - cnt_s
    if not extra or (cnt_s - cnt_l):
        return None
    last_slot = max(i for i, (k, _) in enumerate(toks_l) if k == "slot")
    trailing = [v for i, (k, v) in enumerate(toks_l) if k == "w" and i > last_slot and extra.get(v)]
    if len(trailing) != sum(extra.values()):
        return None
    if not any(m in "".join(trailing) for m in _EVAL_MARKERS):
        return None
    return _out("trailing_eval", 0.8, frame_l)


def rule_relation(text_a: str, text_b: str, *, sim_conflict: float = _SIM_CONFLICT,
                  sim_replicate: float = _SIM_REPLICATE) -> dict | None:
    """两条论断文本的规则关系判定。无关系返回 None（不硬凑）。

    sim_conflict 保留签名兼容（不再用于 contradicts——模板相同才进入判定，相似度
    不再是门槛；低于 0.80 的旧阈值语义已收敛为「模板完全相同」）；sim_replicate
    控制改述 replicates 的相似度门槛。"""
    del sim_conflict
    if polarity_of(text_a) != polarity_of(text_b):
        return None
    template_a, nums_a = _template_and_numbers(str(text_a or ""))
    template_b, nums_b = _template_and_numbers(str(text_b or ""))
    if not template_a or not template_b:
        return None
    if template_a == template_b:
        # 模板完全相同 = 同主体同指标同条件（代理条件）
        if not nums_a or len(nums_a) != len(nums_b) or nums_a == nums_b:
            return None   # 数值全等 = 同一条论断
        diff_positions = sum(1 for x, y in zip(nums_a, nums_b) if x != y)
        if diff_positions != 1:
            return None   # 多个位置不同 = 条件不同，不是矛盾
        if nums_a[-1] == nums_b[-1]:
            return None   # 值相同、只差前面的条件数字（batch size=32 对 64、吞吐都是 120）
        return {"relation": "contradicts", "confidence": 1.0,
                "relation_source": "rule",
                "evidence": {"numbers_a": nums_a, "numbers_b": nums_b,
                             "template": template_a}}
    relaxed = _frame_conflict(str(text_a or ""), str(text_b or ""))
    if relaxed:
        return relaxed
    if not nums_a or nums_a != nums_b:
        return None
    sim = text_similarity(template_a, template_b)
    if sim >= sim_replicate:
        return {"relation": "replicates", "confidence": round(sim, 3),
                "relation_source": "rule",
                "evidence": {"numbers": nums_a, "sim": round(sim, 3)}}
    return None
