#!/usr/bin/env python
"""references[] 断词刷新（深挖工程 1a.2）：不重跑 MinerU，只动参考文献数组。

对每篇论文读盘上的 DocIR，**只对 references[] 套用 normalize_reference**，
其余字段一个字节都不动；写回前比对 blocks / tables / figures / toc 的哈希，
有任何变化即中止（块 id 被锚点、翻译、批注依赖，绝不能漂移）。
DB 侧复用 reimport_refs_from_docir 的 _sync_paper 按 idx 对齐同步（保留行 id）。

安全约定（全局规则 6 / 7.2）：
- 默认 dry-run（只报每篇改动条数与 DB 同步预览）；--apply 才写；
- --apply 前对目标库做 SQLite .backup 到 data/backups/（文件名带阶段与日期）；
- 结束打印改动条数与缓存提示（图谱/年份缓存 TTL 300s、含金量缓存 600s）。

用法：cd api && SCHOLAR_DATA_DIR=<库目录> python scripts/rebuild_references.py [--apply]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app import db
from app.config import DATA_DIR, DOCIR_DIR
from app.parsing.pipeline import normalize_reference

GUARD_KEYS = ("blocks", "tables", "figures", "toc")


def section_hashes(docir: dict) -> dict:
    """非参考文献段的指纹（块 id 稳定性护栏）。"""
    return {k: hashlib.sha256(
        json.dumps(docir.get(k), ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest() for k in GUARD_KEYS}


def refresh_references(docir: dict) -> tuple[dict, int]:
    """只对 references[] 套 normalize_reference。返回 (新 docir, 改动条数)。"""
    refs = docir.get("references") or []
    new_refs = []
    changed = 0
    for r in refs:
        nr = normalize_reference(r) if isinstance(r, dict) else r
        if nr != r:
            changed += 1
        new_refs.append(nr)
    out = dict(docir)
    out["references"] = new_refs
    return out, changed


def write_if_guarded(path: Path, new_docir: dict, before_hashes: dict) -> None:
    """写回前复核：磁盘原文的非参考文献段指纹必须与处理前一致，有任何变化即抛错。"""
    current = section_hashes(json.loads(path.read_text(encoding="utf-8")))
    if current != before_hashes:
        raise RuntimeError("DocIR 的 blocks/tables/figures/toc 在处理期间发生变化，拒绝写回")
    path.write_text(json.dumps(new_docir, ensure_ascii=False), encoding="utf-8")


def backup_db(db_path: Path) -> Path:
    """SQLite .backup（WAL 安全）到 data/backups/，文件名带阶段与日期。"""
    dest_dir = db_path.parent.parent / "data" / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"rebuild_refs-{time.strftime('%Y%m%d-%H%M%S')}.db"
    s = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    d = sqlite3.connect(dest)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    return dest


def assign_missing_ids(c) -> int:
    """历史遗留修复：id 为 NULL 的 references 行补发新 id。

    SQLite 的 TEXT PRIMARY KEY 允许 NULL（怪癖）；data-real 有 1025 条这种行
    （UDL 991 + BART 34，正是 raw 被序列化污染的那批）。没有 id 的行会被
    `_sync_paper` 的按 id UPDATE 判成「缺失」而重复插入、DELETE 也删不掉——
    先补发 id，同步才能就地更新、总行数不变。返回补发行数。"""
    rows = c.execute('SELECT rowid FROM "references" WHERE id IS NULL').fetchall()
    for (rid,) in rows:
        c.execute('UPDATE "references" SET id=? WHERE rowid=?', (db.new_id("r_"), rid))
    return len(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description="references[] 断词刷新（dry-run 默认）")
    ap.add_argument("--apply", action="store_true", help="写 DocIR 并同步 DB")
    args = ap.parse_args()

    db.init_db()
    rows = db.query("SELECT id FROM papers WHERE docir_path IS NOT NULL "
                    "AND docir_path != '' ORDER BY id")
    pids = [r["id"] for r in rows]
    print(f"目标库 {DATA_DIR} · 论文 {len(pids)} 篇 · 模式 {'apply' if args.apply else 'dry-run'}")
    backup_note = ""
    if args.apply:
        b = backup_db(DATA_DIR / "scholar.db")
        backup_note = str(b)
        print(f"[backup] {b}")
        with db.tx() as c:
            n_assigned = assign_missing_ids(c)
        if n_assigned:
            print(f"[repair] id 为 NULL 的 references 行补发 id {n_assigned} 条"
                  f"（历史遗留；否则同步会重复插入）")
    total_changed = total_rows = failed = 0
    for pid in pids:
        path = DOCIR_DIR / f"{pid}.json"
        if not path.exists():
            print(f"{pid}: DocIR 缺失 → 跳过")
            continue
        docir = json.loads(path.read_text(encoding="utf-8"))
        before = section_hashes(docir)
        new_docir, changed = refresh_references(docir)
        n_refs = len(new_docir.get("references") or [])
        total_changed += changed
        total_rows += n_refs
        # idx 集合自检：刷新不得增删条目
        old_idx = [r.get("index") for r in (docir.get("references") or [])]
        new_idx = [r.get("index") for r in (new_docir.get("references") or [])]
        if old_idx != new_idx:
            print(f"{pid}: idx 集合异常（{len(old_idx)}→{len(new_idx)}）→ 中止")
            return 1
        if not args.apply:
            print(f"{pid}: dry-run refs={n_refs} 改动 {changed} 条（--apply 写回）")
            continue
        try:
            write_if_guarded(path, new_docir, before)
            from reimport_refs_from_docir import _norm_idx, _sync_paper
            with db.tx() as c:
                _sync_paper(c, pid, new_docir["references"])
            idx_db = {_norm_idx(r["idx"]) for r in
                      db.query('SELECT idx FROM "references" WHERE paper_id=?', (pid,))}
            assert idx_db == {_norm_idx(i) for i in new_idx}, "DB idx 集合漂移"
        except Exception as e:  # noqa: BLE001 —— 逐篇隔离，单篇失败不拖垮整批
            failed += 1
            print(f"{pid}: 失败 {type(e).__name__}: {e}")
            continue
        print(f"{pid}: 已刷新 refs={n_refs} 改动 {changed} 条（DocIR + DB 同步）")
    print(f"结束：refs 总行数 {total_rows} · 改动 {total_changed} 条 · 失败 {failed}")
    if args.apply:
        n = db.query('SELECT COUNT(*) n FROM "references"')[0]["n"]
        print(f"DB references 总行数 {n}（预期不变）")
        if backup_note:
            print(f"[backup] 回滚点：{backup_note}")
        print("提示：图谱/年份缓存（TTL 300s）与引用含金量缓存（TTL 600s）进程外落库后"
              "不会立即反映；需要立即生效请重启 API。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
