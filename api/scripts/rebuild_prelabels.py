#!/usr/bin/env python
"""只重算校准集的模型预标（prelabels.json），**不动 labels.csv**（人工标注保留）。

背景：判卷器提示词/模型升级后需要重走校准；整跑 build_calibration_set.py 会从
eval 存档重建 items/labels——labels.csv 里已有的人工标注会被清掉（实际发生过：
100 条人工单值标注差点被覆盖）。本脚本读现有 items.csv 逐条重判，盲标文件分离。

用法（需真实 LLM）：
  cd api && uv run python scripts/rebuild_prelabels.py \
      [--calib ../docs/acceptance/eval-calibration]
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    ap = argparse.ArgumentParser(description="重算模型预标（labels.csv 不动）")
    ap.add_argument("--calib", default=str(ROOT / "docs" / "acceptance" / "eval-calibration"))
    args = ap.parse_args()
    calib = Path(args.calib)
    items_path = calib / "items.csv"
    if not items_path.exists():
        print(f"items.csv 不存在：{items_path}（先跑 build_calibration_set.py）")
        return 1
    with items_path.open(encoding="utf-8-sig") as f:
        items = [
            {"id": r["id"], "type": r["type"], "tag": r.get("tag", ""),
             "question": r.get("question", ""), "text": r.get("text", ""),
             "evidence": r.get("evidence", "")}
            for r in csv.DictReader(f)]
    print(f"重算 {len(items)} 条预标（claims {sum(1 for i in items if i['type'] == 'claim')}）…")

    # app 的 import 放在最后：保证 .env / 凭据环境与生产一致（真实 LLM 判卷）
    from build_calibration_set import write_prelabels
    write_prelabels(calib, items)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
