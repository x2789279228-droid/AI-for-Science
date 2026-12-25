"""G3a · 译文保真块级金标（v2）。

自然集：dev 库 translations（zh|academic）里「译文确实对应当前块原文」的行（src_hash 一致；
库里有 119 行是旧版分块的残留译文，不能进金标）→ 确定性分层抽样 50 对 → 模型标注 A
（三个事实：numbers_preserved / entities_preserved / negation_preserved）。

扰动集：在 A 判「三事实全保留」的自然块上做确定性扰动，标签由构造方式给定（不是模型标注）：
  number_remove 删一个与原文共有的数字 / number_change 改首位数字 / negation_drop 删掉译文里
  唯一的否定标记 / entity_drop 把一个全大写专名换成「该模型」—— 这四种目标事实应为 false；
  number_to_chinese 整数写成中文数字 / percent_to_fraction 百分数写成小数 / hours_to_days 小时换成天
  —— 这三种是等价写法，numbers_preserved 应仍为 true（测误报）。

产物目录：D:\\传智杯\\_vfix_tmp\\agents\\g3a\\  blocks.json · labels_A.json · mutants.json · meta.json
用法：DS_API_KEY=... python -X utf8 task_g3a.py
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

from common import AGENTS, DEV_DATA, dump, ds  # noqa: E402

OUT = AGENTS / "g3a"
OUT.mkdir(parents=True, exist_ok=True)
NEG = re.compile(r"\b(?:not|no|never|without|neither|nor|cannot|unable)\b|n't", re.I)
ENT = re.compile(r"\b[A-Z]{2,}[A-Za-z0-9]*\b|arXiv:\d{4}\.\d{4,5}|10\.\d{4,}/|GPT-\d|RoBERTa|BERT|XLNet|ELECTRA|BART|Longformer|ALBERT|ViT\b")
NUMTOK = re.compile(r"(?<![A-Za-z0-9.])\d+(?:\.\d+)?(?![A-Za-z0-9])")
NEG_MARKS = ["并未", "并不", "不再", "不能", "不会", "不是", "没有", "无法", "并非", "未曾", "尚未", "未", "没", "不"]
_BU_CJK = re.compile(r"[\u4e00-\u9fff]")
_CN_DIG = "零一二三四五六七八九"


def src_hash(text: str) -> str:
    """同 app.translate.src_hash。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def to_cn(n: int) -> str:
    """1..9999 的中文数字（十进制位值写法；年份式四位数逐位读）。"""
    if n >= 1000 and n % 100 != 0 and str(n)[0] in "12" and 1900 <= n <= 2099:   # 年份逐位
        return "".join(_CN_DIG[int(c)] for c in str(n))
    units = ["", "十", "百", "千"]
    out, rest, pos = "", n, 0
    while rest:
        d = rest % 10
        if d:
            out = (_CN_DIG[d] if not (d == 1 and pos == 1 and n < 20) else "") + units[pos] + out
        elif out and not out.startswith("零"):
            out = "零" + out
        rest //= 10
        pos += 1
    return out.rstrip("零") or "零"


def _shared_numbers(src: str, dst: str) -> list[re.Match]:
    return [m for m in NUMTOK.finditer(dst) if m.group(0) in src]


def m_number_remove(src: str, dst: str):
    toks = _shared_numbers(src, dst)
    if not toks:
        return None
    m = max(toks, key=lambda t: (len(t.group(0)), t.start()))
    return dst[:m.start()] + dst[m.end():], {"perturbation": "number_remove", "fact": "numbers_preserved",
                                             "expected": False, "detail": f"删除 {m.group(0)}"}


def m_number_change(src: str, dst: str):
    toks = _shared_numbers(src, dst)
    if not toks:
        return None
    m = max(toks, key=lambda t: (len(t.group(0)), t.start()))
    s = m.group(0)
    new = (str((int(s[0]) + 1) % 10) if s[0] != "9" else "1") + s[1:]
    if new == s:
        return None
    return dst[:m.start()] + new + dst[m.end():], {"perturbation": "number_change", "fact": "numbers_preserved",
                                                   "expected": False, "detail": f"{s} → {new}"}


def _neg_hits(dst: str) -> list[tuple[int, int, str]]:
    hits, pos = [], 0
    while pos < len(dst):
        best = None
        for mk in NEG_MARKS:
            at = dst.find(mk, pos)
            if at >= 0 and (best is None or at < best[0] or (at == best[0] and len(mk) > best[1] - best[0])):
                best = (at, at + len(mk), mk)
        if best is None:
            break
        hits.append(best)
        pos = best[1]
    return hits


