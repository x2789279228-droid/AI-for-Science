# -*- coding: utf-8 -*-
"""把 评测校准标注表.xlsx 的人工标注拆回 labels.csv（保行序/utf-8-sig），并校验词表。"""
import csv, sys
from openpyxl import load_workbook

BASE = r"D:\传智杯\scholar-agent"
XLSX = BASE + r"\docs\acceptance\wrapup-20261202\评测校准标注表.xlsx"
CALIB = BASE + r"\docs\acceptance\eval-calibration"

wb = load_workbook(XLSX)
ws = wb["标注"]
CLAIM = {"supported", "partial", "unsupported"}
ANS = {"correct", "partial", "incorrect"}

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

with open(CALIB + r"\labels.csv", "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["id", "human_label", "notes"])
    w.writeheader()
    w.writerows(rows)

by = {}
for r in rows:
    if r["human_label"]:
        by[(r["human_label"])] = by.get(r["human_label"], 0) + 1
print("已写回 labels.csv：", len(rows), "行；已填", filled, "条；分布", by)
print("非法值：", bad if bad else "无")
