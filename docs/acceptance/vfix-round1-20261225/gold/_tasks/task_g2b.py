"""G2 补充：把不像「对比维度」的金标条目（问作者、页码、邮箱、公式用途）换成性能指标/配置参数类维度。

读 g2/goldset_cell_anchor.json，对 REDO 里的条目重新向模型要一个「指标类」维度与期望格，
校验方式同 task_g2（cell_text 必须逐字等于表格块正文 rows[row][col]），替换后写回。
用法：DS_API_KEY=... python -X utf8 task_g2b.py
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
REDO = {"ca04", "ca05", "ca11", "ca12", "ca22"}   # 逐条看过后的判断：这些维度不是用户对比论文时会问的指标

SYS = """你在为「论文对比表取格」标注金标。给你一张论文表格（Markdown）。
请写一个**性能指标或配置参数**类的「维度」短语 dimension（中文为主，可夹英文缩写，不超过 16 个字）——
像用户在对比几篇论文时会问的，例如「EN-DE 开发集 BLEU」「单步训练耗时」「参数量」「ImageNet top-1」。
不要问作者、页码、邮箱、公式含义、用途这类非指标内容。
维度必须具体到能在这张表里唯一定位一个单元格：各行是不同模型/配置时，维度里带上那一行的名字；各列是不同指标时，说明是哪个指标。
然后给出它对应的单元格：row（数据行序号，0 基，不含表头行）、col（列序号，0 基）、cell_text（逐字复制，不要改写）。
只输出 JSON：{"dimension": "…", "row": 0, "col": 0, "cell_text": "…", "reason": "一句话"}"""


def main() -> int:
    from app.parsing.tables import parse_md_table, strip_table_prefix

    gold = json.loads((OUT / "goldset_cell_anchor.json").read_text(encoding="utf-8"))
    con = sqlite3.connect(f"file:{(REAL_DATA / 'scholar.db').as_posix()}?mode=ro", uri=True)
    md_of = {}
    for g in gold:
        if g["id"] not in REDO:
            continue
        d = json.loads((REAL_DATA / "docir" / f"{g['paper_id']}.json").read_text(encoding="utf-8"))
        for t in d.get("tables") or []:
            if str(t.get("id")) == g["table_id"]:
                md_of[g["id"]] = str(t.get("markdown") or "")[:3200]
    targets = [g for g in gold if g["id"] in REDO and g["id"] in md_of]
    results = ds.ask_json_many([(SYS, f"表标题：{g['table_title']}\n\n{md_of[g['id']]}") for g in targets], workers=5)
    n_ok = 0
    for g, res in zip(targets, results):
        if not isinstance(res, dict):
            print("  [keep] 没拿到 JSON：", g["id"], g["dimension"])
            continue
        r = con.execute("SELECT text FROM chunks WHERE id = ?", (g["chunk_id"],)).fetchone()
        head, rows = parse_md_table(strip_table_prefix(r[0] if r else ""))
        try:
            ri, ci = int(res["row"]), int(res["col"])
            cell = str(res.get("cell_text") or "").strip()
            ok = 0 <= ri < len(rows) and 0 <= ci < len(rows[ri]) and rows[ri][ci].strip() == cell and len(cell) >= 2
        except (KeyError, TypeError, ValueError):
            ok = False
        if not ok:
            print("  [keep] 校验未过：", g["id"], res)
            continue
        old = g["dimension"]
        g.update({"dimension": str(res.get("dimension") or "").strip(), "row": ri, "col": ci, "cell_text": cell,
                  "reason": str(res.get("reason") or "")[:120], "replaces_dimension": old})
        n_ok += 1
        print(f"  {g['id']}: 「{old}」 → 「{g['dimension']}」 ({ri},{ci}) {cell[:30]}")
    con.close()
    dump(OUT / "goldset_cell_anchor.json", gold)
    print(f"[G2b] 重做 {len(targets)} 条，替换 {n_ok} 条 → 共 {len(gold)} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
