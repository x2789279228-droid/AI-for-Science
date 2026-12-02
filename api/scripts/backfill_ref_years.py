"""references.year 回填（时序生态第 1 步 + 评审 E1 规则）：按 `raw` 重算年份，修复历史误解析。

实测基线（2026-11-29，scholar.db 2500 条）：旧正则把 arXiv 编号首段当年份——
`1907.11692`（RoBERTa, 2019）被记成 1907 年，1901–1912 误解析 151 条、
2001–2012 误解析 153 条（多为 2001–2022 年论文编号首段）；year>0 仅 51%。

规则与 parsing.pipeline._ref_year 同源（评审 E1 后：全部编号形态剔除 + 下界 1900）：
arXiv 编号前两位定年优先；否则剔除全部编号形态/DOI 片段后取最后一个落在
1900…明年的年份；都不满足记 0。

幂等：只改 `year` 一个字段；计算结果与现值相同的行不写。
默认 dry-run（只输出修改计数），加 --apply 才落库；DocIR JSON 带
`references[].year` 一并回填（同一规则，同幂等语义；评审 E2：按文件加异常
保护，失败时如实报告已改与未改的文件数）。

用法：cd api && uv run python scripts/backfill_ref_years.py [--apply]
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
from app.parsing.pipeline import _ARXIV_ID, _ref_year


def _calc(raw: str) -> int:
    return _ref_year(raw or "", _ARXIV_ID.search(raw or ""))


def main() -> int:
    apply = "--apply" in sys.argv
    db.init_db()
    # 深挖工程 1a.4 协调：只重算 year_source 为空或 'parse' 的行——外部回填的
    # 年份（year_source='external'）不许被解析规则冲掉
    rows = db.query("SELECT id, raw, year FROM \"references\" "
                    "WHERE COALESCE(year_source,'') IN ('', 'parse')")
    changed = 0
    zero_kept = same = 0
    updates: list[tuple[int, str]] = []
    for r in rows:
        new = _calc(r["raw"])
        old = int(r["year"] or 0)
        if new == old:
            same += 1
            continue
        changed += 1
        if new == 0 and old > 0:
            zero_kept += 1   # 旧值是误解析、新规则判未知 → 归 0（如实改）
        updates.append((new, r["id"]))

    print(f"references 共 {len(rows)} 条：不变 {same} · 需改 {changed}（其中改 0/未知 {zero_kept}）")
    mis = db.query('SELECT COUNT(*) n FROM "references" WHERE year BETWEEN 1901 AND 1912')
    mis2 = db.query('SELECT COUNT(*) n FROM "references" WHERE year BETWEEN 2001 AND 2012')
    print(f"现值误解析参考：1901–1912 共 {mis[0]['n']} 条 · 2001–2012 共 {mis2[0]['n']} 条")
    if not apply:
        print("dry-run：未落库。确认计数后加 --apply 执行。")
        return 0

    B = 200
    for b0 in range(0, len(updates), B):
        batch = updates[b0:b0 + B]
        with db.tx() as c:
            for year, rid in batch:
                c.execute('UPDATE "references" SET year=?, year_source=? WHERE id=?',
                          (year, "parse" if year else "", rid))
    print(f"已回填 {len(updates)} 条 references.year")

    # DocIR JSON：references[].year 同一规则回填（幂等；无 references 键的文件跳过）。
    # 评审 E2：逐文件异常保护——单个文件读/写失败不中断整批，结束如实报告
    # 已改与未改（失败）文件数。
    docir_files = sorted(Path(DOCIR_DIR).glob("*.json"))
    n_files = n_refs = n_failed = 0
    for p in docir_files:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            refs = data.get("references")
            if not isinstance(refs, list) or not refs:
                continue
            touched = False
            n_here = 0
            for ref in refs:
                if not isinstance(ref, dict) or "raw" not in ref:
                    continue
                if ref.get("year_source") == "external":
                    continue   # 1a.4：外部回填年份不冲
                new = _calc(ref.get("raw") or "")
                if new != int(ref.get("year") or 0):
                    ref["year"] = new
                    n_here += 1
                    touched = True
            if touched:
                p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                n_files += 1
                n_refs += n_here   # 写入成功后才计数（此前先计数：写失败会虚报）
        except (ValueError, OSError, TypeError) as e:
            n_failed += 1
            print(f"DocIR 文件失败 {p.name}: {type(e).__name__}: {e}")
            continue
    print(f"DocIR：扫 {len(docir_files)} 个 JSON，改 {n_refs} 条 references[].year"
          f"（{n_files} 个文件）" + (f" · 失败 {n_failed} 个文件（未改）" if n_failed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
