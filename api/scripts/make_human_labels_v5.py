#!/usr/bin/env python
"""G5（修复一轮）：生成人工标注表 human_labels_v5.csv——只出表，不填标签。

从 docs/acceptance/eval-calibration/items.csv 取全部论断条目（type=claim，共 60 条），
按同目录 key.json 的 pipeline_status 分三档（supported / needs_check / 其余归
absent_or_unsupported；各 20 条），档内用固定种子打乱、再三档轮转交错——标注者
无法从行序猜档。表里只有 id、论断、证据：不含管线结论、判卷器结论、参考答案。
标注口径见同目录 human_labels_v5_RUBRIC.md。

用法：cd api && python scripts/make_human_labels_v5.py [--out <csv>]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "docs" / "acceptance" / "eval-calibration"
DEFAULT_OUT = ROOT / "docs" / "acceptance" / "vfix-round1-20261225" / "human_labels_v5.csv"
STRATA = ("supported", "needs_check", "absent_or_unsupported")
PER_STRATUM = 20
SEED = 20261225


def _stratum(pipeline_status: str) -> str:
    s = str(pipeline_status or "")
    return s if s in ("supported", "needs_check") else "absent_or_unsupported"


def main() -> int:
    ap = argparse.ArgumentParser(description="G5：生成人工标注表（不填标签）")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()
    items = {r["id"]: r for r in csv.DictReader((SRC / "items.csv").open(encoding="utf-8-sig"))}
    keys = json.loads((SRC / "key.json").read_text(encoding="utf-8")).get("keys") or []
    buckets: dict[str, list[dict]] = {s: [] for s in STRATA}
    for k in keys:
        it = items.get(k["id"])
        if not it or it.get("type") != "claim":
            continue
        buckets[_stratum(k.get("pipeline_status"))].append(
            {"id": k["id"], "claim": it.get("text", ""), "evidence": it.get("evidence", "")})
    sizes = {s: len(buckets[s]) for s in STRATA}
    if any(n < PER_STRATUM for n in sizes.values()):
        print(f"某档不足 {PER_STRATUM} 条：{sizes}", file=sys.stderr)
        return 1
    rng = random.Random(SEED)
    for s in STRATA:
        buckets[s] = sorted(buckets[s], key=lambda r: r["id"])
        rng.shuffle(buckets[s])
        buckets[s] = buckets[s][:PER_STRATUM]
    rows = [buckets[s][i] for i in range(PER_STRATUM) for s in STRATA]   # 三档轮转交错
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "claim", "evidence", "human_label", "notes"])
        w.writeheader()
        for r in rows:
            w.writerow({**r, "human_label": "", "notes": ""})
    print(f"已写出 {out}（{len(rows)} 条；源分布 {sizes}；表内不含档位与任何系统结论）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
