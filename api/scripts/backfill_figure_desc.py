#!/usr/bin/env python
"""图描述 + 公式读法回填（深挖工程 3.2/3.4）：dry-run 默认，--apply 生效。

- 图描述：有裁图的图（MinerU 通道）逐张生成（关思考，实测 ~3s/张）；VLM 通道
  无裁图的图只索引图注、不做描述。figure_key 含图片字节哈希——图片变了重算。
- 公式读法：latex 块逐条生成（一句话、禁止引入数字；护栏不过则不落）。
- 幂等续跑：figure_descs / formula_reads 表缓存，已有条目跳过。
- --apply 末尾对该篇重新 chunk+index（描述/读法进索引文本；展示文本不变）。

用法：cd api && uv run python scripts/backfill_figure_desc.py [--apply] [--paper p_xxx]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app import db
from app.config import DOCIR_DIR
from app.rag import indexing
from app.rag.media_desc import ensure_figure_descs, ensure_formula_reads


def main() -> int:
    ap = argparse.ArgumentParser(description="图描述 + 公式读法回填")
    ap.add_argument("--apply", action="store_true", help="生成并重建该篇索引")
    ap.add_argument("--paper", default="", help="只处理一篇")
    args = ap.parse_args()
    db.init_db()
    rows = db.query("SELECT id, title FROM papers WHERE status='active' AND docir_path IS NOT NULL "
                    "AND docir_path != '' ORDER BY id")
    if args.paper:
        rows = [r for r in rows if r["id"] == args.paper]
    tot = {"desc_added": 0, "desc_skip": 0, "nocrop": 0,
           "read_added": 0, "read_skip": 0, "read_drop": 0}
    for r in rows:
        pid = r["id"]
        path = DOCIR_DIR / f"{pid}.json"
        if not path.is_file():
            continue
        docir = json.loads(path.read_text(encoding="utf-8"))
        figs = len(docir.get("figures") or [])
        forms = sum(1 for b in docir.get("blocks") or []
                    if (b.get("latex") or "").strip().lower() not in ("", "none"))
        if not args.apply:
            print(f"{pid} · {r['title'][:30]} · 图 {figs} · 公式块 {forms}（dry-run）")
            continue
        a, s, n = ensure_figure_descs(pid, docir)
        ra, rs, rd = ensure_formula_reads(pid, docir)
        tot["desc_added"] += a; tot["desc_skip"] += s; tot["nocrop"] += n
        tot["read_added"] += ra; tot["read_skip"] += rs; tot["read_drop"] += rd
        # S2：定向刷新（与 _run_figure_desc 同口径）——不再全量重建（每篇 6 趟
        # 嵌入 pass 的双倍成本实证），只更新文本有变的图/公式相关块行
        refreshed = indexing.refresh_media_chunks(pid, docir)
        print(f"{pid} · 描述 +{a}/跳 {s}/无裁图 {n} · 读法 +{ra}/跳 {rs}/弃 {rd} · "
              f"定向刷新 {refreshed} 块")
    print(f"== 汇总：{tot} ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
