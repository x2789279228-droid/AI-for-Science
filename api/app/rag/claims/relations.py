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

修复四轮（vfix-round4 · 关系规则补全）：在既有 contradicts / replicates 判不出的对上
（原先返回 None 的对）新增 supports / extends 的**保守确定性档**，防误报三闸：
  ① 极性闸：仅正极性对进入（否定阈值句「不低于 80%」的语义太绕，宁可漏）；
  ② 同主体同指标闸：内容词框架必须「一方 ⊂ 另一方」（限定词只差一个、双向不同的
     base/large、GPT-3/GPT-4 永不命中）；限定词差一个但**无扩展线索**的仍不判
     （那正是既往刻意不判的模糊对，交给 LLM 档）；
  ③ 数值兼容闸：绝不与 contradicts 的「值位不同即矛盾」重叠——帧全同的单值对已被
     contradicts 先行吞掉，轮不到这里；supports 只在（a）一方给区间、另一方点值
     落在区间内（range_contains），（b）框架差限定词、值差在舍入容差内
     （granularity，≈ 不同粒度/约等于的一致）时产出；extends 只在数值全等
     （或双方都无数值）且超集侧带扩展线索（「也/同样/扩展到…」）时产出。
     数值不同且超容差、数值不同但框架子集（「集成模型 26.3 对 24.6」）一概不判。
惰性 LLM 关系档（llm_relation_tier）：只补规则判不出（None）且调用方显式请求的候选对，
批量一次调用、按 claim 对缓存、默认关（settings.claims_relation_llm）；LLM 不可用 /
解析失败回退 None（不产出假关系）。问答链路（verify/sufficiency/responder/记忆冲突）
不触发——它们只取 contradicts，且从不传 use_llm。
只对共享论文池的候选对判定——全图两两比对成本不可控（V2 注意事项）。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from decimal import Decimal, InvalidOperation

from ...config import settings
from ...llm import client as llm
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


# ---- 修复四轮：supports / extends 保守确定性档（只接既有分支判不出的对）----
# 区间连接词：两个数值之间的连接才算「数值区间」（逗号/顿号列举不算——「分别为 80、85」
# 是两个值不是范围）。波浪号/连字符/短横覆盖「80-85%」「80～85%」写法。
_RANGE_JOIN_RE = re.compile(r"(?:到|至|之间|区间|~|～|–|—|‐|‑|between|\band\b|/)")
# 扩展线索：内容词是子集关系、且**超集侧文本**出现线索才判 extends（「在 X 上也成立」
# 「扩展到更大规模」）。限定词差一个但没有线索的对（「集成模型」「（base 模型）」）
# 维持既往口径不判——那些是刻意留给 LLM 档的模糊对。
_EXTEND_CUE_RE = re.compile(
    r"也|同样|亦|还|扩展|推广|延伸|泛化|更大|更多|更长|大规模|"
    r"\balso\b|\bas\s+well\b|\bextend(?:s|ed|ing)?\b|\bgeneraliz(?:e|es|ed|ing|ation)?\b"
    r"|\bscale(?:s|d)?\s+(?:up|to)\b")
# supports 的舍入容差（granularity 档）：值差在舍入噪声内才算「约等于 / 不同粒度一致」。
# 1% 相对差或 0.005 绝对差（0-1 制指标小数末位的舍入量级）——超出即可能是真不同的值，
# 留给 contradicts 档（帧全同时先行命中）或 LLM 档，不调阈值硬凑。
_ROUND_REL_TOL = Decimal("0.01")
_ROUND_ABS_TOL = Decimal("0.005")


def _dec(tok: str) -> Decimal | None:
    """canonical_number 产物转 Decimal（防御：不可解析返回 None，不判）。"""
    try:
        return Decimal(str(tok or ""))
    except (InvalidOperation, ValueError):
        return None


def _subset_extra(small: Counter, big: Counter) -> dict | None:
    """small ⊆ big 且真子集时返回多重集差 extra；否则 None（双向不同/全同都不判）。"""
    if not small or (small - big):
        return None   # 空框架没有主体可比；双向不同的（base/large、GPT-3/GPT-4）不判
    extra = big - small
    return extra or None   # 全同交给 contradicts / replicates / 同一条论断分支


