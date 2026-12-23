"""步骤 0 探针用的隔离快照：在线备份两份库到仓库外，原库只读不动。"""
from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

REPO = Path(r"D:\传智杯\scholar-agent")
OUT = Path(r"D:\传智杯\_kgraph_probe")


def backup(src: Path, dst: Path) -> None:
    s = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    d = sqlite3.connect(dst)
    try:
        with d:
            s.backup(d)
    finally:
        d.close()
        s.close()


def main() -> int:
    for name, sub in (("real", "data-real"), ("dev", "data")):
        src = REPO / sub
        dst = OUT / name
        dst.mkdir(parents=True, exist_ok=True)
        db = dst / "scholar.db"
        if db.exists():
            db.unlink()
        backup(src / "scholar.db", db)
        for d in ("docir", "uploads", "figures", "tool_cache"):
            if (src / d).is_dir() and not (dst / d).exists():
                shutil.copytree(src / d, dst / d)
        n = sqlite3.connect(db).execute(
            "SELECT (SELECT COUNT(*) FROM papers WHERE status='active'),"
            " (SELECT COUNT(*) FROM chunks)").fetchone()
        print(f"{name}: papers_active={n[0]} chunks={n[1]} db={db.stat().st_size // 1048576}MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
