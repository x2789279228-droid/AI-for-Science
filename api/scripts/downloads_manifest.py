#!/usr/bin/env python
"""downloads/ 语料清单（T2-3）：arXiv id / 版本 / sha256 / 大小固化成 MANIFEST.json。

真实素材只在本机：清单让「这份 PDF 是不是当年那份」可验证——换机器或重下版本后，
sha256 对不上会立刻暴露（v1/v7 解析结果差异巨大，静默换版会让所有金标漂移）。
幂等；--check 时校验现有清单（文件缺/哈希变 → 非零退出）。

用法：cd api && uv run python scripts/downloads_manifest.py [--check]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DL = Path(__file__).resolve().parents[2].parent / "downloads"   # 传智杯/downloads/
MANIFEST = DL / "MANIFEST.json"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scan() -> list[dict]:
    items = []
    for p in sorted(DL.rglob("*.pdf")):
        rel = p.relative_to(DL).as_posix()
        m = re.search(r"(\d{4}\.\d{4,5})(v\d+)?", p.stem)
        items.append({"path": rel, "sha256": sha256(p), "bytes": p.stat().st_size,
                      "arxiv_id": m.group(1) if m else None,
                      "version": (m.group(2) or "v1") if m else None})
    return items


def main() -> int:
    ap = argparse.ArgumentParser(description="downloads 语料清单生成/校验")
    ap.add_argument("--check", action="store_true", help="校验现有清单（不重写）")
    args = ap.parse_args()
    if not DL.exists():
        print(f"downloads 不存在：{DL}")
        return 1
    if args.check:
        if not MANIFEST.exists():
            print("MANIFEST.json 不存在——先去掉 --check 生成一次")
            return 1
        old = {i["path"]: i for i in json.loads(MANIFEST.read_text(encoding="utf-8"))["items"]}
        now = {i["path"]: i for i in scan()}
        bad = []
        for path, info in now.items():
            o = old.get(path)
            if o is None:
                bad.append(f"{path}: 新增（清单里没有）")
            elif o["sha256"] != info["sha256"]:
                bad.append(f"{path}: sha256 变了（版本漂移！）")
        for path in old:
            if path not in now:
                bad.append(f"{path}: 缺失")
        if bad:
            print(f"✗ {len(bad)} 处不一致：")
            for b in bad:
                print("  -", b)
            return 1
        print(f"✓ 清单一致（{len(now)} 个 PDF）")
        return 0
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M +08")
    items = scan()
    MANIFEST.write_text(json.dumps(
        {"generatedAt": now, "n": len(items), "items": items},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已写 {MANIFEST}（{len(items)} 个 PDF）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
