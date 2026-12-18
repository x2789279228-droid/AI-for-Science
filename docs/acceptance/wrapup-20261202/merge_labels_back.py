# -*- coding: utf-8 -*-
"""把 评测校准标注表.xlsx 的人工标注拆回 labels.csv（保行序/utf-8-sig），并校验词表。

T2-1 增加退化校验：某类型标注单一值占比 ≥80% 时拒绝写回（--allow-degenerate 显式
放行并留痕）——上一轮 100 条人工标注 60 supported + 40 correct 全单值，κ 恒 0，
校准白做；问题必须在写回入口拦住，而不是等 eval_kappa 出 0 才发现。
"""
import argparse
import collections
import csv
import sys
from pathlib import Path

from openpyxl import load_workbook

BASE = Path(__file__).resolve().parents[3]
XLSX = BASE / "docs" / "acceptance" / "wrapup-20261202" / "评测校准标注表.xlsx"
CALIB = BASE / "docs" / "acceptance" / "eval-calibration"
CLAIM = {"supported", "partial", "unsupported"}
ANS = {"correct", "partial", "incorrect"}


def main() -> int:
    ap = argparse.ArgumentParser(description="人工标注 xlsx → labels.csv（含退化校验）")
    ap.add_argument("--allow-degenerate", action="store_true",
                    help="放行单一值占比 ≥80%% 的退化标注（默认拒绝）")
    args = ap.parse_args()

    wb = load_workbook(XLSX)
    ws = wb["标注"]

    rows, filled, bad = [], 0, []
    for r in ws.iter_rows(min_row=2, values_only=True):
        iid, typ, tag = r[0], r[1], r[2]
        lab = (r[6] or "").strip()
        note = (r[7] or "").strip()
        if lab:
            filled += 1
            ok = CLAIM if typ == "claim" else ANS
            if lab not in ok:
                bad.append((iid, typ, lab))
        rows.append({"id": iid, "human_label": lab, "notes": note})

    by = {}
    for r in rows:
        if r["human_label"]:
            by[r["human_label"]] = by.get(r["human_label"], 0) + 1

    # ---- 退化校验：写回入口拦截单值标注（eval_kappa.degenerate_warnings 同口径）----
    degenerate = []
    for typ_name, prefix in (("论断", "c"), ("回答", "a")):
        labs = [r["human_label"] for r in rows
                if str(r["id"]).startswith(prefix) and r["human_label"]]
        if len(labs) < 10:
            continue
        top, n = collections.Counter(labs).most_common(1)[0]
        if n / len(labs) >= 0.8:
            degenerate.append(f"{typ_name}标注退化：{n}/{len(labs)} 全是「{top}」——"
                              "负例缺失，κ 无意义；请补标 partial/unsupported（或 incorrect）")
    if degenerate and not args.allow_degenerate:
        print("拒绝写回 labels.csv：", file=sys.stderr)
        for m in degenerate:
            print("  " + m, file=sys.stderr)
        print("（修复标注表后重跑；确要写回请加 --allow-degenerate，κ 报告会如实标记退化）",
              file=sys.stderr)
        return 2

    with open(CALIB / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "human_label", "notes"])
        w.writeheader()
        w.writerows(rows)

    print("已写回 labels.csv：", len(rows), "行；已填", filled, "条；分布", by)
    print("非法值：", bad if bad else "无")
    if degenerate:
        print("（--allow-degenerate 放行）退化标注：", degenerate)
    return 0


if __name__ == "__main__":
    sys.exit(main())
