#!/usr/bin/env python
"""V9 真实译文对照（修复二轮）：已存译文全部重跑 check_fidelity，一轮代码与当前各跑一遍。

只读：直接打开开发库（--db）和 DocIR 目录（--docir），不写任何东西。块级金标
（goldset_translation_block.json 的 50 块）是开发过程中反复看过的，这里单独计数「开发集之外」的块，
作为没看过的样本上的读数。

口径：
- high 级警告块 = fidelity_ok 为 false 的块（数字丢失 / strong 专名丢失 / 否定全丢）；
- 「疑似错位」= 源、译没有任何共同的拉丁词（≥3 字母）或数字——开发库里有一批早期存的译文整体错了
  一块，这类块报得对，但不是译文保真问题，单独计数；
- 只当前报 = 一轮没报、当前报的块，逐块列出（新增告警要能解释）。

用法：cd api && python scripts/eval_translation_wild.py \
    --db <开发库>/scholar.db --docir <开发库>/docir \
    --out ../docs/acceptance/vfix-round1-20261225/g3a_translation_block/wild_translation_round2.json
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]


def _load_check(ref: str):
    """从 git 历史取某一段 check_fidelity（纯规则，依赖只有 re / Counter / itertools）。"""
    src = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:api/app/translate.py"],
                         capture_output=True, check=True).stdout.decode("utf-8")
    seg = src[src.index("_NUM = re.compile("):src.index("\ndef align_sentences(")]
    ns = {"re": re, "Counter": Counter, "itertools": itertools}
    exec(compile(seg, f"<{ref}:translate.py check_fidelity>", "exec"), ns)  # noqa: S102
    return ns["check_fidelity"]


def _high(check, src: str, dst: str) -> list[dict]:
    return [w for w in check(src, dst)["warnings"] if w.get("severity") == "high"]


def _no_overlap(src: str, dst: str) -> bool:
    lw = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", src)}
    nw = set(re.findall(r"\d+", src))
    return not ((lw & {w.lower() for w in re.findall(r"[A-Za-z]{3,}", dst)}) | (nw & set(re.findall(r"\d+", dst))))


def main() -> int:
    ap = argparse.ArgumentParser(description="V9：真实译文上一轮 / 当前 check_fidelity 对照（只读）")
    ap.add_argument("--db", required=True, help="scholar.db 路径（只读打开）")
    ap.add_argument("--docir", required=True, help="DocIR 目录（<paper_id>.json）")
    ap.add_argument("--baseline-ref", default="cdbdad23", help="修复一轮收尾的 git 版本")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    from app.translate import check_fidelity

    gold_path = ROOT / "api" / "scripts" / "goldset_translation_block.json"
    dev: set[tuple[str, str]] = set()
    if gold_path.exists():
        gold = json.loads(gold_path.read_text(encoding="utf-8"))
        dev = {(it["paper_id"], it["block_id"]) for it in gold.get("items") or []}

    con = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT paper_id, block_id, text FROM translations "
                       "WHERE lang LIKE 'zh%' AND text IS NOT NULL AND text<>''").fetchall()
    old = _load_check(args.baseline_ref)
    docir: dict[str, dict[str, str]] = {}
    res = {"n_rows": len(rows), "n_no_source": 0, "n": 0, "n_outside_dev": 0}
    c = Counter()
    codes_old, codes_new = Counter(), Counter()
    new_only, old_only_examples = [], Counter()
    for r in rows:
        pid = r["paper_id"]
        if pid not in docir:
            p = Path(args.docir) / f"{pid}.json"
            if not p.exists():
                docir[pid] = {}
                continue
            docir[pid] = {b["id"]: b.get("text") or "" for b in json.loads(p.read_text(encoding="utf-8")).get("blocks", [])}
        s = docir[pid].get(r["block_id"])
        if not s:
            res["n_no_source"] += 1
            continue
        d = r["text"]
        res["n"] += 1
        outside = (pid, r["block_id"]) not in dev
        res["n_outside_dev"] += outside
        wo, wn = old(s, d)["warnings"], check_fidelity(s, d)["warnings"]
        ho, hn = any(w["severity"] == "high" for w in wo), any(w["severity"] == "high" for w in wn)
        for tag, cond in (("all", True), ("outside_dev", outside)):
            if cond:
                c[f"{tag}.high_round1"] += ho
                c[f"{tag}.high_now"] += hn
        c["both"] += ho and hn
        c["old_only"] += ho and not hn
        c["high_now_no_overlap"] += hn and _no_overlap(s, d)
        for w in wo:
            codes_old[w["code"]] += 1
        for w in wn:
            codes_new[w["code"]] += 1
        if hn and not ho:
            mis = _no_overlap(s, d)
            c["new_only_n"] += 1
            c["new_only_no_overlap"] += mis
            new_only.append({"paper_id": pid, "block_id": r["block_id"], "no_overlap": mis,
                             "warnings": [(w["code"], w["detail"]) for w in wn if w["severity"] == "high"][:4],
                             "src_head": s[:160], "dst_head": d[:160]})
        if ho and not hn:
            c["old_only_no_overlap"] += _no_overlap(s, d)
            for w in wo:
                if w["severity"] == "high":
                    old_only_examples[f"{w['code']}:{re.sub(r'（.*', '', str(w['detail']))}"] += 1
    report = {
        "definition": ("已存译文（源块来自 DocIR）全部重跑 check_fidelity，只读。high 级警告块 = fidelity_ok=false；"
                       "「疑似错位」= 源、译没有任何共同的拉丁词或数字（早期存的一批译文整体错了 "
                       "一块，报得对但不是保真问题）；outside_dev = 不在 50 块块级金标里的块。"),
        "db": str(args.db), "baseline_ref": args.baseline_ref, **res, **dict(c),
        "codes_round1": dict(codes_old), "codes_now": dict(codes_new),
        "new_only": new_only, "old_only_top": old_only_examples.most_common(30),
        "reading": ("自然集误报看「old_only」里非错位的块有没有被撤干净；新增告警（new_only）逐块列出，"
                    "必须都能解释。剩下的 high 块以错位存量数据为主，不代表保真检查的误报率。"),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("new_only", "old_only_top", "reading",
                                                                   "definition", "codes_round1", "codes_now")},
                     ensure_ascii=False, indent=1))
    print("new_only:", [(x["paper_id"][-6:], x["block_id"], "错位" if x["no_overlap"] else "") for x in new_only])
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