def _raw_numbers(light: str) -> list[tuple[str, int, int]]:
    """轻归一文本上的原始数值 token（含位置）——区间连接词检测用。
    @ 前缀守卫与 _template_and_numbers 同口径（Recall@20 里的数字不是值）。"""
    out: list[tuple[str, int, int]] = []
    for m in _MEASURE_RE.finditer(light):
        if m.start() and light[m.start() - 1] == "@":
            continue
        out.append((m.group(1), m.start(), m.end()))
    return out


def _supports_or_extends(text_a: str, text_b: str,
                         template_a: str, template_b: str) -> dict | None:
    """supports / extends 保守档：只接 rule_relation 既有分支全部判不出的对。

    防误报闸（顺序即优先级）：
    - 正极性（否定阈值句「不低于 80%」语义绕，宁可漏）；
    - S1 range_contains → supports(0.8)：内容词全同、一方单值另一方双值区间
      （区间连接词在场）、点值落在 [lo, hi] 内；
    - S2 granularity → supports(0.7)：框架差限定词（真子集）、双方单值、值差在
      舍入容差内（≈「约等于 / 不同粒度一致」）；多出的词含评价词则不判；
    - E1 scope_extension → extends(0.75)：框架真子集、数值全等（或双方无数值）、
      超集侧文本带扩展线索。
    relation 按**对称**语义判定（store 落边方向是新节点→既有节点，属时序方向，
    与 contradicts/replicates 同口径）；数值不同且超容差、子集但无线索（同值限定
    词对）一概不判——宁可漏，不误报。"""
    if template_a == template_b:
        return None   # 同模板对归既有分支（值位不同 = contradicts 已在上面判过）
    if polarity_of(text_a) != "positive" or polarity_of(text_b) != "positive":
        return None
    toks_a, nums_a = _frame_tokens(text_a)
    toks_b, nums_b = _frame_tokens(text_b)
    words_a = [v for k, v in toks_a if k == "w"]
    words_b = [v for k, v in toks_b if k == "w"]
    cnt_a, cnt_b = Counter(words_a), Counter(words_b)
    slots_a = sum(1 for k, _ in toks_a if k == "slot")
    slots_b = sum(1 for k, _ in toks_b if k == "slot")
    light_a, light_b = _light(text_a), _light(text_b)

    # S1：帧全同 + 点值/区间（1 vs 2 个数值位）。帧全同的其余形状（同位数的
    # 条件不同对）维持 None——那归 contradicts 分支管，这里不越界。
    if cnt_a == cnt_b:
        if {slots_a, slots_b} != {1, 2}:
            return None
        rng_light = light_b if slots_b == 2 else light_a
        point = _dec(nums_a[0] if slots_a == 1 else nums_b[0])
        raws = _raw_numbers(rng_light)
        if len(raws) != 2 or point is None:
            return None
        if not _RANGE_JOIN_RE.search(rng_light[raws[0][2]:raws[1][1]]):
            return None
        bounds = sorted(x for x in (_dec(canonical_number(raws[0][0])),
                                    _dec(canonical_number(raws[1][0]))) if x is not None)
        if len(bounds) != 2 or not (bounds[0] <= point <= bounds[1]):
            return None
        return {"relation": "supports", "confidence": 0.8, "relation_source": "rule",
                "evidence": {"rule": "range_contains", "point": str(point),
                             "range": [str(bounds[0]), str(bounds[1])],
                             "frame": sorted(cnt_a)}}

    small, big = (cnt_a, cnt_b) if len(words_a) <= len(words_b) else (cnt_b, cnt_a)
    extra = _subset_extra(small, big)
    if extra is None:
        return None
    if any(m in w for w in extra for m in _EVAL_MARKERS):
        return None   # 多出来的词是评价（「新最优成绩」）→ 编辑性从句，不判

    nums_small = nums_a if small is cnt_a else nums_b
    nums_big = nums_b if small is cnt_a else nums_a
    big_light = light_b if big is cnt_b else light_a
    # S2：差限定词的单值对，值差在舍入容差内 → supports。值全等的不走这里——
    # 同值+限定词是「改述还是不同论断」的模糊对，交给 E1（有线索）/ None（无线索）。
    if slots_a == 1 and slots_b == 1 and nums_small and nums_big:
        pv, bv = _dec(nums_small[0]), _dec(nums_big[0])
        if pv is not None and bv is not None and pv != bv:
            denom = max(abs(pv), abs(bv)) or Decimal(1)
            if (abs(pv - bv) / denom) <= _ROUND_REL_TOL or abs(pv - bv) <= _ROUND_ABS_TOL:
                return {"relation": "supports", "confidence": 0.7,
                        "relation_source": "rule",
                        "evidence": {"rule": "granularity",
                                     "numbers": [str(pv), str(bv)],
                                     "extra_words": sorted(extra)}}
    # E1：数值全等（或双方无数值）+ 扩展线索 → extends。数值不同的「扩展到更大
    # 规模」不在这里判（值位不同归 contradicts 管，语义归 LLM 档）。
    nums_equal = (not nums_small and not nums_big) or \
        Counter(nums_small) == Counter(nums_big)
    if nums_equal and _EXTEND_CUE_RE.search(big_light):
        return {"relation": "extends", "confidence": 0.75, "relation_source": "rule",
                "evidence": {"rule": "scope_extension",
                             "extra_words": sorted(extra),
                             "numbers": list(nums_big)}}
    return None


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
    if nums_a and nums_a == nums_b:
        sim = text_similarity(template_a, template_b)
        if sim >= sim_replicate:
            return {"relation": "replicates", "confidence": round(sim, 3),
                    "relation_source": "rule",
                    "evidence": {"numbers": nums_a, "sim": round(sim, 3)}}
    # 修复四轮：走到这里 = 既有 contradicts / replicates 分支全部判不出（原先返回 None）。
    # supports / extends 保守档只在这个 None 集合上生效——既有两类的输出一字不动
    # （verify / sufficiency / memory.conflict / copilot 都只取 contradicts，且带
    # 「relation != contradicts → 忽略」过滤，新关系不会泄漏进冲突路径）。
    return _supports_or_extends(str(text_a or ""), str(text_b or ""),
                                template_a, template_b)


