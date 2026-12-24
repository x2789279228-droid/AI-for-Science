"""V2 · claims 抽取归一化：把 verify 产出的 claim 字典规范化为图谱节点键。"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher

# 常见含「不/未/无/非」但并非否定的词：先掩掉再判极性（「非常重要」「未来工作」不误判否定）
_NON_NEG_WORDS = ("非常", "未来", "无论", "除非", "不断", "不仅", "不久", "不少",
                  "无非", "无比")
# 否定/限定词（中文 + 英文，带英文词边界）：出现即判 negative——否定句与正句绝不合并
# （V2 注意事项）。中文先掩非否定词；英文补 \bnot\b/\bno\b/n't/\bwithout\b 等边界。
_NEG_RE = re.compile(
    r"不|未|无|没有|无法|未明确|不存在|cannot|\bnot\b|\bno\b|n't|\bwithout\b|"
    r"\bneither\b|\bnor\b|\bunable\b|\bnever\b|\bno\s+evidence\b",
    re.IGNORECASE)
# 全角→半角（与 rag/verify.py 同款映射）
_WIDTH = str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
                       "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
                       "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
# 标点与空白：归一化时剥除（排版差异不改变论断身份）。
# 小数点（两侧数字）和百分号（数字后）保留——此前剥掉会让「5.0」与「50」撞同一 ID。
_PUNCT_RE = re.compile(r"[\s。．,，、；;：:！!？?（）()「」『』\"'`・·\-—–_$]")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")


def _strip_non_semantic_dots(t: str) -> str:
    """只保留两侧都是数字的小数点、紧跟数字后的百分号。"""
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", "", t)
    t = re.sub(r"(?<!\d)%", "", t)
    return t


def normalize_claim_text(text: str) -> str:
    """论断文本归一：全角→半角、剥空白与标点、小写。稳定去重键的基座。

    小数点和数字后的百分号保留（数值语义的一部分）：`5.0` ≠ `50`。"""
    t = str(text or "").translate(_WIDTH)
    t = _PUNCT_RE.sub("", t)
    t = _strip_non_semantic_dots(t)
    return t.lower()


def _light_norm(text: str) -> str:
    """轻归一：全角转半角、保留空格/标点——用于极性判定的英文词边界。"""
    return str(text or "").translate(_WIDTH)


def _mask_non_neg(text: str) -> str:
    t = text
    for w in _NON_NEG_WORDS:
        t = t.replace(w, "□")
    return t


def polarity_of(text: str) -> str:
    """极性：否定/限定词出现 → negative；否则 positive。（qualified 判定留待 LLM 档）

    轻归一后先掩常见非否定词，再匹配中英两套标记（英文用词边界避免子串误命中）。"""
    t = _mask_non_neg(_light_norm(text))
    return "negative" if _NEG_RE.search(t) else "positive"


def claim_id_for(text_norm: str, scope: str = "", polarity: str = "",
                 raw_text: str = "") -> str:
    """确定性稳定 ID：sha1(text_norm|scope|polarity)[:12]。否定词不同 → 不同 id。

    raw_text：原始（未归一）文本，供极性检测保留英文词边界；未给时用 text_norm。"""
    t = normalize_claim_text(text_norm)
    pol = polarity or polarity_of(raw_text or text_norm)
    key = f"{t}|{scope or ''}|{pol}"
    return f"clm_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def canonical_number(token: str) -> str:
    """数值 token 的等价形式：小数尾零、千分位、百分号换算（88.55% → 0.8855）。

    量级后缀 k/m/b/g 随数值一起换算。不可解析时原样返回。"""
    tok = str(token or "").strip().lower().replace(",", "")
    if not tok:
        return tok
    pct = tok.endswith("%")
    if pct:
        tok = tok[:-1]
    mult = Decimal(1)
    if tok and tok[-1] in "kmbg" and tok[:-1].replace(".", "", 1).isdigit():
        mult = {"k": Decimal(10) ** 3, "m": Decimal(10) ** 6,
                "b": Decimal(10) ** 9, "g": Decimal(10) ** 9}[tok[-1]]
        tok = tok[:-1]
    try:
        d = Decimal(tok) * mult
    except (InvalidOperation, ValueError):
        return token
    if pct:
        d /= Decimal(100)
    out = format(d.normalize(), "f")
    if out == "-0":
        out = "0"
    return out


def extract_numbers(text_norm: str) -> list[str]:
    """论断中的数值 token（归一化等价形式）——关系判定的「同指标数值比对」输入。"""
    t = str(text_norm or "").translate(_WIDTH).replace(",", "")
    return sorted({canonical_number(m) for m in _NUM_RE.findall(t)})


def text_similarity(a_norm: str, b_norm: str) -> float:
    """改述相似度（difflib，短文本够用；embedding 口径金标校准后再上）。"""
    if not a_norm or not b_norm:
        return 0.0
    return SequenceMatcher(None, a_norm, b_norm, autojunk=False).ratio()
