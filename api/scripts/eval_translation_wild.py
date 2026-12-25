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
    ap.add_argument("--review", default="", help="逐块复核记录（JSON：{\"blocks\": {\"<paper_id>/<block_id>\": "
                                                "misaligned|true|false_positive}}）；给了就核对覆盖并计数")
    ap.add_argument("--no-baseline", action="store_true", help="不跑一轮代码（只列出当前 high 块）")
    args = ap.parse_args()
    from app.translate import check_fidelity, src_hash

    gold_path = ROOT / "api" / "scripts" / "goldset_translation_block.json"
    dev: set[tuple[str, str]] = set()
    if gold_path.exists():
        gold = json.loads(gold_path.read_text(encoding="utf-8"))
        dev = {(it["paper_id"], it["block_id"]) for it in gold.get("items") or []}

    con = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT paper_id, block_id, text, src_hash FROM translations "
                       "WHERE lang LIKE 'zh%' AND text IS NOT NULL AND text<>''").fetchall()
    old = None if args.no_baseline else _load_check(args.baseline_ref)
    docir: dict[str, dict[str, str]] = {}
    res = {"n_rows": len(rows), "n_no_source": 0, "n": 0, "n_outside_dev": 0}
    c = Counter()
    codes_old, codes_new = Counter(), Counter()
    new_only, old_only_examples, high_now_rows = [], Counter(), []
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
        wo = old(s, d)["warnings"] if old else []
        wn = check_fidelity(s, d)["warnings"]
        ho, hn = any(w["severity"] == "high" for w in wo), any(w["severity"] == "high" for w in wn)
        # 失效缓存行：论文重新解析后块 id 错位，存的译文是别的块的（src_hash 对不上，读侧校验会拒绝）
        stale = r["src_hash"] != src_hash(s)
        c["stale_rows"] += stale
        if hn:
            high_now_rows.append({"paper_id": pid, "block_id": r["block_id"], "stale": stale,
                                  "no_overlap": _no_overlap(s, d),
                                  "round1_high": ho, "codes": [w["code"] for w in wn if w["severity"] == "high"],
                                  "src_head": s[:120], "dst_head": d[:120]})
        for tag, cond in (("all", True), ("outside_dev", outside)):
            if cond:
                c[f"{tag}.high_round1"] += ho
                c[f"{tag}.high_now"] += hn
                c[f"{tag}.high_round1_current"] += ho and not stale
                c[f"{tag}.high_now_current"] += hn and not stale
        c["both"] += ho and hn
        c["old_only"] += ho and not hn
        c["old_only_current"] += ho and not hn and not stale
        c["high_now_stale"] += hn and stale
        c["high_now_no_overlap"] += hn and _no_overlap(s, d)
        for w in wo:
            codes_old[w["code"]] += 1
        for w in wn:
            codes_new[w["code"]] += 1
        if hn and not ho:
            mis = _no_overlap(s, d)
            c["new_only_n"] += 1
            c["new_only_no_overlap"] += mis
            new_only.append({"paper_id": pid, "block_id": r["block_id"], "no_overlap": mis, "stale": stale,
                             "warnings": [(w["code"], w["detail"]) for w in wn if w["severity"] == "high"][:4],
                             "src_head": s[:160], "dst_head": d[:160]})
        if ho and not hn:
            c["old_only_no_overlap"] += _no_overlap(s, d)
            for w in wo:
                if w["severity"] == "high":
                    old_only_examples[f"{w['code']}:{re.sub(r'（.*', '', str(w['detail']))}"] += 1
    review = None
    if args.review:
        # 逐块复核：每个当前 high 块必须恰好有一条记录；计数只从这里出
        rb_doc = json.loads(Path(args.review).read_text(encoding="utf-8"))
        rb = rb_doc.get("blocks") or {}
        notes = rb_doc.get("notes") or {}
        keys = {f"{x['paper_id']}/{x['block_id']}" for x in high_now_rows}
        outside = {f"{x['paper_id']}/{x['block_id']}" for x in high_now_rows if (x["paper_id"], x["block_id"]) not in dev}
        review = {"file": Path(args.review).name, "label_source": rb_doc.get("label_source"), "n": len(high_now_rows),
                  "unreviewed": sorted(keys - set(rb)), "not_flagged": sorted(set(rb) - keys),
                  "counts": dict(Counter(rb[k] for k in keys if k in rb)),
                  "counts_outside_dev": dict(Counter(rb[k] for k in outside if k in rb)),
                  "n_stale": sum(1 for x in high_now_rows if x["stale"]),
                  "misaligned_not_stale": [f"{x['paper_id']}/{x['block_id']}" for x in high_now_rows
                                           if x["stale"] != (rb.get(f"{x['paper_id']}/{x['block_id']}") == "misaligned")],
                  # 非错位的块逐条列出（属实的报什么、误报的是哪一类）
                  "detail": [{"block": k, "kind": rb[k], "codes": x["codes"], "note": notes.get(k, "")}
                             for x in high_now_rows for k in (f"{x['paper_id']}/{x['block_id']}",) if rb.get(k) != "misaligned"]}
        if review["not_flagged"] or review["unreviewed"]:
            print("复核记录与当前 high 块不一致：", review["unreviewed"], review["not_flagged"])
    report = {
        "definition": ("已存译文（源块来自 DocIR）全部重跑 check_fidelity，只读。high 级警告块 = fidelity_ok=false；"
                       "「失效行」= 行里的 src_hash 与当前块原文对不上（论文重新解析后块 id 错位，存的译文是别的块的；"
                       "读侧校验会拒绝，阅读器看不到）；「无交集」= 源、译没有任何共同的拉丁词或数字（失效行的粗判）；"
                       "outside_dev = 不在 50 块块级金标里的块。"),
        "db": str(args.db), "baseline_ref": None if args.no_baseline else args.baseline_ref, **res, **dict(c),
        "codes_round1": dict(codes_old), "codes_now": dict(codes_new),
        "new_only": new_only, "old_only_top": old_only_examples.most_common(30),
        "high_now_rows": high_now_rows, "high_now_review": review,
        "reading": ("自然集误报看「old_only」里非失效行的块有没有被撤干净；新增告警（new_only）逐块列出，"
                    "必须都能解释。失效行（src_hash 对不上）阅读器看不到，它们上面的告警不代表保真检查的误报率；"
                    "要看的是未失效的行：high_now_review 里 true / false_positive 各几块。"),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("new_only", "old_only_top", "reading", "definition",
                                                                   "codes_round1", "codes_now", "high_now_rows")},
                     ensure_ascii=False, indent=1))
    print("new_only:", [(x["paper_id"][-6:], x["block_id"], "错位" if x["no_overlap"] else "") for x in new_only])
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