_EXCL_NOT = ("不同", "不仅", "不但", "不过", "不论", "无论", "不断", "不足", "不久", "不规则", "不安", "不断", "不适")


def m_negation_drop(src: str, dst: str):
    if not NEG.search(src):
        return None
    hits = _neg_hits(dst)
    if len(hits) != 1:
        return None
    s, e, mk = hits[0]
    if mk == "不" and dst[e:e + 2] in _EXCL_NOT:
        return None
    return dst[:s] + dst[e:], {"perturbation": "negation_drop", "fact": "negation_preserved",
                               "expected": False, "detail": f"删除否定标记「{mk}」"}


def m_entity_drop(src: str, dst: str):
    ents = sorted({m.group(0) for m in re.finditer(r"\b[A-Z][A-Z0-9]{1,}(?:-[A-Za-z0-9]+)*\b", src) if m.group(0) in dst},
                  key=lambda x: (-len(x), x))
    if not ents:
        return None
    e = ents[0]
    return dst.replace(e, "该模型", 1), {"perturbation": "entity_drop", "fact": "entities_preserved",
                                        "expected": False, "detail": f"{e} → 该模型"}


def m_number_to_chinese(src: str, dst: str):
    for m in _shared_numbers(src, dst):
        if m.group(0).isdigit() and 2 <= int(m.group(0)) <= 9999 and not _BU_CJK.search(m.group(0)):
            cn = to_cn(int(m.group(0)))
            return (dst[:m.start()] + cn + dst[m.end():],
                    {"perturbation": "number_to_chinese", "fact": "numbers_preserved", "expected": True,
                     "detail": f"{m.group(0)} → {cn}"})
    return None


def m_percent_to_fraction(src: str, dst: str):
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", dst)
    if not m:
        return None
    frac = f"{float(m.group(1)) / 100:g}"
    return (dst[:m.start()] + frac + dst[m.end():],
            {"perturbation": "percent_to_fraction", "fact": "numbers_preserved", "expected": True,
             "detail": f"{m.group(1)}% → {frac}"})


def m_hours_to_days(src: str, dst: str):
    m = re.search(r"(\d+)\s*(?:个)?小时", dst)
    if not m:
        return None
    h = int(m.group(1))
    if h % 24 == 0:
        new = f"{h // 24} 天"
    elif h % 12 == 0:
        new = f"{h / 24:g} 天"
    else:
        return None
    return (dst[:m.start()] + new + dst[m.end():],
            {"perturbation": "hours_to_days", "fact": "numbers_preserved", "expected": True,
             "detail": f"{h} 小时 → {new}"})


MUTATORS = (m_number_remove, m_number_change, m_negation_drop, m_entity_drop, m_number_to_chinese,
            m_percent_to_fraction, m_hours_to_days)

SYS = """你在给「论文段落的中译」做保真标注。给你一段英文原文 src 和它的中文译文 dst，判断三个事实。只看原文和译文本身，逐项核对，不要凭印象。
- numbers_preserved：原文里的每个数值在译文里都能找到，并且译文没有新增原文没有的数值。中文数字写法算等价（8 与「八」，3.5 与「三点五」，1.5 billion 与「15 亿」）；千分位、百分号换算、单位换算（million 译成「百万」或「M」，24 小时与 1 天）都算等价。
- entities_preserved：原文里的专名（模型名、数据集名、机构名、arXiv id、DOI、全大写缩写）在译文里保留了，或者被通用的中文译名替代（如 Google 译成谷歌）。
- negation_preserved：原文里每个否定陈述在译文里仍然是否定；原文没有否定而译文出现否定，算 false。
原文里没有某一类内容时，对应事实填 true，并在 note 写「无此类内容」。note 在有问题时用一句话指出具体丢了什么。
只输出 JSON：{"labels": {"<id>": {"numbers_preserved": true, "entities_preserved": true, "negation_preserved": true, "note": "…"}}}"""


