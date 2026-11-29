"""references.raw 修复（评审 E3）：把 DocIR 的干净 references 重新导入 DB。

背景（2026-11-29 调查结论）：库内 1025 条 references 的 raw 以 `{"index": …` 开头
（UDL 教材 991 条 + BART 34 条）。定位：**历史一次性写回工具**在 round6 UDL 重解析
时把 _parse_references 的条目 dict 整体序列化进了 raw（git 全史无此代码；现行
jobs.py 落库读 `r["raw"]` 字符串、解析管线输出 dict→DocIR，均干净——磁盘上的
DocIR 即现行代码产物且 raw 全部为纯文本）。当前代码路径无缺陷，属数据陈旧：
DB 行早于 DocIR 重建，未被同步。

本脚本对指定论文用磁盘上干净的 DocIR references 重新执行 jobs.py 同一落库语义
（整节 DELETE + 重 INSERT，idx/title/title_norm/authors/venue/arxiv_id/doi/year
全量以 DocIR 为准），等价于一次「只重建 references 表」的重新解析。
默认 dry-run，--apply 落库；幂等（重复执行结果一致）。

用法：cd api && SCHOLAR_DATA_DIR=<开发库> python scripts/reimport_refs_from_docir.py [--apply]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app import db
from app.config import DOCIR_DIR

# 评审 E3 调查中确认 raw 被序列化污染的两篇（UDL 教材 + BART）
DEFAULT_PAPERS = ["p_1264458b503d", "p_07f89969ed4f"]


def main() -> int:
    apply = "--apply" in sys.argv
    paper_ids = [a for a in sys.argv[1:] if not a.startswith("-")] or DEFAULT_PAPERS
    db.init_db()
    for pid in paper_ids:
        docir_path = DOCIR_DIR / f"{pid}.json"
        try:
            docir = json.loads(docir_path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            print(f"{pid}: DocIR 读取失败 {docir_path.name}: {type(e).__name__}: {e} → 跳过")
            continue
        refs = docir.get("references") or []
        bad_now = db.query(
            'SELECT COUNT(*) n FROM "references" WHERE paper_id=? AND raw LIKE \'{"index"%\'',
            (pid,))[0]["n"]
        bad_docir = sum(1 for r in refs
                        if isinstance(r, dict) and str(r.get("raw") or "").startswith('{"index"'))
        print(f"{pid}: DocIR refs={len(refs)}（DocIR 内污染 {bad_docir} 条）· "
              f"DB 现存污染 {bad_now} 条")
        if bad_docir:
            print(f"{pid}: DocIR 本身含污染行，需先重新解析 → 跳过（不落库）")
            continue
        if not apply:
            print(f"{pid}: dry-run：将以 DocIR {len(refs)} 条重建 references（--apply 落库）")
            continue
        with db.tx() as c:
            c.execute('DELETE FROM "references" WHERE paper_id=?', (pid,))
            for r in refs:
                c.execute('INSERT INTO "references"'
                          '(id,paper_id,idx,raw,title,arxiv_id,doi,authors,year,venue,title_norm)'
                          " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (db.new_id("r_"), pid, r["index"], r["raw"],
                           r.get("title", ""), r.get("arxiv_id", ""), r.get("doi", ""),
                           r.get("authors", ""), r.get("year", 0),
                           r.get("venue", ""), r.get("title_norm", "")))
        after = db.query(
            'SELECT COUNT(*) n FROM "references" WHERE paper_id=? AND raw LIKE \'{"index"%\'',
            (pid,))[0]["n"]
        print(f"{pid}: 已按 DocIR 重建 {len(refs)} 条 references（重建后污染 {after} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
