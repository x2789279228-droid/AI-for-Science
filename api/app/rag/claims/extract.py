"""V2 · claims 抽取归一化：把 verify 产出的 claim 字典规范化为图谱节点键。"""
from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher

# 否定/限定词（中文 + 英文）：出现即判 negative——否定句与正句绝不合并（V2 注意事项）
_NEG_RE = re.compile(r"不|未|无|非|没有|无法|未明确|不存在|cannot|does not|do not|"
                     r"did not|not available|never|no evidence", re.IGNORECASE)
# 全角→半角（与 rag/verify.py 同款映射）
_WIDTH = str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
                       "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
                       "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
# 标点与空白：归一化时剥除（排版差异不改变论断身份）
_PUNCT_RE = re.compile(r"[\s。．.,，、；;：:！!？?（）()「」『』\"'`・·\-—–_%$]")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def normalize_claim_text(text: str) -> str:
    """论断文本归一：全角→半角、剥空白与标点、小写。稳定去重键的基座。"""
    t = str(text or "").translate(_WIDTH)
    t = _PUNCT_RE.sub("", t)
    return t.lower()


def polarity_of(text: str) -> str:
    """极性：否定/限定词出现 → negative；否则 positive。（qualified 判定留待 LLM 档）"""
    return "negative" if _NEG_RE.search(str(text or "")) else "positive"


def claim_id_for(text_norm: str, scope: str = "", polarity: str = "") -> str:
    """确定性稳定 ID：sha1(text_norm|scope|polarity)[:12]。否定词不同 → 不同 id。"""
    t = normalize_claim_text(text_norm)
    pol = polarity or polarity_of(t)
    key = f"{t}|{scope or ''}|{pol}"
    return f"clm_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def extract_numbers(text_norm: str) -> list[str]:
    """论断中的数值 token（归一化形式）——关系判定的「同指标数值比对」输入。"""
    return sorted(set(_NUM_RE.findall(text_norm)))


def text_similarity(a_norm: str, b_norm: str) -> float:
    """改述相似度（difflib，短文本够用；embedding 口径金标校准后再上）。"""
    if not a_norm or not b_norm:
        return 0.0
    return SequenceMatcher(None, a_norm, b_norm, autojunk=False).ratio()