# ---- 修复四轮：惰性 LLM 关系档（默认关；只补规则判不出的候选对）----

_LLM_ALLOWED = frozenset(("supports", "extends", "contradicts", "replicates", "none"))
_LLM_BATCH = 20            # 单次调用最多送入的对数（控 prompt 长度；超出分批顺序调）
_LLM_CACHE_MAX = 4096      # 进程内缓存上限（驻留进程防无界增长，FIFO 逐出）
_LLM_CACHE: dict[tuple[str, str], dict] = {}
# 内置提示（暂不进 app/prompts/*.yaml：claims.yaml 正被并行任务改动，避免冲突；
# 转正时随 prompts 目录版本化）。口径与规则档对齐：拿不准一律 none（宁漏勿错）。
_LLM_SYSTEM = (
    "你是论文论断关系标注器。对每对论断判断关系，relation 只能是以下之一：\n"
    "supports=同一主体同一指标、数值互相印证（区间包含、约等于、不同粒度一致）；\n"
    "extends=同一主体与指标上增加了条件/范围/版本（「在X上也成立」「扩展到更大规模」）；\n"
    "contradicts=同主体同指标数值或方向不一致；replicates=同结论的改述；"
    "none=以上都不是或拿不准。\n"
    "判定前自查：主体或指标不同的对绝不是 supports/extends。\n"
    '只输出 JSON：{"results":[{"i":<对编号>,"relation":"…","reason":"不超过40字"}]}，'
    "不许输出其它文字。")

# settings.claims_relation_llm：惰性档总闸（默认关）——即便调用方传 use_llm=True，
# 开关没开也直接返回空（真跑由 eval_relations.py --with-llm / 未来显式回填作业执行）。


def _pair_key(text_a: str, text_b: str) -> tuple[str, str]:
    """缓存键：按 text_norm（与图谱节点同一归一口径）字典序排列——同对无论谁先谁后
    命中同一份缓存。"""
    x, y = normalize_claim_text(text_a), normalize_claim_text(text_b)
    return (x, y) if x <= y else (y, x)


def _llm_chunks(todo: list[tuple[tuple[str, str], str, str]]) -> \
        Iterator[list[tuple[tuple[str, str], str, str]]]:
    for i in range(0, len(todo), _LLM_BATCH):
        yield todo[i:i + _LLM_BATCH]


