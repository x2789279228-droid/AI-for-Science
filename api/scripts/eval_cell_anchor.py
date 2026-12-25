#!/usr/bin/env python
"""G2（修复一轮）：V7 表格格子级溯源（_align_dimension → find_cell）在金标上的命中率。

金标：scripts/goldset_cell_anchor.json（build_goldset_vfix.py cell_anchor 生成）。每条是
「表格块 + 提问维度 + 期望单元格 (row, col)」；期望格用仓库自己的 parse_md_table 在表格块
正文上逐字校验过（cell_text == rows[row][col]）。维度与期望格由 deepseek-v4.1-flash 给出
（模型，非人工）。

对每条：把真实的表格块文本包成一条证据喂给 _align_dimension，取返回格里的
cell_row / cell_col / cell_text 与期望比。中间量一并报出：
- found：维度没有因 weak_match 被判「未找到」；
- fallback：特征词没匹配上表头/数据行，退回表体 quote（标了 cell_anchor_fallback）；
- 定位到的格 (row, col) 是否就是期望格。

用法：cd api && python scripts/eval_cell_anchor.py --db <data-real/scholar.db> \
    --goldset scripts/goldset_cell_anchor.json \
    --out ../docs/acceptance/vfix-round1-20261225/g2_cell_anchor/eval_cell_anchor.json
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    ap = argparse.ArgumentParser(description="G2：表格格子级溯源命中率")
    ap.add_argument("--goldset", default=str(ROOT / "api" / "scripts" / "goldset_cell_anchor.json"))
    ap.add_argument("--db", required=True, help="data-real/scholar.db（只读打开）")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    from app.agents.tools.impls import _align_dimension

    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    items = gold.get("items") or []
    con = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    rows_out = []
    n_found = n_fallback = n_cell = n_row_ok = n_col_ok = n_exact = n_text_ok = 0
    try:
        for it in items:
            r = con.execute("SELECT text FROM chunks WHERE id = ?", (it["chunk_id"],)).fetchone()
            text = r[0] if r else ""
            ev = [{"aspect": it["dimension"], "paper_id": it["paper_id"], "text": text,
                   "chunk_id": it["chunk_id"], "page": it.get("page") or 0, "rrf": 1.0, "block_ids": []}]
            cell = (_align_dimension(ev, [it["paper_id"]]).get("rows") or [{}])[0].get("cells") or [{}]
            c = cell[0] if cell else {}
            found = bool(c.get("found"))
            fb = bool(c.get("cell_anchor_fallback"))
            has_cell = "cell_row" in c
            row_ok = has_cell and c.get("cell_row") == it["row"]
            col_ok = has_cell and c.get("cell_col") == it["col"]
            exact = row_ok and col_ok
            n_found += int(found)
            n_fallback += int(fb)
            n_cell += int(has_cell)
            n_row_ok += int(row_ok)
            n_col_ok += int(col_ok)
            n_exact += int(exact)
            n_text_ok += int(has_cell and str(c.get("cell_text") or "").strip() == it["cell_text"].strip())
            rows_out.append({
                "id": it["id"], "paper_id": it["paper_id"], "dimension": it["dimension"],
                "expected": {"row": it["row"], "col": it["col"], "cell_text": it["cell_text"]},
                "headers": it.get("headers"), "n_rows": it.get("n_rows"),
                "found": found, "reason": c.get("reason", ""), "fallback": fb,
                "pred": ({"row": c.get("cell_row"), "col": c.get("cell_col"),
                          "cell_text": c.get("cell_text")} if has_cell else None),
                "quote": str(c.get("quote") or "")[:120],
                "row_ok": row_ok, "col_ok": col_ok, "exact": exact,
            })
    finally:
        con.close()
    n = len(items)

    def rate(k: int) -> float | None:
        return round(k / n, 3) if n else None
    report = {
        "goldset": str(args.goldset), "label_source": gold.get("label_source"), "n": n,
        "found_rate": rate(n_found), "fallback_rate": rate(n_fallback), "cell_located_rate": rate(n_cell),
        "row_acc": rate(n_row_ok), "col_acc": rate(n_col_ok), "cell_exact_acc": rate(n_exact),
        "cell_text_acc": rate(n_text_ok),
        "cell_exact_acc_given_located": round(n_exact / n_cell, 3) if n_cell else None,
        "reading": ("find_cell 先按特征词匹配表头列（两级表头合并后找；多列命中取命中词最多、整列名恰是"
                    "特征词、命中词在维度里最靠后的一列），再按维度原文里没被列用掉的词给每一行打分选行"
                    "（都不像才退回第一个有值的行）；伪数据行（跨列分组标题、节标题、数据区顶部的二级表头）"
                    "不参与。修复二轮前它只区分列、不区分行，行对 3/32。剩余未命中：维度主体是语义概括"
                    "（「文本填充」）、伪代码不是表、回退路径取到词所在的格本身、表头与数据行列数错位、"
                    "以及个别金标疑似错标。维度与期望格由模型给出，不是人工提问。"),
        "mismatches": [r for r in rows_out if not r["exact"]],
        "rows": rows_out,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"n {n} · found {n_found} · fallback {n_fallback} · 定位到格 {n_cell} · 行对 {n_row_ok} · "
          f"列对 {n_col_ok} · 行列全对 {n_exact} · cell_text 对 {n_text_ok}")
    for r in rows_out:
        if not r["exact"]:
            print(f"  [x] {r['id']} {r['dimension']} → 期望 ({r['expected']['row']},{r['expected']['col']}) "
                  f"{r['expected']['cell_text'][:30]} | 预测 {r['pred'] and (r['pred']['row'], r['pred']['col'])}"
                  f"{' | fallback' if r['fallback'] else ''}{' | ' + r['reason'] if r['reason'] else ''}")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
