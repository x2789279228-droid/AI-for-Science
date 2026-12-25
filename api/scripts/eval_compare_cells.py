#!/usr/bin/env python
"""R3（修复一轮）：定向真跑 eval 的 3 道对比金标题，看 compare_cell_quote（修前归档 0.80，线 ≥0.90）。

做法与 eval_gold 的隔离口径一致：先把 data-real（或 --src）的库与文档复制到 <out>/_isolated/
并把 SCHOLAR_DATA_DIR 指过去（必须在导入任何 app 模块之前），再按 eval_gold 自己的方式建
TestClient，调 eval_gold.compare_metrics(client)（内部跑 3 道题并算出 cell_quote_provenance
与 cell_quote_detail）。不复制粘贴口径、不改门禁阈值；`--only` 模式会跳过这 3 道题所在的
legacy 段，所以这里不能走 `--only`。

真跑要 LLM；重排/LLM 报 SSL 或连接错误是本机代理的问题——跑之前把 provider 域名加进 NO_PROXY。
用法：cd api && python scripts/eval_compare_cells.py --out ../docs/acceptance/vfix-round1-20261225/r3_compare
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _git(*a: str) -> str:
    try:
        return subprocess.check_output(["git", *a], cwd=API_DIR.parent, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="R3：对比 3 题定向真跑")
    ap.add_argument("--out", default=str(API_DIR.parent / "docs" / "acceptance"
                                         / "vfix-round1-20261225" / "r3_compare"))
    ap.add_argument("--src", default=r"D:\传智杯\scholar-agent\data-real", help="data-real 目录（只读源）")
    args = ap.parse_args()
    import eval_gold

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    iso = eval_gold._setup_isolation(out, src=Path(args.src))
    print(f"[isolate] SCHOLAR_DATA_DIR → {iso}")
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    db.init_db()
    client = TestClient(app)
    # 3 道题是并行发出的；进程里第一次建 checkpoint 图时，get_saver() 的单例创建不加锁，
    # 三路同时建连、同时切 WAL，后到的会立刻报 database is locked（首跑 3 题里 2 题栽在这）。
    # 这是主线既有的启动竞态，不是本轮改动——这里先在主线程把单例建好，再并行发题。
    from app.agents.checkpointer import get_graph as _warm_graph
    _warm_graph()
    t0 = time.time()
    cmp_ = eval_gold.compare_metrics(client)
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"), "git_head": _git("rev-parse", "--short", "HEAD") or None,
        "dirty": bool(_git("status", "--porcelain")), "elapsed_s": round(time.time() - t0, 1),
        "isolated_dir": str(iso), "compare": cmp_,
    }
    (out / "eval_compare_cells.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
    print(f"cell_quote_provenance = {cmp_.get('cell_quote_provenance')} · 用时 {report['elapsed_s']}s")
    for row in cmp_.get("cell_quote_detail") or []:
        print(f"  {json.dumps(row, ensure_ascii=False)[:300]}")
    for k, v in cmp_.items():
        if k not in ("cell_quote_provenance", "cell_quote_detail"):
            print(f"  {k} = {json.dumps(v, ensure_ascii=False)[:200]}")
    print(f"已写出 {out / 'eval_compare_cells.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