def llm_relation_tier(pairs: Iterable[tuple[str, str]], *, use_llm: bool = False,
                      cache: dict | None = None, gate: bool | None = None,
                      diag: dict | None = None) -> dict[tuple[str, str], dict]:
    """惰性 LLM 关系档：批量判定规则判不出（None）的候选对。

    门控三重：调用方显式 use_llm=True ∧ 闸门（默认 settings.claims_relation_llm；调用方可
    用 gate= 另指一个开关——记忆冲突走 settings.memory_conflict_llm）∧ LLM 可用——问答链路
    （verify/sufficiency）不传 use_llm，故默认零触发、零开销。规则已判出的对直接跳过
    （不送 LLM、不覆盖规则结果）。

    返回 {pair_key: {"relation", "confidence", "relation_source": "llm", "reason"}}；
    relation ∈ supports/extends/contradicts/replicates/none（none = LLM 亦判无关，
    图上不建边但缓存，避免同对反复送审）。LLM 不可用 / 调用失败 / 解析失败 /
    非法关系值 → 该对不出现在返回里（调用方视为 None，即回退规则档口径）。
    结果按 claim 对缓存（进程内，FIFO 逐出；可传 cache 复用外部缓存字典）。
    diag（可选）：回填这次调用的落点 status（skipped / no_pairs / llm_unavailable / call_failed /
    parse_failed / ok）与 n_pairs / n_chunks——失败与「判不出」对调用方可区分。"""
    allowed = settings.claims_relation_llm if gate is None else gate
    if diag is not None:
        diag.update(status="skipped", n_pairs=0, n_chunks=0)
    if not (use_llm and allowed):
        return {}
    store = _LLM_CACHE if cache is None else cache
    out: dict[tuple[str, str], dict] = {}
    todo: list[tuple[tuple[str, str], str, str]] = []
    for a, b in pairs:
        if rule_relation(a, b) is not None:
            continue   # 规则已判出的对不送 LLM（惰性档只补 None）
        key = _pair_key(a, b)
        hit = store.get(key)
        if hit is not None:
            out[key] = hit
        else:
            todo.append((key, str(a or ""), str(b or "")))
    if diag is not None:
        diag.update(n_pairs=len(todo), n_chunks=0)
    if not todo:
        if diag is not None:
            diag["status"] = "no_pairs"
        return out
    if not llm.available():
        if diag is not None:
            diag["status"] = "llm_unavailable"
        return out
    for chunk in _llm_chunks(todo):
        if diag is not None:
            diag["n_chunks"] += 1
        listing = "\n".join(f"{i}. A: {t[1][:160]}\n   B: {t[2][:160]}"
                            for i, t in enumerate(chunk))
        try:
            res = llm.chat(
                [{"role": "system", "content": _LLM_SYSTEM},
                 {"role": "user", "content": f"<pairs>\n{listing}\n</pairs>"}],
                json_mode=True, max_tokens=120 + 40 * len(chunk),
                module="claims_relations", audit_prompt=chunk[0][1][:100],
                prompt_version="claims_relations@1")
        except Exception:  # noqa: BLE001 —— LLM 失败不是图谱阻断项，回退 None
            if diag is not None:
                diag["status"] = "call_failed"
            return out
        if not res.ok:
            if diag is not None:
                diag["status"] = "call_failed"
            return out
        try:
            m = re.search(r"\{.*\}", res.get("text") or "", re.DOTALL)
            data = json.loads(m.group(0)) if m else {}
        except (ValueError, TypeError):
            if diag is not None:
                diag["status"] = "parse_failed"
            return out
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            if diag is not None:
                diag["status"] = "parse_failed"
            return out
        for it in items:
            if not isinstance(it, dict):
                continue
            rel = str(it.get("relation") or "").strip().lower()
            if rel not in _LLM_ALLOWED:
                continue   # 非法关系值：该对不判（回退 None），不污染图
            try:
                idx = int(it.get("i"))
                key, _, _ = chunk[idx]
            except (ValueError, TypeError, IndexError):
                continue
            verdict = {"relation": rel, "confidence": None,
                       "relation_source": "llm",
                       "reason": str(it.get("reason") or "")[:120]}
            if len(store) >= _LLM_CACHE_MAX and key not in store:
                store.pop(next(iter(store)))   # FIFO 逐出（dict 保插入序）
            store[key] = verdict
            out[key] = verdict
    if diag is not None:
        diag["status"] = "ok"
    return out
