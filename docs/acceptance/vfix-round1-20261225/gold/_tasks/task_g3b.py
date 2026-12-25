"""G3b · 句级对齐金标草稿：英文段落 + 中译，参考切分（独立于实现）+ 模型给句对映射。

产物：D:\\传智杯\\_vfix_tmp\\agents\\g3b\\alignment.json
参考切分（本文件的 _split_src/_split_dst，评测脚本必须用同一函数，不得用被测实现的切分）：
  英文：按 [.!?] 后跟空白+大写字母切；先遮蔽常见缩写（e.g. / et al. / Fig. / 人名首字母 J.）避免误切
  中文：按 [。！？] 之后切
模型只判断「第 i 个英文句 ↔ 哪些中文句」，不看长度。
用法：DS_API_KEY=... python -X utf8 task_g3b.py
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys

from common import AGENTS, DEV_DATA, dump, ds  # noqa: E402

OUT = AGENTS / "g3b"


def src_hash(text: str) -> str:
    """同 app.translate.src_hash。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

_MASK = [
    (re.compile(r"\b(?:e\.g|i\.e|et al|Fig|Figs|Tab|vs|cf|Eq|Eqs|Sec|Ref|Nos|No|ca|w\.r\.t|resp|approx)\.",
                re.I), lambda m: m.group(0)[:-1] + "§"),
    (re.compile(r"\b([A-Z])\.\s(?=[A-Z][a-z])"), lambda m: m.group(1) + "§ "),
]
_SRC_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'\[])")
_DST_SPLIT = re.compile(r"(?<=[。！？])")


def split_src(text: str) -> list[tuple[int, int]]:
    """英文参考切分 → [(start, end)]，偏移基于原文（遮蔽是等长替换）。"""
    masked = text
    for rx, rep in _MASK:
        masked = rx.sub(rep, masked)
    out, pos = [], 0
    for m in _SRC_SPLIT.finditer(masked):
        if masked[pos:m.start()].strip():
            out.append((pos, m.start()))
        pos = m.end()
    if masked[pos:].strip():
        out.append((pos, len(text)))
    return [(s, e) for s, e in out]


def split_dst(text: str) -> list[tuple[int, int]]:
    """中文参考切分 → [(start, end)]。"""
    out, pos = [], 0
    for m in _DST_SPLIT.finditer(text):
        out.append((pos, m.end()))
        pos = m.end()
    if text[pos:].strip():
        out.append((pos, len(text)))
    return [(s, e) for s, e in out if text[s:e].strip()]


SYS = """你在给「英文论文段落 + 它的中文译文」做句级对齐金标。两边都已切成句子并编号。
请按含义判断每个英文句子对应哪些中文句子。允许 1:1、一对多、多对一；英文句没有对应译文时 dst 给空数组。
不要根据长度或顺序猜测，要看意思。src 必须覆盖全部英文句子编号。
只输出 JSON：{"pairs": [{"src": 1, "dst": [1]}, {"src": 2, "dst": [2, 3]}, …]}"""


def main() -> int:
    con = sqlite3.connect(f"file:{(DEV_DATA / 'scholar.db').as_posix()}?mode=ro", uri=True)
    rows = con.execute("SELECT paper_id, block_id, text, src_hash FROM translations "
                       "WHERE lang='zh|academic' ORDER BY paper_id, block_id").fetchall()
    con.close()
    docir: dict[str, dict[str, str]] = {}
    cands = []
    n_stale = 0
    for pid, bid, dst, h in rows:
        if pid not in docir:
            d = json.loads((DEV_DATA / "docir" / f"{pid}.json").read_text(encoding="utf-8"))
            docir[pid] = {b.get("id"): b.get("text") or "" for b in d.get("blocks", [])}
        src = docir[pid].get(bid, "")
        # 只收「译文确实对应当前块原文」的行：dev 库里有 119 行是旧版分块的残留译文
        # （块 id 已变），其译文与当前块内容无关，不能进对齐金标。口径同 translate.src_hash。
        if not src or src_hash(src) != h:
            n_stale += 1
            continue
        if not (200 <= len(src) <= 1100 and len(dst) >= 100):
            continue
        a, b = split_src(src), split_dst(dst)
        if len(a) >= 4 and len(b) >= 3 and abs(len(a) - len(b)) <= 3:
            cands.append({"paper_id": pid, "block_id": bid, "src": src, "dst": dst, "n_src": len(a), "n_dst": len(b)})
    picked, used = [], set()
    papers = sorted({c["paper_id"] for c in cands})
    by_paper: dict[str, list[dict]] = {}
    for c in cands:
        by_paper.setdefault(c["paper_id"], []).append(c)
    i = 0
    while len(picked) < 25 and any(by_paper.values()):
        p = papers[i % len(papers)]
        i += 1
        if by_paper.get(p):
            picked.append(by_paper[p].pop(0))
    asks = []
    for c in picked:
        s_units = [c["src"][a:b].strip() for a, b in split_src(c["src"])]
        d_units = [c["dst"][a:b].strip() for a, b in split_dst(c["dst"])]
        user = ("英文句：\n" + "\n".join(f"{k + 1}. {s}" for k, s in enumerate(s_units))
                + "\n\n中文句：\n" + "\n".join(f"{k + 1}. {s}" for k, s in enumerate(d_units)))
        asks.append((SYS, user))
    results = ds.ask_json_many(asks, workers=5)
    out, bad = [], 0
    for c, res in zip(picked, results):
        ok = isinstance(res, dict) and isinstance(res.get("pairs"), list)
        mapping = {}
        for p in (res.get("pairs") if ok else []):
            try:
                si = int(p["src"])
                dj = [int(x) for x in (p.get("dst") or [])]
            except (KeyError, TypeError, ValueError):
                ok = False
                break
            mapping[si] = dj
        if ok and sorted(mapping) != list(range(1, c["n_src"] + 1)):
            ok = False
        if not ok:
            bad += 1
            continue
        out.append({"id": f"al{len(out) + 1:02d}", "paper_id": c["paper_id"], "block_id": c["block_id"],
                    "src": c["src"], "dst": c["dst"], "n_src": c["n_src"], "n_dst": c["n_dst"],
                    "mapping": {str(k): v for k, v in mapping.items()}})
    dump(OUT / "alignment.json", out)
    n_pairs = sum(len(v) for o in out for v in o["mapping"].values())
    kinds = {1: 0, 2: 0, 0: 0}
    for o in out:
        for v in o["mapping"].values():
            kinds[min(len(v), 2)] += 1
    dump(OUT / "splits.json", [{"id": o["id"], "src": [o["src"][a:b] for a, b in split_src(o["src"])],
                                "dst": [o["dst"][a:b] for a, b in split_dst(o["dst"])]} for o in out])
    print(f"[G3b] 候选 {len(cands)}（剔除残留译文 {n_stale} 行）→ 取 {len(picked)} 块 · 有效 {len(out)} · 无效 {bad} · "
          f"参考句对 {n_pairs}（dst 为空 {kinds[0]} / 1 对 1 {kinds[1]} / 1 对多 {kinds[2]}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
