#!/usr/bin/env python
"""备份恢复演练（T2-3）：把最近一份备份恢复到临时目录并逐表核对行数。

「有备份」≠「能恢复」——WAL 截断、VACUUM 半途、拷贝丢文件都只有演练才暴露。
本脚本不碰任何在用目录：恢复目标在系统临时目录，用完即删。

用法：python scripts/restore_drill.py [--backup-dir backup-20261212-234914]
缺省取仓库根下最新 backup-*；对照源用 data-real/scholar.db（若 --source 指定则用之）。
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def counts(db: Path) -> dict[str, int]:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'chunks_fts%'")]
        return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                for t in sorted(tables)}
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="备份恢复演练（临时目录，逐表核对）")
    ap.add_argument("--backup-dir", default="")
    ap.add_argument("--source", default=str(ROOT / "data-real" / "scholar.db"),
                    help="行数对照源（默认 data-real 演示快照）")
    args = ap.parse_args()

    bdir = (Path(args.backup_dir).resolve() if args.backup_dir
            else max(ROOT.glob("backup-*"), key=lambda p: p.name))
    if not bdir.exists():
        print(f"备份目录不存在：{bdir}")
        return 1
    bak_db = bdir / "snapshot_scholar.db"
    if not bak_db.exists():
        bak_db = bdir / "scholar.db"
    src = Path(args.source)
    print(f"演练目标：{bak_db}\n对照源：{src}")

    with tempfile.TemporaryDirectory(prefix="restore_drill_") as td:
        # 模拟真实恢复：整库拷到「数据目录」位置再打开（不是原地只读探测）
        work = Path(td) / "data" / "scholar.db"
        work.parent.mkdir()
        shutil.copy2(bak_db, work)
        bak_counts = counts(work)

    ok = True
    if src.exists():
        src_counts = counts(src)
        only_bak = {k: v for k, v in bak_counts.items() if k not in src_counts}
        for t, n in sorted(src_counts.items()):
            got = bak_counts.get(t)
            if got != n:
                ok = False
                print(f"  ✗ {t}: 备份 {got} ≠ 源 {n}")
        print(f"逐表核对：{len(src_counts)} 表一致" if ok else "逐表核对存在差异（见上）")
        if only_bak:
            print(f"备份多出的表（迁移新建，属正常）：{only_bak}")
    else:
        print(f"对照源不存在（{src}）——只验证备份可开：{len(bak_counts)} 表，"
              f"papers={bak_counts.get('papers')} chunks={bak_counts.get('chunks')}")
        ok = bak_counts.get("papers", 0) > 0
    print("✓ 恢复演练通过" if ok else "✗ 恢复演练失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
