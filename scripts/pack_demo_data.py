#!/usr/bin/env python
"""P0-3：打演示数据包（data-real + downloads）→ zip + sha256 + 文件清单。

用法（仓库根）：
  python scripts/pack_demo_data.py [--out scripts/runs] [--date 20261226]

包内路径固定为 data-real/... 与 downloads/...；api/scripts/fetch_demo_data.py 解压到
仓库根即可还原。默认剔除 data-real/backups/（138MB 历史备份）、*.log、*_evidence.txt、
*-shm / *-wal（运行期副文件）。产物不入 git（scripts/runs/ 已忽略）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]        # scholar-agent/
sys.path.insert(0, str(ROOT / "api" / "scripts"))
from downloads_dir import downloads_dir


def _excluded_data_real(rel: Path) -> bool:
    parts = rel.parts
    if parts and parts[0] == "backups":
        return True
    name = rel.name
    if name.endswith((".log", "_evidence.txt", "-shm", "-wal")):
        return True
    return name in (".DS_Store", "Thumbs.db")


def _iter_files(src: Path, arc_prefix: str, skip=None):
    if not src.exists():
        return
    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(src)
        if skip and skip(rel):
            continue
        yield p, f"{arc_prefix}/{rel.as_posix()}"


def main() -> int:
    ap = argparse.ArgumentParser(description="打演示数据包（data-real + downloads）")
    ap.add_argument("--data-real", default=str(ROOT / "data-real"))
    ap.add_argument("--downloads", default=str(downloads_dir()))
    ap.add_argument("--out", default=str(ROOT / "scripts" / "runs"))
    ap.add_argument("--date", default=time.strftime("%Y%m%d"))
    args = ap.parse_args()

    data_real = Path(args.data_real)
    downloads = Path(args.downloads)
    if not (data_real / "scholar.db").exists():
        print(f"✗ 缺少演示快照：{data_real / 'scholar.db'}（先跑 make corpus 或解出上一版 demo 包）",
              file=sys.stderr)
        return 1
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = f"scholar-demo-data-{args.date}"
    zpath = out_dir / f"{base}.zip"
    sha_path = out_dir / f"{base}.sha256"
    man_path = out_dir / f"{base}.manifest.json"

    files: list[dict] = []
    t0 = time.time()
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as zf:
        for p, arc in _iter_files(data_real, "data-real", _excluded_data_real):
            zf.write(p, arc)
            files.append({"path": arc, "bytes": p.stat().st_size})
        for p, arc in _iter_files(downloads, "downloads"):
            zf.write(p, arc)
            files.append({"path": arc, "bytes": p.stat().st_size})
    h = hashlib.sha256()
    with zpath.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    sha_path.write_text(f"{digest}  {zpath.name}\n", encoding="utf-8")
    manifest = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "zip": zpath.name,
        "sha256": digest,
        "bytes": zpath.stat().st_size,
        "entries": len(files),
        "sources": {"data-real": str(data_real), "downloads": str(downloads)},
        "excluded_rules": ["data-real/backups/", "*.log", "*_evidence.txt", "*-shm", "*-wal"],
        "files": files,
    }
    man_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[pack] {zpath} · {manifest['bytes'] / 1048576:.1f} MB · {len(files)} files · "
          f"sha256={digest[:16]}… · {time.time() - t0:.1f}s")
    print(f"[pack] sha256 → {sha_path.name} · manifest → {man_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
