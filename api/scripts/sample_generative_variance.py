"""生成阶段重复采样：量 anchor_precision 等生成类指标的运行间波动（性能收口 2026-12-24）。

背景：全量 eval_gold 的 anchor_precision 门禁（≥0.85）只由 15 道生成题的回答决定，
回答由 LLM 生成，指标天然带采样噪声（历史 full 轮落在 0.83–0.93）。单轮低于门槛时
要区分「本轮采样偏低」与「真实回归」——重跑 95 分钟的全量太贵，这里只把
eval_gold.generative_metrics 重复 N 遍，看它自己的分布。

口径与 eval_gold 一致，两处不同：
- 回答缓存关闭（ANSWER_CACHE_ENABLED=0）：缓存键不含会话 id，同题重复问会直接回放
  上一遍的答案，量不出任何波动；
- 跑在 <out>/_isolated 的 data-real 副本上，不写开发库。

用法：cd api && python scripts/sample_generative_variance.py --out <dir> [--passes 3]
输出：<out>/generative_variance.json（逐遍指标 + 汇总）。
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_KEYS = ("anchor_precision", "anchor_claims", "supported_ratio", "hallucination_rate",
         "quote_unverified_rate", "best_anchors_ok")
THRESHOLD = 0.85   # eval_gold 金标门禁 anchor_precision 的阈值


def _git_head(root: Path) -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=root, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="生成阶段重复采样（anchor_precision 波动）")
    ap.add_argument("--out", required=True, help="输出目录（同时是隔离副本的父目录）")
    ap.add_argument("--passes", type=int, default=3)
    ap.add_argument("--data-src", default="", help="data-real 源目录（默认仓库内 data-real）")
    args = ap.parse_args()

    import eval_gold as eg

    # 隔离与关缓存都必须早于任何 app 模块导入（config 在首次导入时读 env）
    src = Path(args.data_src) if args.data_src else None
    eg._setup_isolation(Path(args.out), src)   # 复用评测脚本的隔离入口
    os.environ["ANSWER_CACHE_ENABLED"] = "0"

    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    db.init_db()
    client = TestClient(app)
    paper_id = eg.pick_paper()

    passes: list[dict] = []
    for i in range(1, args.passes + 1):
        t0 = time.time()
        g = eg.generative_metrics(client, paper_id)
        row = {"pass": i, **{k: g.get(k) for k in _KEYS}, "claims": g.get("claims"),
               "elapsed_s": round(time.time() - t0, 1),
               "failed_anchor_sample": [d for d in g.get("anchor_detail_sample") or []
                                        if not d.get("pass")]}
        passes.append(row)
        print(f"[PASS {i}/{args.passes}] anchor_precision={row['anchor_precision']} · "
              f"n={row['anchor_claims']} · supported={row['supported_ratio']} · "
              f"halluc={row['hallucination_rate']} · {row['elapsed_s']}s", flush=True)

    vals = [p["anchor_precision"] for p in passes]
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"), "git_head": _git_head(eg.ROOT_DIR),
        "paper_id": paper_id, "answer_cache": "off", "passes": passes,
        "summary": {"n": len(vals), "values": vals, "threshold": THRESHOLD,
                    "mean": round(statistics.fmean(vals), 3) if vals else None,
                    "stdev": round(statistics.stdev(vals), 3) if len(vals) > 1 else None,
                    "min": min(vals) if vals else None, "max": max(vals) if vals else None,
                    "ge_threshold": sum(v >= THRESHOLD for v in vals)},
    }
    out = Path(args.out) / "generative_variance.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写出：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
