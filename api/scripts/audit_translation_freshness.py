#!/usr/bin/env python
"""译文缓存新鲜度体检（只读）。

口径与 GET /api/papers/{id}/translation 一致：译文行的 src_hash 必须等于当前
DocIR 对应块源文本的 src_hash 才算新鲜。
- fresh：src_hash 与当前 DocIR 源块一致；
- stale：块仍在 DocIR，但 src_hash 不一致（源文本被重解析 / 回填改过，旧译文
  会配到新原文上）；
- orphan：译文行的 block_id 在当前 DocIR 里已不存在（或该块源文本为空）；
  论文 DocIR 缺失 / 损坏时，其全部译文行都计入 orphan。

`stale > 0` 退出码 1（给门禁用），否则 0。SQLite 以 `file:...?mode=ro`
只读打开，不会写库。可测逻辑集中在 `audit_translations(conn, load_docir)`，
脚本入口只做参数解析。

用法：
  cd api && .venv/Scripts/python.exe scripts/audit_translation_freshness.py \
      [--data-dir data/] [--json]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.translate import current_src_hashes

# 默认数据目录 = 仓库根 data/（与 app.config.DATA_DIR 默认值一致）
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """以只读 URI 打开 SQLite（file:...?mode=ro）——体检脚本绝不写库。"""
    uri = f"file:{Path(db_path).resolve().as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def make_docir_loader(conn: sqlite3.Connection, data_dir: Path):
    """DocIR 定位（复用应用口径）：papers.docir_path 优先，数据目录 docir/ 回退。"""
    data_dir = Path(data_dir)

    def load_docir(paper_id: str) -> dict | None:
        cands: list[Path] = []
        try:
            row = conn.execute(
                "SELECT docir_path FROM papers WHERE id=?", (paper_id,)).fetchone()
            if row and row[0]:
                cands.append(Path(row[0]))
        except sqlite3.Error:
            pass
        cands.append(data_dir / "docir" / f"{paper_id}.json")
        cands.append(data_dir / "docir" / f"p_{paper_id}.json")
        for path in cands:
            if not path.exists():
                continue
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None   # 损坏视同不可用（app load_docir 默认口径）
        return None

    return load_docir


def audit_translations(conn: sqlite3.Connection, load_docir) -> dict:
    """按论文统计译文行 fresh / stale / orphan；纯读，返回
    {"papers": [{paper_id, rows, fresh, stale, orphan}], "totals": {...}}。"""
    empty = {"rows": 0, "fresh": 0, "stale": 0, "orphan": 0}
    if not _table_exists(conn, "translations"):
        return {"papers": [], "totals": dict(empty)}

    rows = conn.execute(
        "SELECT paper_id, block_id, src_hash FROM translations "
        "ORDER BY paper_id, block_id, lang, id").fetchall()
    by_paper: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        pid, bid, src_hash = row[0], row[1], row[2]
        by_paper.setdefault(pid, []).append((bid, src_hash))

    papers: list[dict] = []
    totals = dict(empty)
    for pid in sorted(by_paper):
        docir = load_docir(pid)
        hashes = current_src_hashes(docir) if isinstance(docir, dict) else {}
        item = {"paper_id": pid, "rows": 0, "fresh": 0, "stale": 0, "orphan": 0}
        for bid, src_hash in by_paper[pid]:
            want = hashes.get(bid)
            if not want:
                item["orphan"] += 1
            elif src_hash == want:
                item["fresh"] += 1
            else:
                item["stale"] += 1
            item["rows"] += 1
        papers.append(item)
        for k in ("rows", "fresh", "stale", "orphan"):
            totals[k] += item[k]
    return {"papers": papers, "totals": totals}


def format_text(report: dict) -> str:
    lines = []
    for p in report["papers"]:
        lines.append(f"{p['paper_id']}: rows={p['rows']} fresh={p['fresh']} "
                     f"stale={p['stale']} orphan={p['orphan']}")
    t = report["totals"]
    lines.append(f"总计: rows={t['rows']} fresh={t['fresh']} "
                 f"stale={t['stale']} orphan={t['orphan']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="译文缓存新鲜度体检（只读）")
    ap.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR),
                    help="数据目录（含 scholar.db 与 docir/，默认仓库根 data/）")
    ap.add_argument("--json", action="store_true", dest="as_json",
                    help="输出 JSON 结构")
    args = ap.parse_args(argv)

    data_dir = Path(args.data_dir)
    db_path = data_dir / "scholar.db"
    if not db_path.exists():
        print(f"数据库不存在: {db_path}", file=sys.stderr)
        return 2

    conn = open_readonly(db_path)
    try:
        report = audit_translations(conn, make_docir_loader(conn, data_dir))
    finally:
        conn.close()

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text(report))
    return 1 if report["totals"]["stale"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
