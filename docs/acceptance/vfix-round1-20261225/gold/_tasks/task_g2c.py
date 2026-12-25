"""G2 扩充：第一批轮转取到的多是各篇的第 1 张表（作者表、目录表），不像「对比表」。
这里补取**数值密集**的表（数字格占比 ≥0.4），再向模型要指标类维度与期望格，校验后追加。

用法：DS_API_KEY=... python -X utf8 task_g2c.py [要补的条数，默认 12]
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

from common import AGENTS, REAL_DATA, dump, ds  # noqa: E402

OUT = AGENTS / "g2"
WT_API = Path(r"D:\传智杯\scholar-agent-perf-closeout\api")
sys.path.insert(0, str(WT_API))
DROP = {"ca04", "ca05", "ca11"}     # 目录页码表 / 作者表：不是用户会对比的指标
SYS = """你在为「论文对比表取格」标注金标。给你一张论文表格（Markdown），里面是实验结果或配置。
请写一个**性能指标或配置参数**类的「维度」短语 dimension（中文为主，可夹英文缩写，不超过 16 个字）——
像用户在对比几篇论文时会问的，例如「EN-DE 开发集 BLEU」「单步训练耗时」「参数量」「ImageNet top-1」。
维度必须具体到能在这张表里唯一定位一个单元格：各行是不同模型/配置时，维度里带上那一行的名字；各列是不同指标时，说明是哪个指标。
尽量用用户的自然问法，不要照抄表头。然后给出它对应的单元格：row（数据行序号，0 基，不含表头行）、col（列序号，0 基）、cell_text（逐字复制，不要改写）。
只输出 JSON：{"dimension": "…", "row": 0, "col": 0, "cell_text": "…", "reason": "一句话"}"""
_NUM = re.compile(r"\d")


def main() -> int:
    want = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    from app.parsing.tables import parse_md_table, strip_table_prefix

    path = OUT / "goldset_cell_anchor.json"
    gold = [g for g in json.loads(path.read_text(encoding="utf-8")) if g["id"] not in DROP]
    used = {(g["paper_id"], g["table_id"]) for g in gold}
    con = sqlite3.connect(f"file:{(REAL_DATA / 'scholar.db').as_posix()}?mode=ro", uri=True)
    cands = []
    for f in sorted((REAL_DATA / "docir").glob("*.json")):
        pid = f.stem
        d = json.loads(f.read_text(encoding="utf-8"))
        for t in d.get("tables") or []:
            md, tid = str(t.get("markdown") or ""), str(t.get("id") or "")
            if not md or not tid or len(md) > 3200 or (pid, tid) in used:
                continue
            head, rows = parse_md_table(md)
            if not (3 <= len(rows) <= 40 and 3 <= len(head) <= 14):
                continue
            cells = [c for r in rows for c in r]
            if sum(1 for c in cells if _NUM.search(c)) / max(1, len(cells)) < 0.4:
                continue
            r = con.execute("SELECT id, text, page FROM chunks WHERE paper_id = ? AND text LIKE '[表格%' "
                            "AND block_ids LIKE ? ORDER BY seq LIMIT 1", (pid, f'%"{tid}"%')).fetchone()
            if not r:
                continue
            c_head, c_rows = parse_md_table(strip_table_prefix(r[1] or ""))
            if c_rows:
                cands.append({"paper_id": pid, "table_id": tid, "table_title": str(t.get("title") or "")[:120],
                              "table_number": t.get("number"), "markdown": md, "chunk_id": r[0], "page": r[2] or 0,
                              "c_head": c_head, "c_rows": c_rows})
    by_paper: dict[str, list[dict]] = {}
    for c in cands:
        by_paper.setdefault(c["paper_id"], []).append(c)
    papers, picked, i = sorted(by_paper), [], 0
    while len(picked) < want and any(by_paper.values()):
        p = papers[i % len(papers)]
        i += 1
        if by_paper.get(p):
            picked.append(by_paper[p].pop(0))
    results = ds.ask_json_many(
        [(SYS, f"表标题：{c['table_title']}\n\n{c['markdown']}") for c in picked], workers=5)
    n = max(int(g["id"][2:]) for g in gold)   # 新条目编号接在现有最大编号之后，不与被剔除的编号撞车
    for c, res in zip(picked, results):
        try:
            ri, ci = int(res["row"]), int(res["col"])
            cell = str(res.get("cell_text") or "").strip()
            rows = c["c_rows"]
            assert 0 <= ri < len(rows) and 0 <= ci < len(rows[ri])
            assert rows[ri][ci].strip() == cell and len(cell) >= 2
        except (AssertionError, KeyError, TypeError, ValueError, IndexError):
            print("  [rej]", c["paper_id"], c["table_id"], str(res)[:120])
            continue
        n += 1
        gold.append({"id": f"ca{n:02d}", "paper_id": c["paper_id"], "table_id": c["table_id"],
                     "table_title": c["table_title"], "table_number": c["table_number"],
                     "dimension": str(res.get("dimension") or "").strip(), "row": ri, "col": ci,
                     "cell_text": cell, "chunk_id": c["chunk_id"], "page": c["page"],
                     "headers": c["c_head"], "n_rows": len(rows), "n_cols": len(c["c_head"]),
                     "reason": str(res.get("reason") or "")[:120]})
    con.close()
    dump(path, gold)
    print(f"[G2c] 数值密集候选 {len(cands)} → 取 {len(picked)} 张 → 金标共 {len(gold)} 条 · "
          f"{len({g['paper_id'] for g in gold})} 篇")
    for g in gold:
        print(f"  {g['id']} {g['paper_id']} {g['table_id']} | {g['dimension']} → ({g['row']},{g['col']}) {g['cell_text'][:36]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
