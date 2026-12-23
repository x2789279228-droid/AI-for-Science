"""实体匹配与规则抽取（GraphRAG 层 2 的一档：纯函数、零 LLM、确定性）。

匹配方式：文本切成 token（字母数字段 / CJK 连续段），1..MAX_NGRAM 元组归一后查表，最长匹配
优先、不重叠；缩写与驼峰名大小写敏感（BERT ≠ Bert 人名），短语大小写不敏感；中文别名在 CJK
段内做子串匹配。几百个别名走正则交替在 5500 块上要跑分钟级，查表是秒级（探针实测 ~6s）。

规则候选（seed 之外的未知实体）的噪声控制——探针实证不设防时约四成是噪声：
参考文献 / 索引段与样板段不参与；会议、机构、厂商、框架（VENUE）不算实体；≤2 字母的大写串
是公式记号；引用键（MKAT18）与「Name et al」上下文里的是作者名；无类型提示语支持的不收。
类型由提示语票数决定，只对规则发现的候选可信度有限——正式类型以 LLM 二档为准。
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import lexicon as lx

MAX_NGRAM = 7
# 规则候选的收录门槛：出现次数 / 提示语支持率（有任一类型线索词的出现占比）
RULE_MIN_COUNT = 3
RULE_HYPHEN_MIN_COUNT = 6
RULE_MIN_CUE_SUPPORT = 0.5
RULE_MAX_CITE_RATIO = 0.5
# 规格后缀：PDF 抽取把下标粘进名字（RoBERTa_{BASE} → RoBERTaBASE）；去掉后缀能对上已有实体就并入
RE_SIZE_SUFFIX = re.compile(r"(?i)(xxlarge|xlarge|base|large|small|mini|medium|xl|xxl|\d+b)$")


@dataclass
class Entity:
    eid: str
    name: str
    type: str
    aliases: list[str] = field(default_factory=list)
    source: str = "seed"        # seed | rule | llm
    description: str = ""


@dataclass(frozen=True)
class Candidate:
    name: str
    type: str
    n: int
    cue_support: float
    forms: tuple[str, ...]


class Lexicon:
    """实体词表 + 查表匹配器。add 可重复调用（别名取并集，先到者的类型保留）。"""

    def __init__(self) -> None:
        self.ents: dict[str, Entity] = {}
        self._ci: dict[str, str] = {}          # 归一键 → eid（大小写不敏感）
        self._cs: dict[str, str] = {}          # 去分隔符原样 → eid（大小写敏感）
        self._zh: list[tuple[str, str]] = []   # (中文别名, eid)
        self._n = 0

    def __len__(self) -> int:
        return len(self.ents)

    def add(self, name: str, etype: str, aliases: list[str] | None = None, source: str = "seed",
            description: str = "") -> str:
        eid = lx.entity_id(name)
        e = self.ents.get(eid)
        if e is None:
            e = Entity(eid=eid, name=name.strip(), type=etype, source=source,
                       description=description or "")
            self.ents[eid] = e
        elif description and not e.description:
            e.description = description
        for a in [name, *(aliases or [])]:
            self._register(e, a)
        return eid

    def add_alias(self, eid: str, surface: str) -> bool:
        """给已有实体挂别名（复数形态 GANs → GAN、变体写法）。已有同名别名或实体名本身 → False。"""
        e = self.ents.get(eid)
        a = (surface or "").strip()
        if e is None or not a or a == e.name or a in e.aliases:
            return False
        self._register(e, a)
        return True

    def _register(self, e: Entity, a: str) -> None:
        a = a.strip()
        if not a:
            return
        if a != e.name and a not in e.aliases:
            e.aliases.append(a)
        if lx.RE_CJK.search(a):
            self._zh.append((a, e.eid))
            return
        raw = re.sub(r"[\s\-_.]+", "", a)
        if lx.is_sensitive(a):
            self._cs.setdefault(raw, e.eid)
        else:
            self._ci.setdefault(raw.lower(), e.eid)
        self._n = max(self._n, len(lx.tokens_of(a)))

    def build(self) -> Lexicon:
        self._zh.sort(key=lambda kv: -len(kv[0]))
        return self

    def resolve(self, name: str) -> str | None:
        """名称 / 别名 → 实体 id（与 add 同一套归一：分隔符去除、缩写大小写敏感）；找不到返回 None。"""
        a = (name or "").strip()
        if not a:
            return None
        if lx.RE_CJK.search(a):
            return next((eid for alias, eid in self._zh if alias == a), None)
        raw = re.sub(r"[\s\-_.]+", "", a)
        return self._cs.get(raw) or self._ci.get(raw.lower())

    def find(self, text: str) -> list[tuple[str, int, int, str]]:
        """文本 → [(eid, 起, 止, 表面形式)]；最长匹配优先、不重叠；按位置排序。"""
        toks = lx.tokens_of(text)
        claimed = [False] * len(toks)
        out: list[tuple[str, int, int, str]] = []
        nmax = min(self._n, MAX_NGRAM)
        for n in range(nmax, 0, -1):
            for s in range(len(toks) - n + 1):
                if any(claimed[s:s + n]):
                    continue
                a, end = toks[s][1], toks[s + n - 1][2]
                raw = re.sub(r"[\s\-_.]+", "", "".join(t[0] for t in toks[s:s + n]))
                eid = self._cs.get(raw) or self._ci.get(raw.lower())
                if eid:
                    for k in range(s, s + n):
                        claimed[k] = True
                    out.append((eid, a, end, text[a:end]))
        for tok, a, _b in toks:                      # CJK 段内的中文别名（子串匹配）
            if not lx.RE_CJK.search(tok):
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
        """查询 → [(eid, 表面形式)]（去重保序）：图检索通道的实体链接入口。"""
        seen: set[str] = set()
        out: list[tuple[str, str]] = []
        for eid, _a, _b, surf in self.find(text):
            if eid not in seen:
                seen.add(eid)
                out.append((eid, surf))
        return out

    def merge_into_known(self, name: str) -> bool:
        """规则候选并入已有实体（挂别名，不另立节点）：复数（GANs）、PDF 下标粘连的规格后缀
        （RoBERTaBASE / ALBERT-xxlarge）、连字符变体（auto-regressive）。并入成功返回 True。"""
        cands: list[str] = [name[:-1]] if name.endswith("s") and len(name) > 3 else []
        stem = RE_SIZE_SUFFIX.sub("", name).rstrip("-_ ")
        if stem and stem.lower() != name.lower():
            cands.append(stem)
        if "-" in name:
            cands.append(name.replace("-", ""))
        for c in cands:
            eid = self.resolve(c)
            if eid and self.add_alias(eid, name):
                return True
        return False


def seed_lexicon() -> Lexicon:
    lxr = Lexicon()
    for name, etype, aliases in lx.SEED:
        lxr.add(name, etype, aliases)
    return lxr.build()


def cue_type(window: str, default: str = "other") -> str:
    """上下文窗 → 类型（提示语计数取多者，并列按优先级）；无线索词 → default。"""
    w = window.lower()
    best, best_n = default, 0
    for t in lx.CUE_PRIORITY:
        n = len(lx.CUE_RX[t].findall(w))
        if n > best_n:
            best, best_n = t, n
    return best


RE_AUTHOR_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]{3,}")


def author_tokens(author_rows) -> set[str]:
    """参考文献作者字段里的词（小写）：规则档用来排除「长得像作者名」的候选。
    审计抽样实证：LeGresley / Casper 这类驼峰人名靠引用次数进了词表（UDL 正文里的作者列表段）。"""
    out: set[str] = set()
    for r in author_rows:
        raw = r["authors"] if not isinstance(r, str) else r
        for m in RE_AUTHOR_WORD.finditer(raw or ""):
            out.add(m.group(0).lower())
    return out


def rule_candidates(texts: list[str], known: Lexicon,
                    authors: set[str] | None = None) -> dict[str, Candidate]:
    """未知候选 → {name: Candidate}。只收有类型线索词支持、不像作者名 / 引用键 / 记号 / 出处的。"""
    cnt: Counter = Counter()
    lower_cnt: Counter = Counter()
    votes: dict[str, Counter] = defaultdict(Counter)
    forms: dict[str, Counter] = defaultdict(Counter)
    cite: Counter = Counter()
    cued: Counter = Counter()
    rx = {"acronym": lx.RE_ACRONYM, "camel": lx.RE_CAMEL, "hyphen": lx.RE_HYPHEN_TECH}
    for t in texts:
        brackets = [m.span() for m in lx.RE_BRACKET_CITE.finditer(t)]
        for tok, _a, _b in lx.tokens_of(t):
            if tok.islower() and len(tok) > 1:
                lower_cnt[tok] += 1
        for form, pattern in rx.items():
            for m in pattern.finditer(t):
                w = m.group(1)
                letters = [c for c in w if c.isalpha()]
                caps = sum(1 for c in letters if c.isupper())
                low = w.lower()
                if low in lx.STOP or low in lx.VENUE or lx.RE_NOTATION.match(w) or lx.RE_CITE_KEY.match(w):
                    continue
                if form == "acronym":
                    if len(letters) < 3 or not (caps >= 2 or any(ch.isdigit() for ch in w)):
                        continue
                    if lx.RE_YEAR_SUFFIX.match(w):
                        continue     # RCM19 / SDSE19：尾随年份的引用键
                    if w.isupper() and lower_cnt.get(low, 0) >= 3 * (cnt.get(w, 0) + 1):
                        continue     # WITH / AND：小写形态在语料里更常见 → 普通词
                if authors and low in authors and not w.isupper():
                    continue         # LeGresley / McDonald：混合大小写的作者名（缩写正则放进来的）不是实体
                if form == "camel" and len(w) < 6:
                    continue
                if form == "hyphen" and (lx.RE_HYPHEN_BAD_SUFFIX.search(w) or w in lx.STOP):
                    continue         # pre-trained / state-of-the-art：修饰语不是实体
                window = t[max(0, m.start() - lx.CUE_WINDOW):m.end() + lx.CUE_WINDOW]
                after = t[m.end():m.end() + 24]
                cnt[w] += 1
                forms[w][form] += 1
                in_cite = any(a <= m.start() and m.end() <= b for a, b in brackets)
                if in_cite or lx.RE_CITE_CTX.search(after):
                    cite[w] += 1
                ty = cue_type(window)
                if ty != "other":
                    cued[w] += 1
                    votes[w][ty] += 1
    known_keys = set(known._ci) | {k.lower() for k in known._cs}
    out: dict[str, Candidate] = {}
    for w, n in cnt.items():
        if lx.norm(w) in known_keys:
            continue
        min_n = RULE_HYPHEN_MIN_COUNT if "hyphen" in forms[w] and forms[w]["acronym"] == 0 \
            else RULE_MIN_COUNT
        support = cued[w] / n
        if n < min_n or support < RULE_MIN_CUE_SUPPORT or cite[w] / n > RULE_MAX_CITE_RATIO:
            continue
        etype = votes[w].most_common(1)[0][0]
        out[w] = Candidate(name=w, type=etype, n=n, cue_support=round(support, 2),
                           forms=tuple(sorted(forms[w])))
    return out
