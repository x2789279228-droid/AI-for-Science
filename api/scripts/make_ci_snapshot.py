#!/usr/bin/env python
"""生成 CI 用 mini 演示快照（T2-3）：从 data-real 抽 2 篇论文的一致子集。

为什么：data-real（143MB 库 + 200MB 目录）只在开发机存在，CI/新克隆上
test_legacy_probe（旧库零迁移可开）、test_parsing_round4（快照 references 健康度）
只能整组 skip——恰是重构最硬的两条不变量在 CI 上长期失明。mini 快照（2 篇论文，
几百 KB）随仓库分发，让这两条在 CI 真跑；本机有 data-real 时仍以全量快照优先。

一致性口径：只抽 papers / chunks / references / docir 里属于这两篇的行；
其余表保持空表（迁移幂等性只关心行数不变与可打开，与表是否为空无关）。
幂等：输出目录整个重建。

用法：cd api && uv run python scripts/make_ci_snapshot.py [--papers p_xxx,p_yyy]
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # scholar-agent/
SRC = ROOT / "data-real"
OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures_ci" / "snapshot"
DEFAULT_PAPERS = "p_5e84333e8e1d,p_eb4a1c1f12c6"    # Attention v7 + BERT

# 按论文过滤的行级表：table → (论文列名, 相关表)
PER_PAPER_TABLES = {
    "papers": "id",
    "chunks": "paper_id",
    "references": "paper_id",
    "chunk_contexts": "paper_id",
    "figure_descs": "paper_id",
    "formula_reads": "paper_id",
    "citation_intents": "paper_id",
}


def copy_schema_only(src: sqlite3.Connection, dst: sqlite3.Connection) -> None:
    """建全部表/索引/FTS（不拷行），保证 init_db 的迁移序列面对真实 DDL。

    FTS5 虚表（chunks_fts）的 CREATE 会自动建影子表（chunks_fts_data 等），
    影子表自己的 CREATE 语句必须跳过，否则重复建表报错。"""
    for name, sql in src.execute(
            "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%'"):
        if name.startswith("chunks_fts_"):
            continue
        dst.execute(sql)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成 CI mini 演示快照")
    ap.add_argument("--papers", default=DEFAULT_PAPERS)
    args = ap.parse_args()
    pids = [p.strip() for p in args.papers.split(",") if p.strip()]

    if not (SRC / "scholar.db").exists():
        print("data-real/scholar.db 不存在（mini 快照只能从真快照生成）")
        return 1
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    src = sqlite3.connect(f"file:{(SRC / 'scholar.db').resolve().as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(str(OUT / "scholar.db"))
    copy_schema_only(src, dst)

    total_rows = 0
    for table, col in PER_PAPER_TABLES.items():
        try:
            rows = src.execute(
                f'SELECT * FROM "{table}" WHERE {col} IN ({",".join("?" * len(pids))})',
                pids).fetchall()
        except sqlite3.Error:
            continue
        cols = [d[0] for d in src.execute(f'SELECT * FROM "{table}" LIMIT 1').description] \
            if rows else []
        if rows:
            if table == "chunks" and "vec" in cols:
                # 向量 BLOB 占 90% 体积，CI 不需要——置空（行数不变量与向量无关）
                vi = cols.index("vec")
                rows = [(*r[:vi], None, *r[vi + 1:]) for r in rows]
            ph = ",".join("?" * len(rows[0]))
            dst.executemany(
                f'INSERT INTO "{table}" VALUES ({ph})', rows)
            total_rows += len(rows)
            print(f"  {table}: {len(rows)} 行" + ("（vec 置空）" if table == "chunks" else ""))
    dst.commit()

    for pid in pids:
        d = SRC / "docir" / f"{pid}.json"
        if d.exists():
            data = json.loads(d.read_text(encoding="utf-8"))
            # 图块可能内嵌 base64 大图——CI 快照只保留结构（meta/toc/blocks/refs）
            for f in data.get("figures", []):
                f.pop("image_base64", None)
            (OUT / "docir").mkdir(exist_ok=True)
            (OUT / "docir" / f"{pid}.json").write_text(
                json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if (SRC / "checkpoints.db").exists():
        cp = sqlite3.connect(f"file:{(SRC / 'checkpoints.db').resolve().as_posix()}?mode=ro",
                             uri=True)
        cp_dst = sqlite3.connect(str(OUT / "checkpoints.db"))
        copy_schema_only(cp, cp_dst)
        cp.close()
        cp_dst.commit()
        cp_dst.close()

    src.close()
    # 本机 TMPDIR=/tmp 泄漏时 SQLite 的 VACUUM 临时文件写不出来（同 app/_runtime 教训）
    dst.execute("PRAGMA temp_store=MEMORY")
    dst.execute("VACUUM")
    dst.close()
    print(f"mini 快照 → {OUT}（{len(pids)} 篇 / {total_rows} 行）；"
          "tests 会优先用 data-real，缺席（CI）时回退本目录")
    return 0


if __name__ == "__main__":
    sys.exit(main())
