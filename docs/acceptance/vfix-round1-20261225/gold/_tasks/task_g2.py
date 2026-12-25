"""G2 · 表格格子金标草稿：data-real 表格块 × 模型出「维度 → 期望格」+ 结构化校验。

产物：D:\\传智杯\\_vfix_tmp\\agents\\g2\\goldset_cell_anchor.json（校验通过的条目）
每条：id / paper_id / table_id / table_title / dimension / row / col / cell_text /
      chunk_id / page / headers / n_rows / n_cols / reason
期望格用仓库自己的 parse_md_table 在「表格块正文」上逐字校验（cell_text 必须等于 rows[row][col]）。
用法：DS_API_KEY=... python -X utf8 task_g2.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from common import AGENTS, REAL_DATA, dump, ds  # noqa: E402

OUT = AGENTS / "g2"
WT_API = Path(r"D:\传智杯\scholar-agent-perf-closeout\api")
sys.path.insert(0, str(WT_API))

SYS = """你在为「论文对比表取格」标注金标。给你一张论文表格（Markdown）。
请站在提问者的角度写一个自然语言「维度」短语 dimension（中文为主，可夹英文缩写，不超过 16 个字），像用户在对比几篇论文时会问的指标，例如「EN-DE 开发集 BLEU」「单步训练耗时」「参数量」。
维度必须具体到能在这张表里唯一定位一个单元格：如果各行是不同模型/配置，维度里要带上那一行的名字；如果各列是不同指标，维度要说明是哪个指标。
然后指出它对应的单元格：row（数据行序号，0 基，不含表头行）、col（列序号，0 基，第一列为 0）、cell_text（逐字复制单元格原文，不要改写）。
尽量让维度像真实用户的问法，而不是照抄表头。只输出 JSON：
{"dimension": "…", "row": 0, "col": 0, "cell_text": "…", "reason": "一句话"}"""


def main() -> int:
    from app.parsing.tables import parse_md_table, strip_table_prefix

    con = sqlite3.connect(f"file:{(REAL_DATA / 'scholar.db').as_posix()}?mode=ro", uri=True)
    try:
        cands: list[dict] = []
        for f in sorted((REAL_DATA / "docir").glob("*.json")):
            pid = f.stem
            d = json.loads(f.read_text(encoding="utf-8"))
            for t in d.get("tables") or []:
                md = str(t.get("markdown") or "")
                tid = str(t.get("id") or "")
                if not md or not tid or len(md) > 3200:
                    continue
                head, rows = parse_md_table(md)
                if not (3 <= len(rows) <= 60 and 3 <= len(head) <= 14 and len(head) == len(rows[0])):
                    continue
                r = con.execute(
                    "SELECT id, text, page FROM chunks WHERE paper_id = ? AND text LIKE '[表格%' "
                    "AND block_ids LIKE ? ORDER BY seq LIMIT 1", (pid, f'%"{tid}"%')).fetchone()
                if not r:
                    continue
                c_head, c_rows = parse_md_table(strip_table_prefix(r[1] or ""))
                if not c_rows:
                    continue
                cands.append({"paper_id": pid, "table_id": tid, "table_title": str(t.get("title") or "")[:120],
                              "table_number": t.get("number"), "markdown": md, "chunk_id": r[0],
                              "page": r[2] or 0, "c_head": c_head, "c_rows": c_rows})
        # 轮转取 30 张：按论文分散（每轮每篇取一张尚未用过的表）
        picked: list[dict] = []
        by_paper: dict[str, list[dict]] = {}
        for c in cands:
            by_paper.setdefault(c["paper_id"], []).append(c)
        papers = sorted(by_paper)
        i = 0
        while len(picked) < 30 and any(by_paper.values()):
            p = papers[i % len(papers)]
            i += 1
            if by_paper.get(p):
                picked.append(by_paper[p].pop(0))
        print(f"[G2] 候选表 {len(cands)}（{len(papers)} 篇）→ 取 {len(picked)} 张求标注")
        results = ds.ask_json_many(
            [(SYS, f"表标题：{c['table_title']}\n\n{c['markdown']}") for c in picked], workers=6)
    finally:
        con.close()
    gold, rejected = [], []
    for c, res in zip(picked, results):
        if not isinstance(res, dict):
            rejected.append({"paper_id": c["paper_id"], "table_id": c["table_id"], "why": "no_json"})
            continue
        try:
            ri, ci = int(res["row"]), int(res["col"])
        except (KeyError, TypeError, ValueError):
            rejected.append({"paper_id": c["paper_id"], "table_id": c["table_id"], "why": "bad_index"})
            continue
        cell = str(res.get("cell_text") or "").strip()
        rows = c["c_rows"]
        if not (0 <= ri < len(rows) and 0 <= ci < len(rows[ri])) or rows[ri][ci].strip() != cell \
                or len(cell) < 2 or cell.strip("-–—") == "":
            rejected.append({"paper_id": c["paper_id"], "table_id": c["table_id"], "why": "cell_mismatch",
                             "model": res, "actual": rows[ri][ci] if 0 <= ri < len(rows) and 0 <= ci < len(rows[ri]) else None})
            continue
        gold.append({"id": f"ca{len(gold) + 1:02d}", "paper_id": c["paper_id"], "table_id": c["table_id"],
                     "table_title": c["table_title"], "table_number": c["table_number"],
                     "dimension": str(res.get("dimension") or "").strip(), "row": ri, "col": ci,
                     "cell_text": cell, "chunk_id": c["chunk_id"], "page": c["page"],
                     "headers": c["c_head"], "n_rows": len(rows), "n_cols": len(c["c_head"]),
                     "reason": str(res.get("reason") or "")[:120]})
    dump(OUT / "goldset_cell_anchor.json", gold)
    dump(OUT / "rejected.json", rejected)
    print(f"[G2] 校验通过 {len(gold)} · 剔除 {len(rejected)}")
    for g in gold:
        print(f"  {g['id']} {g['paper_id']} {g['table_id']} | {g['dimension']} → ({g['row']},{g['col']}) {g['cell_text'][:40]}")
    for r in rejected:
        print("  [rej]", r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