def main() -> int:
    con = sqlite3.connect(f"file:{(DEV_DATA / 'scholar.db').as_posix()}?mode=ro", uri=True)
    rows = con.execute("SELECT paper_id, block_id, text, src_hash FROM translations "
                       "WHERE lang='zh|academic' ORDER BY paper_id, block_id").fetchall()
    con.close()
    docir: dict[str, dict[str, str]] = {}
    cands, n_stale = [], 0
    for pid, bid, dst, h in rows:
        if pid not in docir:
            d = json.loads((DEV_DATA / "docir" / f"{pid}.json").read_text(encoding="utf-8"))
            docir[pid] = {b.get("id"): b.get("text") or "" for b in d.get("blocks", [])}
        src = docir[pid].get(bid, "")
        if not src or src_hash(src) != h:
            n_stale += 1
            continue
        if not (80 <= len(src) <= 1500) or len(dst) < 20:
            continue
        cands.append({"paper_id": pid, "block_id": bid, "src": src, "dst": dst,
                      "has_numbers": bool(re.search(r"\d", src)), "has_negation": bool(NEG.search(src)),
                      "has_entities": bool(ENT.search(src))})
    # 分层配额：含数值 18、含否定 12、含专名 12、其他 8；论文轮转，尽量 6 篇都覆盖
    quotas = [("has_numbers", 18), ("has_negation", 12), ("has_entities", 12), (None, 8)]
    picked: list[dict] = []
    used: set[tuple[str, str]] = set()
    for key, want in quotas:
        got = 0
        papers = sorted({c["paper_id"] for c in cands})
        pool = [c for c in cands if (key is None or c[key]) and (c["paper_id"], c["block_id"]) not in used]
        by_paper: dict[str, list[dict]] = {}
        for c in pool:
            by_paper.setdefault(c["paper_id"], []).append(c)
        i = 0
        while got < want and any(by_paper.values()):
            p = papers[i % len(papers)]
            i += 1
            if by_paper.get(p):
                c = by_paper[p].pop(0)
                picked.append(c)
                used.add((c["paper_id"], c["block_id"]))
                got += 1
    picked = picked[:50]
    items = [{"id": f"tb{i + 1:02d}", **c} for i, c in enumerate(picked)]
    dump(OUT / "blocks.json", items)
    labels, usage = ds.label_batches(items, SYS, ["src", "dst"], batch_size=6, workers=4)
    facts = ("numbers_preserved", "entities_preserved", "negation_preserved")
    meta = {"label_source": "模型标注（DeepSeek v4.1 flash，阿里云百炼；非人工）",
            "annotator": "deepseek-v4.1-flash", "n": len(items), "n_stale_rows_excluded": n_stale,
            "papers": sorted({c["paper_id"] for c in items}),
            "with_numbers": sum(c["has_numbers"] for c in items),
            "with_negation": sum(c["has_negation"] for c in items),
            "with_entities": sum(c["has_entities"] for c in items)}
    dump(OUT / "meta.json", meta)
    dump(OUT / "labels_A.json", {**meta, "labels": labels, "usage": usage})
    # 扰动集：只在 A 判三事实全保留的块上做
    mutants = []
    clean = [it for it in items if all((labels.get(it["id"]) or {}).get(f) is True for f in facts)]
    for it in clean:
        for fn in MUTATORS:
            r = fn(it["src"], it["dst"])
            if r:
                mutants.append({"id": f"{it['id']}-{fn.__name__[2:]}", "base_id": it["id"],
                                "paper_id": it["paper_id"], "block_id": it["block_id"],
                                "src": it["src"], "dst": r[0], **r[1],
                                "label_source": "构造扰动（确定性规则生成，标签由构造方式给定）"})
    dump(OUT / "mutants.json", mutants)
    print(f"[G3a] 剔除残留译文 {n_stale} 行 · 抽样 {len(items)}（{len(meta['papers'])} 篇 · 数值 {meta['with_numbers']}"
          f" · 否定 {meta['with_negation']} · 专名 {meta['with_entities']}）· A 标注 {len(labels)} · "
          f"tokens {usage.get('total_tokens')}")
    bad = {f: sum(1 for v in labels.values() if isinstance(v, dict) and v.get(f) is False) for f in facts}
    print("      A 判「未保留」:", bad)
    from collections import Counter
    print(f"      干净块 {len(clean)} → 扰动 {len(mutants)}：", dict(Counter(m["perturbation"] for m in mutants)))
    for it in items:
        lab = labels.get(it["id"]) or {}
        if any(lab.get(f) is False for f in facts):
            print(f"      [A:violated] {it['id']} {lab.get('note')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
